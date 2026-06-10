import os
import time
import logging
import sqlite3
from flask import Flask, render_template, Response, request, jsonify, session, redirect, url_for, send_file
import numpy as np
import cv2

# Import custom modules
from database import DB_PATH, init_db, get_db_connection, set_setting, get_setting, log_audit
from face_recognition import face_engine, CameraStream, YUNET_MODEL_PATH
from voter_manager import register_voter_metadata, save_face_sample, train_model, delete_voter
from voting_engine import voting_engine
from gpio_handler import gpio_handler
from system_monitor import system_monitor
from events import event_bus
from backup_manager import create_backup, restore_backup, get_available_backups

# Configure Logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "voting_system_super_secret_key_10293")

# Admin credentials
ADMIN_USER = "admin"
ADMIN_PASS = "securepass"

# Temp registration state
reg_state = {
    "voter_id": None,
    "name": None
}

def admin_required(f):
    """Decorator to enforce admin login."""
    def wrapper(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    wrapper.__name__ = f.__name__
    return wrapper

@app.route('/')
def index():
    """Main voter terminal interface."""
    return render_template('voter.html')

def generate_frames():
    """Generates JPEG frame byte stream for the client video feed with server-side HUD overlays."""
    # Ensure camera stream is initialized at startup
    if not face_engine.camera:
        try:
            face_engine.camera = CameraStream().start()
            logger.info("Camera Stream auto-started for video feed.")
        except Exception as e:
            logger.error("Failed to start camera for video feed: %s", e)

    # State tracking variables for server-side drawing
    last_draw_time = 0
    cached_face = None
    
    # Subscribe to FRAME_PROCESSED to cache coordinates for overlays
    def cache_overlay(event):
        nonlocal cached_face
        cached_face = event.data
    
    event_bus.subscribe("FRAME_PROCESSED", cache_overlay)

    try:
        while True:
            grabbed, frame = face_engine.camera.read() if face_engine.camera else (False, None)
            
            if not grabbed or frame is None:
                # Fallback black frame if camera is offline
                img = np.zeros((480, 640, 3), dtype=np.uint8)
                cv2.putText(img, "CAMERA SIGNAL OFFLINE", (150, 240), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
                ret, jpeg = cv2.imencode('.jpg', img)
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + jpeg.tobytes() + b'\r\n\r\n')
                time.sleep(0.1)
                continue

            # Draw face bounding box overlay if a face is detected
            if cached_face and cached_face.get("face_coords"):
                fx, fy, fw, fh = cached_face["face_coords"]
                # Scale coordinates back up (320x240 processing -> 640x480 stream frame)
                fx_u, fy_u, fw_u, fh_u = fx * 2, fy * 2, fw * 2, fh * 2
                
                # Determine box color based on liveness stage
                stage = cached_face.get("liveness_stage")
                state = cached_face.get("auth_state")
                
                color = (255, 240, 0) # Neon blue (BGR: 255, 240, 0)
                if stage == "COMPLETE" or state == "SUCCESS":
                    color = (0, 240, 46) # Neon green
                elif stage == "BLINK":
                    color = (221, 78, 157) # Neon purple
                
                # Draw Corner ticks for a sci-fi HUD look
                length = 20
                thickness = 3
                # Top Left
                cv2.line(frame, (fx_u, fy_u), (fx_u + length, fy_u), color, thickness)
                cv2.line(frame, (fx_u, fy_u), (fx_u, fy_u + length), color, thickness)
                # Top Right
                cv2.line(frame, (fx_u + fw_u, fy_u), (fx_u + fw_u - length, fy_u), color, thickness)
                cv2.line(frame, (fx_u + fw_u, fy_u), (fx_u + fw_u, fy_u + length), color, thickness)
                # Bottom Left
                cv2.line(frame, (fx_u, fy_u + fh_u), (fx_u + length, fy_u + fh_u), color, thickness)
                cv2.line(frame, (fx_u, fy_u + fh_u), (fx_u, fy_u + fh_u - length), color, thickness)
                # Bottom Right
                cv2.line(frame, (fx_u + fw_u, fy_u + fh_u), (fx_u + fw_u - length, fy_u + fh_u), color, thickness)
                cv2.line(frame, (fx_u + fw_u, fy_u + fh_u), (fx_u + fw_u, fy_u + fh_u - length), color, thickness)

                # Draw uncertainty warning overlay if necessary
                if cached_face.get("uncertain_attempts", 0) > 0:
                    cv2.putText(frame, "HOLD STILL - REPOSITIONING", (fx_u - 10, fy_u - 15),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 196, 241), 2) # Yellow warning

            # Encode frame to JPEG
            ret, jpeg = cv2.imencode('.jpg', frame)
            if not ret:
                continue

            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + jpeg.tobytes() + b'\r\n\r\n')
            
            # Control frame rate output to browser (approx 25 FPS)
            time.sleep(0.04)
    finally:
        event_bus.unsubscribe("FRAME_PROCESSED", cache_overlay)

@app.route('/video_feed')
def video_feed():
    """Serves camera stream MJPEG feed."""
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/api/voting_status')
def api_voting_status():
    """Exposes current voting engine and liveness checks statuses."""
    # Auto-activate face engine to authenticating state if in IDLE mode
    if not face_engine.is_active and voting_engine.state == "IDLE":
        election_state = get_setting("election_state", "PREPARATION")
        if election_state == "ACTIVE":
            face_engine.start_auth()

    status = {
        "engine_state": voting_engine.state,
        "liveness_stage": face_engine.liveness_stage,
        "authorized_voter": voting_engine.authorized_voter_name,
        "elapsed_s": voting_engine.get_status().get("elapsed_s", 0.0),
        "uncertain_attempts": face_engine.uncertain_attempts,
        "election_state": get_setting("election_state", "PREPARATION")
    }
    return jsonify(status)

@app.route('/api/cast_vote', methods=['POST'])
def api_cast_vote():
    """API endpoint to cast a vote through the web UI (simulating button press)."""
    data = request.json or {}
    cand_id = data.get("candidate_id")
    if not cand_id:
        return jsonify({"status": "error", "message": "candidate_id missing"}), 400

    # Execute vote casting
    success = voting_engine.cast_vote(cand_id)
    
    if success:
        # Stop facial recognition loop to wait for next voter
        face_engine.shutdown()
        return jsonify({"status": "success"})
    else:
        # Retrieve error explanation
        return jsonify({"status": "error", "message": "Vote rejected. Session may have timed out or already voted."}), 400

# -----------------------------------------------------------------------------
# ADMIN DASHBOARD ROUTES
# -----------------------------------------------------------------------------
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    """Handles admin authentication."""
    if session.get('admin_logged_in'):
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        user = request.form.get('username')
        passwd = request.form.get('password')
        
        if user == ADMIN_USER and passwd == ADMIN_PASS:
            session['admin_logged_in'] = True
            log_audit("ADMIN_LOGIN", None, "SUCCESS", "Administrator unlocked command center.")
            return redirect(url_for('admin_dashboard'))
        else:
            log_audit("ADMIN_LOGIN", None, "FAILED", f"Invalid credentials attempted for: {user}")
            return render_template('admin_login.html', error="Invalid security credentials. Access denied.")
            
    return render_template('admin_login.html')

@app.route('/admin/logout')
def admin_logout():
    """Destroys admin session."""
    session.pop('admin_logged_in', None)
    log_audit("ADMIN_LOGOUT", None, "SUCCESS", "Administrator locked command center.")
    return redirect(url_for('index'))

@app.route('/admin')
@admin_required
def admin_dashboard():
    """Renders dashboard results page."""
    res = voting_engine.get_election_results()
    res["election_state"] = get_setting("election_state", "PREPARATION")
    return render_template('admin_dashboard.html', results=res)

@app.route('/admin/voters')
@admin_required
def admin_voters():
    """Lists registered voters."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, voter_id, name, has_voted, created_at FROM voters ORDER BY id DESC")
    voters = cursor.fetchall()
    conn.close()
    return render_template('admin_voters.html', voters=voters)

@app.route('/admin/voters/delete/<voter_id>', methods=['POST'])
@admin_required
def admin_voters_delete(voter_id):
    """Deletes voter records and rebuilds model."""
    success = delete_voter(voter_id)
    if success:
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "Failed to delete voter."}), 400

@app.route('/admin/register')
@admin_required
def admin_register():
    """Registration template portal."""
    return render_template('admin_register.html')

@app.route('/api/register/start', methods=['POST'])
@admin_required
def api_register_start():
    """Initializes voter details for capture session."""
    data = request.json or {}
    voter_id = data.get("voter_id")
    name = data.get("name")
    
    if not voter_id or not name:
        return jsonify({"status": "error", "message": "Missing fields"}), 400

    # Reset/Pre-load temporary state
    reg_state["voter_id"] = voter_id
    reg_state["name"] = name
    
    # Temporarily shutdown voting auth loop to claim camera exclusively for registration
    face_engine.shutdown()
    
    return jsonify({"status": "success"})

@app.route('/api/register/capture')
@admin_required
def api_register_capture():
    """Captures a single snapshot, crops face, and saves it."""
    sample_idx = request.args.get('sample_idx', type=int)
    voter_id = reg_state.get("voter_id")
    
    if sample_idx is None or not voter_id:
        return jsonify({"status": "error", "message": "Registration state not active."}), 400

    # Ensure camera stream is active
    if not face_engine.camera:
        face_engine.camera = CameraStream().start()

    # Wait briefly for a fresh frame
    time.sleep(0.05)
    grabbed, frame = face_engine.camera.read()
    if not grabbed or frame is None:
        return jsonify({"status": "error", "message": "Camera signal missing."}), 400

    success = save_face_sample(voter_id, frame, sample_idx)
    if success:
        return jsonify({"status": "success", "index": sample_idx})
    else:
        return jsonify({"status": "error", "message": "Face bounding box not found."}), 400

@app.route('/api/register/submit', methods=['POST'])
@admin_required
def api_register_submit():
    """Inserts voter into database and retrains recognition model."""
    voter_id = reg_state.get("voter_id")
    name = reg_state.get("name")
    
    if not voter_id or not name:
        return jsonify({"status": "error", "message": "Registration state missing."}), 400

    # Write metadata
    db_id = register_voter_metadata(voter_id, name)
    if not db_id:
        return jsonify({"status": "error", "message": "Voter ID is already registered."}), 400

    # Retrain model
    trained = train_model()
    
    # Clean temporary registration state
    reg_state["voter_id"] = None
    reg_state["name"] = None
    
    # Reload model inside face recognizer
    face_engine.initialize()

    if trained:
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "Failed to train LBPH biometric model."}), 500

@app.route('/admin/logs')
@admin_required
def admin_logs():
    """Displays audit trails."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT timestamp, event_type, hashed_voter_id, status, details FROM audit_logs ORDER BY id DESC LIMIT 500")
    logs = cursor.fetchall()
    conn.close()
    return render_template('admin_logs.html', logs=logs)

@app.route('/admin/system')
@admin_required
def admin_system():
    """System health dashboard settings page."""
    settings = {
        "recognition_threshold": float(get_setting("recognition_threshold", 50.0)),
        "uncertain_threshold": float(get_setting("uncertain_threshold", 75.0)),
        "blur_threshold": float(get_setting("blur_threshold", 80.0))
    }
    backups = get_available_backups()
    return render_template('admin_system.html', settings=settings, backups=backups)

@app.route('/admin/change_settings', methods=['POST'])
@admin_required
def admin_change_settings():
    """Updates system thresholds."""
    set_setting("recognition_threshold", request.form.get("recognition_threshold"))
    set_setting("uncertain_threshold", request.form.get("uncertain_threshold"))
    set_setting("blur_threshold", request.form.get("blur_threshold"))
    
    # Force reload face engine configuration
    face_engine.initialize()
    
    log_audit("SETTINGS_CHANGED", None, "SUCCESS", "Modified classification thresholds.")
    return redirect(url_for('admin_system'))

@app.route('/admin/change_state', methods=['POST'])
@admin_required
def admin_change_state():
    """API endpoint to set election lock state."""
    data = request.json or {}
    new_state = data.get("state")
    if new_state not in ["PREPARATION", "ACTIVE", "PAUSED", "CLOSED"]:
        return jsonify({"status": "error", "message": "Invalid state"}), 400

    set_setting("election_state", new_state)
    log_audit("ELECTION_STATE_CHANGED", None, "SUCCESS", f"Election state modified to: {new_state}")
    
    # Shutdown face engine if election goes inactive to conserve CPU
    if new_state != "ACTIVE":
        face_engine.shutdown()

    return jsonify({"status": "success"})

@app.route('/admin/simulate_vote', methods=['POST'])
@admin_required
def admin_simulate_vote():
    """Simulates a physical GPIO button press."""
    data = request.json or {}
    cand_id = data.get("candidate_id")
    
    if cand_id not in ["A", "B", "C"]:
        return jsonify({"status": "error", "message": "Invalid candidate ID"}), 400

    # Trigger press event
    event_bus.publish("BUTTON_PRESSED", {"button_id": cand_id, "source": "admin_panel"})
    return jsonify({"status": "success"})

@app.route('/admin/reset', methods=['POST'])
@admin_required
def admin_reset():
    """Wipes election results, resets voter has_voted flags."""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM votes")
        cursor.execute("UPDATE voters SET has_voted = 0")
        conn.commit()
        log_audit("ELECTION_RESET", None, "SUCCESS", "All ballots cleared and voter permissions reset.")
        return jsonify({"status": "success"})
    except Exception as e:
        logger.error("Failed to reset election: %s", e)
        return jsonify({"status": "error", "message": str(e)}), 500
    finally:
        conn.close()

@app.route('/admin/export')
@admin_required
def admin_export():
    """Exports voting results to a CSV file."""
    export_file = "data/election_results_export.csv"
    
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, candidate_id, timestamp FROM votes ORDER BY id ASC")
        rows = cursor.fetchall()
        
        with open(export_file, mode="w", newline="") as f:
            writer = csv = __import__('csv').writer(f)
            writer.writerow(["Vote Serial", "Candidate ID", "Timestamp"])
            for r in rows:
                writer.writerow([r['id'], r['candidate_id'], r['timestamp']])
                
        log_audit("EXPORT_RESULTS", None, "SUCCESS", "Results exported to CSV.")
        return send_file(export_file, as_attachment=True, download_name="election_results.csv")
    except Exception as e:
        logger.error("CSV Export error: %s", e)
        return "Failed to export data", 500
    finally:
        conn.close()

@app.route('/admin/backup', methods=['POST'])
@admin_required
def admin_backup():
    """Creates a database and assets backup."""
    backup_name = create_backup()
    if backup_name:
        log_audit("SYSTEM_BACKUP", None, "SUCCESS", f"Created hot backup: {backup_name}")
        return jsonify({"status": "success", "backup_name": backup_name})
    return jsonify({"status": "error", "message": "Failed to generate backups."}), 500

@app.route('/admin/restore', methods=['POST'])
@admin_required
def admin_restore():
    """Restores database and assets from backup."""
    data = request.json or {}
    backup_name = data.get("backup_name")
    if not backup_name:
        return jsonify({"status": "error", "message": "Backup name missing"}), 400

    # Shutdown engines before overwriting files
    face_engine.shutdown()
    time.sleep(0.5)

    success = restore_backup(backup_name)
    if success:
        # Re-initialize face engine with restored files
        face_engine.initialize()
        log_audit("SYSTEM_RESTORE", None, "SUCCESS", f"Restored system states from backup: {backup_name}")
        return jsonify({"status": "success"})
    return jsonify({"status": "error", "message": "Integrity or consistency check failed."}), 400

@app.route('/api/metrics')
def api_metrics():
    """Combines election stats and system health metrics for polling."""
    election_metrics = voting_engine.get_election_results()
    election_metrics["state"] = get_setting("election_state", "PREPARATION")
    
    system_metrics = system_monitor.get_metrics()
    
    # Append queue size
    system_metrics["event_queue_size"] = event_bus._queue.qsize()

    return jsonify({
        "election": election_metrics,
        "system": system_metrics
    })

def cleanup_services():
    """Performs graceful shutdown of background services and threads."""
    logger.info("Cleaning up voting system services...")
    face_engine.shutdown()
    gpio_handler.shutdown()
    system_monitor.stop()
    event_bus.stop()
    voting_engine.shutdown()

if __name__ == '__main__':
    # Initialize components
    init_db()
    face_engine.initialize()
    gpio_handler.initialize()
    
    # Start thread services
    event_bus.start()
    system_monitor.start()

    logger.info("Raspberry Pi Zero 2W based Voting System using Facial Recognition web server launching on port 5000.")
    try:
        app.run(host='0.0.0.0', port=5000, debug=False, threaded=True)
    except KeyboardInterrupt:
        pass
    finally:
        cleanup_services()
