"""Main GUI application for the auto-fishing bot.

Wires together all panels (control, ROI selector, template manager,
log viewer, debug overlay) into a single tkinter window.
"""
import queue
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, Optional

from src.core.fishing_bot import FishingBot
from src.core.worker import BotWorker
from src.detection.screen_capture import CaptureManager
from src.gui.control_panel import ControlPanel
from src.gui.debug_overlay import DebugOverlay
from src.gui.log_viewer import LogViewer
from src.gui.roi_selector import ROISelector
from src.gui.template_manager import TemplateManager
from src.input.input_provider import InputFactory
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


class FishingBotApp:
    """Main application window for the auto-fishing bot."""

    def __init__(self, config_path: str, headless: bool = False) -> None:
        self._config_path = config_path
        self._headless = headless

        # Load configuration
        self._config = ConfigManager()
        self._config.load(config_path)

        # Shared state between GUI and worker threads
        self._shared_state: Dict[str, Any] = {
            "current_state": "NONE",
            "is_running": False,
            "is_paused": False,
            "fps": 0.0,
            "stats": {"caught": 0, "escaped": 0, "casts": 0},
        }
        self._state_lock = threading.Lock()

        # Command queue (GUI → Worker)
        self._cmd_queue: queue.Queue = queue.Queue()

        # Components (initialized in _init_components)
        self._capture: Optional[CaptureManager] = None
        self._input = None
        self._bot: Optional[FishingBot] = None
        self._worker: Optional[BotWorker] = None

        # GUI widgets
        self._root: Optional[tk.Tk] = None
        self._control_panel: Optional[ControlPanel] = None
        self._log_viewer: Optional[LogViewer] = None
        self._debug_overlay: Optional[DebugOverlay] = None

        # Toplevel popup windows (created lazily)
        self._log_window: Optional[tk.Toplevel] = None
        self._config_window: Optional[tk.Toplevel] = None

        # F11 hotkey edge-detection state
        self._f11_was_down: bool = False

        if not headless:
            self._init_gui()
        else:
            self._init_headless()

    # ---- Initialization ---------------------------------------------------

    def _init_components(self) -> bool:
        """Initialize capture, input, bot, and worker."""
        # Screen capture
        self._capture = CaptureManager()
        if not self._capture.initialize():
            logger.error("Failed to initialize screen capture")
            return False

        # Input provider
        self._input = InputFactory.create()
        if self._input is None:
            logger.error("No input provider available")
            return False

        # Fishing bot
        self._bot = FishingBot(self._capture, self._input)

        # Worker
        self._worker = BotWorker(
            self._bot, self._shared_state, self._cmd_queue
        )

        return True

    def _init_gui(self) -> None:
        """Build the tkinter GUI."""
        self._root = tk.Tk()
        self._root.title("异环 自动钓鱼助手")
        self._root.geometry("600x520")
        self._root.minsize(380, 420)

        # Try to set icon
        try:
            self._root.iconbitmap(default="")
        except Exception:
            pass

        # Initialize backend components
        if not self._init_components():
            logger.error("Failed to initialize bot components")
            return

        # Build UI
        self._overlay_var = tk.BooleanVar(value=False)
        self._build_main_page()

        # Start periodic refresh
        self._root.after(100, self._periodic_refresh)
        self._root.after(100, self._drain_logs)
        self._root.after(50, self._poll_hotkey)

        # Handle window close
        self._root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _init_headless(self) -> None:
        """Initialize for headless mode (no GUI)."""
        if not self._init_components():
            logger.error("Failed to initialize bot components")
            sys.exit(1)

        logger.info("Running in headless mode")
        self._worker.start()

        try:
            # Keep main thread alive
            import time
            while self._worker.is_running:
                time.sleep(0.5)
        except KeyboardInterrupt:
            logger.info("Interrupted by user")
        finally:
            self._worker.stop()

    # ---- GUI Construction -------------------------------------------------

    def _build_main_page(self) -> None:
        """Create the single-page main UI."""
        self._control_panel = ControlPanel(
            self._root, self._shared_state, self._state_lock,
            self._cmd_queue, self._on_close,
            worker_start_fn=lambda: self._worker.start() if self._worker else None,
            open_log_fn=self._open_log_window,
            export_log_fn=self._export_log,
            open_config_fn=self._open_config_window,
            toggle_overlay_fn=self._toggle_overlay,
        )
        self._control_panel.pack(fill=tk.BOTH, expand=True)

        # Build the (hidden) log viewer up front so it keeps draining the
        # queue and retains entries for export even before the user opens it.
        self._log_window = tk.Toplevel(self._root)
        self._log_window.title("实时日志 - 异环")
        self._log_window.geometry("760x500")
        log_manager = LogManager()
        self._log_viewer = LogViewer(self._log_window, log_manager.log_queue)
        self._log_viewer.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self._log_window.protocol("WM_DELETE_WINDOW", self._log_window.withdraw)
        self._log_window.withdraw()

    # ---- Popup windows ----------------------------------------------------

    def _open_log_window(self) -> None:
        """Show the live log viewer window."""
        if self._log_window is None:
            return
        self._log_window.deiconify()
        self._log_window.lift()
        self._log_window.focus_force()

    def _export_log(self) -> None:
        """Trigger a log export from the log viewer."""
        if self._log_viewer:
            self._log_viewer._export_log()

    def _open_config_window(self) -> None:
        """Show the ROI / template configuration window (tabbed Toplevel)."""
        if self._config_window is not None and self._config_window.winfo_exists():
            self._config_window.deiconify()
            self._config_window.lift()
            self._config_window.focus_force()
            return

        win = tk.Toplevel(self._root)
        win.title("ROI / 模板配置 - 异环")
        win.geometry("900x680")
        self._config_window = win

        notebook = ttk.Notebook(win)
        notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        roi_tab = ttk.Frame(notebook)
        notebook.add(roi_tab, text="ROI 配置")
        ROISelector(roi_tab, capture_fn=self._capture_screen).pack(
            fill=tk.BOTH, expand=True, padx=5, pady=5)

        tpl_tab = ttk.Frame(notebook)
        notebook.add(tpl_tab, text="模板管理")
        TemplateManager(tpl_tab, capture_fn=self._capture_screen).pack(
            fill=tk.BOTH, expand=True, padx=5, pady=5)

        win.protocol("WM_DELETE_WINDOW", win.withdraw)

    # ---- Periodic Updates -------------------------------------------------

    def _periodic_refresh(self) -> None:
        """Refresh GUI elements from shared state."""
        if self._root is None:
            return

        if self._control_panel:
            self._control_panel.refresh()

        if self._debug_overlay and self._debug_overlay.is_visible:
            self._debug_overlay.refresh()

        self._root.after(150, self._periodic_refresh)

    def _drain_logs(self) -> None:
        """Pull log entries from the queue into the log viewer."""
        if self._root is None:
            return

        if self._log_viewer:
            self._log_viewer.drain_queue()

        self._root.after(100, self._drain_logs)

    def _poll_hotkey(self) -> None:
        """Poll the ` (backtick) global hotkey to toggle start/stop.

        Uses GetAsyncKeyState so the hotkey works even when the game window
        (not this GUI) has focus. Edge-triggered to fire once per press.
        """
        if self._root is None:
            return
        try:
            import ctypes
            VK_BACKTICK = 0xC0  # VK_OEM_3, the ` / ~ key
            pressed = bool(ctypes.windll.user32.GetAsyncKeyState(VK_BACKTICK) & 0x8000)
            if pressed and not self._f11_was_down:
                if self._control_panel:
                    self._control_panel.toggle()
            self._f11_was_down = pressed
        except Exception:
            pass  # Non-Windows or no user32: hotkey simply inactive

        self._root.after(50, self._poll_hotkey)

    # ---- Actions ----------------------------------------------------------

    def _capture_screen(self):
        """Capture a full screenshot for ROI/template configuration."""
        if self._capture:
            return self._capture.get_screen_for_roi_selection()
        return None

    def _toggle_overlay(self) -> None:
        """Toggle the debug overlay on/off."""
        if self._overlay_var.get():
            if self._debug_overlay is None:
                self._debug_overlay = DebugOverlay(
                    self._shared_state, self._state_lock
                )
            self._debug_overlay.show()
        else:
            if self._debug_overlay:
                self._debug_overlay.hide()

    def _load_config(self) -> None:
        """Load a different config file."""
        from tkinter import filedialog
        filename = filedialog.askopenfilename(
            title="Load Configuration",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            initialdir=".",
        )
        if filename:
            self._config.load(filename)

    def _save_config(self) -> None:
        """Save current config to file."""
        self._config.save()

    def _show_about(self) -> None:
        """Show about dialog."""
        messagebox.showinfo(
            "About",
            "Auto-Fishing Bot for 异环\n\n"
            "Automates fishing in the PC game 异环\n"
            "using computer vision and input simulation.",
        )

    def _on_close(self) -> None:
        """Handle window close event."""
        if self._worker and self._worker.is_running:
            self._worker.stop()
        if self._root:
            self._root.destroy()

    # ---- Public API -------------------------------------------------------

    def run(self) -> None:
        """Start the application main loop."""
        if self._headless:
            return  # Already running in headless mode

        if self._root:
            # Auto-start if configured
            if self._config.get("bot.auto_start_on_launch", False):
                self._root.after(500, self._auto_start)

            self._root.mainloop()

    def _auto_start(self) -> None:
        """Start the bot automatically if configured."""
        if self._worker:
            self._worker.start()
            logger.info("Bot auto-started")
