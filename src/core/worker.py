"""Background worker thread for the auto-fishing bot.

Runs the detection loop: capture → detect → act → update, at a
configurable frame rate (default 20 FPS). Communicates with the
GUI thread via shared state and queues.
"""
import queue
import threading
import time
from typing import Any, Callable, Dict, Optional

from src.core.fishing_bot import FishingBot
from src.core.state_machine import Event, StateMachine
from src.utils.config_manager import ConfigManager
from src.utils.helpers import FPSCounter
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)
config = ConfigManager()


class BotWorker:
    """Runs the bot logic on a background thread.

    Architecture:
    - Owns the FishingBot and its state machine
    - Runs a tick loop at detection_interval Hz
    - Reads commands from cmd_queue (start, stop, pause, resume)
    - Publishes state updates to shared_state (thread-safe)
    - Publishes stats updates to shared_state
    """

    def __init__(self, bot: FishingBot, shared_state: Dict[str, Any],
                 cmd_queue: queue.Queue) -> None:
        """
        Args:
            bot: The fully-constructed FishingBot instance.
            shared_state: Dict shared with GUI thread (protected by Lock).
            cmd_queue: Queue through which the GUI sends commands.
        """
        self._bot = bot
        self._machine: StateMachine = bot.machine
        self._shared_state = shared_state
        self._cmd_queue = cmd_queue

        self._thread: Optional[threading.Thread] = None
        self._stop_requested = threading.Event()
        self._paused = threading.Event()

        self._fps = FPSCounter(window_size=60)
        self._detection_interval: float = config.get(
            "timing.detection_interval", 0.05
        )

    # -- Lifecycle ----------------------------------------------------------

    def start(self) -> None:
        """Start the worker thread."""
        if self._thread and self._thread.is_alive():
            logger.warning("Worker already running")
            return

        self._stop_requested.clear()
        self._paused.clear()

        self._thread = threading.Thread(
            target=self._run_loop,
            name="FishingBot-Worker",
            daemon=True,
        )
        self._thread.start()
        logger.info("Worker thread started")

    def stop(self) -> None:
        """Request the worker to stop and wait for the thread to finish."""
        logger.info("Stopping worker...")
        self._stop_requested.set()
        self._paused.clear()  # Unpause so the loop can exit
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
            if self._thread.is_alive():
                logger.warning("Worker thread did not exit in time")
        logger.info("Worker stopped")

    def pause(self) -> None:
        """Pause the bot (worker thread sleeps until resumed)."""
        self._paused.set()
        self._machine.pause()

    def resume(self) -> None:
        """Resume the bot from pause."""
        self._paused.clear()
        self._machine.resume()

    # -- Properties ---------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    @property
    def fps(self) -> float:
        """Current FPS (updated every tick)."""
        return self._fps.tick()

    # -- Main Loop ----------------------------------------------------------

    def _run_loop(self) -> None:
        """Main worker loop: capture → detect → act → update."""
        logger.info("Worker loop started")

        # Focus the game window before starting
        from src.utils.window_focus import find_game_window, focus_game_window
        find_game_window()
        focus_game_window()
        import time
        time.sleep(0.3)  # Let OS finish focus switch

        # Start the state machine
        self._machine.start()
        self._machine.post_event(Event.START)

        while not self._stop_requested.is_set():
            # Process incoming commands
            self._process_commands()

            # Handle pause
            if self._paused.is_set():
                self._update_shared_state()
                time.sleep(0.1)
                continue

            t_start = time.perf_counter()

            try:
                # Run one tick of the state machine
                self._machine.tick()

                # Update shared state for GUI
                self._update_shared_state()

            except Exception as e:
                logger.error(f"Worker loop error: {e}", exc_info=True)
                self._machine.post_event(Event.STOP)
                self._update_shared_state()

            # Sleep for remaining tick budget
            elapsed = time.perf_counter() - t_start
            sleep_time = max(0, self._detection_interval - elapsed)
            if sleep_time > 0:
                time.sleep(sleep_time)

            # Record FPS
            self._fps.tick()

        # Cleanup
        self._machine.stop()
        logger.info("Worker loop ended")

    def _process_commands(self) -> None:
        """Drain and process all pending commands from the GUI."""
        try:
            while True:
                cmd = self._cmd_queue.get_nowait()
                if cmd["action"] == "start":
                    self._machine.post_event(Event.START)
                elif cmd["action"] == "stop":
                    self._stop_requested.set()
                elif cmd["action"] == "pause":
                    self.pause()
                elif cmd["action"] == "resume":
                    self.resume()
                elif cmd["action"] == "recast":
                    # Force a recast from current state
                    self._machine.post_event(Event.COOLDOWN_DONE)
        except queue.Empty:
            pass

    def _update_shared_state(self) -> None:
        """Push current bot state into the shared state dict (thread-safe)."""
        try:
            self._shared_state["current_state"] = self._machine.current_state_name
            self._shared_state["is_running"] = self._machine.is_running
            self._shared_state["is_paused"] = self._paused.is_set()
            self._shared_state["fps"] = self._fps.tick()
            self._shared_state["stats"] = self._bot.stats
        except Exception as e:
            logger.error(f"Failed to update shared state: {e}")
