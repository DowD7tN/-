"""Control panel widget for the auto-fishing bot GUI.

Displays start/stop/pause buttons, status indicator, real-time statistics,
and current state information.
"""
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, Optional


class ControlPanel(ttk.Frame):
    """Top control bar with buttons, status LED, and statistics."""

    def __init__(self, parent: tk.Widget, shared_state: Dict[str, Any],
                 state_lock: threading.Lock, cmd_queue: queue.Queue,
                 on_quit: Callable[[], None],
                 worker_start_fn: Optional[Callable[[], None]] = None) -> None:
        super().__init__(parent, padding=10)
        self._shared_state = shared_state
        self._state_lock = state_lock
        self._cmd_queue = cmd_queue
        self._on_quit = on_quit
        self._worker_start_fn = worker_start_fn

        # Button state tracking
        self._bot_active = False
        self._bot_paused = False

        self._build_ui()

    def _build_ui(self) -> None:
        # ---- Row 0: Status indicator + State label ----
        status_frame = ttk.Frame(self)
        status_frame.pack(fill=tk.X, pady=(0, 5))

        # LED indicator (Canvas circle)
        self._led_canvas = tk.Canvas(status_frame, width=20, height=20,
                                     highlightthickness=0)
        self._led_canvas.pack(side=tk.LEFT, padx=(0, 8))
        self._led = self._led_canvas.create_oval(
            2, 2, 18, 18, fill="#808080", outline="#555555"
        )

        self._status_label = ttk.Label(status_frame, text="IDLE",
                                       font=("", 10, "bold"))
        self._status_label.pack(side=tk.LEFT)

        self._state_label = ttk.Label(status_frame,
                                      text="State: ---",
                                      foreground="#888888")
        self._state_label.pack(side=tk.RIGHT)

        # ---- Row 1: Control buttons ----
        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill=tk.X, pady=5)

        self._start_btn = ttk.Button(btn_frame, text="▶ Start",
                                     command=self._on_start, width=10)
        self._start_btn.pack(side=tk.LEFT, padx=2)

        self._pause_btn = ttk.Button(btn_frame, text="⏸ Pause",
                                     command=self._on_pause, width=10,
                                     state=tk.DISABLED)
        self._pause_btn.pack(side=tk.LEFT, padx=2)

        self._stop_btn = ttk.Button(btn_frame, text="⏹ Stop",
                                    command=self._on_stop, width=10,
                                    state=tk.DISABLED)
        self._stop_btn.pack(side=tk.LEFT, padx=2)

        # Separator
        ttk.Separator(btn_frame, orient=tk.VERTICAL).pack(
            side=tk.LEFT, padx=10, fill=tk.Y
        )

        self._quit_btn = ttk.Button(btn_frame, text="✕ Quit",
                                    command=self._on_quit, width=8)
        self._quit_btn.pack(side=tk.RIGHT, padx=2)

        # ---- Row 2: Stats ----
        stats_frame = ttk.Frame(self)
        stats_frame.pack(fill=tk.X, pady=(5, 0))

        self._stats_vars = {
            "caught": tk.StringVar(value="Caught: 0"),
            "escaped": tk.StringVar(value="Escaped: 0"),
            "rate": tk.StringVar(value="Rate: --%"),
            "fps": tk.StringVar(value="FPS: --"),
        }

        for key, var in self._stats_vars.items():
            lbl = ttk.Label(stats_frame, textvariable=var,
                            font=("Consolas", 9))
            lbl.pack(side=tk.LEFT, padx=10)

    # -- Public refresh -----------------------------------------------------

    def refresh(self) -> None:
        """Update display from shared state. Call from GUI main thread
        via tkinter.after()."""
        with self._state_lock:
            state = dict(self._shared_state)

        current_state = state.get("current_state", "NONE")
        is_running = state.get("is_running", False)
        is_paused = state.get("is_paused", False)
        fps = state.get("fps", 0.0)
        stats = state.get("stats", {})

        # Update LED
        if current_state == "ERROR_STOP":
            led_color = "#FF0000"  # red
        elif is_paused:
            led_color = "#FFD700"  # yellow
        elif is_running and current_state not in ("IDLE", "SHUTDOWN", "NONE"):
            led_color = "#00FF00"  # green
        else:
            led_color = "#808080"  # gray

        self._led_canvas.itemconfig(self._led, fill=led_color)

        # Update state text
        self._state_label.config(text=f"State: {current_state}")

        # Update status text
        if is_paused:
            self._status_label.config(text="PAUSED", foreground="#FFD700")
        elif current_state in ("IDLE", "NONE"):
            self._status_label.config(text="IDLE", foreground="#808080")
        elif current_state == "ERROR_STOP":
            self._status_label.config(text="ERROR", foreground="#FF0000")
        else:
            self._status_label.config(text="RUNNING", foreground="#00CC00")

        # Update buttons
        if is_running and not is_paused:
            self._start_btn.config(state=tk.DISABLED)
            self._pause_btn.config(state=tk.NORMAL)
            self._stop_btn.config(state=tk.NORMAL)
        elif is_running and is_paused:
            self._start_btn.config(state=tk.DISABLED)
            self._pause_btn.config(state=tk.NORMAL, text="▶ Resume")
            self._stop_btn.config(state=tk.NORMAL)
        else:
            self._start_btn.config(state=tk.NORMAL)
            self._pause_btn.config(state=tk.DISABLED, text="⏸ Pause")
            self._stop_btn.config(state=tk.DISABLED)

        # Update stats
        caught = stats.get("caught", 0)
        escaped = stats.get("escaped", 0)
        total = caught + escaped
        rate = f"{(caught / total * 100):.1f}%" if total > 0 else "--%"

        self._stats_vars["caught"].set(f"Caught: {caught}")
        self._stats_vars["escaped"].set(f"Escaped: {escaped}")
        self._stats_vars["rate"].set(f"Rate: {rate}")
        self._stats_vars["fps"].set(f"FPS: {fps:.1f}" if fps > 0 else "FPS: --")

    # -- Button handlers ----------------------------------------------------

    def _on_start(self) -> None:
        # Start worker thread if not already running
        if self._worker_start_fn is not None:
            self._worker_start_fn()
        self._cmd_queue.put({"action": "start"})
        self._bot_active = True
        self._bot_paused = False
        self._start_btn.config(state=tk.DISABLED)
        self._pause_btn.config(state=tk.NORMAL, text="⏸ Pause")
        self._stop_btn.config(state=tk.NORMAL)

    def _on_pause(self) -> None:
        if self._bot_paused:
            self._cmd_queue.put({"action": "resume"})
            self._bot_paused = False
            self._pause_btn.config(text="⏸ Pause")
        else:
            self._cmd_queue.put({"action": "pause"})
            self._bot_paused = True
            self._pause_btn.config(text="▶ Resume")

    def _on_stop(self) -> None:
        self._cmd_queue.put({"action": "stop"})
        self._bot_active = False
        self._bot_paused = False
        self._start_btn.config(state=tk.NORMAL)
        self._pause_btn.config(state=tk.DISABLED, text="⏸ Pause")
        self._stop_btn.config(state=tk.DISABLED)
