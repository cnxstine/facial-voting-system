import os
import cv2
import shutil
import sqlite3
import numpy as np
import logging
from database import DB_PATH, get_db_connection, log_audit

logger = logging.getLogger(__name__)

FACES_DIR = "data/faces"
LBPH_MODEL_PATH = "data/models/lbph_model.xml"

def register_voter_metadata(voter_id, name, db_path=DB_PATH):
    """Inserts a new voter record into the database, returning the voter's integer row ID."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO voters (voter_id, name, has_voted) VALUES (?, ?, 0)",
            (voter_id, name)
        )
        conn.commit()
        row_id = cursor.lastrowid
        log_audit("VOTER_REGISTERED", voter_id, "SUCCESS", f"Registered voter {name}", path=db_path)
        return row_id
    except sqlite3.IntegrityError:
        logger.warning("Voter ID %s is already registered.", voter_id)
        return None
    except Exception as e:
        logger.error("Failed to register voter metadata: %s", e)
        return None
    finally:
        conn.close()

def save_face_sample(voter_id, frame, sample_idx, faces_dir=FACES_DIR):
    """
    Detects a face in the frame, crops, grayscales, resizes to 200x200,
    and saves it to the voter's directory. Returns True if successful.
    """
    user_dir = os.path.join(faces_dir, str(voter_id))
    os.makedirs(user_dir, exist_ok=True)

    # Convert to grayscale
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    
    # We use a simple face detector (Haar cascade) for registration cropping
    # since registration occurs on a dedicated admin page.
    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    face_cascade = cv2.CascadeClassifier(cascade_path)
    
    faces = face_cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80))
    
    if len(faces) == 0:
        return False # No face detected
        
    # Take the largest face
    faces = sorted(faces, key=lambda x: x[2]*x[3], reverse=True)
    x, y, w, h = faces[0]
    
    # Crop and resize to 200x200
    face_crop = gray[y:y+h, x:x+w]
    face_resized = cv2.resize(face_crop, (200, 200))
    
    # Save the sample
    file_path = os.path.join(user_dir, f"sample_{sample_idx}.png")
    cv2.imwrite(file_path, face_resized)
    return True

def delete_voter(voter_id, db_path=DB_PATH, faces_dir=FACES_DIR):
    """Deletes a voter from the database and removes their facial samples from disk."""
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM voters WHERE voter_id = ?", (voter_id,))
        row = cursor.fetchone()
        if not row:
            logger.warning("Voter %s not found for deletion.", voter_id)
            return False
        
        name = row['name']
        cursor.execute("DELETE FROM voters WHERE voter_id = ?", (voter_id,))
        conn.commit()
        
        # Remove images directory
        user_dir = os.path.join(faces_dir, str(voter_id))
        if os.path.exists(user_dir):
            shutil.rmtree(user_dir)
            
        log_audit("VOTER_DELETED", voter_id, "SUCCESS", f"Deleted voter {name}", path=db_path)
        logger.info("Deleted voter %s from database and disk.", voter_id)
        
        # Retrain model with remaining voters
        train_model(db_path, faces_dir)
        return True
    except Exception as e:
        logger.error("Failed to delete voter %s: %s", voter_id, e)
        return False
    finally:
        conn.close()

def train_model(db_path=DB_PATH, faces_dir=FACES_DIR, model_path=LBPH_MODEL_PATH):
    """
    Retrains the LBPH model on all saved facial samples in the faces directory.
    Uses the voters' SQLite auto-increment integer IDs as training labels.
    """
    logger.info("Retraining LBPH face recognition model...")
    conn = get_db_connection(db_path)
    cursor = conn.cursor()
    cursor.execute("SELECT id, voter_id, name FROM voters")
    voters = cursor.fetchall()
    conn.close()

    faces = []
    labels = []

    for voter in voters:
        db_id = voter['id']
        voter_id = voter['voter_id']
        user_dir = os.path.join(faces_dir, str(voter_id))
        
        if not os.path.exists(user_dir):
            logger.warning("No face training samples found for voter %s (%s). Skipping.", voter['name'], voter_id)
            continue
            
        for file in os.listdir(user_dir):
            if file.endswith(".png"):
                img_path = os.path.join(user_dir, file)
                img = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)
                if img is not None:
                    faces.append(img)
                    labels.append(db_id)

    if len(faces) == 0:
        logger.warning("No face samples found to train. Deleting existing model file.")
        if os.path.exists(model_path):
            os.remove(model_path)
        return False

    try:
        os.makedirs(os.path.dirname(model_path), exist_ok=True)
        # Create a new LBPH recognizer instance and train
        recognizer = cv2.face.LBPHFaceRecognizer_create()
        recognizer.train(faces, np.array(labels))
        recognizer.write(model_path)
        logger.info("LBPH model trained on %s samples and saved to %s.", len(faces), model_path)
        return True
    except Exception as e:
        logger.error("Failed to train LBPH model: %s", e)
        return False

def verify_voter_eligibility(voter_id, db_path=DB_PATH):
    """
    Checks if a voter exists and is eligible to vote (has_voted == 0).
    Returns a tuple (eligible_bool, status_str, voter_name).
    """
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT name, has_voted FROM voters WHERE voter_id = ?", (voter_id,))
        row = cursor.fetchone()
        if not row:
            return False, "UNREGISTERED", None
        
        if row['has_voted'] == 1:
            return False, "ALREADY_VOTED", row['name']
            
        return True, "ELIGIBLE", row['name']
    except Exception as e:
        logger.error("Error verifying voter eligibility: %s", e)
        return False, "DATABASE_ERROR", None
    finally:
        conn.close()
