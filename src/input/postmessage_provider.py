"""Input provider using Win32 PostMessage to send input directly to
the game window. This bypasses the global input queue and is often
effective when SendInput / DirectInput are blocked by anti-cheat.

Key techniques (from MaaNTE/MaaFramework):
  1. WM_ACTIVATE + WA_CLICKACTIVE trick before key events — fools the
     game into thinking the window was legitimately activated by mouse.
  2. Non-standard lparam: repeat_count=1 for keydown events — avoids
     the "too clean" (repeat_count=0) filter some anti-cheat systems use.
  3. MapVirtualKeyW for real OEM scan codes (not hardcoded).
  4. PostMessageW directly to the game window HWND, bypassing
     SendInput's LLMHF_INJECTED flag.

Uses FindWindow to locate the game window, then sends
WM_LBUTTONDOWN/UP, WM_KEYDOWN/UP, and WM_MOUSEMOVE directly.
"""
import ctypes
import time
from ctypes import wintypes
from typing import Optional

from src.input.input_provider import InputProvider
from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager


logger = LogManager().get_logger(__name__)
config = ConfigManager()

# ---- Win32 constants --------------------------------------------------------

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEMOVE = 0x0200
WM_MOUSEWHEEL = 0x020A
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_ACTIVATE = 0x0006
WM_KILLFOCUS = 0x0008

MK_LBUTTON = 0x0001
WA_CLICKACTIVE = 2

# Virtual key codes for common keys (fallback when MapVirtualKey is unavailable)
VK_CODES: dict[str, int] = {
    "w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "f": 0x46, "e": 0x45, "q": 0x51, "r": 0x52,
    "l": 0x4C,
    "space": 0x20, "enter": 0x0D, "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B,
    "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
}


def _make_key_lparam(scan_code: int, is_down: bool) -> int:
    """Build keyboard LPARAM with real hardware scan code.

    Windows WM_KEYDOWN/WM_KEYUP lparam format:
      Bits 0-15:  repeat count
      Bits 16-23: OEM scan code
      Bit 24:     extended key flag
      Bits 25-28: reserved
      Bit 29:     context code (1 if Alt pressed)
      Bit 30:     previous key state (1 if was already down)
      Bit 31:     transition state (0 = press, 1 = release)

    We set repeat_count=1 for keydown (non-standard) to bypass
    anti-cheat filters that flag repeat_count=0 as "suspiciously clean"
    injected input.  This is the MaaNTE approach.
    """
    # repeat_count = 1, scan_code in bits 16-23
    lparam = 1 | (scan_code << 16)
    if not is_down:
        # previous key state = 1 (was down), transition = 1 (release)
        lparam |= 0xC0000000
    return lparam


def _make_mouse_lparam(x: int, y: int) -> int:
    """Pack client-area x, y into an LPARAM for mouse messages."""
    return (y << 16) | (x & 0xFFFF)


class PostMessageProvider(InputProvider):
    """Input simulation via PostMessage to the game window.

    Instead of injecting input into the global queue (which many games
    block by checking LLMHF_INJECTED), this sends window messages
    directly to the game's HWND — just like MaaFramework's background
    "SendMessageWithWindowPos" controller mode.
    """

    def __init__(self) -> None:
        self._user32 = None
        self._hwnd: Optional[int] = None
        self._window_title: str = ""

    # -- Provider interface ---------------------------------------------------

    def name(self) -> str:
        return "PostMessage (Direct Window)"

    def is_available(self) -> bool:
        """Find the game window by UnrealWindow class + title regex.

        Uses the exact same matching as MaaNTE's interface.json:
          class_regex: "UnrealWindow"
          window_regex: "^\\s*(异环|NTE)\\s*$"

        This is more reliable than title-only matching because it
        targets the actual game render window, not launcher/overlay windows.
        """
        import re

        if self._user32 is not None and self._hwnd is not None:
            # Already found — verify window still exists
            if self._user32.IsWindow(self._hwnd):
                return True
            self._hwnd = None

        try:
            self._user32 = ctypes.windll.user32
        except Exception as e:
            logger.debug(f"PostMessage: cannot load user32.dll: {e}")
            return False

        # MaaNTE-compatible patterns: UnrealWindow class + title
        title_regex = re.compile(r"^\s*(异环|NTE)\s*$")
        found_hwnd = ctypes.c_void_p(0)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_callback(hwnd, _lparam):
            if not self._user32.IsWindowVisible(hwnd):
                return True

            # Check window class first (must be UnrealWindow)
            class_buf = ctypes.create_unicode_buffer(256)
            self._user32.GetClassNameW(hwnd, class_buf, 256)
            if class_buf.value != "UnrealWindow":
                return True

            # Check title regex
            length = self._user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            self._user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value and title_regex.match(buf.value):
                nonlocal found_hwnd
                found_hwnd.value = hwnd
                return False  # stop enum
            return True

        self._user32.EnumWindows(enum_callback, 0)

        if found_hwnd.value:
            self._hwnd = found_hwnd.value
            length = self._user32.GetWindowTextLengthW(self._hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            self._user32.GetWindowTextW(self._hwnd, buf, length + 1)
            class_buf = ctypes.create_unicode_buffer(256)
            self._user32.GetClassNameW(self._hwnd, class_buf, 256)
            self._window_title = buf.value or ""
            logger.info(
                f"PostMessage: found UnrealWindow '{self._window_title}' "
                f"(class={class_buf.value}, HWND=0x{self._hwnd:08X})"
            )
            return True
        else:
            logger.debug("PostMessage: no UnrealWindow with matching title found")
            self._hwnd = None
            return False

    # -- Window helpers -------------------------------------------------------

    def _activate_window(self) -> None:
        """Send WM_ACTIVATE + WA_CLICKACTIVE to trick the game into
        thinking the window was activated by a real mouse click.

        This is the key MaaNTE technique — some games ignore keyboard
        input unless the window was "properly" activated.
        """
        if self._hwnd is None or self._user32 is None:
            return
        try:
            # MaaNTE technique: send mouse-click activation signal
            self._user32.SendMessageW(
                self._hwnd, WM_ACTIVATE, WA_CLICKACTIVE, 0
            )
        except Exception:
            pass  # best-effort, don't fail on this

    def _screen_to_client(self, screen_x: int, screen_y: int) -> tuple[int, int]:
        """Convert screen coordinates to client coordinates."""
        if self._hwnd is None or self._user32 is None:
            return (screen_x, screen_y)
        try:
            pt = wintypes.POINT(screen_x, screen_y)
            self._user32.ScreenToClient(self._hwnd, ctypes.byref(pt))
            return (pt.x, pt.y)
        except Exception:
            return (screen_x, screen_y)

    def _get_scan_code(self, vk: int) -> int:
        """Get the real OEM scan code for a virtual key via MapVirtualKeyW."""
        if self._user32 is None:
            return 0
        try:
            return self._user32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC = 0
        except Exception:
            return 0

    # -- Mouse ----------------------------------------------------------------

    def click(self, x: Optional[int] = None, y: Optional[int] = None,
              button: str = "left") -> bool:
        try:
            if self._hwnd is None or self._user32 is None:
                return False

            self._activate_window()

            if x is not None and y is not None:
                cx, cy = self._screen_to_client(x, y)
            else:
                cx = cy = 0

            if button == "left":
                down_msg = WM_LBUTTONDOWN
                up_msg = WM_LBUTTONUP
                wparam_down = MK_LBUTTON
            else:
                down_msg = WM_RBUTTONDOWN
                up_msg = WM_RBUTTONUP
                wparam_down = MK_LBUTTON  # Windows convention for right click

            lparam = _make_mouse_lparam(cx, cy)

            self._user32.PostMessageW(self._hwnd, down_msg, wparam_down, lparam)
            time.sleep(0.025)
            self._user32.PostMessageW(self._hwnd, up_msg, 0, lparam)
            return True
        except Exception as e:
            logger.error(f"PostMessage click failed: {e}")
            return False

    def move_to(self, x: int, y: int) -> bool:
        try:
            if self._hwnd is None or self._user32 is None:
                return False
            cx, cy = self._screen_to_client(x, y)
            self._user32.PostMessageW(
                self._hwnd, WM_MOUSEMOVE, 0, _make_mouse_lparam(cx, cy)
            )
            return True
        except Exception as e:
            logger.error(f"PostMessage move_to failed: {e}")
            return False

    # -- Keyboard -------------------------------------------------------------

    def press_key(self, key: str) -> bool:
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None or self._hwnd is None or self._user32 is None:
                if vk is None:
                    logger.warning(f"PostMessage: unknown key '{key}'")
                return False

            self._activate_window()
            scan = self._get_scan_code(vk)

            keydown_lparam = _make_key_lparam(scan, is_down=True)
            keyup_lparam = _make_key_lparam(scan, is_down=False)

            self._user32.PostMessageW(self._hwnd, WM_KEYDOWN, vk, keydown_lparam)
            time.sleep(0.025)
            self._user32.PostMessageW(self._hwnd, WM_KEYUP, vk, keyup_lparam)
            return True
        except Exception as e:
            logger.error(f"PostMessage press_key('{key}') failed: {e}")
            return False

    def key_down(self, key: str) -> bool:
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None or self._hwnd is None or self._user32 is None:
                if vk is None:
                    logger.warning(f"PostMessage: unknown key '{key}'")
                return False

            self._activate_window()
            scan = self._get_scan_code(vk)
            keydown_lparam = _make_key_lparam(scan, is_down=True)

            self._user32.PostMessageW(self._hwnd, WM_KEYDOWN, vk, keydown_lparam)
            return True
        except Exception as e:
            logger.error(f"PostMessage key_down('{key}') failed: {e}")
            return False

    def key_up(self, key: str) -> bool:
        try:
            vk = VK_CODES.get(key.lower())
            if vk is None or self._hwnd is None or self._user32 is None:
                return False

            scan = self._get_scan_code(vk)
            keyup_lparam = _make_key_lparam(scan, is_down=False)

            self._user32.PostMessageW(self._hwnd, WM_KEYUP, vk, keyup_lparam)
            return True
        except Exception as e:
            logger.error(f"PostMessage key_up('{key}') failed: {e}")
            return False
