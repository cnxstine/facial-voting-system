import unittest
import os
import time

from events import event_bus
from system_monitor import SystemMonitor

TEST_DB = "data/test_monitor.db"

class TestSystemMonitor(unittest.TestCase):
    def setUp(self):
        if os.path.exists(TEST_DB):
            os.remove(TEST_DB)
        
        # Instantiate localized system monitor
        self.monitor = SystemMonitor(db_path=TEST_DB, check_interval=0.1)
        event_bus.start()
        
        self.alerts_received = []
        event_bus.subscribe("SYSTEM_HEALTH_ALERT", self._handle_alert)

    def tearDown(self):
        self.monitor.stop()
        event_bus.stop()
        event_bus.unsubscribe("SYSTEM_HEALTH_ALERT", self._handle_alert)
        if os.path.exists(TEST_DB):
            try:
                os.remove(TEST_DB)
            except Exception:
                pass

    def _handle_alert(self, event):
        self.alerts_received.append(event)

    def test_initial_running_state(self):
        """Initial state should be RUNNING."""
        metrics = self.monitor.get_metrics()
        self.assertEqual(metrics["status"], "RUNNING")
        self.assertEqual(self.monitor.state, "RUNNING")

    def test_database_failure_transition(self):
        """If database file is missing or connection fails, state transitions to FAILED."""
        # Force a database connection check (db path is non-existent/invalid folder)
        self.monitor.db_path = "invalid_dir/non_existent.db"
        self.monitor._collect_db_latency()
        self.monitor._check_health_rules()
        
        self.assertEqual(self.monitor.state, "FAILED")
        self.assertEqual(self.monitor.db_latency, -1.0)
        
        # Verify critical alert was dispatched
        time.sleep(0.05)
        self.assertTrue(len(self.alerts_received) >= 1)
        self.assertEqual(self.alerts_received[0].data["level"], "CRITICAL")

    def test_health_degradation_alerts(self):
        """Monitor must trigger warnings and set state to DEGRADED when thresholds are violated."""
        # Inject resource starvation values
        self.monitor.cpu_usage = 95.0 # CPU > 90% threshold
        self.monitor.ram_usage = 30.0 # Under RAM threshold
        self.monitor.camera_fps = 10.0 # Normal FPS
        self.monitor.queue_latency = 0.05 # Normal delay
        self.monitor.db_latency = 1.2 # Normal latency
        
        self.monitor._check_health_rules()
        
        self.assertEqual(self.monitor.state, "DEGRADED")
        
        # Alert received
        time.sleep(0.05)
        self.assertTrue(len(self.alerts_received) >= 1)
        self.assertEqual(self.alerts_received[-1].data["level"], "WARNING")
        self.assertIn("High CPU", self.alerts_received[-1].data["message"])

if __name__ == '__main__':
    unittest.main()
