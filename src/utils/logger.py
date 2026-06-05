"""Dual-sink logging system for the auto-fishing bot.

Features:
- File sink: rotating log files (10 MB per file, 5 backups)
- GUI sink: thread-safe queue consumed by the GUI log viewer
- Per-module loggers via logging.getLogger(__name__)
- Color-coded log levels for GUI display
"""
import logging
import logging.handlers
import os
import queue
import sys
import threading
from datetime import datetime
from enum import Enum
from typing import Optional


class LogLevel(Enum):
    DEBUG = logging.DEBUG
    INFO = logging.INFO
    WARNING = logging.WARNING
    ERROR = logging.ERROR
    CRITICAL = logging.CRITICAL


# Color mapping for GUI log display
LEVEL_COLORS = {
    "DEBUG": "#808080",      # gray
    "INFO": "#FFFFFF",        # white
    "WARNING": "#FFD700",     # gold
    "ERROR": "#FF4444",       # red
    "CRITICAL": "#FF0000",    # bright red
}

# Log record format
LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(name)s: %(message)s"
DATE_FORMAT = "%H:%M:%S"


class GUILogHandler(logging.Handler):
    """A logging handler that pushes records into a thread-safe queue.

    The GUI main thread drains this queue periodically to display log
    entries in the LogViewer widget.
    """

    def __init__(self, log_queue: queue.Queue):
        super().__init__()
        self._queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "time": self.format(record),
                "level": record.levelname,
                "name": record.name,
                "message": record.getMessage(),
                "color": LEVEL_COLORS.get(record.levelname, "#FFFFFF"),
            }
            self._queue.put(entry)
        except Exception:
            self.handleError(record)


class LogManager:
    """Singleton that configures and manages all logging."""

    _instance: Optional["LogManager"] = None
    _lock = threading.Lock()

    def __new__(cls) -> "LogManager":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._log_queue: queue.Queue = queue.Queue()
        self._file_handler: Optional[logging.Handler] = None
        self._gui_handler: Optional[GUILogHandler] = None
        self._root_logger: Optional[logging.Logger] = None
        self._log_dir: str = "./logs"

    def setup(self, log_dir: str = "./logs", log_level: str = "INFO",
              log_to_file: bool = True) -> None:
        """Initialize the logging system.

        Args:
            log_dir: Directory for log files.
            log_level: One of DEBUG, INFO, WARNING, ERROR, CRITICAL.
            log_to_file: Whether to enable the rotating file sink.
        """
        self._log_dir = log_dir

        # Create root logger
        self._root_logger = logging.getLogger("fishing_bot")
        self._root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
        self._root_logger.handlers.clear()

        # Console handler (for headless mode)
        console = logging.StreamHandler(sys.stdout)
        console.setLevel(logging.DEBUG)
        console.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)-5s] %(name)s: %(message)s",
            datefmt=DATE_FORMAT,
        ))
        self._root_logger.addHandler(console)

        # File handler (rotating)
        if log_to_file:
            os.makedirs(log_dir, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            log_path = os.path.join(log_dir, f"fishing_{timestamp}.log")
            self._file_handler = logging.handlers.RotatingFileHandler(
                log_path,
                maxBytes=10 * 1024 * 1024,  # 10 MB
                backupCount=5,
                encoding="utf-8",
            )
            self._file_handler.setLevel(logging.DEBUG)
            self._file_handler.setFormatter(logging.Formatter(
                "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(name)s: %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            ))
            self._root_logger.addHandler(self._file_handler)

        # GUI handler
        self._gui_handler = GUILogHandler(self._log_queue)
        self._gui_handler.setLevel(logging.DEBUG)
        self._gui_handler.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d", datefmt=DATE_FORMAT,
        ))
        self._root_logger.addHandler(self._gui_handler)

        self._root_logger.info("Logging system initialized")

    @property
    def log_queue(self) -> queue.Queue:
        """Return the queue used to send log entries to the GUI."""
        return self._log_queue

    @property
    def root_logger(self) -> logging.Logger:
        """Return the root logger for the fishing bot."""
        if self._root_logger is None:
            self._root_logger = logging.getLogger("fishing_bot")
        return self._root_logger

    def get_logger(self, name: str) -> logging.Logger:
        """Get a child logger for a specific module.

        Args:
            name: Typically __name__ from the calling module.

        Returns:
            A logger that inherits from the root 'fishing_bot' logger.
        """
        return logging.getLogger(f"fishing_bot.{name.split('.')[-1]}")

    def shutdown(self) -> None:
        """Cleanly shut down all log handlers."""
        if self._root_logger:
            self._root_logger.info("Logging system shutting down")
            for handler in list(self._root_logger.handlers):
                handler.close()
                self._root_logger.removeHandler(handler)
