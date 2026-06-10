import os
import cv2
import numpy as np
import threading
import time
import logging
import sqlite3
from auth_interfaces import AbstractAuthenticationMethod
from events import event_bus
from database import DB_PATH, get_setting, log_audit

logger = logging.getLogger(__name__)

# Paths for models
YUNET_MODEL_PATH = "data/models/face_detection_yunet_2023mar.onnx"
LBPH_MODEL_PATH = "data/models/lbph_model.xml"

class CameraStream:
    """Asynchronous camera frame grabber to prevent blocking on low-resource hardware."""
    def __init__(self, src=0):
        self.stream = cv2.VideoCapture(src)
        # Set resolution for Pi Zero 2W performance (640x480)
        self.stream.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.stream.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        self.grabbed, self.frame = self.stream.read()
        self.stopped = False
        self.lock = threading.Lock()
        
        # FPS calculation
        self.fps = 0.0
        self._fps_count = 0
        self._fps_start_time = time.time()

    def start(self):
        t = threading.Thread(target=self.update, name="CameraGrabber", daemon=True)
        t.start()
        return self

    def update(self):
        while not self.stopped:
            grabbed, frame = self.stream.read()
            if not grabbed:
                # Retrying connection if frame drop
                time.sleep(0.1)
                continue
            
            with self.lock:
                self.grabbed = grabbed
                self.frame = frame

            # FPS metrics
            self._fps_count += 1
            now = time.time()
            elapsed = now - self._fps_start_time
            if elapsed >= 1.0:
                self.fps = self._fps_count / elapsed
                self._fps_count = 0
                self._fps_start_time = now

    def read(self):
        with self.lock:
            return self.grabbed, self.frame.copy() if self.frame is not None else None

    def stop(self):
        self.stopped = True
        self.stream.release()


class FaceRecognitionEngine(AbstractAuthenticationMethod):
    """
    Production-grade facial authentication engine using YuNet/Haar cascades for detection,
    LBPH for recognition, and a multi-stage liveness verification pipeline (Texture, Blink, Motion).
    """
    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.camera = None
        self.recognizer = None
        
        # State tracking
        self.is_active = False
        self.current_voter_id = None
        self.auth_state = "IDLE" # IDLE, TESTING_LIVENESS, TESTING_RECOGNITION, SUCCESS, FAILED
        self.liveness_stage = "TEXTURE" # TEXTURE, BLINK, TURN_LEFT, TURN_RIGHT, COMPLETE
        
        # Liveness progress
        self.blink_detected = False
        self.eye_state_history = [] # Tracks eye-cascade findings (True = Open, False = Closed)
        self.initial_head_ratio = None
        self.head_turn_left_passed = False
        self.head_turn_right_passed = False
        self.liveness_start_time = 0.0
        
        # Repositioning / Retries
        self.uncertain_attempts = 0
        self.last_recognized_name = None
        self.last_recognized_id = None

        # Haar fallback files
        self.face_cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        self.eye_cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_eye.xml")
        self.face_cascade = None
        self.eye_cascade = None
        
        # YuNet Detector
        self.detector = None
        self.use_yunet = False

        self._processing_thread = None

    def initialize(self) -> bool:
        """Initializes detectors, loads cascades/YuNet, and prepares the LBPH recognizer."""
        logger.info("Initializing FaceRecognitionEngine...")

        # 1. Try loading YuNet face detector
        if os.path.exists(YUNET_MODEL_PATH):
            try:
                # Create detector. Default input size is 320x240
                self.detector = cv2.FaceDetectorYN.create(
                    model=YUNET_MODEL_PATH,
                    config="",
                    input_size=(320, 240),
                    score_threshold=0.85,
                    nms_threshold=0.3,
                    top_k=1
                )
                self.use_yunet = True
                logger.info("OpenCV YuNet detector loaded successfully.")
            except Exception as e:
                logger.error("Failed to load YuNet model: %s. Falling back to Haar Cascades.", e)
                self.use_yunet = False
        else:
            logger.warning("YuNet model file not found at %s. Falling back to Haar Cascades.", YUNET_MODEL_PATH)
            self.use_yunet = False

        # Load Haar cascades (used as fallback or for eye blink detection)
        try:
            self.face_cascade = cv2.CascadeClassifier(self.face_cascade_path)
            self.eye_cascade = cv2.CascadeClassifier(self.eye_cascade_path)
            if self.face_cascade.empty() or self.eye_cascade.empty():
                raise RuntimeError("Failed to load Haar Cascade XML files.")
            logger.info("Haar Cascade models loaded.")
        except Exception as e:
            logger.error("Error loading Haar Cascades: %s", e)
            return False

        if not self.use_yunet:
            # Log the fallback event
            log_audit("SYSTEM_FALLBACK", None, "WARNING", "YuNet face detector unavailable. Fell back to Haar Cascade.", path=self.db_path)
            event_bus.publish("SYSTEM_HEALTH_ALERT", {"level": "WARNING", "message": "YuNet unavailable. Using Haar Cascade."})

        # 2. Load LBPH Face Recognizer
        try:
            self.recognizer = cv2.face.LBPHFaceRecognizer_create()
            if os.path.exists(LBPH_MODEL_PATH):
                self.recognizer.read(LBPH_MODEL_PATH)
                logger.info("LBPH recognizer loaded model from %s.", LBPH_MODEL_PATH)
            else:
                logger.warning("LBPH face recognition model not found. System requires voter registration.")
        except Exception as e:
            logger.error("Failed to initialize LBPH recognizer: %s", e)
            return False

        return True

    def start_auth(self, voter_id: str = None) -> bool:
        """Starts the background processing thread for voter authentication."""
        if self.is_active:
            return True

        # Check if LBPH model is loaded
        if not os.path.exists(LBPH_MODEL_PATH):
            logger.error("Cannot start authentication: LBPH model file is missing.")
            return False

        self.current_voter_id = voter_id
        self.is_active = True
        self.auth_state = "TESTING_LIVENESS"
        self.liveness_stage = "TEXTURE"
        self.blink_detected = False
        self.eye_state_history.clear()
        self.initial_head_ratio = None
        self.head_turn_left_passed = False
        self.head_turn_right_passed = False
        self.uncertain_attempts = 0
        self.liveness_start_time = time.time()

        # Start camera stream
        if not self.camera:
            try:
                self.camera = CameraStream().start()
            except Exception as e:
                logger.error("Failed to start camera stream: %s", e)
                self.is_active = False
                return False

        # Start authentication loop
        self._processing_thread = threading.Thread(target=self._auth_loop, name="AuthEngineLoop", daemon=True)
        self._processing_thread.start()
        logger.info("Authentication thread started.")
        return True

    def reset(self) -> None:
        """Resets the state back to IDLE, keeping camera stream alive for performance."""
        self.is_active = False
        self.auth_state = "IDLE"
        self.liveness_stage = "COMPLETE"
        self.current_voter_id = None
        self.blink_detected = False
        self.uncertain_attempts = 0
        logger.info("Authentication engine reset.")

    def shutdown(self) -> None:
        """Stops authentication and releases camera hardware."""
        self.reset()
        if self.camera:
            self.camera.stop()
            self.camera = None
            logger.info("Camera stream stopped.")

    def get_status(self) -> dict:
        """Returns diagnostic state metrics."""
        return {
            "is_active": self.is_active,
            "auth_state": self.auth_state,
            "liveness_stage": self.liveness_stage,
            "uncertain_attempts": self.uncertain_attempts,
            "camera_fps": round(self.camera.fps, 1) if self.camera else 0.0,
            "use_yunet": self.use_yunet
        }

    def _auth_loop(self):
        """Worker thread processing camera frames for liveness and recognition."""
        logger.info("Authentication processing loop running.")
        frame_skip_counter = 0

        while self.is_active:
            t0 = time.time()
            grabbed, frame = self.camera.read()
            if not grabbed or frame is None:
                time.sleep(0.05)
                continue

            # Update FPS in the system monitor
            from system_monitor import system_monitor
            system_monitor.update_fps(self.camera.fps)

            # Resize frame for efficient processing (320x240)
            small_frame = cv2.resize(frame, (320, 240))
            gray = cv2.cvtColor(small_frame, cv2.COLOR_BGR2GRAY)
            height, width = small_frame.shape[:2]

            # Detect faces
            face_coords = None
            landmarks = None

            if self.use_yunet:
                self.detector.setInputSize((width, height))
                retval, faces = self.detector.detect(small_frame)
                if retval and faces is not None and len(faces) > 0:
                    # Get first detected face
                    face = faces[0]
                    # Format: x, y, w, h
                    face_coords = (int(face[0]), int(face[1]), int(face[2]), int(face[3]))
                    # Extract 5 landmarks (right eye, left eye, nose tip, right mouth, left mouth)
                    landmarks = face[4:14].reshape((5, 2))
            else:
                faces = self.face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(60, 60))
                if len(faces) > 0:
                    face_coords = tuple(faces[0])

            # Publish raw frame details for UI drawing
            overlay_data = {
                "face_coords": face_coords,
                "liveness_stage": self.liveness_stage,
                "auth_state": self.auth_state,
                "uncertain_attempts": self.uncertain_attempts
            }
            event_bus.publish("FRAME_PROCESSED", overlay_data)

            if face_coords is None:
                # No face detected
                self.eye_state_history.clear()
                self.initial_head_ratio = None
                time.sleep(0.03)
                continue

            fx, fy, fw, fh = face_coords
            # Bound coordinates to frame
            fx = max(0, fx)
            fy = max(0, fy)
            fw = min(fw, width - fx)
            fh = min(fh, height - fy)

            # Crop face area
            face_gray_crop = gray[fy:fy+fh, fx:fx+fw]

            # -----------------------------------------------------------------
            # STAGE 1: TEXTURE CHECK (Blur & Screen Replay Protection)
            # -----------------------------------------------------------------
            if self.liveness_stage == "TEXTURE":
                laplacian_var = cv2.Laplacian(face_gray_crop, cv2.CV_64F).var()
                blur_thresh = float(get_setting("blur_threshold", 80.0, self.db_path))

                if laplacian_var < blur_thresh:
                    # Blurry/Spoof detected
                    logger.warning("Texture Check Failed: low Laplacian variance (%s)", laplacian_var)
                    log_audit("LIVENESS_FAILED", None, "REJECTED", f"Low texture variance: {laplacian_var:.1f}", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "LIVENESS_TEXTURE_FAILED"})
                    self.auth_state = "FAILED"
                    self.reset()
                    break
                elif laplacian_var > 650.0:
                    # Likely digital screen Moire / Glare
                    logger.warning("Texture Check Failed: high Laplacian variance (possible screen attack): %s", laplacian_var)
                    log_audit("LIVENESS_FAILED", None, "REJECTED", f"High texture variance: {laplacian_var:.1f}", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "LIVENESS_GLARE_FAILED"})
                    self.auth_state = "FAILED"
                    self.reset()
                    break
                else:
                    self.liveness_stage = "BLINK"
                    self.liveness_start_time = time.time()
                    event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "BLINK"})

            # -----------------------------------------------------------------
            # STAGE 2: BLINK VERIFICATION
            # -----------------------------------------------------------------
            elif self.liveness_stage == "BLINK":
                # Timeout check (5 seconds to complete blink)
                if time.time() - self.liveness_start_time > 8.0:
                    logger.warning("Blink Verification Timeout")
                    log_audit("LIVENESS_FAILED", None, "REJECTED", "Blink verification timed out.", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "LIVENESS_BLINK_TIMEOUT"})
                    self.auth_state = "FAILED"
                    self.reset()
                    break

                eyes_detected = False
                if self.use_yunet and landmarks is not None:
                    # Crop eye regions centered around landmarks
                    # Landmark 0: right eye (voter's right, so left of image), Landmark 1: left eye (voter's left)
                    for eye_idx in [0, 1]:
                        ex_center, ey_center = landmarks[eye_idx]
                        # Create box around center (rescaled relative to cropped face coordinates)
                        ex = int(ex_center - 20)
                        ey = int(ey_center - 15)
                        ew, eh = 40, 30
                        # Clamp bounds
                        ex = max(0, ex)
                        ey = max(0, ey)
                        eye_crop = small_frame[ey:ey+eh, ex:ex+ew]
                        if eye_crop.size > 0:
                            eye_gray = cv2.cvtColor(eye_crop, cv2.COLOR_BGR2GRAY)
                            detected_eyes = self.eye_cascade.detectMultiScale(eye_gray, 1.15, 2)
                            if len(detected_eyes) > 0:
                                eyes_detected = True
                                break
                else:
                    # Fallback: crop upper 55% of the face region
                    eye_region_y = int(fh * 0.55)
                    face_eyes_crop = face_gray_crop[0:eye_region_y, :]
                    detected_eyes = self.eye_cascade.detectMultiScale(face_eyes_crop, 1.15, 3)
                    if len(detected_eyes) > 0:
                        eyes_detected = True

                # Track eye open/close sequence
                self.eye_state_history.append(eyes_detected)
                if len(self.eye_state_history) > 30:
                    self.eye_state_history.pop(0)

                # Blink condition: transitions from open -> closed -> open
                # E.g. sequence of: True (open) -> False (closed) -> True (open)
                # Let's inspect the state history for this signature
                if self._check_blink_pattern():
                    logger.info("Blink detected successfully.")
                    self.liveness_stage = "TURN_LEFT"
                    self.initial_head_ratio = None
                    self.liveness_start_time = time.time()
                    event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "TURN_LEFT"})

            # -----------------------------------------------------------------
            # STAGE 3: MOTION VERIFICATION (Turn Head Left)
            # -----------------------------------------------------------------
            elif self.liveness_stage == "TURN_LEFT":
                if time.time() - self.liveness_start_time > 8.0:
                    logger.warning("Head Turn Left Timeout")
                    log_audit("LIVENESS_FAILED", None, "REJECTED", "Turn Head Left timed out.", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "LIVENESS_MOTION_TIMEOUT"})
                    self.auth_state = "FAILED"
                    self.reset()
                    break

                if self.use_yunet and landmarks is not None:
                    # Calculate ratio of nose tip between eyes
                    lex, ley = landmarks[1] # Left eye
                    rex, rey = landmarks[0] # Right eye
                    nx, ny = landmarks[2]   # Nose tip

                    d_left = np.sqrt((nx - lex)**2 + (ny - ley)**2)
                    d_right = np.sqrt((nx - rex)**2 + (ny - rey)**2)
                    ratio = d_left / (d_left + d_right + 1e-6)

                    # Turn left: nose moves closer to the right eye in the image,
                    # so d_right decreases, meaning ratio increases.
                    # Wait, let's look at the ratio:
                    # Left turn -> nose tip shifts right in image -> d_right decreases, ratio increases.
                    # Let's check both extremes: if ratio > 0.65 (Turn Left)
                    if ratio > 0.65:
                        self.liveness_stage = "TURN_RIGHT"
                        self.liveness_start_time = time.time()
                        event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "TURN_RIGHT"})
                else:
                    # Fallback: track center X offset of the bounding box
                    # Normal center is ~160 (frame is 320px wide)
                    center_x = fx + (fw / 2.0)
                    if self.initial_head_ratio is None:
                        self.initial_head_ratio = center_x # store baseline
                    
                    # Turn left -> center X shifts left (decreases)
                    if center_x < (self.initial_head_ratio - 35):
                        self.liveness_stage = "TURN_RIGHT"
                        self.initial_head_ratio = None # reset baseline
                        self.liveness_start_time = time.time()
                        event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "TURN_RIGHT"})

            # -----------------------------------------------------------------
            # STAGE 4: MOTION VERIFICATION (Turn Head Right)
            # -----------------------------------------------------------------
            elif self.liveness_stage == "TURN_RIGHT":
                if time.time() - self.liveness_start_time > 8.0:
                    logger.warning("Head Turn Right Timeout")
                    log_audit("LIVENESS_FAILED", None, "REJECTED", "Turn Head Right timed out.", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "LIVENESS_MOTION_TIMEOUT"})
                    self.auth_state = "FAILED"
                    self.reset()
                    break

                if self.use_yunet and landmarks is not None:
                    lex, ley = landmarks[1]
                    rex, rey = landmarks[0]
                    nx, ny = landmarks[2]

                    d_left = np.sqrt((nx - lex)**2 + (ny - ley)**2)
                    d_right = np.sqrt((nx - rex)**2 + (ny - rey)**2)
                    ratio = d_left / (d_left + d_right + 1e-6)

                    # Turn right -> nose tip shifts left in image -> d_left decreases, ratio decreases (< 0.35)
                    if ratio < 0.35:
                        self.liveness_stage = "COMPLETE"
                        self.auth_state = "TESTING_RECOGNITION"
                        event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "COMPLETE"})
                else:
                    center_x = fx + (fw / 2.0)
                    if self.initial_head_ratio is None:
                        self.initial_head_ratio = center_x
                    
                    # Turn right -> center X shifts right (increases)
                    if center_x > (self.initial_head_ratio + 35):
                        self.liveness_stage = "COMPLETE"
                        self.auth_state = "TESTING_RECOGNITION"
                        event_bus.publish("LIVENESS_STAGE_CHANGED", {"stage": "COMPLETE"})

            # -----------------------------------------------------------------
            # STAGE 5: RECOGNITION (LBPH Inference)
            # -----------------------------------------------------------------
            elif self.auth_state == "TESTING_RECOGNITION":
                # Resizing the cropped grayscale face to 200x200 (LBPH expectation)
                face_resized = cv2.resize(face_gray_crop, (200, 200))
                
                try:
                    t_inf_start = time.time()
                    label_idx, confidence = self.recognizer.predict(face_resized)
                    latency_ms = (time.time() - t_inf_start) * 1000.0
                    event_bus.publish("RECOGNITION_COMPLETE", {"latency_ms": latency_ms})

                    # Read configuration thresholds
                    recognition_thresh = float(get_setting("recognition_threshold", 50.0, self.db_path))
                    uncertain_thresh = float(get_setting("uncertain_threshold", 75.0, self.db_path))

                    logger.info("LBPH Prediction: label=%s, distance=%s (thresh_accept=%s, thresh_uncertain=%s)",
                                label_idx, confidence, recognition_thresh, uncertain_thresh)

                    # Query voter database to resolve candidate voter info
                    voter_info = self._get_voter_by_label(label_idx)

                    if voter_info:
                        voter_id = voter_info['voter_id']
                        name = voter_info['name']

                        # If 1:1 authentication is requested, assert matching voter ID
                        if self.current_voter_id and self.current_voter_id != voter_id:
                            # Recognized a face, but not the requested voter
                            logger.warning("Voter ID mismatch: recognized %s, expected %s", voter_id, self.current_voter_id)
                            # Treat as rejected to prevent cross-person approval
                            confidence = 999.0

                        if confidence < recognition_thresh:
                            # ACCEPTED
                            logger.info("Authentication SUCCESS for voter: %s (%s)", name, voter_id)
                            self.auth_state = "SUCCESS"
                            self.last_recognized_name = name
                            self.last_recognized_id = voter_id
                            
                            event_bus.publish("FACE_RECOGNIZED", {
                                "voter_id": voter_id,
                                "name": name,
                                "confidence": confidence
                            })
                            # Terminate loop
                            self.is_active = False
                            break

                        elif confidence <= uncertain_thresh:
                            # UNCERTAIN
                            self.uncertain_attempts += 1
                            logger.warning("Authentication UNCERTAIN (dist=%s). Attempt %s of 3", confidence, self.uncertain_attempts)
                            
                            event_bus.publish("RECOGNITION_UNCERTAIN", {
                                "attempt": self.uncertain_attempts,
                                "message": "Please look straight at the camera and hold still."
                            })

                            if self.uncertain_attempts >= 3:
                                logger.error("Authentication REJECTED: 3 uncertain attempts exceeded.")
                                log_audit("AUTHENTICATION_REJECTED", voter_id if self.current_voter_id else None, "REJECTED", "Too many uncertain attempts.", path=self.db_path)
                                event_bus.publish("AUTHORIZATION_DENIED", {"reason": "RECOGNITION_UNCERTAIN_MAX_EXCEEDED"})
                                self.auth_state = "FAILED"
                                self.reset()
                                break
                            else:
                                # Sleep briefly to let user reposition
                                time.sleep(1.5)
                        else:
                            # REJECTED
                            logger.error("Authentication REJECTED (dist=%s).", confidence)
                            log_audit("AUTHENTICATION_REJECTED", voter_info['voter_id'], "REJECTED", f"Low confidence score: {confidence:.1f}", path=self.db_path)
                            event_bus.publish("AUTHORIZATION_DENIED", {"reason": "RECOGNITION_LOW_CONFIDENCE"})
                            self.auth_state = "FAILED"
                            self.reset()
                            break
                    else:
                        logger.error("LBPH prediction returned index %s, but no matching database entry exists.", label_idx)
                        event_bus.publish("AUTHORIZATION_DENIED", {"reason": "RECOGNITION_UNKNOWN_FACE"})
                        self.auth_state = "FAILED"
                        self.reset()
                        break

                except Exception as e:
                    logger.error("Error during LBPH prediction: %s", e)
                    self.auth_state = "FAILED"
                    self.reset()
                    break

            # Frame processing throttle (approx 20-30 FPS max loop execution on Pi Zero)
            elapsed_processing = time.time() - t0
            sleep_time = max(0.01, 0.04 - elapsed_processing)
            time.sleep(sleep_time)

    def _check_blink_pattern(self):
        """Analyzes the recent eye states for an Open -> Closed -> Open signature."""
        if len(self.eye_state_history) < 3:
            return False

        # Convert state history to binary runs (1 = Open, 0 = Closed)
        states = [1 if s else 0 for s in self.eye_state_history]
        
        # We need to find transitions. Let's look for:
        # Some ones (eyes open), followed by some zeros (eyes closed), followed by some ones (eyes open).
        # We can run a simple pattern match or count state changes:
        # A simple state machine checking the history
        has_open_start = False
        has_closed = False
        has_open_end = False
        
        for state in states:
            if not has_open_start and state == 1:
                has_open_start = True
            elif has_open_start and not has_closed and state == 0:
                has_closed = True
            elif has_closed and not has_open_end and state == 1:
                has_open_end = True
                
        if has_open_start and has_closed and has_open_end:
            # Clear history so we don't trigger multiple blinks
            self.eye_state_history.clear()
            return True
            
        return False

    def _get_voter_by_label(self, label_idx):
        """Looks up a voter in the SQLite database by their LBPH label index."""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT voter_id, name FROM voters WHERE id = ?", (label_idx,))
            row = cursor.fetchone()
            conn.close()
            return row
        except Exception as e:
            logger.error("Failed to query voter by label index: %s", e)
            return None

# Global recognizer instance
face_engine = FaceRecognitionEngine()
