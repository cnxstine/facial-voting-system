# Raspberry Pi Zero 2W based Voting System using Facial Recognition - Security Model & Hardening

This document explains the cybersecurity defenses, threat models, and biometric anti-spoofing implementations built into the voting system.

---

## 1. Biometric Anti-Spoofing & Liveness Checks

Electronic voting terminals are subject to presentation attacks (spoofing via printed photos, video replays, or facial masks). The voting system implements a **three-stage liveness challenge pipeline** that runs fully locally:

```mermaid
graph LR
    Start[Biometric Input] --> Texture{Stage 1: Texture}
    Texture -->|Variance < 80 or > 650| Reject1[Photo / Screen Spoof Rejected]
    Texture -->|Passed| Blink{Stage 2: Blink}
    Blink -->|Timeout exceeded| Reject2[Stale Photo / Mask Rejected]
    Blink -->|Passed| Motion{Stage 3: Head Motion}
    Motion -->|Ratios match left & right| Accept[Authenticated & Decrypted]
    Motion -->|Timeout exceeded| Reject3[No-motion Replay Rejected]
```

### Stage 1: Texture & Sharpness Check (Laplacian Variance)
- **Concept**: Calculate the Laplacian of the face crop to measure edge sharpness.
  $$\sigma^2 = \text{Var}(\nabla^2 I_{face})$$
- **Defense**: A high-resolution printed photo has different high-frequency grain than a three-dimensional human skin surface. A digital screen has specific glare and Moire artifacts.
- **Parameters**: Bounded check: `80 < Laplacian Variance < 600`. Blurry photos or flat screen grabs will fall outside this range.

### Stage 2: Eye Blink Challenge
- **Concept**: Prompts the user to blink. Runs the OpenCV Haar Eye Cascade inside high-precision crops around YuNet eye landmarks.
- **Defense**: Static print attacks and passive digital replay loops cannot replicate a dynamic eye open-to-closed-to-open sequence.
- **Signature**: Verifies a transition of (Eyes Open $\rightarrow$ Eyes Closed $\rightarrow$ Eyes Open) within an 8-second window.

### Stage 3: Head Motion Challenge (3D Pose Estimation)
- **Concept**: Prompts the voter to "Turn Head Left" and "Turn Head Right". Computes the horizontal asymmetry ratio of the nose tip relative to the left and right eyes:
  $$\text{Ratio} = \frac{d(\text{left\_eye}, \text{nose})}{d(\text{left\_eye}, \text{nose}) + d(\text{right\_eye}, \text{nose})}$$
- **Defense**: Prevents flat photo replays (which keep landmarks in static ratios) and forces physical head rotation in three dimensions.
- **Verification**: Asserts ratio shifts below `0.35` (Left Turn) and above `0.65` (Right Turn).

---

## 2. Voter Privacy & Audit Obfuscation

To prevent voter-to-ballot correlation while maintaining audit trails, the system implements:

1. **SHA-256 Voter Hashing**:
   - Voter IDs are never stored in raw text in log tables.
   - A cryptographically random `secret_salt` (32 bytes) is generated at database setup and stored in settings.
   - When logging authentication attempts, the system stores:
     $$\text{Hashed ID} = \text{SHA-256}(\text{Voter ID} + \text{Secret Salt})$$
   - This prevents administrators from mapping voter identities to registration logs, while still allowing audit integrity counts (ensuring no registration ID was used twice).

2. **Decoupled Ballot Storage**:
   - The actual `votes` table has no columns linking to voter records.
   - Flask server-side inputs are buffered, ensuring slight timing randomizations when writing database rows, which defeats time-correlation analysis of registration vs vote logs.

---

## 3. Database Integrity & Atomic Transactions

To prevent race conditions, voter double-voting fraud, or write corruption, the voting transaction is executed inside a strict SQL transaction:

```sql
BEGIN IMMEDIATE TRANSACTION;
-- 1. Read voter state inside database write lock
SELECT has_voted FROM voters WHERE voter_id = ?;
-- 2. Raise error if has_voted == 1, aborting transaction
-- 3. Set voter flag
UPDATE voters SET has_voted = 1 WHERE voter_id = ?;
-- 4. Anonymously commit ballot
INSERT INTO votes (candidate_id) VALUES (?);
COMMIT;
```

If the system experiences a power failure mid-transaction (common in remote voting setups), SQLite's write-ahead logging rollback guarantees that the transaction is either fully completed or fully reverted, preventing a voter from being flagged as "voted" without their ballot being registered.

---

## 4. Hardening Offline Operations

The terminal is designed as an air-gapped system:
- **No Internet Dependency**: All detection, recognition, and metrics checks occur locally. No external APIs or CDN resources are loaded (all scripts, styles, and fonts are self-contained or fall back gracefully).
- **Physical Debouncing**: GPIO pin inputs use a `200ms` software debouncing window to filter physical contact bounce, preventing double-press inputs or false-trigger overrides.
