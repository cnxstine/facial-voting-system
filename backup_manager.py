import os
import shutil
import hashlib
import zipfile
import sqlite3
import time
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

BACKUP_DIR = "data/backups"
DB_PATH = "data/voting_system.db"
EVENTS_DB_PATH = "data/events_history.db"
FACES_DIR = "data/faces"
MODELS_DIR = "data/models"

def calculate_sha256(file_path):
    """Calculates the SHA-256 hash of a file."""
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(4096), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()

def write_checksum(file_path, checksum_path):
    """Writes the SHA-256 checksum of file_path to checksum_path."""
    checksum = calculate_sha256(file_path)
    with open(checksum_path, "w") as f:
        f.write(checksum)
    return checksum

def verify_checksum(file_path, checksum_path):
    """Verifies if the SHA-256 checksum of a file matches the stored checksum file."""
    if not os.path.exists(file_path) or not os.path.exists(checksum_path):
        return False
    try:
        calculated = calculate_sha256(file_path)
        with open(checksum_path, "r") as f:
            stored = f.read().strip()
        return calculated == stored
    except Exception as e:
        logger.error("Error verifying checksum for %s: %s", file_path, e)
        return False

def verify_db_consistency(db_path):
    """Checks the physical integrity of a SQLite database using PRAGMA integrity_check."""
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("PRAGMA integrity_check;")
        result = cursor.fetchone()[0]
        conn.close()
        return result == "ok"
    except Exception as e:
        logger.error("Database integrity check failed for %s: %s", db_path, e)
        return False

def create_backup(backup_dir=BACKUP_DIR, db_path=DB_PATH, events_db_path=EVENTS_DB_PATH, faces_dir=FACES_DIR, models_dir=MODELS_DIR):
    """Creates a timestamped backup of the voting system data, generating SHA-256 hash files."""
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"backup_{timestamp}"
    sub_backup_dir = os.path.join(backup_dir, backup_name)
    os.makedirs(sub_backup_dir, exist_ok=True)

    logger.info("Starting backup creation in %s...", sub_backup_dir)

    try:
        # 1. Backup Voting DB (Using Online SQLite Backup API for safety)
        voting_backup_file = os.path.join(sub_backup_dir, "voting_system.db")
        src_conn = sqlite3.connect(db_path)
        dst_conn = sqlite3.connect(voting_backup_file)
        with dst_conn:
            src_conn.backup(dst_conn)
        src_conn.close()
        dst_conn.close()
        write_checksum(voting_backup_file, voting_backup_file + ".sha256")
        logger.info("Voting database backed up and hashed.")

        # 2. Backup Events DB (If exists)
        if os.path.exists(events_db_path):
            events_backup_file = os.path.join(sub_backup_dir, "events_history.db")
            src_conn = sqlite3.connect(events_db_path)
            dst_conn = sqlite3.connect(events_backup_file)
            with dst_conn:
                src_conn.backup(dst_conn)
            src_conn.close()
            dst_conn.close()
            write_checksum(events_backup_file, events_backup_file + ".sha256")
            logger.info("Events database backed up and hashed.")

        # 3. Zip Face Datasets
        if os.path.exists(faces_dir) and os.listdir(faces_dir):
            faces_zip_file = os.path.join(sub_backup_dir, "faces.zip")
            with zipfile.ZipFile(faces_zip_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(faces_dir):
                    for file in files:
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, faces_dir)
                        zipf.write(full_path, rel_path)
            write_checksum(faces_zip_file, faces_zip_file + ".sha256")
            logger.info("Face datasets compressed and hashed.")

        # 4. Zip Models
        if os.path.exists(models_dir) and os.listdir(models_dir):
            models_zip_file = os.path.join(sub_backup_dir, "models.zip")
            with zipfile.ZipFile(models_zip_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(models_dir):
                    for file in files:
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, models_dir)
                        zipf.write(full_path, rel_path)
            write_checksum(models_zip_file, models_zip_file + ".sha256")
            logger.info("Model files compressed and hashed.")

        logger.info("Backup %s completed successfully.", backup_name)
        return backup_name
    except Exception as e:
        logger.error("Failed to create backup: %s", e)
        # Cleanup incomplete backup directory
        if os.path.exists(sub_backup_dir):
            shutil.rmtree(sub_backup_dir)
        return None

def restore_backup(backup_name, backup_dir=BACKUP_DIR, db_path=DB_PATH, events_db_path=EVENTS_DB_PATH, faces_dir=FACES_DIR, models_dir=MODELS_DIR):
    """Restores database and asset files after checking SHA-256 and database consistency."""
    sub_backup_dir = os.path.join(backup_dir, backup_name)
    if not os.path.exists(sub_backup_dir):
        logger.error("Backup folder %s does not exist.", sub_backup_dir)
        return False

    logger.info("Starting restoration of backup %s...", backup_name)

    voting_backup_file = os.path.join(sub_backup_dir, "voting_system.db")
    events_backup_file = os.path.join(sub_backup_dir, "events_history.db")
    faces_zip_file = os.path.join(sub_backup_dir, "faces.zip")
    models_zip_file = os.path.join(sub_backup_dir, "models.zip")

    # 1. Verify integrity of all files in the backup
    if not verify_checksum(voting_backup_file, voting_backup_file + ".sha256"):
        logger.error("Voting database backup is corrupted (checksum mismatch). Restoring aborted.")
        return False

    if not verify_db_consistency(voting_backup_file):
        logger.error("Voting database consistency check failed. File is corrupt. Restoring aborted.")
        return False

    if os.path.exists(events_backup_file):
        if not verify_checksum(events_backup_file, events_backup_file + ".sha256") or not verify_db_consistency(events_backup_file):
            logger.error("Events database backup is corrupted or inconsistent. Restoring aborted.")
            return False

    if os.path.exists(faces_zip_file):
        if not verify_checksum(faces_zip_file, faces_zip_file + ".sha256"):
            logger.error("Faces dataset zip file is corrupted. Restoring aborted.")
            return False

    if os.path.exists(models_zip_file):
        if not verify_checksum(models_zip_file, models_zip_file + ".sha256"):
            logger.error("Models zip file is corrupted. Restoring aborted.")
            return False

    # 2. Perform restoration
    try:
        # Create directories
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        os.makedirs(faces_dir, exist_ok=True)
        os.makedirs(models_dir, exist_ok=True)

        # Restore SQLite DBs
        shutil.copy2(voting_backup_file, db_path)
        logger.info("Restored voting database.")
        
        if os.path.exists(events_backup_file):
            shutil.copy2(events_backup_file, events_db_path)
            logger.info("Restored events database.")

        # Restore Faces ZIP
        if os.path.exists(faces_zip_file):
            # Clear old faces directory first to prevent mixed states
            shutil.rmtree(faces_dir)
            os.makedirs(faces_dir, exist_ok=True)
            with zipfile.ZipFile(faces_zip_file, 'r') as zipf:
                zipf.extractall(faces_dir)
            logger.info("Restored face datasets.")

        # Restore Models ZIP
        if os.path.exists(models_zip_file):
            shutil.rmtree(models_dir)
            os.makedirs(models_dir, exist_ok=True)
            with zipfile.ZipFile(models_zip_file, 'r') as zipf:
                zipf.extractall(models_dir)
            logger.info("Restored models.")

        logger.info("Restoration completed successfully.")
        return True
    except Exception as e:
        logger.error("Restoration failed midway: %s. The system state may be inconsistent.", e)
        return False

def get_available_backups(backup_dir=BACKUP_DIR):
    """Lists all valid backups found in the backup directory."""
    if not os.path.exists(backup_dir):
        return []
    backups = []
    for item in os.listdir(backup_dir):
        item_path = os.path.join(backup_dir, item)
        if os.path.isdir(item_path) and item.startswith("backup_"):
            voting_db = os.path.join(item_path, "voting_system.db")
            if os.path.exists(voting_db) and os.path.exists(voting_db + ".sha256"):
                # Fetch backup details
                timestamp = item.replace("backup_", "")
                try:
                    formatted_time = datetime.strptime(timestamp, "%Y%m%d_%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    formatted_time = timestamp
                backups.append({
                    "name": item,
                    "date": formatted_time,
                    "size_bytes": os.path.getsize(voting_db)
                })
    # Return sorted by date descending (newest first)
    return sorted(backups, key=lambda x: x["name"], reverse=True)
