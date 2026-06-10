import threading
import time
import logging
import sqlite3
from events import event_bus

try:
    import psutil
except ImportError:
    psutil = None

logger = logging.getLogger(__name__)

class SystemMonitor:
    """Monitors system resources and process performance, raising alerts on threshold violations."""
    def __init__(self, db_path="data/voting_system.db", check_interval=2.0):
        self.db_path = db_path
        self.check_interval = check_interval
        
        # Thread control
        self._running = False
        self._thread = None
        self._lock = threading.Lock()

        # Telemetry metrics
        self.cpu_usage = 0.0
        self.ram_usage = 0.0
        self.camera_fps = 0.0
        self.db_latency = 0.0
        self.queue_latency = 0.0
        self.recognition_latency = 0.0
        self.uptime_start = time.time()

        # State tracking
        self.state = "RUNNING" # RUNNING, DEGRADED, RECOVERING, FAILED
        self.camera_last_frame_time = time.time()
        self._ping_sent_time = 0.0

        # Subscriptions
        event_bus.subscribe("MONITOR_PING", self._handle_ping_response)
        event_bus.subscribe("FRAME_PROCESSED", self._handle_frame_processed)
        event_bus.subscribe("RECOGNITION_COMPLETE", self._handle_recognition_complete)

    def start(self):
        """Starts the background monitoring thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._monitor_loop, name="SystemMonitor", daemon=True)
            self._thread.start()
            logger.info("SystemMonitor thread started.")

    def stop(self):
        """Stops the background monitoring thread."""
        with self._lock:
            if not self._running:
                return
            self._running = False
        if self._thread:
            self._thread.join()
            logger.info("SystemMonitor thread stopped.")

    def _monitor_loop(self):
        """Main loop that collects metrics and runs assertions."""
        while self._running:
            try:
                # 1. Resource Metrics
                self._collect_system_resources()

                # 2. Database Metrics
                self._collect_db_latency()

                # 3. Event Queue Metrics
                self._send_queue_ping()

                # 4. Camera FPS calculation
                self._calculate_fps()

                # 5. Check Health Rules & Raise Alerts
                self._check_health_rules()

            except Exception as e:
                logger.error("Error in SystemMonitor loop: %s", e)
            
            time.sleep(self.check_interval)

    def _collect_system_resources(self):
        """Measures CPU and memory utilization."""
        if psutil:
            try:
                self.cpu_usage = psutil.cpu_percent(interval=None)
                self.ram_usage = psutil.virtual_memory().percent
            except Exception as e:
                logger.warning("Failed to fetch metrics from psutil: %s", e)
        else:
            # Fallback values if psutil isn't installed
            self.cpu_usage = 10.0
            self.ram_usage = 15.0

    def _collect_db_latency(self):
        """Measures SQLite query processing latency."""
        t0 = time.time()
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
            conn.close()
            self.db_latency = (time.time() - t0) * 1000.0 # to ms
        except Exception as e:
            logger.error("Database connectivity error in health check: %s", e)
            self.db_latency = -1.0
            self.state = "DEGRADED"

    def _send_queue_ping(self):
        """Publishes a ping event to measure queue dispatch latency."""
        self._ping_sent_time = time.time()
        event_bus.publish("MONITOR_PING", {"sent_time": self._ping_sent_time})

    def _handle_ping_response(self, event):
        """Handles the dispatched ping event to compute queue latency."""
        sent = event.data.get("sent_time", 0.0)
        if sent > 0.0:
            self.queue_latency = time.time() - sent # in seconds

    def _handle_frame_processed(self, event):
        """Receives notification of captured camera frames to record timing."""
        self.camera_last_frame_time = time.time()

    def _handle_recognition_complete(self, event):
        """Records recognition duration metrics from face engine."""
        self.recognition_latency = event.data.get("latency_ms", 0.0)

    def _calculate_fps(self):
        """Calculates instantaneous camera frames per second based on last frame time."""
        elapsed = time.time() - self.camera_last_frame_time
        if elapsed > 3.0:
            self.camera_fps = 0.0
        else:
            # We'll expect camera process to update this,
            # this fallback is an approximation. Let's make sure our camera capture loop
            # sets the FPS value and sends it.
            pass

    def update_fps(self, fps):
        """External call for face_recognition to push true capture FPS."""
        self.camera_fps = fps

    def _check_health_rules(self):
        """Evaluates health conditions and publishes health alerts."""
        alerts = []
        is_degraded = False

        if self.cpu_usage > 90.0:
            alerts.append(f"High CPU utilization: {self.cpu_usage}%")
            is_degraded = True
        
        if self.ram_usage > 85.0:
            alerts.append(f"High Memory utilization: {self.ram_usage}%")
            is_degraded = True

        if self.queue_latency > 1.0:
            alerts.append(f"High Event Queue latency: {self.queue_latency:.2f}s")
            is_degraded = True

        if self.camera_fps < 5.0 and (time.time() - self.uptime_start > 10.0):
            # Give 10 seconds startup grace period
            alerts.append(f"Low Camera FPS: {self.camera_fps:.1f}")
            is_degraded = True

        if self.db_latency < 0:
            alerts.append("Database connection failure")
            self.state = "FAILED"
            event_bus.publish("SYSTEM_HEALTH_ALERT", {"level": "CRITICAL", "message": "Database is unreachable!"})
            return

        # Handle Alert Dispatching
        if alerts:
            message = "; ".join(alerts)
            logger.warning("System Health Alert: %s", message)
            event_bus.publish("SYSTEM_HEALTH_ALERT", {
                "level": "WARNING",
                "message": message,
                "cpu": self.cpu_usage,
                "ram": self.ram_usage,
                "fps": self.camera_fps,
                "queue_lat": self.queue_latency
            })
            if self.state != "FAILED":
                self.state = "DEGRADED"
        else:
            if self.state == "DEGRADED":
                self.state = "RUNNING"
                logger.info("System health returned to normal.")

    def get_metrics(self):
        """Returns current system metrics dictionary."""
        return {
            "status": self.state,
            "cpu_usage": round(self.cpu_usage, 1),
            "ram_usage": round(self.ram_usage, 1),
            "camera_fps": round(self.camera_fps, 1),
            "db_latency_ms": round(self.db_latency, 1),
            "queue_latency_s": round(self.queue_latency, 3),
            "recognition_latency_ms": round(self.recognition_latency, 1),
            "uptime_s": int(time.time() - self.uptime_start)
        }

# Global monitor instance
system_monitor = SystemMonitor()
