"""Slider minigame detector — MaaNTE auto_fish.py template matching port.

Primary method:
  - valid_region_left.png  → template match → green bar LEFT boundary x
  - valid_region_right.png → template match → green bar RIGHT boundary x
  - slider.png             → template match → cursor x
  - Green bar center = (left + right) / 2, with partial-visibility estimation
  - Cursor persistence: miss < 3 frames → reuse last position (responsive)
  - Green bar persistence: miss < 8 frames → reuse last target
  - EMA smoothing on green_x and cursor_x to reduce jitter
  - Subpixel refinement via 1D parabola fit on correlation surface
  - Bar width geometric constraint + EMA-smoothed _last_bar_width
  - Differentiated match thresholds: slider=0.70, left/right=0.62

Fallback (when templates unavailable): HSV/BGR color matching.
"""
import os

import cv2
import numpy as np

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


class SliderDetector:
    """Template-matching slider detector with smoothing (MaaNTE auto_fish.py method)."""

    CURSOR_MISS_LIMIT = 3      # frames before giving up on cursor (responsive)
    GREEN_MISS_LIMIT = 8       # frames before giving up on green bar
    GREEN_EMA_ALPHA = 0.4      # smoothing factor for green bar (slower)
    CURSOR_EMA_ALPHA = 0.5     # smoothing factor for cursor (more responsive)

    # Differentiated match thresholds
    SLIDER_THRESHOLD = 0.62        # slider cursor — lowered for 3x12 small template
    LEFT_RIGHT_THRESHOLD = 0.62    # green bar boundaries — moderate
    WEAK_THRESHOLD = 0.55          # local search near last known position

    # Bar width constraints (pixels at 481px baseline, scaled to ROI width)
    BAR_WIDTH_MIN = 40             # minimum plausible green bar width
    BAR_WIDTH_MAX = 180            # maximum plausible green bar width
    BAR_WIDTH_EMA_ALPHA = 0.2      # smoothing factor for bar width (EMA mix-in)
    BAR_FULL_VALID_FRAMES = 10     # max frames since full-bar detection to trust single-side estimate

    # Color + template fusion
    GREEN_FUSION_TEMPLATE_WEIGHT = 0.7   # template weight when both agree
    GREEN_FUSION_COLOR_WEIGHT = 0.3      # color weight when both agree
    GREEN_FUSION_DISAGREE_PX = 30        # max px between template and color to trust fusion
    # Max jump (px) a template-only green position may differ from the last
    # known target before it is rejected as a background false-match. The
    # valid_region_left/right edge templates match spurious vertical edges in
    # forest/building backgrounds and teleport across the ROI — color leads,
    # templates only fill gaps when they stay near the last target.
    GREEN_TPL_MAX_JUMP = 70

    # Dynamic EMA: jump threshold (pixels) to switch from slow to fast alpha
    GREEN_JUMP_THRESHOLD = 25      # px — beyond this use fast alpha
    GREEN_ALPHA_SLOW = 0.35        # normal smoothing (small jitter)
    GREEN_ALPHA_FAST = 0.70        # fast response (large movement)
    CURSOR_JUMP_THRESHOLD = 8      # px — beyond this use fast alpha (very responsive)
    CURSOR_ALPHA_SLOW = 0.85       # normal smoothing (high — minimal lag)
    CURSOR_ALPHA_FAST = 1.0        # fast response (no smoothing — track raw)

    # Yellow cursor color fallback (robust day & night when slider template
    # fails — e.g. dark night background that breaks CLAHE gray matching).
    CURSOR_COLOR_CONF = 0.70       # pseudo-confidence for color-detected cursor

    # Green-bar HSV range. The game progress bar is a *saturated teal/emerald*
    # (measured H~85, S~186). Forest foliage is a *desaturated yellow-green*
    # (measured H~40-50, S~52-79). Requiring high saturation (S>=120) and a
    # tight teal hue (H 65-95) rejects green forest/grass backgrounds that
    # otherwise flood the old loose range (H38+, S70+) with false positives.
    GREEN_HSV_LOW = (65, 120, 90)
    GREEN_HSV_HIGH = (95, 255, 255)
    # If the green mask covers a huge fraction of the ROI, the scene is a green
    # background (forest) rather than the bar — distrust color entirely.
    GREEN_BG_FLOOD_RATIO = 0.45    # mask area / ROI area above this → background

    def __init__(self) -> None:
        self._config = ConfigManager()
        self._log = LogManager().get_logger(__name__)

        # Templates (BGR)
        self._tpl_slider: np.ndarray | None = None
        self._tpl_left: np.ndarray | None = None
        self._tpl_right: np.ndarray | None = None
        # Alpha masks (None if no alpha channel)
        self._tpl_slider_mask: np.ndarray | None = None
        self._tpl_left_mask: np.ndarray | None = None
        self._tpl_right_mask: np.ndarray | None = None
        # Edge templates (Canny) for left/right boundaries
        self._tpl_left_edge: np.ndarray | None = None
        self._tpl_right_edge: np.ndarray | None = None
        self._has_tpl = False

        # Multi-scale matching: try these scales around 1.0
        self._match_scales = [0.90, 0.95, 1.00, 1.05, 1.10]
        # CLAHE for contrast normalization
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        self._load_templates()

        # Detection state
        self._green_x: float | None = None
        self._green_left: float | None = None
        self._green_right: float | None = None
        self._cursor_x: float | None = None
        self._last_cursor_x: float | None = None
        self._cursor_miss: int = 0
        self._green_miss: int = 0
        self._green_px: int = 0
        self._cursor_px: int = 0

        # EMA smoothing state
        self._green_x_smooth: float | None = None
        self._cursor_x_smooth: float | None = None
        self._frame_count: int = 0  # debug frame counter
        self._last_dbg_ts: float = 0.0  # throttle debug log
        self._last_green_raw: float | None = None   # for velocity estimation
        self._last_cursor_raw: float | None = None  # for velocity estimation

        # Detection source tracking ("detected" | "reused") — only "detected" updates EMA
        self._green_source: str = ""
        self._cursor_source: str = ""

        # Partial-visibility tracking (MaaNTE auto_fish.py)
        self._last_bar_width: float = 100.0
        self._last_target: float = 0.0
        self._frames_since_full_bar: int = 999  # initially > BAR_FULL_VALID_FRAMES → don't trust single-side

    # ---- Template loading -------------------------------------------------

    def _load_templates(self) -> None:
        td = self._config.get("template.template_dir", "./config/templates")
        if not os.path.isabs(td):
            # Resolve relative template dir against project root (works frozen + source)
            from src.utils.paths import get_project_root
            td = os.path.normpath(os.path.join(get_project_root(), td))

        def _load_bgr_mask(name):
            """Load template preserving alpha channel as mask."""
            path = os.path.join(td, name)
            if not os.path.isfile(path):
                return None, None, None
            img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if img is None or img.size == 0:
                return None, None, None

            if img.shape[2] == 4:
                bgr = img[:, :, :3]
                alpha = img[:, :, 3]
                mask = (alpha > 10).astype(np.uint8) * 255
            else:
                bgr = img
                mask = None

            # Edge version for boundary templates (Canny on grayscale)
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            edge = cv2.Canny(gray, 50, 150)

            return bgr, mask, edge

        self._tpl_slider, self._tpl_slider_mask, _ = _load_bgr_mask("slider.png")
        self._tpl_left, self._tpl_left_mask, self._tpl_left_edge = _load_bgr_mask("valid_region_left.png")
        self._tpl_right, self._tpl_right_mask, self._tpl_right_edge = _load_bgr_mask("valid_region_right.png")

        self._has_tpl = all(
            t is not None for t in [self._tpl_slider, self._tpl_left, self._tpl_right]
        )
        if self._has_tpl:
            # Count effective mask pixels for diagnostics
            slider_mask_px = cv2.countNonZero(self._tpl_slider_mask) if self._tpl_slider_mask is not None else 0
            slider_total = self._tpl_slider.shape[0] * self._tpl_slider.shape[1]
            left_mask_px = cv2.countNonZero(self._tpl_left_mask) if self._tpl_left_mask is not None else 0
            right_mask_px = cv2.countNonZero(self._tpl_right_mask) if self._tpl_right_mask is not None else 0
            self._log.info(
                f"Templates loaded: slider={self._tpl_slider.shape[1]}x{self._tpl_slider.shape[0]} "
                f"(mask={'yes' if self._tpl_slider_mask is not None else 'no'}, "
                f"mask_px={slider_mask_px}/{slider_total}), "
                f"left={self._tpl_left.shape[1]}x{self._tpl_left.shape[0]} "
                f"(mask={'yes' if self._tpl_left_mask is not None else 'no'}, "
                f"mask_px={left_mask_px}), "
                f"right={self._tpl_right.shape[1]}x{self._tpl_right.shape[0]} "
                f"(mask_px={right_mask_px})"
            )
        else:
            missing = []
            if self._tpl_slider is None: missing.append("slider.png")
            if self._tpl_left is None: missing.append("valid_region_left.png")
            if self._tpl_right is None: missing.append("valid_region_right.png")
            self._log.info(f"Templates missing: {missing} — using color fallback")

    @property
    def has_template(self) -> bool:
        return self._has_tpl

    # ---- Public API -------------------------------------------------------

    def reset(self) -> None:
        self._green_x = None
        self._green_left = None
        self._green_right = None
        self._cursor_x = None
        self._last_cursor_x = None
        self._cursor_miss = 0
        self._green_miss = 0
        self._green_px = 0
        self._cursor_px = 0
        self._green_x_smooth = None
        self._cursor_x_smooth = None
        self._last_green_raw = None
        self._last_cursor_raw = None
        self._green_source = ""
        self._cursor_source = ""
        self._last_bar_width = 100.0
        self._last_target = 0.0
        self._frames_since_full_bar = 999

    def tick(self, frame_bgra: np.ndarray) -> dict:
        """Process one BGRA frame. Returns detection dict with smoothed positions.

        Detection runs at the original ROI resolution — no downscaling.
        _detect_templates() scales its internal width constraints via
        _bar_scale = bgr_w / 481.0, so it works correctly at any resolution.
        Templates must match the resolution of the captured ROI (962x48 for 2560x1440).
        """
        result = {
            "green_x": None, "cursor_x": None, "offset": None,
            "green_px": 0, "cursor_px": 0,
            "green_w": 0,  # estimated green bar width for validation
            "has_green": False, "has_cursor": False,
        }
        if frame_bgra is None or frame_bgra.size == 0:
            return result

        bgr = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR)
        h, w = bgr.shape[:2]

        # Always run detection on the original ROI — no downscaling.
        # Templates must be captured at the same resolution as the ROI.
        if self._has_tpl:
            self._detect_templates(bgr, result)
        else:
            self._detect_color(bgr, result)

        # ---- Safety check: reject implausibly wide green bar ----
        green_w = result.get("green_w", 0)
        if result["has_green"] and green_w > 0:
            roi_scale = w / 481.0  # > 1 for 2560, < 1 for 720
            max_green_w = int(self.BAR_WIDTH_MAX * roi_scale)
            # Green bar wider than half the ROI → invalid (background detected)
            if green_w > w * 0.5 or green_w > max_green_w:
                result["has_green"] = False
                result["green_x"] = None
                result["green_w"] = 0
                self._green_x = None
                self._green_source = ""

        # ---- EMA smoothing on raw positions ----
        self._apply_smoothing(result)

        # ---- Offset ----
        if result["green_x"] is not None and result["cursor_x"] is not None:
            result["offset"] = result["cursor_x"] - result["green_x"]

        # ---- Detailed per-frame debug (throttled to every 5 frames) ----
        import time as _time
        self._frame_count += 1
        now = _time.perf_counter()
        if self._frame_count % 5 == 0 and now - self._last_dbg_ts > 0.2:
            self._last_dbg_ts = now
            tpl_w = self._tpl_slider.shape[1] if self._tpl_slider is not None else 0
            tpl_h = self._tpl_slider.shape[0] if self._tpl_slider is not None else 0
            self._log.debug(
                "slider frame=%d roi=%dx%d tpl=%dx%d "
                "g_x=%.0f g_w=%d g_src=%s g_px=%d "
                "c_x=%.0f c_conf=%.2f c_src=%s c_px=%d "
                "offset=%.1f",
                self._frame_count, w, h, tpl_w, tpl_h,
                result.get("green_x", -1) if result.get("green_x") else -1,
                result.get("green_w", 0),
                self._green_source,
                result.get("green_px", 0),
                result.get("cursor_x", -1) if result.get("cursor_x") else -1,
                result.get("cursor_conf", -1.0),
                self._cursor_source,
                result.get("cursor_px", 0),
                result.get("offset", -999) if result.get("offset") is not None else -999,
            )

        return result

    def _apply_smoothing(self, result: dict) -> None:
        """Dynamic EMA: slow alpha for small jitter, fast alpha for large jumps.

        Only "detected" / "fused" / "color" positions update the EMA state.
        "reused" positions pass through without updating the filter.
        """
        # ---- Green bar smoothing ----
        if result["has_green"] and result["green_x"] is not None:
            raw = result["green_x"]
            source = self._green_source

            if source in ("detected", "fused", "color"):
                # Fresh detection → update EMA with dynamic alpha
                if self._green_x_smooth is None:
                    self._green_x_smooth = raw
                else:
                    diff = abs(raw - self._green_x_smooth)
                    if diff > self.GREEN_JUMP_THRESHOLD:
                        alpha = self.GREEN_ALPHA_FAST
                    else:
                        alpha = self.GREEN_ALPHA_SLOW
                    self._green_x_smooth = (
                        alpha * raw + (1.0 - alpha) * self._green_x_smooth
                    )
                result["green_x"] = self._green_x_smooth
            elif source == "reused":
                # Reused position — don't update EMA, just output last smooth
                if self._green_x_smooth is not None:
                    result["green_x"] = self._green_x_smooth
                else:
                    result["green_x"] = raw
            self._green_x = result["green_x"]
            result["green_source"] = source

        # ---- Cursor smoothing ----
        if result["has_cursor"] and result["cursor_x"] is not None:
            raw = result["cursor_x"]
            source = self._cursor_source

            if source == "detected":
                # Fresh detection → update EMA with dynamic alpha
                if self._cursor_x_smooth is None:
                    self._cursor_x_smooth = raw
                else:
                    diff = abs(raw - self._cursor_x_smooth)
                    if diff > self.CURSOR_JUMP_THRESHOLD:
                        alpha = self.CURSOR_ALPHA_FAST
                    else:
                        alpha = self.CURSOR_ALPHA_SLOW
                    self._cursor_x_smooth = (
                        alpha * raw + (1.0 - alpha) * self._cursor_x_smooth
                    )
                result["cursor_x"] = self._cursor_x_smooth
            elif source == "reused":
                # Reused position — don't update EMA
                if self._cursor_x_smooth is not None:
                    result["cursor_x"] = self._cursor_x_smooth
                else:
                    result["cursor_x"] = raw
            self._cursor_x = result["cursor_x"]
            result["cursor_source"] = source

    # ---- Template matching (enhanced) -------------------------------------

    def _match(self, frame_bgr, template, threshold=0.70, mask=None,
               edge_tpl=None, multi_scale=False):
        """Match template within frame. Returns (found, x_center, confidence).

        Enhancements:
          - mask: alpha-channel mask for transparent template regions
          - edge_tpl: if provided, use Canny edge matching instead of color
          - multi_scale: try 0.90–1.10 scales, return best match
          - CLAHE: applied to grayscale for contrast normalization (color mode)

        Uses subpixel refinement: fits a 1D parabola to the 3 correlation
        values around the peak to get subpixel precision.
        """
        fh, fw = frame_bgr.shape[:2]

        # ---- Edge mode: Canny matching (best for boundary templates) ----
        if edge_tpl is not None:
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            frame_edge = cv2.Canny(gray, 50, 150)
            return self._match_core(
                frame_edge, edge_tpl, threshold, mask=None, multi_scale=multi_scale,
                fw=fw, fh=fh
            )

        # ---- Color mode with optional CLAHE preprocessing ----
        # Convert to grayscale + CLAHE for robustness against brightness changes
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        gray_eq = self._clahe.apply(gray)
        frame_bgr_eq = cv2.cvtColor(gray_eq, cv2.COLOR_GRAY2BGR)

        # Also prepare CLAHE'd template
        tpl_gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
        tpl_eq = cv2.cvtColor(self._clahe.apply(tpl_gray), cv2.COLOR_GRAY2BGR)

        return self._match_core(
            frame_bgr_eq, tpl_eq, threshold, mask=mask, multi_scale=multi_scale,
            fw=fw, fh=fh
        )

    def _match_core(self, frame, template, threshold, mask, multi_scale, fw, fh):
        """Core matching engine: mask-aware + optional multi-scale + subpixel."""
        th, tw = template.shape[:2]
        if fh < th or fw < tw:
            return (False, None, 0.0)

        if multi_scale:
            return self._match_multi_scale(
                frame, template, threshold, mask, fw, fh
            )

        return self._match_single(frame, template, threshold, mask, fw, fh, tw)

    def _match_single(self, frame, template, threshold, mask, fw, fh, tw):
        """Single-scale match with mask support + subpixel refinement."""
        if mask is not None and mask.shape[:2] == template.shape[:2]:
            res = cv2.matchTemplate(
                frame, template, cv2.TM_CCOEFF_NORMED, mask=mask
            )
        else:
            res = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)

        # Guard: replace NaN/Inf in correlation surface
        res = np.nan_to_num(res, nan=-1.0, posinf=-1.0, neginf=-1.0)

        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < threshold or not np.isfinite(max_val):
            return (False, None, max_val)

        # Subpixel refinement: 1D parabola fit in x-direction
        mx, my = max_loc
        sub_x = float(mx)
        if 1 <= mx < fw - tw - 1:
            left_val = float(res[my, mx - 1])
            center_val = float(res[my, mx])
            right_val = float(res[my, mx + 1])

            if (np.isfinite(left_val) and np.isfinite(center_val)
                    and np.isfinite(right_val)):
                denominator = 2.0 * center_val - left_val - right_val
                if np.isfinite(denominator) and abs(denominator) > 1e-6:
                    delta = (left_val - right_val) / (2.0 * denominator)
                    if np.isfinite(delta) and abs(delta) <= 1.0:
                        sub_x = float(mx) + delta

        return (True, sub_x + tw / 2.0, max_val)

    def _match_multi_scale(self, frame, template, threshold, mask, fw, fh):
        """Multi-scale matching: try template at 0.90–1.10, return best."""
        best = (False, None, 0.0)
        th, tw = template.shape[:2]

        for s in self._match_scales:
            new_w = int(tw * s)
            new_h = int(th * s)
            if new_w < 3 or new_h < 3:
                continue
            if new_w > fw or new_h > fh:
                continue

            tpl_scaled = cv2.resize(template, (new_w, new_h))
            msk_scaled = None
            if mask is not None:
                msk_scaled = cv2.resize(mask, (new_w, new_h))

            found, x, conf = self._match_single(
                frame, tpl_scaled, threshold, msk_scaled, fw, fh, new_w
            )
            if found and conf > best[2]:
                best = (True, x, conf)

        return best

    def _detect_templates(self, bgr, result) -> None:
        """MaaNTE auto_fish.py template matching + color fusion for slider elements."""
        # Scale-aware constraints (bgr may or may not be at 481px baseline)
        _bgr_w = bgr.shape[1]
        _bar_scale = _bgr_w / 481.0

        # ---- Cursor detection (mask-aware) ----
        m_slider, x_slider, slider_conf = self._match(
            bgr, self._tpl_slider, self.SLIDER_THRESHOLD,
            mask=self._tpl_slider_mask
        )

        if m_slider:
            self._cursor_x = x_slider
            self._last_cursor_x = x_slider
            self._cursor_miss = 0
            self._cursor_source = "detected"
            self._last_cursor_raw = x_slider
            result["has_cursor"] = True
            result["cursor_x"] = x_slider
            result["cursor_px"] = 1
            result["cursor_conf"] = slider_conf
        else:
            # Template failed — try yellow color fallback before reusing.
            # Critical for night lighting, where the grayscale slider template
            # fails but the yellow cursor bar is still vivid.
            color_cx, color_ok = self._detect_yellow_cursor(bgr)
            if color_ok and color_cx is not None:
                self._cursor_x = color_cx
                self._last_cursor_x = color_cx
                self._cursor_miss = 0
                self._cursor_source = "detected"
                self._last_cursor_raw = color_cx
                result["has_cursor"] = True
                result["cursor_x"] = color_cx
                result["cursor_px"] = 1
                result["cursor_conf"] = self.CURSOR_COLOR_CONF
            else:
                self._cursor_miss += 1
                if self._cursor_miss < self.CURSOR_MISS_LIMIT and self._last_cursor_x is not None:
                    self._cursor_x = self._last_cursor_x
                    self._cursor_source = "reused"
                    result["has_cursor"] = True
                    result["cursor_x"] = self._cursor_x
                    result["cursor_conf"] = 0.0
                else:
                    self._cursor_x = None
                    self._cursor_source = ""

        # ---- Green bar detection (edge-match with mask for boundaries) ----
        # Edge matching is more stable for structural boundaries than color matching.
        # Falls back to CLAHE'd color matching if edge_tpl unavailable.
        m_left, x_left, left_conf = self._match(
            bgr, self._tpl_left, self.LEFT_RIGHT_THRESHOLD,
            mask=self._tpl_left_mask, edge_tpl=self._tpl_left_edge,
            multi_scale=True
        )
        m_right, x_right, right_conf = self._match(
            bgr, self._tpl_right, self.LEFT_RIGHT_THRESHOLD,
            mask=self._tpl_right_mask, edge_tpl=self._tpl_right_edge,
            multi_scale=True
        )

        template_green_x: float | None = None
        template_ok = False
        template_conf = 0.0

        if m_left and m_right:
            bar_left = min(x_left, x_right)
            bar_right = max(x_left, x_right)
            bar_width = bar_right - bar_left

            if (self.BAR_WIDTH_MIN * _bar_scale <= bar_width
                    <= self.BAR_WIDTH_MAX * _bar_scale):
                self._last_bar_width = (
                    (1.0 - self.BAR_WIDTH_EMA_ALPHA) * self._last_bar_width
                    + self.BAR_WIDTH_EMA_ALPHA * bar_width
                )
                template_green_x = (bar_left + bar_right) / 2.0
                template_conf = (left_conf + right_conf) / 2.0
                template_ok = True
                result["green_w"] = int(bar_width)  # from template
                self._last_target = template_green_x
                self._green_miss = 0
                self._frames_since_full_bar = 0
        elif m_left and not m_right:
            self._frames_since_full_bar += 1
            template_conf = left_conf
            if self._frames_since_full_bar <= self.BAR_FULL_VALID_FRAMES:
                template_green_x = x_left + self._last_bar_width / 2.0
                self._last_target = template_green_x
                self._green_miss = 0
                template_ok = True
        elif not m_left and m_right:
            self._frames_since_full_bar += 1
            template_conf = right_conf
            if self._frames_since_full_bar <= self.BAR_FULL_VALID_FRAMES:
                template_green_x = x_right - self._last_bar_width / 2.0
                self._last_target = template_green_x
                self._green_miss = 0
                template_ok = True
        elif self._last_target > 0:
            self._frames_since_full_bar += 1
            self._green_miss += 1
            if self._green_miss < self.GREEN_MISS_LIMIT:
                template_green_x = self._last_target
                template_ok = True
                template_conf = 0.0  # reused — zero confidence

        # ---- Green bar center: teal COLOR is PRIMARY ----
        # The valid_region_left/right edge templates match spurious vertical
        # edges in high-detail backgrounds (forest foliage, buildings) and
        # return high-confidence-but-wrong positions (measured: left/right caps
        # land 200-500px off the real bar, conf 0.7-0.86). Saturated-teal color
        # is far more reliable, so it leads. Templates only fill gaps when color
        # is lost AND they stay near the last known target.
        color_x, color_px, color_ok, color_w = self._detect_green_color(bgr)
        result["green_px"] = max(result.get("green_px", 0), color_px)

        if color_ok and color_x is not None:
            # Primary path — trust teal color directly.
            if self.BAR_WIDTH_MIN * _bar_scale <= color_w <= self.BAR_WIDTH_MAX * _bar_scale:
                self._last_bar_width = (
                    (1.0 - self.BAR_WIDTH_EMA_ALPHA) * self._last_bar_width
                    + self.BAR_WIDTH_EMA_ALPHA * color_w
                )
            self._green_x = color_x
            self._green_source = "color"
            self._last_target = color_x
            self._green_miss = 0
            self._frames_since_full_bar = 0
            result["has_green"] = True
            result["green_x"] = color_x
            result["green_w"] = color_w or int(self._last_bar_width)
            self._last_green_raw = color_x
        elif (template_ok and template_green_x is not None
              and (self._last_target <= 0
                   or abs(template_green_x - self._last_target) <= self.GREEN_TPL_MAX_JUMP)):
            # Color lost — accept template ONLY if it agrees with the last
            # target (rejects forest false-matches that teleport across the ROI).
            self._green_x = template_green_x
            self._green_source = "detected" if template_conf > 0 else "reused"
            self._last_target = template_green_x
            result["has_green"] = True
            result["green_x"] = template_green_x
            result["green_w"] = result.get("green_w") or int(self._last_bar_width)
            if template_conf > 0:
                self._last_green_raw = template_green_x
        elif self._last_target > 0 and self._green_miss < self.GREEN_MISS_LIMIT:
            # Nothing reliable this frame — briefly hold the last target so a
            # one-frame color dropout doesn't release control.
            self._green_miss += 1
            self._green_x = self._last_target
            self._green_source = "reused"
            result["has_green"] = True
            result["green_x"] = self._last_target
            result["green_w"] = result.get("green_w") or int(self._last_bar_width)
        else:
            self._green_x = None
            self._green_source = ""

    # ---- Color fusion helper -----------------------------------------------

    def _detect_yellow_cursor(self, bgr) -> tuple:
        """HSV yellow cursor (vertical bar) detection — template fallback.

        The cursor is a bright yellow vertical bar that stays vivid under
        both day and night lighting, unlike the grayscale slider template
        which fails when the night background darkens.

        Returns (x_center: float|None, valid: bool).
        """
        h, w = bgr.shape[:2]
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        ymask = cv2.inRange(
            hsv,
            np.array([18, 80, 120], dtype=np.uint8),
            np.array([38, 255, 255], dtype=np.uint8),
        )
        if cv2.countNonZero(ymask) < 5:
            return (None, False)

        contours, _ = cv2.findContours(
            ymask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            return (None, False)

        # Cursor is a narrow, tall vertical bar spanning most of the track
        # height (template is 24px tall on a 48px ROI ≈ 50%). Stray yellow UI
        # clutter near the screen edges (e.g. a green/lime button with a yellow
        # glyph) forms SHORT slivers (h≈10-17px) — require ≥45% height to reject
        # them while keeping the real cursor (h≈24-26px).
        min_cursor_h = max(4, int(h * 0.45))
        max_cursor_w = max(6, int(w * 0.05))
        best = None
        best_score = -1.0
        for cnt in contours:
            rx, ry, rw, rh = cv2.boundingRect(cnt)
            if rh < min_cursor_h:            # must be tall (full track height)
                continue
            if rw < 3 or rw > max_cursor_w:  # narrow vertical bar, not a dot
                continue
            score = rh * cv2.contourArea(cnt)
            if score > best_score:
                best_score = score
                best = (rx, ry, rw, rh)

        if best is None:
            return (None, False)

        rx, ry, rw, rh = best
        return (float(rx + rw / 2.0), True)

    def _detect_green_color(self, bgr) -> tuple:
        """Lightweight HSV green bar center detection for template fusion.

        Returns (x_center: float|None, green_px: int, valid: bool, width: int).
        """
        h, w = bgr.shape[:2]
        scale = w / 481.0
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

        # Saturated-teal range — rejects desaturated forest/grass green.
        # See GREEN_HSV_LOW/HIGH for the measured rationale.
        gmask = cv2.inRange(
            hsv,
            np.array(self.GREEN_HSV_LOW, dtype=np.uint8),
            np.array(self.GREEN_HSV_HIGH, dtype=np.uint8),
        )
        green_px = int(cv2.countNonZero(gmask))
        if green_px < 5:
            return (None, green_px, False, 0)

        # Green-background guard: if the saturated-green mask floods the ROI,
        # the whole scene is green (forest) — color detection is unreliable.
        if green_px > self.GREEN_BG_FLOOD_RATIO * (h * w):
            return (None, green_px, False, 0)

        # Morphological close: small kernel to fill minor gaps WITHOUT
        # merging the green bar with background. Critical: cap kernel height
        # at 15% of ROI height (was 60% — merged entire ROI).
        kw = max(2, int(w * 0.012))
        kh = max(1, min(int(h * 0.15), 4))  # hard cap at 4px
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kw, kh))
        closed = cv2.morphologyEx(gmask, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(
            closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            return (None, green_px, False, 0)

        # Width constraints (scaled to ROI)
        min_w = max(3, int(20 * scale))
        max_w = int(180 * scale)
        min_h = max(2, int(4 * scale))
        max_h = int(35 * scale)

        # Filter contours: shape + size, take best score (NOT just largest)
        best = None
        best_score = -1.0
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < max(10, 50 * scale * scale):
                continue
            rx, ry, rw, rh = cv2.boundingRect(cnt)

            # Size filter
            if rw < min_w or rw > max_w:
                continue
            if rh < min_h or rh > max_h:
                continue

            # Aspect filter: green bar is horizontal
            aspect = rw / max(rh, 1)
            if aspect < 2.0:
                continue

            # Reject if width > 50% of ROI (safety: entire background detected)
            if rw > w * 0.5:
                continue

            # Score: prefer area × aspect (up to 6x), center-weighted
            center_y = ry + rh / 2.0
            y_score = 1.0 - abs(center_y - h / 2.0) / (h / 2.0 + 1)
            score = area * min(aspect, 6.0) * (0.5 + 0.5 * y_score)

            if score > best_score:
                best_score = score
                best = (rx, ry, rw, rh)

        if best is None:
            return (None, green_px, False, 0)

        rx, ry, rw, rh = best
        # Final safety: reject implausibly wide results
        if rw > w * 0.5 or rw > max_w:
            return (None, green_px, False, 0)

        return (float(rx + rw / 2.0), green_px, True, rw)

    # ---- Color fallback (when templates unavailable) ----------------------

    def _detect_color(self, bgr, result) -> None:
        """HSV/BGR color detection fallback."""
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        h, w = bgr.shape[:2]

        # Green bar: saturated-teal range (same rationale as _detect_green_color
        # — reject desaturated forest/grass green).
        gmask = cv2.inRange(
            hsv,
            np.array(self.GREEN_HSV_LOW, dtype=np.uint8),
            np.array(self.GREEN_HSV_HIGH, dtype=np.uint8),
        )
        self._green_px = int(cv2.countNonZero(gmask))
        if self._green_px >= 5 and self._green_px <= self.GREEN_BG_FLOOD_RATIO * (h * w):
            kernel = cv2.getStructuringElement(
                cv2.MORPH_RECT, (max(2, int(w * 0.015)), max(2, int(h * 0.6)))
            )
            closed = cv2.morphologyEx(gmask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(
                closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            if contours:
                largest = max(contours, key=cv2.contourArea)
                if cv2.contourArea(largest) >= 3:
                    rx, ry, rw, rh = cv2.boundingRect(largest)
                    self._green_x = float(rx + rw / 2.0)
                    result["has_green"] = True
                    result["green_x"] = self._green_x
                    result["green_px"] = self._green_px
        else:
            self._green_x = None

        # Cursor: template first, then HSV blue, then white
        found = False
        if self._tpl_slider is not None:
            m, cx, _ = self._match(bgr, self._tpl_slider, self.SLIDER_THRESHOLD,
                                        mask=self._tpl_slider_mask)
            if m:
                self._cursor_x = cx
                self._last_cursor_x = cx
                self._cursor_miss = 0
                found = True

        if not found:
            cm = cv2.inRange(
                hsv,
                np.array([90, 30, 80], dtype=np.uint8),
                np.array([135, 255, 255], dtype=np.uint8),
            )
            self._cursor_px = int(cv2.countNonZero(cm))
            if self._cursor_px >= 5:
                cy, cx = np.where(cm > 0)
                self._cursor_x = float(np.mean(cx))
                self._last_cursor_x = self._cursor_x
                self._cursor_miss = 0
                found = True

        if not found:
            cm = cv2.inRange(
                hsv,
                np.array([0, 0, 160], dtype=np.uint8),
                np.array([180, 40, 255], dtype=np.uint8),
            )
            wp = int(cv2.countNonZero(cm))
            if wp >= 5:
                wy, wx = np.where(cm > 0)
                self._cursor_x = float(np.mean(wx))
                self._last_cursor_x = self._cursor_x
                self._cursor_miss = 0
                self._cursor_px = wp
                found = True

        if not found:
            self._cursor_miss += 1
            if self._cursor_miss < self.CURSOR_MISS_LIMIT and self._last_cursor_x is not None:
                self._cursor_x = self._last_cursor_x
                found = True
            else:
                self._cursor_x = None

        result["has_cursor"] = found
        if self._cursor_x is not None:
            result["cursor_x"] = self._cursor_x
            result["cursor_px"] = max(result.get("cursor_px", 0), self._cursor_px)

    # ---- Debug visualization -----------------------------------------------

    def draw_debug(self, frame_bgra, result, dead_zone=0,
                   enter_zone=0, exit_zone=0, current_key="") -> np.ndarray:
        """Draw detection debug overlay on the ROI frame.

        Returns a BGR frame with overlays that can be shown/saved.
        Green line = green bar center, Blue line = cursor position.
        """
        if frame_bgra is None or frame_bgra.size == 0:
            return frame_bgra

        debug = cv2.cvtColor(frame_bgra, cv2.COLOR_BGRA2BGR).copy()
        h, w = debug.shape[:2]

        green_x = result.get("green_x")
        cursor_x = result.get("cursor_x")
        offset = result.get("offset")

        # Draw green bar center (green line)
        if green_x is not None:
            gx = int(green_x)
            cv2.line(debug, (gx, 0), (gx, h - 1), (0, 255, 0), 2)

        # Draw cursor position (blue line)
        if cursor_x is not None:
            cx = int(cursor_x)
            cv2.line(debug, (cx, 0), (cx, h - 1), (255, 0, 0), 2)

        # Dead zones around green bar (dashed style: short horizontal ticks)
        if green_x is not None and dead_zone > 0:
            dz = dead_zone
            gx = int(green_x)
            for zx, color in [(gx - dz, (0, 200, 200)), (gx + dz, (0, 200, 200))]:
                if 0 <= zx < w:
                    cv2.line(debug, (zx, 0), (zx, 5), color, 1)
                    cv2.line(debug, (zx, h - 5), (zx, h - 1), color, 1)

        # Enter/exit zone markers
        if green_x is not None:
            gx = int(green_x)
            if enter_zone > 0:
                for zx in [gx - enter_zone, gx + enter_zone]:
                    if 0 <= zx < w:
                        cv2.line(debug, (zx, h // 2 - 4), (zx, h // 2 + 4),
                                 (0, 140, 255), 1)
            if exit_zone > 0:
                for zx in [gx - exit_zone, gx + exit_zone]:
                    if 0 <= zx < w:
                        cv2.line(debug, (zx, h // 2 - 2), (zx, h // 2 + 2),
                                 (255, 140, 0), 1)

        # Info text
        y0 = 12
        dy = 14
        font = cv2.FONT_HERSHEY_SIMPLEX
        texts = []
        if offset is not None:
            texts.append(f"offset={offset:+.1f}")
        texts.append(f"green={green_x:.1f}" if green_x else "green=None")
        texts.append(f"cursor={cursor_x:.1f}" if cursor_x else "cursor=None")
        texts.append(f"src: g={self._green_source} c={self._cursor_source}")
        if current_key:
            texts.append(f"key={current_key}")
        texts.append(f"dz={dead_zone} enter={enter_zone} exit={exit_zone}")

        for text in texts:
            cv2.putText(debug, text, (4, y0), font, 0.35, (255, 255, 255), 1,
                        cv2.LINE_AA)
            y0 += dy

        return debug

    # ---- Properties -------------------------------------------------------

    @property
    def green_x(self) -> float | None:
        return self._green_x

    @property
    def cursor_x(self) -> float | None:
        return self._cursor_x

    @property
    def green_px(self) -> int:
        return self._green_px

    @property
    def cursor_px(self) -> int:
        return self._cursor_px

    @property
    def cursor_miss(self) -> int:
        return self._cursor_miss

    @property
    def game_active(self) -> bool:
        return self._green_x is not None or self._cursor_x is not None
