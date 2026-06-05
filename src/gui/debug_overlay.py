"""Transparent debug overlay window.

Displays detection ROIs, current state, FPS, and detection events
as a semi-transparent overlay on top of the game. Useful for
visual debugging without alt-tabbing.
"""
import threading
import tkinter as tk
from typing import Any, Dict, Optional


class DebugOverlay:
    """A semi-transparent, topmost window that overlays debug info.

    Features:
    - Colored ROI rectangles showing detection regions
    - Current state name and FPS display
    - Float bite indicator (flashes when MSE spikes)
    - Can be toggled on/off from the main GUI
    """

    def __init__(self, shared_state: Dict[str, Any],
                 state_lock: threading.Lock) -> None:
        self._shared_state = shared_state
        self._state_lock = state_lock
        self._window: Optional[tk.Toplevel] = None
        self._visible: bool = False

        # Display state
        self._state_text_id: Optional[int] = None
        self._fps_text_id: Optional[int] = None
        self._rect_ids: Dict[str, int] = {}
        self._flash_timer: Optional[str] = None  # after() timer id

    def show(self) -> None:
        """Create and show the overlay window."""
        if self._window is not None:
            self._window.deiconify()
            self._visible = True
            return

        self._window = tk.Toplevel()
        self._window.title("Debug Overlay")
        self._window.attributes("-topmost", True)
        self._window.attributes("-alpha", 0.5)
        self._window.overrideredirect(True)  # No borders

        # Full-screen transparent window
        screen_w = self._window.winfo_screenwidth()
        screen_h = self._window.winfo_screenheight()
        self._window.geometry(f"{screen_w}x{screen_h}+0+0")

        # Transparent background color
        self._window.config(bg="#000000")
        self._window.attributes("-transparentcolor", "#000000")

        # Canvas for drawing
        self._canvas = tk.Canvas(
            self._window, bg="#000000",
            highlightthickness=0,
        )
        self._canvas.pack(fill=tk.BOTH, expand=True)

        # Initial text elements
        self._state_text_id = self._canvas.create_text(
            10, 10, anchor=tk.NW,
            text="State: ---",
            fill="#00FF00",
            font=("Consolas", 14, "bold"),
        )
        self._fps_text_id = self._canvas.create_text(
            10, 32, anchor=tk.NW,
            text="FPS: --",
            fill="#00FF00",
            font=("Consolas", 12),
        )

        self._visible = True
        self.refresh()

    def hide(self) -> None:
        """Hide the overlay window."""
        if self._window:
            self._window.withdraw()
            self._visible = False

    def toggle(self) -> None:
        """Toggle overlay visibility."""
        if self._visible:
            self.hide()
        else:
            self.show()

    @property
    def is_visible(self) -> bool:
        return self._visible

    def refresh(self) -> None:
        """Update the overlay display from shared state.

        Should be called periodically from the GUI main thread.
        """
        if not self._visible or self._window is None:
            return

        try:
            with self._state_lock:
                state_name = self._shared_state.get("current_state", "NONE")
                fps = self._shared_state.get("fps", 0.0)
                stats = self._shared_state.get("stats", {})

            # Update text
            if self._state_text_id:
                self._canvas.itemconfig(
                    self._state_text_id,
                    text=f"State: {state_name}"
                )
            if self._fps_text_id:
                self._canvas.itemconfig(
                    self._fps_text_id,
                    text=f"FPS: {fps:.1f} | Caught: {stats.get('caught', 0)} | Escaped: {stats.get('escaped', 0)}"
                )

            # Redraw ROI rectangles
            self._draw_rois()

            # Schedule next refresh
            if self._visible:
                self._window.after(200, self.refresh)

        except tk.TclError:
            # Window was destroyed
            self._visible = False
            self._window = None
        except Exception:
            pass

    def flash_bite(self) -> None:
        """Briefly flash the float ROI to indicate a bite detection."""
        if not self._visible:
            return
        # Implementation: briefly change float rect color
        # (requires knowing the float rect id)

    # -- Private ------------------------------------------------------------

    def _draw_rois(self) -> None:
        """Draw colored rectangles for configured ROIs."""
        from src.utils.config_manager import ConfigManager
        config = ConfigManager()

        roi_colors = {
            "fishing_button_area": "#00FF00",
        }
        labels = {
            "fishing_button_area": "Button",
        }

        for roi_key, color in roi_colors.items():
            roi = config.get_roi(roi_key)
            if roi["width"] <= 0 or roi["height"] <= 0:
                continue

            # Remove old rect
            old_id = self._rect_ids.pop(roi_key, None)
            if old_id:
                self._canvas.delete(old_id)

            # Draw new rect
            x1, y1 = roi["x"], roi["y"]
            x2, y2 = x1 + roi["width"], y1 + roi["height"]

            rect_id = self._canvas.create_rectangle(
                x1, y1, x2, y2,
                outline=color, width=2,
            )
            self._rect_ids[roi_key] = rect_id

            # Draw label
            self._canvas.create_text(
                x1 + 2, y1 + 2, anchor=tk.NW,
                text=labels.get(roi_key, roi_key),
                fill=color,
                font=("Consolas", 9, "bold"),
            )
