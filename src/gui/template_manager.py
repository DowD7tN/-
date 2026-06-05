"""Template manager widget for capturing and testing QTE/result templates.

Allows users to capture reference images of on-screen key prompts and
result indicators, then test how well they match against live game frames.
"""
import os
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageTk

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)


# Template type definitions
TEMPLATE_DEFS = [
    # QTE keys
    {"name": "key_w", "label": "Key W", "category": "QTE Keys"},
    {"name": "key_a", "label": "Key A", "category": "QTE Keys"},
    {"name": "key_s", "label": "Key S", "category": "QTE Keys"},
    {"name": "key_d", "label": "Key D", "category": "QTE Keys"},
    {"name": "key_up", "label": "Key Up", "category": "QTE Keys"},
    {"name": "key_down", "label": "Key Down", "category": "QTE Keys"},
    {"name": "key_left", "label": "Key Left", "category": "QTE Keys"},
    {"name": "key_right", "label": "Key Right", "category": "QTE Keys"},
    # Results
    {"name": "fish_caught", "label": "Fish Caught", "category": "Results"},
    {"name": "fish_escaped", "label": "Fish Escaped", "category": "Results"},
]


class TemplateManager(ttk.Frame):
    """Widget for capturing, viewing, and testing template images."""

    def __init__(self, parent: tk.Widget,
                 capture_fn: Callable[[], np.ndarray]) -> None:
        """
        Args:
            parent: Parent tk widget.
            capture_fn: Callable that returns a full-screen RGB numpy array.
        """
        super().__init__(parent)
        self._capture_fn = capture_fn
        self._config = ConfigManager()
        self._template_dir = self._config.get_template_path("")

        self._active_template: str = "key_w"
        self._captured_image: Optional[np.ndarray] = None
        self._screen_image: Optional[ImageTk.PhotoImage] = None

        self._build_ui()

    def _build_ui(self) -> None:
        # ---- Toolbar ----
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, pady=(0, 5))

        ttk.Label(toolbar, text="Template:").pack(side=tk.LEFT, padx=(0, 5))
        self._template_var = tk.StringVar(value="key_w")
        template_combo = ttk.Combobox(
            toolbar, textvariable=self._template_var,
            values=[t["name"] for t in TEMPLATE_DEFS],
            state="readonly", width=16,
        )
        template_combo.pack(side=tk.LEFT, padx=(0, 10))
        template_combo.bind("<<ComboboxSelected>>", self._on_template_change)

        ttk.Button(toolbar, text="Test Match",
                   command=self._test_match).pack(side=tk.LEFT, padx=2)

        # ---- Main content (2-column) ----
        content = ttk.Frame(self)
        content.pack(fill=tk.BOTH, expand=True)
        content.columnconfigure(0, weight=1)
        content.columnconfigure(1, weight=1)

        # Left: Stored template
        left_frame = ttk.LabelFrame(content, text="Stored Template", padding=5)
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 5))

        self._template_canvas = tk.Canvas(
            left_frame, bg="#2D2D2D", height=150,
            highlightthickness=0,
        )
        self._template_canvas.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        ttk.Label(left_frame, text="(Click 'Test Match' to capture and save)",
                  foreground="#888888", font=("", 8)).pack(pady=5)

        # Right: Match result
        right_frame = ttk.LabelFrame(content, text="Match Result", padding=5)
        right_frame.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        self._result_canvas = tk.Canvas(
            right_frame, bg="#2D2D2D", height=150,
            highlightthickness=0,
        )
        self._result_canvas.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        self._result_label = ttk.Label(
            right_frame, text="Confidence: --",
            font=("", 10, "bold"),
        )
        self._result_label.pack(pady=5)

        # ---- Bottom: All templates status grid ----
        status_frame = ttk.LabelFrame(self, text="All Templates Status", padding=5)
        status_frame.pack(fill=tk.X, pady=(10, 0))

        self._status_vars: Dict[str, tk.StringVar] = {}
        self._status_labels: Dict[str, ttk.Label] = {}

        # Create a grid of status indicators (2 rows per category)
        row = 0
        categories = sorted(set(t["category"] for t in TEMPLATE_DEFS))
        for category in categories:
            ttk.Label(status_frame, text=f"{category}:",
                      font=("", 9, "bold")).grid(
                row=row, column=0, sticky=tk.W, padx=(0, 10), pady=(5, 0)
            )
            row += 1

            cat_templates = [t for t in TEMPLATE_DEFS if t["category"] == category]
            for i, tdef in enumerate(cat_templates):
                var = tk.StringVar(value="⚪")
                self._status_vars[tdef["name"]] = var
                lbl = ttk.Label(status_frame, textvariable=var,
                                font=("", 14))
                lbl.grid(row=row, column=i * 2, padx=(5, 0))
                ttk.Label(status_frame, text=tdef["label"],
                          font=("", 8)).grid(row=row, column=i * 2 + 1,
                                             padx=(2, 10))
                self._status_labels[tdef["name"]] = lbl
            row += 1

        self._refresh_status()

    # -- Event handlers -----------------------------------------------------

    def _on_template_change(self, event: Optional[tk.Event] = None) -> None:
        self._active_template = self._template_var.get()
        self._load_template_display()

    def _test_match(self) -> None:
        """Capture current screen and test the selected template against it."""
        try:
            screen = self._capture_fn()  # RGB numpy array
            if screen is None:
                return

            # Load the stored template
            template_path = self._config.get_template_path(
                f"{self._active_template}.png"
            )

            if not os.path.isfile(template_path):
                self._display_no_template(screen)
                return

            template = cv2.imread(template_path, cv2.IMREAD_COLOR)
            if template is None:
                self._display_no_template(screen)
                return

            # Convert screen RGB to BGR for cv2
            screen_bgr = cv2.cvtColor(screen, cv2.COLOR_RGB2BGR)

            # Run template matching
            result = cv2.matchTemplate(
                screen_bgr, template, cv2.TM_CCOEFF_NORMED
            )
            _, max_val, _, max_loc = cv2.minMaxLoc(result)

            # Draw result on screen
            h, w = template.shape[:2]
            top_left = max_loc
            bottom_right = (top_left[0] + w, top_left[1] + h)

            display = screen.copy()
            color = (0, 255, 0) if max_val >= 0.80 else (255, 0, 0)
            cv2.rectangle(display, top_left, bottom_right, color, 3)

            # Show on result canvas
            self._show_image(self._result_canvas, display,
                             getattr(self, '_result_photo', None))
            # Store reference
            self._result_photo = getattr(self, '_result_photo_ref', None)

            # Update label
            status = "✓ MATCH" if max_val >= 0.80 else "✗ NO MATCH"
            self._result_label.config(
                text=f"Confidence: {max_val:.1%}  {status}",
                foreground="#00CC00" if max_val >= 0.80 else "#FF4444",
            )

            # Save this as the template
            self._save_template(template_path, screen_bgr, top_left, w, h, max_val)

            # Refresh status grid
            self._refresh_status()

        except Exception as e:
            logger.error(f"Template test match failed: {e}")
            self._result_label.config(text=f"Error: {e}", foreground="#FF0000")

    def _display_no_template(self, screen: np.ndarray) -> None:
        """Show that no template exists yet on the result canvas."""
        # Show the screen on the result canvas
        self._show_image(self._result_canvas, screen)
        self._result_label.config(
            text="No template found — will save from match area",
            foreground="#FFD700",
        )

    def _save_template(self, template_path: str, screen_bgr: np.ndarray,
                       top_left: Tuple[int, int], w: int, h: int,
                       confidence: float) -> None:
        """Auto-save the matched region as a new/updated template."""
        x, y = top_left
        region = screen_bgr[y:y + h, x:x + w]

        if region.size == 0:
            return

        os.makedirs(os.path.dirname(template_path), exist_ok=True)
        cv2.imwrite(template_path, region)
        logger.info(
            f"Template saved: {self._active_template}.png "
            f"(size: {w}x{h}, confidence: {confidence:.1%})"
        )

        # Reload display
        self._load_template_display()

    def _load_template_display(self) -> None:
        """Load and display the stored template for the active selection."""
        template_path = self._config.get_template_path(
            f"{self._active_template}.png"
        )
        if os.path.isfile(template_path):
            img = cv2.imread(template_path, cv2.IMREAD_COLOR)
            if img is not None:
                rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                self._show_image(self._template_canvas, rgb)
                return

        # No template: clear canvas
        self._template_canvas.delete("all")
        self._template_canvas.create_text(
            self._template_canvas.winfo_width() // 2 if self._template_canvas.winfo_width() > 1 else 100,
            75,
            text="(no template)",
            fill="#888888",
        )

    def _refresh_status(self) -> None:
        """Update the bottom status grid to show which templates exist."""
        for tdef in TEMPLATE_DEFS:
            template_path = self._config.get_template_path(
                f"{tdef['name']}.png"
            )
            var = self._status_vars.get(tdef["name"])
            if var:
                if os.path.isfile(template_path):
                    var.set("🟢")
                else:
                    var.set("🔴")

    def _show_image(self, canvas: tk.Canvas, image: np.ndarray,
                    keep_ref: Optional[ImageTk.PhotoImage] = None) -> None:
        """Display a numpy RGB image on a tkinter Canvas."""
        canvas_w = canvas.winfo_width()
        canvas_h = canvas.winfo_height()

        if canvas_w < 50:
            canvas_w = 300
        if canvas_h < 50:
            canvas_h = 150

        pil = Image.fromarray(image)

        # Scale to fit
        img_w, img_h = pil.size
        scale = min(canvas_w / img_w, canvas_h / img_h, 1.0)
        if scale < 1.0:
            pil = pil.resize(
                (int(img_w * scale), int(img_h * scale)), Image.LANCZOS
            )

        photo = ImageTk.PhotoImage(pil)

        canvas.delete("all")
        canvas.create_image(0, 0, anchor=tk.NW, image=photo)

        # Keep a reference to prevent garbage collection
        canvas._photo_ref = photo
