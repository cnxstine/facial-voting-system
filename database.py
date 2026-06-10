import os
import sqlite3
import hashlib
import logging

DB_PATH = "data/voting_system.db"
_cached_salts = {}

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def get_db_connection(path=DB_PATH):
    """Returns a SQLite connection with dict factory enabled."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # Enable WAL mode for better concurrency and Pi Zero performance
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn

def init_db(path=DB_PATH):
    """Initializes tables, configuration settings, and default candidates."""
    logger.info("Initializing database at %s...", path)
    conn = get_db_connection(path)
    cursor = conn.cursor()

    # 1. Voters Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS voters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        voter_id TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        has_voted INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 2. Votes Table (Anonymized, no foreign keys to voters)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS votes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        candidate_id TEXT NOT NULL,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 3. Audit Logs Table (Hashed voter ID for privacy)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS audit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_type TEXT NOT NULL,
        hashed_voter_id TEXT,
        status TEXT NOT NULL,
        details TEXT,
        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    """)

    # 4. Candidates Table
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS candidates (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        party TEXT NOT NULL
    );
    """)

    # 5. Settings Table (For system configuration)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """)

    conn.commit()

    # Seed configuration settings if not present
    # Salt for hashing voter IDs in audit logs
    cursor.execute("SELECT value FROM settings WHERE key = 'secret_salt'")
    row = cursor.fetchone()
    if not row:
        new_salt = os.urandom(32).hex()
        cursor.execute("INSERT INTO settings (key, value) VALUES ('secret_salt', ?)", (new_salt,))
        logger.info("Generated new secret salt for audit logging.")

    # Election State
    cursor.execute("SELECT value FROM settings WHERE key = 'election_state'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO settings (key, value) VALUES ('election_state', 'PREPARATION')")

    # LBPH Thresholds:
    # Under 50 is typically a strong match. 50-75 is uncertain. Above 75 is rejected.
    cursor.execute("SELECT value FROM settings WHERE key = 'recognition_threshold'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO settings (key, value) VALUES ('recognition_threshold', '50.0')")

    cursor.execute("SELECT value FROM settings WHERE key = 'uncertain_threshold'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO settings (key, value) VALUES ('uncertain_threshold', '75.0')")

    # Laplacian Variance Threshold for Liveness Blur detection
    cursor.execute("SELECT value FROM settings WHERE key = 'blur_threshold'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO settings (key, value) VALUES ('blur_threshold', '80.0')")

    conn.commit()

    # Seed candidates if table is empty
    cursor.execute("SELECT COUNT(*) as count FROM candidates")
    if cursor.fetchone()['count'] == 0:
        candidates = [
            ("A", "Alice Smith", "Progressive Party"),
            ("B", "Bob Jones", "Conservative Coalition"),
            ("C", "Charlie Brown", "Independent Union")
        ]
        cursor.executemany("INSERT INTO candidates (id, name, party) VALUES (?, ?, ?)", candidates)
        logger.info("Seeded candidates A, B, and C.")
        conn.commit()

    conn.close()
    logger.info("Database initialized successfully.")

def get_setting(key, default=None, path=DB_PATH):
    """Retrieve a configuration value from the settings table."""
    conn = get_db_connection(path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row['value'] if row else default
    finally:
        conn.close()

def set_setting(key, value, path=DB_PATH):
    """Upsert a configuration value into the settings table."""
    conn = get_db_connection(path)
    try:
        cursor = conn.cursor()
        cursor.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=?", (key, str(value), str(value)))
        conn.commit()
    finally:
        conn.close()

def get_secret_salt(path=DB_PATH):
    """Cached retriever for audit logging salt."""
    global _cached_salts
    if path not in _cached_salts:
        _cached_salts[path] = get_setting('secret_salt', path=path)
    return _cached_salts[path]

def hash_voter_id(voter_id, path=DB_PATH):
    """Hashes a voter ID using the secret salt to anonymize log records."""
    if not voter_id:
        return None
    salt = get_secret_salt(path)
    if not salt:
        return hashlib.sha256(voter_id.encode()).hexdigest()
    return hashlib.sha256((voter_id + salt).encode()).hexdigest()

def log_audit(event_type, voter_id, status, details, path=DB_PATH):
    """Saves an audit event. The voter_id is anonymized via SHA-256 hashing."""
    hashed = hash_voter_id(voter_id, path) if voter_id else None
    conn = get_db_connection(path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO audit_logs (event_type, hashed_voter_id, status, details) VALUES (?, ?, ?, ?)",
            (event_type, hashed, status, details)
        )
        conn.commit()
    except Exception as e:
        logger.error("Failed to log audit event: %s", e)
    finally:
        conn.close()
