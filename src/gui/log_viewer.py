"""Log viewer widget for the auto-fishing bot GUI.

Displays real-time log entries from the bot's logging system with
color-coded levels, filtering, and search capabilities.
"""
import queue
import tkinter as tk
from tkinter import ttk
from typing import Any, Dict, List, Optional


# Maximum log entries to keep in the widget
MAX_LOG_ENTRIES = 1000


class LogViewer(ttk.Frame):
    """Scrollable, filterable log display widget.

    Drains the log_queue from the LogManager periodically and displays
    entries with color-coded severity levels.
    """

    def __init__(self, parent: tk.Widget, log_queue: queue.Queue) -> None:
        super().__init__(parent)
        self._log_queue = log_queue
        self._entries: List[Dict[str, Any]] = []
        self._filter_level: str = "ALL"
        self._search_text: str = ""
        self._auto_scroll: bool = True

        self._build_ui()

    def _build_ui(self) -> None:
        # ---- Toolbar ----
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, pady=(0, 5))

        # Filter dropdown
        ttk.Label(toolbar, text="Filter:").pack(side=tk.LEFT, padx=(0, 5))
        self._filter_var = tk.StringVar(value="ALL")
        filter_combo = ttk.Combobox(
            toolbar, textvariable=self._filter_var,
            values=["ALL", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL",
                    "State Changes", "Detections", "Key Presses"],
            state="readonly", width=14,
        )
        filter_combo.pack(side=tk.LEFT, padx=(0, 10))
        filter_combo.bind("<<ComboboxSelected>>", self._on_filter_change)

        # Search
        ttk.Label(toolbar, text="Search:").pack(side=tk.LEFT, padx=(0, 5))
        self._search_var = tk.StringVar()
        search_entry = ttk.Entry(toolbar, textvariable=self._search_var, width=20)
        search_entry.pack(side=tk.LEFT, padx=(0, 10))
        search_entry.bind("<Return>", self._on_search)
        ttk.Button(toolbar, text="Find", command=self._on_search, width=6).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        # Auto-scroll toggle
        self._auto_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            toolbar, text="Auto-scroll", variable=self._auto_var,
            command=self._on_auto_toggle,
        ).pack(side=tk.LEFT)

        # Clear + Export
        ttk.Button(toolbar, text="Clear", command=self._clear_log, width=6).pack(
            side=tk.RIGHT, padx=2
        )
        ttk.Button(toolbar, text="Export", command=self._export_log, width=6).pack(
            side=tk.RIGHT, padx=2
        )

        # ---- Log text area ----
        text_frame = ttk.Frame(self)
        text_frame.pack(fill=tk.BOTH, expand=True)

        self._text = tk.Text(
            text_frame, wrap=tk.WORD, state=tk.DISABLED,
            bg="#1E1E1E", fg="#D4D4D4", insertbackground="#FFFFFF",
            font=("Consolas", 9), relief=tk.SUNKEN, borderwidth=1,
        )
        self._text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(text_frame, command=self._text.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._text.config(yscrollcommand=scrollbar.set)

        # Configure color tags
        self._text.tag_configure("DEBUG", foreground="#808080")
        self._text.tag_configure("INFO", foreground="#D4D4D4")
        self._text.tag_configure("WARNING", foreground="#FFD700")
        self._text.tag_configure("ERROR", foreground="#FF4444")
        self._text.tag_configure("CRITICAL", foreground="#FF0000")

    # -- Public methods -----------------------------------------------------

    def drain_queue(self) -> None:
        """Pull all pending log entries from the queue and display them."""
        try:
            while True:
                entry = self._log_queue.get_nowait()
                self._entries.append(entry)
                # Limit memory usage
                if len(self._entries) > MAX_LOG_ENTRIES:
                    self._entries = self._entries[-MAX_LOG_ENTRIES:]

                if self._should_display(entry):
                    self._append_entry(entry)
        except queue.Empty:
            pass

    # -- Private methods ----------------------------------------------------

    def _should_display(self, entry: Dict[str, Any]) -> bool:
        """Check if an entry matches the current filter and search."""
        level = entry.get("level", "INFO")
        message = entry.get("message", "")

        # Level filter
        if self._filter_level == "ALL":
            pass
        elif self._filter_level == "State Changes":
            if "State:" not in message and "State transition" not in message:
                return False
        elif self._filter_level == "Detections":
            if not any(kw in message for kw in
                       ["detected", "MSE", "confidence", "Bite", "Result"]):
                return False
        elif self._filter_level == "Key Presses":
            if "key" not in message.lower() and "pressing" not in message.lower():
                return False
        else:
            if level != self._filter_level:
                return False

        # Search filter
        if self._search_text:
            search_lower = self._search_text.lower()
            if search_lower not in message.lower() and search_lower not in level.lower():
                return False

        return True

    def _append_entry(self, entry: Dict[str, Any]) -> None:
        """Append a single log entry to the text widget."""
        self._text.config(state=tk.NORMAL)
        self._text.insert(tk.END, f"{entry['time']}  ", "DEBUG")
        self._text.insert(tk.END, f"[{entry['level']:<5}] ", entry.get("level", "INFO"))
        self._text.insert(tk.END, f"{entry['message']}\n", entry.get("level", "INFO"))
        self._text.config(state=tk.DISABLED)

        if self._auto_var.get():
            self._text.see(tk.END)

    def _refresh_display(self) -> None:
        """Clear and redraw all visible entries."""
        self._text.config(state=tk.NORMAL)
        self._text.delete("1.0", tk.END)
        self._text.config(state=tk.DISABLED)

        for entry in self._entries:
            if self._should_display(entry):
                self._append_entry(entry)

    # -- Event handlers -----------------------------------------------------

    def _on_filter_change(self, event: Optional[tk.Event] = None) -> None:
        self._filter_level = self._filter_var.get()
        self._refresh_display()

    def _on_search(self, event: Optional[tk.Event] = None) -> None:
        self._search_text = self._search_var.get().strip()
        self._refresh_display()

    def _on_auto_toggle(self) -> None:
        self._auto_scroll = self._auto_var.get()

    def _clear_log(self) -> None:
        self._entries.clear()
        self._text.config(state=tk.NORMAL)
        self._text.delete("1.0", tk.END)
        self._text.config(state=tk.DISABLED)

    def _export_log(self) -> None:
        """Export current log to a text file."""
        from tkinter import filedialog
        from datetime import datetime

        filename = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
            initialfile=f"fishing_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
        )
        if not filename:
            return

        try:
            with open(filename, "w", encoding="utf-8") as f:
                for entry in self._entries:
                    f.write(
                        f"{entry['time']} [{entry['level']:<5}] {entry['message']}\n"
                    )
        except Exception as e:
            print(f"Failed to export log: {e}")
