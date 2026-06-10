import sqlite3
import threading
import time
import logging
from events import event_bus
from database import DB_PATH, get_db_connection, log_audit, get_setting

logger = logging.getLogger(__name__)

SESSION_TIMEOUT_SECONDS = 30.0

class VotingEngine:
    """Core voting business logic managing states, election locks, timeouts, and atomic vote transactions."""
    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.state = "IDLE" # IDLE, AUTHENTICATING, AUTHORIZED, VOTE_CASTING
        self.authorized_voter_id = None
        self.authorized_voter_name = None
        self.auth_timestamp = 0.0
        self.lock = threading.Lock()

        # Background thread to handle session timeouts
        self._running = True
        self._timeout_thread = threading.Thread(target=self._timeout_loop, name="VotingTimeout", daemon=True)
        self._timeout_thread.start()

        # Subscribe to Event Bus
        event_bus.subscribe("FACE_RECOGNIZED", self._handle_face_recognized)
        event_bus.subscribe("BUTTON_PRESSED", self._handle_button_pressed)

    def _timeout_loop(self):
        """Monitor thread to automatically clear authorized sessions after inactivity."""
        while self._running:
            with self.lock:
                if self.state == "AUTHORIZED" and (time.time() - self.auth_timestamp > SESSION_TIMEOUT_SECONDS):
                    logger.warning("Voter session timed out for voter: %s", self.authorized_voter_name)
                    log_audit(
                        "SESSION_TIMEOUT", 
                        self.authorized_voter_id, 
                        "TIMEOUT", 
                        f"Session expired after {SESSION_TIMEOUT_SECONDS}s",
                        path=self.db_path
                    )
                    self._reset_session_unlocked()
                    event_bus.publish("SESSION_TIMEOUT", {})
            time.sleep(1.0)

    def _handle_face_recognized(self, event):
        """Callback invoked when a voter is successfully recognized by the facial recognition module."""
        voter_id = event.data.get("voter_id")
        name = event.data.get("name")
        
        self.authorize_voter(voter_id, name)

    def _handle_button_pressed(self, event):
        """Callback invoked when a physical GPIO switch (or dashboard virtual button) is pressed."""
        candidate_id = event.data.get("button_id")
        logger.info("Button pressed event received for candidate %s", candidate_id)
        
        success = self.cast_vote(candidate_id)
        if not success:
            logger.warning("Vote casting failed or was unauthorized.")

    def authorize_voter(self, voter_id, name):
        """Validates eligibility and authorizes a voter to cast a ballot."""
        with self.lock:
            # 1. Verify election state is ACTIVE
            election_state = get_setting("election_state", "PREPARATION", self.db_path)
            if election_state != "ACTIVE":
                logger.warning("Auth rejected: election is not ACTIVE. Current state: %s", election_state)
                log_audit("AUTHORIZATION_DENIED", voter_id, "BLOCKED", f"Election state is {election_state}", path=self.db_path)
                event_bus.publish("AUTHORIZATION_DENIED", {"reason": f"ELECTION_NOT_ACTIVE ({election_state})"})
                return False

            # 2. Assert voting machine is in an idle state
            if self.state != "IDLE" and self.state != "AUTHENTICATING":
                logger.warning("Auth rejected: engine is busy in state %s", self.state)
                return False

            # 3. Check voter database records for duplicate voting
            conn = get_db_connection(self.db_path)
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT has_voted FROM voters WHERE voter_id = ?", (voter_id,))
                row = cursor.fetchone()
                if not row:
                    logger.warning("Auth rejected: voter %s is not registered.", voter_id)
                    log_audit("AUTHORIZATION_DENIED", voter_id, "REJECTED", "Voter is not registered in system.", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "VOTER_NOT_REGISTERED"})
                    return False

                if row['has_voted'] == 1:
                    logger.warning("Auth rejected: voter %s has already voted.", voter_id)
                    log_audit("AUTHORIZATION_DENIED", voter_id, "REJECTED", "Voter has already cast a vote.", path=self.db_path)
                    event_bus.publish("AUTHORIZATION_DENIED", {"reason": "ALREADY_VOTED"})
                    return False
                
                # Voter is eligible. Grant authorization.
                self.state = "AUTHORIZED"
                self.authorized_voter_id = voter_id
                self.authorized_voter_name = name
                self.auth_timestamp = time.time()
                
                log_audit("AUTHORIZATION_GRANTED", voter_id, "SUCCESS", f"Authorized voter {name} to vote.", path=self.db_path)
                event_bus.publish("AUTHORIZATION_GRANTED", {"voter_id": voter_id, "name": name})
                logger.info("Voter %s authorized. Terminal unlocked.", name)
                return True

            except Exception as e:
                logger.error("Database error during voter authorization: %s", e)
                return False
            finally:
                conn.close()

    def cast_vote(self, candidate_id):
        """Atomically records a vote and flags the voter as 'has_voted' in a secure transaction."""
        with self.lock:
            # 1. Verify election state is ACTIVE
            election_state = get_setting("election_state", "PREPARATION", self.db_path)
            if election_state != "ACTIVE":
                logger.warning("Vote rejected: election is not ACTIVE. Current state: %s", election_state)
                event_bus.publish("VOTE_CAST_FAILED", {"reason": "ELECTION_NOT_ACTIVE"})
                return False

            # 2. Check engine state
            if self.state != "AUTHORIZED":
                logger.warning("Vote rejected: machine state is %s (must be AUTHORIZED)", self.state)
                event_bus.publish("VOTE_CAST_FAILED", {"reason": "TERMINAL_LOCKED"})
                return False

            self.state = "VOTE_CASTING"
            voter_id = self.authorized_voter_id
            
            # 3. Process database updates inside a single atomic transaction
            conn = get_db_connection(self.db_path)
            try:
                # Set transaction isolation level
                conn.execute("BEGIN IMMEDIATE TRANSACTION;")
                cursor = conn.cursor()

                # Re-verify voter has_voted flag inside database lock to prevent race conditions
                cursor.execute("SELECT has_voted FROM voters WHERE voter_id = ?", (voter_id,))
                row = cursor.fetchone()
                if not row or row['has_voted'] == 1:
                    conn.rollback()
                    logger.error("Voter duplicate vote detected inside lock for %s!", voter_id)
                    log_audit("VOTE_CAST_FAILED", voter_id, "FRAUD_ATTEMPT", "Attempted duplicate vote inside transaction.", path=self.db_path)
                    event_bus.publish("VOTE_CAST_FAILED", {"reason": "DUPLICATE_BALLOT"})
                    self._reset_session_unlocked()
                    return False

                # Assert candidate ID is valid ('A', 'B', 'C')
                cursor.execute("SELECT COUNT(*) as count FROM candidates WHERE id = ?", (candidate_id,))
                if cursor.fetchone()['count'] == 0:
                    conn.rollback()
                    logger.error("Invalid candidate ID chosen: %s", candidate_id)
                    event_bus.publish("VOTE_CAST_FAILED", {"reason": "INVALID_CANDIDATE"})
                    self._reset_session_unlocked()
                    return False

                # Mark voter as Voted
                cursor.execute("UPDATE voters SET has_voted = 1 WHERE voter_id = ?", (voter_id,))

                # Record anonymized vote (NO foreign key connection to voters)
                cursor.execute("INSERT INTO votes (candidate_id) VALUES (?)", (candidate_id,))

                # Commit atomic updates
                conn.commit()

                # Log transaction success (hashed voter ID logs, keeping ballot anonymous)
                log_audit("VOTE_CAST_SUCCESS", voter_id, "SUCCESS", "Vote cast successfully and anonymized.", path=self.db_path)
                event_bus.publish("VOTE_CAST_SUCCESS", {"candidate_id": candidate_id})
                logger.info("Vote cast successfully for candidate %s. Terminal locked.", candidate_id)

                self._reset_session_unlocked()
                return True

            except Exception as e:
                conn.rollback()
                logger.error("Transaction rolled back due to error: %s", e)
                log_audit("VOTE_CAST_FAILED", voter_id, "ERROR", f"Transaction rolled back: {str(e)}", path=self.db_path)
                event_bus.publish("VOTE_CAST_FAILED", {"reason": "DATABASE_ERROR"})
                self._reset_session_unlocked()
                return False
            finally:
                conn.close()

    def reset_session(self):
        """Force reset the session back to IDLE (e.g. from admin command)."""
        with self.lock:
            self._reset_session_unlocked()

    def _reset_session_unlocked(self):
        """Resets the state back to IDLE (assumes lock is already held)."""
        self.state = "IDLE"
        self.authorized_voter_id = None
        self.authorized_voter_name = None
        self.auth_timestamp = 0.0

    def get_status(self):
        """Returns the current state details."""
        with self.lock:
            return {
                "state": self.state,
                "authorized_voter": self.authorized_voter_name,
                "elapsed_s": round(time.time() - self.auth_timestamp, 1) if self.auth_timestamp > 0 else 0.0
            }

    def get_election_results(self):
        """Computes current candidate tallies and voter turnout dynamically from votes table."""
        conn = get_db_connection(self.db_path)
        try:
            cursor = conn.cursor()
            
            # Fetch candidates list
            cursor.execute("SELECT id, name, party FROM candidates")
            candidates = {c['id']: {"name": c['name'], "party": c['party'], "votes": 0} for c in cursor.fetchall()}
            
            # Count votes
            cursor.execute("SELECT candidate_id, COUNT(*) as vote_count FROM votes GROUP BY candidate_id")
            for row in cursor.fetchall():
                c_id = row['candidate_id']
                if c_id in candidates:
                    candidates[c_id]["votes"] = row['vote_count']
            
            # Turnout statistics
            cursor.execute("SELECT COUNT(*) as total FROM voters")
            total_voters = cursor.fetchone()['total']

            cursor.execute("SELECT COUNT(*) as voted FROM voters WHERE has_voted = 1")
            voted_voters = cursor.fetchone()['voted']

            turnout_pct = (voted_voters / total_voters * 100.0) if total_voters > 0 else 0.0

            return {
                "candidates": candidates,
                "total_voters": total_voters,
                "votes_cast": voted_voters,
                "turnout_pct": round(turnout_pct, 1)
            }
        except Exception as e:
            logger.error("Failed to fetch election results: %s", e)
            return {}
        finally:
            conn.close()

    def shutdown(self):
        self._running = False
        self._timeout_thread.join()

# Global voting engine instance
voting_engine = VotingEngine()
