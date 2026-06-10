import unittest
import os
import sqlite3
import time

from database import init_db, get_db_connection, set_setting
from voting_engine import VotingEngine
from voter_manager import register_voter_metadata

TEST_DB = "data/test_voting_engine.db"

class TestVotingEngine(unittest.TestCase):
    def setUp(self):
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
        init_db(TEST_DB)
        
        # Instantiate localized voting engine
        self.engine = VotingEngine(db_path=TEST_DB)
        
        # Register test voter
        self.voter_id = "VOTER-T1"
        self.voter_name = "Test Voter One"
        register_voter_metadata(self.voter_id, self.voter_name, db_path=TEST_DB)

    def tearDown(self):
        self.engine.shutdown()
        if os.path.exists(TEST_DB):
            try:
                os.remove(TEST_DB)
            except Exception:
                pass

    def test_initial_state(self):
        """Engine should be in IDLE state on boot."""
        status = self.engine.get_status()
        self.assertEqual(status["state"], "IDLE")
        self.assertIsNone(status["authorized_voter"])

    def test_auth_blocks_when_inactive(self):
        """Voter authorization must fail if election is in PREPARATION state."""
        set_setting("election_state", "PREPARATION", path=TEST_DB)
        success = self.engine.authorize_voter(self.voter_id, self.voter_name)
        
        self.assertFalse(success)
        self.assertEqual(self.engine.state, "IDLE")

    def test_successful_authorization(self):
        """Voter authorization must succeed if eligible and election is ACTIVE."""
        set_setting("election_state", "ACTIVE", path=TEST_DB)
        success = self.engine.authorize_voter(self.voter_id, self.voter_name)
        
        self.assertTrue(success)
        self.assertEqual(self.engine.state, "AUTHORIZED")
        self.assertEqual(self.engine.authorized_voter_id, self.voter_id)

    def test_prevent_double_voting(self):
        """Voter cannot be authorized to vote if they have already voted."""
        set_setting("election_state", "ACTIVE", path=TEST_DB)
        
        # Mark as voted
        conn = get_db_connection(TEST_DB)
        conn.execute("UPDATE voters SET has_voted = 1 WHERE voter_id = ?", (self.voter_id,))
        conn.commit()
        conn.close()

        success = self.engine.authorize_voter(self.voter_id, self.voter_name)
        self.assertFalse(success)
        self.assertEqual(self.engine.state, "IDLE")

    def test_cast_vote_success(self):
        """Cast vote transaction writes the ballot and updates voter permission atomically."""
        set_setting("election_state", "ACTIVE", path=TEST_DB)
        
        # Authorize and vote
        self.engine.authorize_voter(self.voter_id, self.voter_name)
        success = self.engine.cast_vote("A")
        
        self.assertTrue(success)
        self.assertEqual(self.engine.state, "IDLE")

        # Verify voter has_voted update
        conn = get_db_connection(TEST_DB)
        cursor = conn.cursor()
        cursor.execute("SELECT has_voted FROM voters WHERE voter_id = ?", (self.voter_id,))
        self.assertEqual(cursor.fetchone()['has_voted'], 1)

        # Verify anonymized vote insertion
        cursor.execute("SELECT candidate_id FROM votes")
        votes = cursor.fetchall()
        self.assertEqual(len(votes), 1)
        self.assertEqual(votes[0]['candidate_id'], "A")
        conn.close()

    def test_cast_vote_invalid_candidate(self):
        """Voting for a non-existent candidate must fail and rollback changes."""
        set_setting("election_state", "ACTIVE", path=TEST_DB)
        
        self.engine.authorize_voter(self.voter_id, self.voter_name)
        success = self.engine.cast_vote("X") # Invalid candidate ID
        
        self.assertFalse(success)
        self.assertEqual(self.engine.state, "IDLE")

        # Verify voter is STILL eligible (not marked as Voted)
        conn = get_db_connection(TEST_DB)
        cursor = conn.cursor()
        cursor.execute("SELECT has_voted FROM voters WHERE voter_id = ?", (self.voter_id,))
        self.assertEqual(cursor.fetchone()['has_voted'], 0)
        conn.close()

if __name__ == '__main__':
    unittest.main()
