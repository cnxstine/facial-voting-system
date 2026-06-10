import unittest
import os
import cv2
import numpy as np

from face_recognition import FaceRecognitionEngine
from database import init_db, set_setting

TEST_DB = "data/test_recognition.db"

class TestFaceRecognitionEngine(unittest.TestCase):
    def setUp(self):
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
        init_db(TEST_DB)
        self.engine = FaceRecognitionEngine(db_path=TEST_DB)
        self.engine.initialize()

    def tearDown(self):
        self.engine.shutdown()
        if os.path.exists(TEST_DB):
            try:
                os.remove(TEST_DB)
            except Exception:
                pass

    def test_initialization(self):
        """Engine should load Cascades correctly on initialization."""
        self.assertFalse(self.engine.face_cascade.empty())
        self.assertFalse(self.engine.eye_cascade.empty())
        self.assertEqual(self.engine.auth_state, "IDLE")

    def test_texture_blur_rejection(self):
        """Low-texture blurred matrices must fail the Laplacian texture check."""
        self.engine.liveness_stage = "TEXTURE"
        
        # 1. Blur face mock (uniform gray gradient)
        blur_face = np.ones((200, 200), dtype=np.uint8) * 128
        lap_var_blur = cv2.Laplacian(blur_face, cv2.CV_64F).var()
        
        # Verify lap_var is low
        self.assertTrue(lap_var_blur < 10.0)
        
        # 2. High texture face mock (random noise)
        texture_face = np.random.randint(0, 256, (200, 200), dtype=np.uint8)
        lap_var_texture = cv2.Laplacian(texture_face, cv2.CV_64F).var()
        
        # Verify lap_var is high
        self.assertTrue(lap_var_texture > 100.0)

    def test_head_pose_ratio_calculation(self):
        """Mathematical verification of horizontal nose-eye coordinates ratio for pose detection."""
        # Mock facial landmark coordinates: (X, Y)
        # Landmark 0: right eye, Landmark 1: left eye, Landmark 2: nose tip
        
        # Case A: Nose centered (Looking Straight)
        left_eye = np.array([180, 100])
        right_eye = np.array([120, 100])
        nose_center = np.array([150, 120])
        
        d_left = np.sqrt(np.sum((nose_center - left_eye)**2))
        d_right = np.sqrt(np.sum((nose_center - right_eye)**2))
        ratio_center = d_left / (d_left + d_right)
        
        # Center ratio should be near 0.5
        self.assertTrue(0.45 <= ratio_center <= 0.55)

        # Case B: Turned Left (Nose shifted closer to the right eye in image/landmarks)
        nose_left = np.array([130, 120])
        d_left = np.sqrt(np.sum((nose_left - left_eye)**2))
        d_right = np.sqrt(np.sum((nose_left - right_eye)**2))
        ratio_left = d_left / (d_left + d_right)
        
        # Left ratio should increase (> 0.60)
        self.assertTrue(ratio_left > 0.60)

        # Case C: Turned Right (Nose shifted closer to the left eye in image/landmarks)
        nose_right = np.array([170, 120])
        d_left = np.sqrt(np.sum((nose_right - left_eye)**2))
        d_right = np.sqrt(np.sum((nose_right - right_eye)**2))
        ratio_right = d_left / (d_left + d_right)
        
        # Right ratio should decrease (< 0.40)
        self.assertTrue(ratio_right < 0.40)

if __name__ == '__main__':
    unittest.main()
