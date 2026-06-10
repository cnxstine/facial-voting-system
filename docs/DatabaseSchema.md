# Raspberry Pi Zero 2W based Voting System using Facial Recognition - Database Schema & Optimizations

This document describes the schema design, field constraints, security-anonymization features, and performance configurations used in the SQLite databases for the voting system.

---

## 1. Database Separation & Decoupled Schema

To ensure ballot privacy, the system stores voter registration identities separately from actual cast votes. There are **no foreign key relationships, shared indices, or joinable columns** between the `voters` table and the `votes` table.

```mermaid
erDiagram
    voters {
        int id PK
        text voter_id UK
        text name
        int has_voted
        timestamp created_at
    }

    candidates {
        text id PK
        text name
        text party
    }

    votes {
        int id PK
        text candidate_id
        timestamp timestamp
    }

    audit_logs {
        int id PK
        text event_type
        text hashed_voter_id
        text status
        text details
        timestamp timestamp
    }

    settings {
        text key PK
        text value
    }
    
    voters ||--|| settings : "No direct keys"
    votes }|--|| candidates : "Refers dynamically"
```

- **Voter Record Anonymity**: When a vote is cast, `voters.has_voted` is set to `1` and a new record is added to `votes` with a timestamp. Because entries are written in bulk or shifted slightly in timing queues, there is no reliable way to map individual voter timestamps to vote timestamps (especially under high load or multi-station exports).

---

## 2. Table Definitions

### 2.1 Table: `voters`
Stores voter registration metadata and has_voted permission flags.

| Column | Type | Constraints | Description |
|:---|:---|:---|:---|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Primary database index. Serves as the training class label for the LBPH recognizer. |
| `voter_id` | TEXT | UNIQUE NOT NULL | Unique national identification code or voter registration number. |
| `name` | TEXT | NOT NULL | Voter's full legal name. |
| `has_voted` | INTEGER | DEFAULT 0 | Bit flag representing voting status. `0 = Eligible`, `1 = Already Voted`. |
| `created_at` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP | Date and time the voter registration was captured. |

### 2.2 Table: `votes`
Stores cast ballots. Contains no references to voter records.

| Column | Type | Constraints | Description |
|:---|:---|:---|:---|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique serial number for ballot audits. |
| `candidate_id` | TEXT | NOT NULL | ID of the candidate selected ('A', 'B', or 'C'). |
| `timestamp` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP | Date and time the vote was committed. |

### 2.3 Table: `audit_logs`
Stores security events, state changes, and authentication attempts.

| Column | Type | Constraints | Description |
|:---|:---|:---|:---|
| `id` | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique log entry index. |
| `event_type` | TEXT | NOT NULL | Type of action logged (e.g. `VOTER_REGISTERED`, `VOTE_CAST_SUCCESS`). |
| `hashed_voter_id` | TEXT | NULLABLE | SHA-256 hash of the voter ID, using a cryptographically random, database-wide `secret_salt`. |
| `status` | TEXT | NOT NULL | Status outcome: `SUCCESS`, `REJECTED`, `WARNING`, `FAILED`. |
| `details` | TEXT | NULLABLE | Human-readable explanation of log parameters. |
| `timestamp` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP | Log creation timestamp. |

### 2.4 Table: `candidates`
Stores election candidate details.

| Column | Type | Constraints | Description |
|:---|:---|:---|:---|
| `id` | TEXT | PRIMARY KEY | Unique candidate letter identifier ('A', 'B', 'C'). |
| `name` | TEXT | NOT NULL | Candidate's legal name. |
| `party` | TEXT | NOT NULL | Political party affiliation. |

### 2.5 Table: `settings`
Key-Value configurations cache.

| Column | Type | Constraints | Description |
|:---|:---|:---|:---|
| `key` | TEXT | PRIMARY KEY | Config parameter key name (e.g., `election_state`, `recognition_threshold`). |
| `value` | TEXT | NOT NULL | Serialized parameter value. |

---

## 3. Database Performance Tuning & Concurrency

SQLite database connections are optimized for Raspberry Pi Zero 2W memory and disk limitations by setting the following performance PRAGMAs:

1. **Write-Ahead Logging (WAL) Mode**:
   ```sql
   PRAGMA journal_mode=WAL;
   ```
   - **Why**: Allows concurrent readers and writers. In standard rollback journal mode, writing locks the entire database. Under WAL, Flask web dashboard analytics can read turnout metrics while the voting engine is writing a vote transaction, preventing UI freezes.
2. **Foreign Key Enforcement**:
   ```sql
   PRAGMA foreign_keys=ON;
   ```
   - **Why**: Guarantees integrity checks are strictly enforced.
3. **Synchronous Mode Configuration**:
   - For standard runs, synchronous mode defaults to normal to preserve SSD/SD card life by minimizing write barriers while maintaining safety in WAL mode.
