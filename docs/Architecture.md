# Raspberry Pi Zero 2W based Voting System using Facial Recognition - System Architecture

This document outlines the software and systems architecture of the voting system, a lightweight, secure, and fully offline facial-recognition-based electronic voting system optimized for the Raspberry Pi Zero 2W.

---

## 1. Structural Component Diagram

The system comprises decoupled modules interacting asynchronously through a thread-safe central Event Bus:

```mermaid
graph TD
    classDef hardware fill:#e74c3c,stroke:#c0392b,color:#fff;
    classDef core fill:#3498db,stroke:#2980b9,color:#fff;
    classDef data fill:#27ae60,stroke:#2196f3,color:#fff;
    
    subgraph Hardware Layer
        Cam[Pi Camera Module v1.3]:::hardware
        Btn[3x GPIO Buttons]:::hardware
    end

    subgraph Service Layer
        RE[Face Recognition Engine]:::core
        VE[Voting State Engine]:::core
        EB[Event Bus / events.py]:::core
        SM[System Health Monitor]:::core
        BM[Backup & Recovery Manager]:::core
    end

    subgraph Storage Layer
        DB[(SQLite Voting DB)]:::data
        EDB[(SQLite Event History)]:::data
    end

    subgraph User Interface
        Flask[Flask Dashboard / app.py]:::core
        Web[Admin Panel & Voter Screen]:::core
    end

    Cam -->|Video Frames| RE
    Btn -->|GPIO callbacks| EB
    RE -->|Events: FACE_RECOGNIZED, etc| EB
    EB -->|Triggers callbacks| VE
    EB -->|Prunes & logs critical events| EDB
    VE -->|Atomic Transactions| DB
    SM -->|Heartbeats & telemetry query| DB
    SM -->|Ping latency checks| EB
    Flask -->|Video Feed & Status API| Web
    Flask -->|Admin overrides & settings| DB
    BM -->|SHA-256 Backups| DB
```

---

## 2. Multi-Threaded Concurrency Model

To ensure high responsiveness on a single-core or resource-constrained CPU like the Broadcom BCM2710A1 in the Pi Zero 2W, the system splits work across independent threads:

1. **Camera Grabber Thread (`CameraStream`)**: Continually pulls frame matrices from the V4L2 video interface using OpenCV, caching only the latest frame in memory. This isolates video I/O from Flask request threads.
2. **Face Authentication Thread (`AuthEngineLoop`)**: Grabs cached frames, downsamples them to 320x240, executes YuNet face detection and LBPH matching, and drives the liveness check state machine.
3. **Event Bus Loop (`EventBusWorker`)**: Processes events sequentially from a thread-safe Queue, executing registered callback functions in a decoupled worker thread.
4. **System Health Check Thread (`SystemMonitor`)**: Wakes up every 2 seconds to query CPU/RAM usage, calculate DB latency, execute event queue pings, and verify service activity.
5. **Session Inactivity Watchdog (`VotingTimeout`)**: Background daemon in the voting engine that tracks elapsed time since voter authorization, auto-locking the booth after 30 seconds of inactivity.

---

## 3. Event Bus Routing & Flow

Events decouple state updates between distinct layers. Below is the workflow for a successful voting session:

```mermaid
sequenceDiagram
    autonumber
    actor Voter
    participant Camera as Camera Grabber
    participant RE as Face Engine
    participant EB as Event Bus
    participant VE as Voting Engine
    participant DB as SQLite Database
    participant UI as Flask Frontend

    Voter->>Camera: Looks at camera
    Camera->>RE: Yields frame
    RE->>RE: Passes Texture Check (Laplacian)
    RE->>EB: Publish LIVENESS_STAGE_CHANGED (BLINK)
    EB->>UI: Poll detects change -> Prompt blink
    Voter->>Camera: Blinks eyes
    RE->>RE: Detects blink sequence (Haar eye cascade)
    RE->>EB: Publish LIVENESS_STAGE_CHANGED (TURN_LEFT)
    EB->>UI: Prompt head movement left
    Voter->>Camera: Turns face left
    RE->>RE: Verifies nose horizontal shift ratio (< 0.35)
    RE->>EB: Publish LIVENESS_STAGE_CHANGED (TURN_RIGHT)
    EB->>UI: Prompt head movement right
    Voter->>Camera: Turns face right
    RE->>RE: Nose shift verifies (> 0.65)
    RE->>RE: Runs LBPH Predict (accepted distance < 50)
    RE->>EB: Publish FACE_RECOGNIZED (voter_id, name)
    EB->>VE: Dispatches callback
    VE->>DB: Query eligibility (has_voted == 0)
    VE->>EB: Publish AUTHORIZATION_GRANTED
    EB->>UI: Poll detects Auth -> Show candidate cards
    Voter->>UI: Presses physical candidate button (or web UI)
    UI->>VE: POST /api/cast_vote (Candidate B)
    VE->>DB: Begin Atomic transaction (has_voted = 1, insert vote)
    DB->>VE: Transaction Commit
    VE->>EB: Publish VOTE_CAST_SUCCESS
    EB->>UI: Transition screen to "Thank You"
    VE->>VE: Reset state to IDLE
```

---

## 4. Voting Terminal State Machine

The state of the voting booth transitions strictly through a one-way deterministic loop to prevent out-of-order execution:

```mermaid
stateDiagram-v2
    [*] --> IDLE : Boot/Initialize
    
    IDLE --> AUTHENTICATING : Face detected & Election ACTIVE
    AUTHENTICATING --> IDLE : Face lost or Liveness timeout
    AUTHENTICATING --> AUTHORIZED : Liveness passes & LBPH Accept Match
    AUTHENTICATING --> AUTHENTICATING : LBPH Uncertain (reposition / retry <= 3)
    AUTHENTICATING --> IDLE : LBPH Rejected or Retries exceeded
    
    AUTHORIZED --> IDLE : Session timeout (30s)
    AUTHORIZED --> VOTE_CASTING : Physical button press
    
    VOTE_CASTING --> IDLE : Transaction complete (anonymized & locked)
    VOTE_CASTING --> IDLE : Transaction failed (DB error/rollback)
```

- **IDLE**: The camera is active. The interface displays "Ready for biometric unlock".
- **AUTHENTICATING**: Liveness tests (texture check, blink, head turns) are actively verified.
- **AUTHORIZED**: Biometrics verified. Voter eligibility confirmed. Candidate cards illuminate, physical button presses are unlocked, and a 30s session timer ticks down.
- **VOTE_CASTING**: An entry is written to `votes` table, and `has_voted` is set to 1 for the voter, inside an exclusive database transaction.
