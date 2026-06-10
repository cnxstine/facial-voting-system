# Raspberry Pi Zero 2W based Voting System using Facial Recognition - API Reference

This document details the HTTP endpoints, JSON schemas, camera feed streaming protocols, and access levels implemented in the Flask backend.

---

## 1. Voter Screen Endpoints

### 1.1 GET `/`
- **Description**: Renders the client-facing voter terminal interface page.
- **Access Level**: Public (anonymous terminal)

### 1.2 GET `/video_feed`
- **Description**: Serves the live camera feed processed with server-side biometric overlays.
- **Access Level**: Public
- **Content-Type**: `multipart/x-mixed-replace; boundary=frame` (MJPEG stream)

### 1.3 GET `/api/voting_status`
- **Description**: Returns the active state of the voting machine and liveness checking challenges. Used by the client javascript frontend to refresh overlays and screens.
- **Access Level**: Public
- **Response Schema (`application/json`)**:
  ```json
  {
    "engine_state": "AUTHORIZED",
    "liveness_stage": "COMPLETE",
    "authorized_voter": "Alice Smith",
    "elapsed_s": 5.4,
    "uncertain_attempts": 0,
    "election_state": "ACTIVE"
  }
  ```

### 1.4 POST `/api/cast_vote`
- **Description**: Submits a vote for a candidate. Typically triggered by clicking virtual on-screen buttons or pressing keyboard shortcuts. (Note: physical buttons trigger this directly on the back-end).
- **Access Level**: Public (requires active voter session `AUTHORIZED` state)
- **Request Schema (`application/json`)**:
  ```json
  {
    "candidate_id": "A"
  }
  ```
- **Response Schema (`application/json`)**:
  - Success (`200 OK`):
    ```json
    {
      "status": "success"
    }
    ```
  - Error (`400 Bad Request`):
    ```json
    {
      "status": "error",
      "message": "Vote rejected. Session may have timed out or already voted."
    }
    ```

---

## 2. Admin Portal Endpoints

All admin endpoints (except login) require a session containing `admin_logged_in = True` (enforced via `@admin_required`).

### 2.1 POST `/admin/login`
- **Description**: Authenticates administrator credentials and grants dashboard access.
- **Access Level**: Public
- **Form Data Parameters**:
  - `username` (string)
  - `password` (string)
- **Response**: Redirects to `/admin` on success, renders login page with error message on failure.

### 2.2 GET `/api/metrics`
- **Description**: Combined dashboard metrics retrieval endpoint. Returns current voter turnout, vote distribution, and system hardware telemetry.
- **Access Level**: Admin
- **Response Schema (`application/json`)**:
  ```json
  {
    "election": {
      "candidates": {
        "A": { "name": "Alice Smith", "party": "Progressive Party", "votes": 12 },
        "B": { "name": "Bob Jones", "party": "Conservative Coalition", "votes": 9 },
        "C": { "name": "Charlie Brown", "party": "Independent Union", "votes": 4 }
      },
      "total_voters": 40,
      "votes_cast": 25,
      "turnout_pct": 62.5,
      "state": "ACTIVE"
    },
    "system": {
      "status": "RUNNING",
      "cpu_usage": 12.5,
      "ram_usage": 32.4,
      "camera_fps": 24.5,
      "db_latency_ms": 1.2,
      "queue_latency_s": 0.005,
      "event_queue_size": 0,
      "recognition_latency_ms": 4.5,
      "uptime_s": 3600
    }
  }
  ```

### 2.3 POST `/api/register/start`
- **Description**: Sets up the voter ID and name variables in the backend server memory to begin registering face snapshots.
- **Access Level**: Admin
- **Request Schema (`application/json`)**:
  ```json
  {
    "voter_id": "VOTE-129-A",
    "name": "Jane Doe"
  }
  ```

### 2.4 GET `/api/register/capture`
- **Description**: Captures a single image frame, detects the voter's face, crops it, and saves it on the local disk as sample index `sample_idx`.
- **Query Parameters**:
  - `sample_idx` (integer, range `0` to `9`)
- **Response Schema (`application/json`)**:
  - Success (`200 OK`):
    ```json
    {
      "status": "success",
      "index": 0
    }
    ```
  - Error (`400 Bad Request`):
    ```json
    {
      "status": "error",
      "message": "Face bounding box not found."
    }
    ```

### 2.5 POST `/api/register/submit`
- **Description**: Finalizes registration. Inserts voter records into the database, trains the LBPH model, and restarts the face verification loop.
- **Access Level**: Admin
- **Response Schema (`application/json`)**:
  ```json
  {
    "status": "success"
  }
  ```

### 2.6 POST `/admin/change_state`
- **Description**: Sets the election active locking state.
- **Access Level**: Admin
- **Request Schema (`application/json`)**:
  ```json
  {
    "state": "ACTIVE"
  }
  ```

### 2.7 POST `/admin/backup`
- **Description**: Prompts the system to run an online SQLite backup and compress the face templates directory, generating SHA-256 validation checksums.
- **Access Level**: Admin
- **Response Schema (`application/json`)**:
  ```json
  {
    "status": "success",
    "backup_name": "backup_20260610_193500"
  }
  ```
