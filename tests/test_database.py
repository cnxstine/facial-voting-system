import unittest
import os
import sqlite3
import shutil
import hashlib

from database import init_db, get_db_connection, get_setting, set_setting, hash_voter_id, log_audit

TEST_DB = "data/test_voting.db"

class TestDatabaseLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Setup test directory
        os.makedirs("data", exist_ok=True)

    def setUp(self):
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
        init_db(TEST_DB)

    def tearDown(self):
        if os.path.exists(TEST_DB):
            try:
                os.remove(TEST_DB)
            except Exception:
                pass

    def test_db_initialization(self):
        """Verify that all tables and default records exist after init_db."""
        conn = get_db_connection(TEST_DB)
        cursor = conn.cursor()
        
        # Test tables list
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row['name'] for row in cursor.fetchall()]
        
        self.assertIn("voters", tables)
        self.assertIn("votes", tables)
        self.assertIn("audit_logs", tables)
        self.assertIn("candidates", tables)
        self.assertIn("settings", tables)
        
        # Verify candidate seeding
        cursor.execute("SELECT COUNT(*) as count FROM candidates")
        self.assertEqual(cursor.fetchone()['count'], 3)
        
        conn.close()

    def test_settings_get_set(self):
        """Test getting and setting custom configuration options."""
        # Check defaults seeded
        state = get_setting("election_state", path=TEST_DB)
        self.assertEqual(state, "PREPARATION")
        
        # Update setting
        set_setting("election_state", "ACTIVE", path=TEST_DB)
        self.assertEqual(get_setting("election_state", path=TEST_DB), "ACTIVE")
        
        # Custom setting
        set_setting("custom_key", "custom_val", path=TEST_DB)
        self.assertEqual(get_setting("custom_key", path=TEST_DB), "custom_val")

    def test_voter_id_hashing(self):
        """Ensure voter IDs are hashed using SHA-256 and the persistent db salt."""
        v_id = "VOTER-1234"
        
        # Generate hash
        h1 = hash_voter_id(v_id, path=TEST_DB)
        h2 = hash_voter_id(v_id, path=TEST_DB)
        
        self.assertEqual(h1, h2) # Deterministic
        self.assertNotEqual(h1, v_id) # Obfuscated
        self.assertEqual(len(h1), 64) # SHA-256 size

        # Ensure different database (with different salt) produces a different hash
        other_db = "data/other_test.db"
        if os.path.exists(other_db):
            os.remove(other_db)
        init_db(other_db)
        
        h3 = hash_voter_id(v_id, path=other_db)
        self.assertNotEqual(h1, h3) # Different salts
        
        if os.path.exists(other_db):
            os.remove(other_db)

    def test_audit_logging(self):
        """Test that audit log records are written and hashed successfully."""
        v_id = "VOTER-5678"
        log_audit("TEST_EVENT", v_id, "SUCCESS", "Test logs detail", path=TEST_DB)
        
        conn = get_db_connection(TEST_DB)
        cursor = conn.cursor()
        cursor.execute("SELECT event_type, hashed_voter_id, status, details FROM audit_logs WHERE event_type='TEST_EVENT'")
        row = cursor.fetchone()
        conn.close()
        
        self.assertIsNotNone(row)
        self.assertEqual(row['status'], "SUCCESS")
        self.assertEqual(row['details'], "Test logs detail")
        
        # Verify voter ID is hashed in audit logs
        expected_hash = hash_voter_id(v_id, path=TEST_DB)
        self.assertEqual(row['hashed_voter_id'], expected_hash)

if __name__ == '__main__':
    unittest.main()
