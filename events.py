import os
import queue
import threading
import json
import sqlite3
import time
import logging

logger = logging.getLogger(__name__)

HISTORY_DB_PATH = "data/events_history.db"
CRITICAL_EVENTS = {
    "FACE_RECOGNIZED",
    "AUTHORIZATION_GRANTED",
    "AUTHORIZATION_DENIED",
    "VOTE_CAST_SUCCESS",
    "SYSTEM_HEALTH_ALERT"
}

class Event:
    """System event data class."""
    def __init__(self, event_type, data=None):
        self.event_type = event_type
        self.data = data if data is not None else {}
        self.timestamp = time.time()

    def __repr__(self):
        return f"Event(type={self.event_type}, timestamp={self.timestamp}, data={self.data})"


class EventBus:
    """Thread-safe publish-subscribe Event Bus with database persistence for critical logs."""
    def __init__(self, history_db_path=HISTORY_DB_PATH):
        self._listeners = {}
        self._queue = queue.Queue()
        self._db_path = history_db_path
        self._running = False
        self._worker_thread = None
        self._lock = threading.Lock()
        self._insert_counter = 0
        self._init_history_db()

    def _init_history_db(self):
        """Initializes the database used to log critical event history."""
        os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        try:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS event_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                data TEXT NOT NULL,
                timestamp REAL NOT NULL
            );
            """)
            conn.commit()
        finally:
            conn.close()
        self._prune_history()

    def _prune_history(self):
        """Maintains the 10,000 event retention policy by deleting oldest events."""
        conn = sqlite3.connect(self._db_path)
        try:
            # Efficient query to prune rows beyond the last 10,000
            conn.execute("""
                DELETE FROM event_logs 
                WHERE id <= (SELECT max(id) - 10000 FROM event_logs)
            """)
            conn.commit()
        except Exception as e:
            logger.error("Failed to prune event history: %s", e)
        finally:
            conn.close()

    def subscribe(self, event_type, callback):
        """Registers a callback for a specific event type."""
        with self._lock:
            if event_type not in self._listeners:
                self._listeners[event_type] = []
            if callback not in self._listeners[event_type]:
                self._listeners[event_type].append(callback)

    def unsubscribe(self, event_type, callback):
        """Removes a callback for a specific event type."""
        with self._lock:
            if event_type in self._listeners and callback in self._listeners[event_type]:
                self._listeners[event_type].remove(callback)

    def publish(self, event_type, data=None):
        """Pushes a new event onto the queue."""
        event = Event(event_type, data)
        self._queue.put(event)

    def start(self):
        """Starts the background event processor thread."""
        with self._lock:
            if self._running:
                return
            self._running = True
            self._worker_thread = threading.Thread(target=self._run_loop, name="EventBusWorker", daemon=True)
            self._worker_thread.start()
            logger.info("EventBus worker thread started.")

    def stop(self):
        """Stops the background event processor thread."""
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._queue.put(None) # Sentinel to break loop
        if self._worker_thread:
            self._worker_thread.join()
            logger.info("EventBus worker thread stopped.")

    def _run_loop(self):
        """Main queue loop pulling and distributing events."""
        while self._running:
            try:
                event = self._queue.get(timeout=0.5)
                if event is None: # Shutdown signal
                    break

                # 1. Distribute event to listeners
                event_type = event.event_type
                callbacks = []
                with self._lock:
                    if event_type in self._listeners:
                        callbacks = list(self._listeners[event_type])
                    # Also support wildcard listeners
                    if "*" in self._listeners:
                        callbacks.extend(self._listeners["*"])

                for cb in callbacks:
                    try:
                        cb(event)
                    except Exception as e:
                        logger.error("Error invoking callback %s for event %s: %s", cb, event_type, e)

                # 2. Persist critical events
                if event_type in CRITICAL_EVENTS:
                    self._persist_event(event)

                self._queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                logger.error("Error in EventBus loop: %s", e)

    def _persist_event(self, event):
        """Inserts a critical event into the database and checks retention limits."""
        conn = sqlite3.connect(self._db_path)
        try:
            conn.execute(
                "INSERT INTO event_logs (event_type, data, timestamp) VALUES (?, ?, ?)",
                (event.event_type, json.dumps(event.data), event.timestamp)
            )
            conn.commit()
            
            # Prune every 100 insertions to prevent DB lock overhead on Pi
            self._insert_counter += 1
            if self._insert_counter >= 100:
                self._insert_counter = 0
                self._prune_history()
        except Exception as e:
            logger.error("Failed to persist event %s: %s", event.event_type, e)
        finally:
            conn.close()

    def get_recent_events(self, limit=100):
        """Query recent persisted events for UI visualization."""
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id, event_type, data, timestamp FROM event_logs ORDER BY id DESC LIMIT ?", (limit,))
            rows = cursor.fetchall()
            events = []
            for r in rows:
                events.append({
                    "id": r["id"],
                    "event_type": r["event_type"],
                    "data": json.loads(r["data"]),
                    "timestamp": r["timestamp"]
                })
            return events
        except Exception as e:
            logger.error("Failed to fetch recent events: %s", e)
            return []
        finally:
            conn.close()

# Global EventBus instance for import convenience
event_bus = EventBus()
