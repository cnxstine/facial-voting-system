import threading
import time
import logging
import os
import sys
from events import event_bus

logger = logging.getLogger(__name__)

# Pin Assignments
BUTTON_A_PIN = 17
BUTTON_B_PIN = 27
BUTTON_C_PIN = 22

class GPIOButtonHandler:
    """Interfaces with physical GPIO switches on Raspberry Pi, falling back to keyboard emulations."""
    def __init__(self):
        self.is_pi = False
        self.buttons = []
        self._keyboard_thread = None
        self._running = False

    def initialize(self):
        """Attempts to set up physical GPIO buttons, falling back to keyboard emulation if not on Pi."""
        try:
            # Try importing gpiozero
            from gpiozero import Button
            
            logger.info("Initializing Raspberry Pi GPIO Buttons...")
            # Setup buttons with internal pull-up and 200ms software debounce
            self.btn_a = Button(BUTTON_A_PIN, pull_up=True, bounce_time=0.20)
            self.btn_b = Button(BUTTON_B_PIN, pull_up=True, bounce_time=0.20)
            self.btn_c = Button(BUTTON_C_PIN, pull_up=True, bounce_time=0.20)

            # Assign click handlers
            self.btn_a.when_pressed = lambda: self._on_button_press("A")
            self.btn_b.when_pressed = lambda: self._on_button_press("B")
            self.btn_c.when_pressed = lambda: self._on_button_press("C")

            self.buttons = [self.btn_a, self.btn_b, self.btn_c]
            self.is_pi = True
            logger.info("Physical GPIO buttons mapped: A->GPIO%s, B->GPIO%s, C->GPIO%s", BUTTON_A_PIN, BUTTON_B_PIN, BUTTON_C_PIN)

        except (ImportError, RuntimeError) as e:
            logger.warning("GPIO libraries unavailable or not running on Raspberry Pi: %s", e)
            logger.info("Starting Keyboard Emulation Mode (Press keys '1', '2', or '3' in console to vote).")
            self.is_pi = False
            self._start_keyboard_emulation()

    def _on_button_press(self, candidate_id):
        """Fires the button pressed event."""
        logger.info("Hardware Button Pressed for candidate: %s", candidate_id)
        event_bus.publish("BUTTON_PRESSED", {"button_id": candidate_id, "source": "hardware"})

    def _start_keyboard_emulation(self):
        """Launches a background listener thread to capture console inputs."""
        self._running = True
        self._keyboard_thread = threading.Thread(target=self._keyboard_loop, name="KeyboardEmulator", daemon=True)
        self._keyboard_thread.start()

    def _keyboard_loop(self):
        """Polls for keystrokes in a platform-independent way."""
        # Windows-specific console reading
        if os.name == 'nt':
            import msvcrt
            while self._running:
                if msvcrt.kbhit():
                    ch = msvcrt.getch().decode('utf-8', errors='ignore')
                    if ch == '1':
                        self._on_button_press("A")
                    elif ch == '2':
                        self._on_button_press("B")
                    elif ch == '3':
                        self._on_button_press("C")
                time.sleep(0.05)
        # Linux / MacOS console reading (non-blocking select)
        else:
            import select
            import termios
            import tty

            # Save terminal settings to restore later
            try:
                fd = sys.stdin.fileno()
                old_settings = termios.tcgetattr(fd)
            except Exception:
                # Running without a standard TTY (e.g. background container)
                logger.info("No interactive TTY found. Keyboard emulation inactive. Please use Admin panel virtual buttons.")
                return

            try:
                tty.setcbreak(sys.stdin.fileno())
                while self._running:
                    rlist, _, _ = select.select([sys.stdin], [], [], 0.1)
                    if rlist:
                        ch = sys.stdin.read(1)
                        if ch == '1':
                            self._on_button_press("A")
                        elif ch == '2':
                            self._on_button_press("B")
                        elif ch == '3':
                            self._on_button_press("C")
            except Exception as ex:
                logger.error("Error in terminal keyboard listener: %s", ex)
            finally:
                # Restore terminal settings
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    def shutdown(self):
        """Stops listeners."""
        self._running = False
        if self._keyboard_thread:
            self._keyboard_thread.join(timeout=1.0)
        logger.info("GPIO Button Handler shut down.")

# Global handler instance
gpio_handler = GPIOButtonHandler()
