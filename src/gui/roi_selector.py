"""ROI (Region of Interest) configuration widget.

Allows users to visually select detection regions by drawing rectangles
on a captured screenshot. Supports float area, QTE area, and result area.
"""
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Dict, Optional, Tuple

from PIL import Image, ImageTk
import numpy as np

from src.utils.config_manager import ConfigManager


# ROI type definitions with display names and colors
ROI_DEFS = [
    {"key": "fishing_button_area", "label": "Fishing Button", "color": "#00FF00"},
]


class ROISelector(ttk.Frame):
    """Visual ROI selection tool using a screenshot canvas.

    The user loads a screenshot, then click-drags to draw detection
    regions. Coordinates are saved back to the config manager.
    """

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

        # Canvas state
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._pil_image: Optional[Image.Image] = None
        self._canvas_image_id: Optional[int] = None
        self._scale: float = 1.0

        # Drawing state
        self._active_roi: str = ROI_DEFS[0]["key"]
        self._start_x: int = 0
        self._start_y: int = 0
        self._rect_ids: Dict[str, int] = {}  # roi_key -> canvas rect id
        self._label_ids: Dict[str, int] = {}  # roi_key -> canvas text id

        self._build_ui()

    def _build_ui(self) -> None:
        # ---- Toolbar ----
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, pady=(0, 5))

        ttk.Button(toolbar, text="Capture Screen",
                   command=self._capture_screen).pack(side=tk.LEFT, padx=2)

        ttk.Label(toolbar, text="Active ROI:").pack(side=tk.LEFT, padx=(10, 5))
        self._roi_var = tk.StringVar(value=ROI_DEFS[0]["key"])
        roi_combo = ttk.Combobox(
            toolbar, textvariable=self._roi_var,
            values=[r["key"] for r in ROI_DEFS],
            state="readonly", width=14,
        )
        roi_combo.pack(side=tk.LEFT, padx=(0, 10))
        roi_combo.bind("<<ComboboxSelected>>", self._on_roi_change)

        ttk.Button(toolbar, text="Save ROIs",
                   command=self._save_rois).pack(side=tk.RIGHT, padx=2)
        ttk.Button(toolbar, text="Clear All",
                   command=self._clear_all).pack(side=tk.RIGHT, padx=2)

        # ---- Coordinate display ----
        coord_frame = ttk.Frame(self)
        coord_frame.pack(fill=tk.X, pady=(0, 5))

        self._coord_labels: Dict[str, tk.StringVar] = {}
        for roi_def in ROI_DEFS:
            var = tk.StringVar(value=f"{roi_def['label']}: --")
            self._coord_labels[roi_def["key"]] = var
            lbl = ttk.Label(coord_frame, textvariable=var,
                            foreground=roi_def["color"],
                            font=("Consolas", 8))
            lbl.pack(side=tk.LEFT, padx=8)

        # ---- Canvas ----
        canvas_frame = ttk.Frame(self)
        canvas_frame.pack(fill=tk.BOTH, expand=True)

        self._canvas = tk.Canvas(
            canvas_frame, bg="#2D2D2D",
            cursor="crosshair", highlightthickness=0,
        )
        self._canvas.pack(fill=tk.BOTH, expand=True)

        # Scrollbars
        h_scroll = ttk.Scrollbar(canvas_frame, orient=tk.HORIZONTAL,
                                 command=self._canvas.xview)
        h_scroll.pack(side=tk.BOTTOM, fill=tk.X)
        v_scroll = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL,
                                 command=self._canvas.yview)
        v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._canvas.config(
            xscrollcommand=h_scroll.set,
            yscrollcommand=v_scroll.set,
        )

        # Bind mouse events for drawing
        self._canvas.bind("<ButtonPress-1>", self._on_mouse_down)
        self._canvas.bind("<B1-Motion>", self._on_mouse_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_mouse_up)

        # Load existing ROIs
        self._load_existing_rois()

    # -- Screenshot capture -------------------------------------------------

    def _capture_screen(self) -> None:
        """Capture a full screenshot and display it on the canvas."""
        try:
            self._pil_image = None  # Clear old reference
            rgb = self._capture_fn()
            # Convert numpy array to PIL Image
            self._pil_image = Image.fromarray(rgb)

            # Calculate scale to fit in the canvas
            canvas_w = self._canvas.winfo_width()
            canvas_h = self._canvas.winfo_height()

            if canvas_w > 100 and canvas_h > 100:
                img_w, img_h = self._pil_image.size
                self._scale = min(
                    canvas_w / img_w,
                    canvas_h / img_h,
                    1.0,  # Don't upscale
                )
                display_w = int(img_w * self._scale)
                display_h = int(img_h * self._scale)

                # Resize for display
                display_img = self._pil_image.resize(
                    (display_w, display_h), Image.LANCZOS
                )
            else:
                self._scale = 1.0
                display_img = self._pil_image

            self._photo = ImageTk.PhotoImage(display_img)

            # Update canvas
            self._canvas.config(
                scrollregion=(0, 0, display_img.width, display_img.height)
            )
            if self._canvas_image_id:
                self._canvas.delete(self._canvas_image_id)
            self._canvas_image_id = self._canvas.create_image(
                0, 0, anchor=tk.NW, image=self._photo
            )

            # Redraw ROIs on top
            self._draw_saved_rois()

        except Exception as e:
            print(f"Failed to capture screen: {e}")

    # -- Mouse drawing ------------------------------------------------------

    def _on_mouse_down(self, event: tk.Event) -> None:
        """Start drawing a rectangle."""
        # Convert to canvas coordinates
        self._start_x = int(self._canvas.canvasx(event.x))
        self._start_y = int(self._canvas.canvasy(event.y))

        # Remove old rectangle for this ROI
        old_id = self._rect_ids.get(self._active_roi)
        if old_id:
            self._canvas.delete(old_id)
        old_label = self._label_ids.get(self._active_roi)
        if old_label:
            self._canvas.delete(old_label)

    def _on_mouse_drag(self, event: tk.Event) -> None:
        """Update the rectangle while dragging."""
        cur_x = int(self._canvas.canvasx(event.x))
        cur_y = int(self._canvas.canvasy(event.y))

        roi_def = next(r for r in ROI_DEFS if r["key"] == self._active_roi)

        # Remove temp rect
        temp_id = self._rect_ids.get("_temp")
        if temp_id:
            self._canvas.delete(temp_id)

        self._rect_ids["_temp"] = self._canvas.create_rectangle(
            self._start_x, self._start_y, cur_x, cur_y,
            outline=roi_def["color"], width=2, dash=(4, 2),
        )

    def _on_mouse_up(self, event: tk.Event) -> None:
        """Finalize the rectangle and save coordinates."""
        cur_x = int(self._canvas.canvasx(event.x))
        cur_y = int(self._canvas.canvasy(event.y))

        # Remove temp rect
        temp_id = self._rect_ids.pop("_temp", None)
        if temp_id:
            self._canvas.delete(temp_id)

        # Calculate ROI in screen coordinates
        x1, y1 = min(self._start_x, cur_x), min(self._start_y, cur_y)
        x2, y2 = max(self._start_x, cur_x), max(self._start_y, cur_y)

        if x2 - x1 < 5 or y2 - y1 < 5:
            return  # Too small, ignore

        # Convert to screen coordinates
        sx = int(x1 / self._scale)
        sy = int(y1 / self._scale)
        sw = int((x2 - x1) / self._scale)
        sh = int((y2 - y1) / self._scale)

        # Save to config
        self._config.set(f"rois.{self._active_roi}",
                         {"x": sx, "y": sy, "width": sw, "height": sh})

        # Draw permanent rectangle
        self._draw_roi_rect(self._active_roi, x1, y1, x2, y2)
        self._update_coord_display()

    # -- ROI visualization --------------------------------------------------

    def _draw_roi_rect(self, roi_key: str,
                       x1: int, y1: int, x2: int, y2: int) -> None:
        """Draw a labeled ROI rectangle on the canvas."""
        roi_def = next(r for r in ROI_DEFS if r["key"] == roi_key)

        # Remove old
        old_rect = self._rect_ids.pop(roi_key, None)
        if old_rect:
            self._canvas.delete(old_rect)
        old_label = self._label_ids.pop(roi_key, None)
        if old_label:
            self._canvas.delete(old_label)

        # Draw new
        rect_id = self._canvas.create_rectangle(
            x1, y1, x2, y2,
            outline=roi_def["color"], width=2,
        )
        self._rect_ids[roi_key] = rect_id

        label_id = self._canvas.create_text(
            x1 + 4, y1 + 4, anchor=tk.NW,
            text=roi_def["label"],
            fill=roi_def["color"],
            font=("", 9, "bold"),
        )
        self._label_ids[roi_key] = label_id

    def _draw_saved_rois(self) -> None:
        """Redraw all saved ROIs on the canvas."""
        for roi_def in ROI_DEFS:
            roi = self._config.get_roi(roi_def["key"])
            if roi["width"] > 0 and roi["height"] > 0:
                x1 = int(roi["x"] * self._scale)
                y1 = int(roi["y"] * self._scale)
                x2 = int((roi["x"] + roi["width"]) * self._scale)
                y2 = int((roi["y"] + roi["height"]) * self._scale)
                self._draw_roi_rect(roi_def["key"], x1, y1, x2, y2)
        self._update_coord_display()

    def _load_existing_rois(self) -> None:
        """Update coordinate labels from current config."""
        self._update_coord_display()

    def _update_coord_display(self) -> None:
        """Refresh the coordinate label text."""
        for roi_def in ROI_DEFS:
            roi = self._config.get_roi(roi_def["key"])
            text = (
                f"{roi_def['label']}: "
                f"x={roi['x']} y={roi['y']} "
                f"w={roi['width']} h={roi['height']}"
            )
            self._coord_labels[roi_def["key"]].set(text)

    # -- Button handlers ----------------------------------------------------

    def _on_roi_change(self, event: Optional[tk.Event] = None) -> None:
        self._active_roi = self._roi_var.get()

    def _save_rois(self) -> None:
        """Save all ROIs to settings.json."""
        if self._config.save():
            print("ROIs saved to settings.json")
        else:
            print("Failed to save ROIs")

    def _clear_all(self) -> None:
        """Remove all ROI rectangles and reset coordinates."""
        for roi_def in ROI_DEFS:
            self._config.set(f"rois.{roi_def['key']}",
                             {"x": 0, "y": 0, "width": 0, "height": 0})
            old_rect = self._rect_ids.pop(roi_def["key"], None)
            if old_rect:
                self._canvas.delete(old_rect)
            old_label = self._label_ids.pop(roi_def["key"], None)
            if old_label:
                self._canvas.delete(old_label)
        self._update_coord_display()
