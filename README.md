# Raspberry Pi Zero 2W based Voting System using Facial Recognition

This system is a lightweight, secure, and fully offline electronic voting system prototype designed to run on the Raspberry Pi Zero 2W. It integrates edge computer vision, event-driven architecture, and privacy-preserving audit logs to create a production-grade voting terminal.

---

## System Architecture

The voting system is built using a decoupled, event-driven architecture. Components communicate asynchronously via a thread-safe Event Bus, preventing blocks and ensuring performance on the Pi Zero 2W's limited CPU resources.

### Architectural Blueprint
Detailed system component relationships, concurrency models, state machines, and sequential workflows are documented in the [Architecture Guide](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/Architecture.md).

```
   [Pi Camera Module v1.3] --------> [Face Recognition Engine] (YuNet / LBPH)
                                               |
                                               v (Event: FACE_RECOGNIZED)
   [3x GPIO Switches] -------> [Event Bus] (events.py) ------> [Voting Engine]
                                                                      |
   [Flask Dashboard] <-------------------------------------- [SQLite DB]
```

---

## Project File Structure

Click any file link below to view its source code and implementation:

### Core Code Modules
- [app.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/app.py): Flask server mapping routes, AJAX biometrics endpoints, and processed MJPEG camera streams.
- [database.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/database.py): SQLite helper initializing tables, default candidates, parameters, and SALTs.
- [auth_interfaces.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/auth_interfaces.py): Abstract interfaces enabling future biometric (RFID, fingerprint) authentication methods.
- [events.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/events.py): Decoupled Queue-based Event Bus with persistent logging to `events_history.db`.
- [system_monitor.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/system_monitor.py): System telemetry profiler tracking CPU, RAM, camera FPS, and latency.
- [backup_manager.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/backup_manager.py): Recovery manager creating ZIP packages and hot-backups verified by SHA-256 hashes.
- [face_recognition.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/face_recognition.py): OpenCV YuNet/Haar face detector, LBPH recognizer, and multi-stage liveness challenge checks.
- [voter_manager.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/voter_manager.py): Voter registration logic capturing face snapshots and training LBPH models.
- [voting_engine.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/voting_engine.py): Voting state engine checking states (PREPARATION, ACTIVE, PAUSED, CLOSED) and committing atomic votes.
- [gpio_handler.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/gpio_handler.py): Physical GPIO button mapper featuring console emulator fallbacks.
- [requirements.txt](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/requirements.txt): Required python packages.

### Setup & Testing Scripts
- [install_models.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/install_models.py): Model downloader utility loading YuNet ONNX model files from OpenCV Zoo.
- [benchmark_simulator.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/benchmark_simulator.py): Scale benchmark simulating up to 10,000 voters and generating charts.

### Automated Unit Tests
- [tests/test_database.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/tests/test_database.py): Schema and hashing tests.
- [tests/test_voting.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/tests/test_voting.py): State engine transition and double-voting locks tests.
- [tests/test_recognition.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/tests/test_recognition.py): Texture blur and nose ratio algorithms checks.
- [tests/test_events.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/tests/test_events.py): Queue routing and event logging checks.
- [tests/test_monitor.py](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/tests/test_monitor.py): Telemetry threshold alerts tests.

### Project Web Interface Templates
- [templates/layout.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/layout.html) | [templates/voter.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/voter.html) | [templates/admin_login.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/admin_login.html) | [templates/admin_dashboard.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/admin_dashboard.html) | [templates/admin_voters.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/admin_voters.html) | [templates/admin_logs.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/admin_logs.html) | [templates/admin_system.html](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/templates/admin_system.html)
- [static/css/style.css](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/static/css/style.css): Neon dark-mode global stylesheet.

---

## Quick Start & Installation

### 1. Hardware Pinout Wiring
Physical switches must connect BCM Pin 17, 27, and 22 to Ground (GND). For details, see the [Deployment & Wiring Guide](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/DeploymentGuide.md).

### 2. Environment Setup
Install dependencies and run the model downloader:
```bash
# Install OpenCV and other system requirements
pip install -r requirements.txt

# Download YuNet ONNX model (face_detection_yunet_2023mar.onnx)
python install_models.py
```

### 3. Running the App
Start the Flask application server:
```bash
python app.py
```
- Open Voter Portal: `http://localhost:5000/`
- Open Administrative Portal: `http://localhost:5000/admin` (Username: `admin`, Password: `securepass`)

### 4. Running Benchmarks
Execute scale tests simulating up to 10,000 voters and generate performance graphs:
```bash
python benchmark_simulator.py
```
View results in the [Benchmark Report](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/BenchmarkReport.md) and CSV log [benchmark_report.csv](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/benchmark_report.csv).

---

## Security & Privacy Hardening

The system implements advanced security features:
- **Anonymized Vote Logs**: Ballots contain no voter key references.
- **SHA-256 Obfuscation**: Voter registration IDs are hashed in the audit log using a random database SALT.
- **Biometric Liveness Checks**: Texture Laplacian checks, blinking eye cascades, and horizontal nose-tilt ratios.
Read the full details in the [Security Model Guide](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/SecurityModel.md) and [Database Schema Guide](file:///c:/Users/nxahw/Downloads/github/Facial-recognition-based-voting-system/docs/DatabaseSchema.md).
