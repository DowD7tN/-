"""Game window focus utility.

Finds the game window by title keyword and brings it to the foreground.

Key technique: Before calling SetForegroundWindow, we simulate an Alt key
press via SendInput. This gives our process foreground activation rights
because Windows allows a process that generated recent input to set the
foreground window. (Without this, SetForegroundWindow silently fails.)
"""
import ctypes
import time
from ctypes import wintypes

from src.utils.config_manager import ConfigManager
from src.utils.logger import LogManager

logger = LogManager().get_logger(__name__)
config = ConfigManager()

_user32 = None
_game_hwnd = None

# Win32 constants
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", wintypes.LPARAM),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


def _init_user32():
    global _user32
    if _user32 is None:
        _user32 = ctypes.windll.user32


def _send_alt_key() -> None:
    """Simulate a quick Alt key press/release via SendInput.

    This is the critical trick: it makes Windows think our process
    generated recent keyboard input, granting us the right to call
    SetForegroundWindow successfully.
    """
    _init_user32()
    scan_alt = _user32.MapVirtualKeyW(0x12, 0)  # VK_MENU = 0x12, MAPVK_VK_TO_VSC = 0

    inputs = (_INPUT * 2)()
    # Alt key down (SCANCODE only, no regular VK processing)
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].union.ki.wVk = 0x12
    inputs[0].union.ki.wScan = scan_alt
    inputs[0].union.ki.dwFlags = KEYEVENTF_SCANCODE
    inputs[0].union.ki.time = 0
    inputs[0].union.ki.dwExtraInfo = 0x4D41414E

    # Alt key up
    inputs[1].type = INPUT_KEYBOARD
    inputs[1].union.ki.wVk = 0x12
    inputs[1].union.ki.wScan = scan_alt
    inputs[1].union.ki.dwFlags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP
    inputs[1].union.ki.time = 0
    inputs[1].union.ki.dwExtraInfo = 0x4D41414E

    _user32.SendInput(2, ctypes.byref(inputs), ctypes.sizeof(_INPUT))


def _force_foreground(hwnd: int) -> bool:
    """Bring a window to foreground aggressively.

    1. Simulate Alt key via SendInput (grants foreground activation rights)
    2. Restore window if minimized
    3. SetForegroundWindow (now allowed because we "generated input")
    4. SwitchToThisWindow as fallback (undocumented but reliable)
    """
    if hwnd is None or _user32 is None:
        return False

    try:
        fg_hwnd = _user32.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return True  # Already foreground

        # Step 1: Gain foreground activation rights by simulating Alt key
        _send_alt_key()
        time.sleep(0.03)

        # Step 2: Restore window if minimized
        SW_RESTORE = 9
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)

        # Step 3: Bring to foreground
        _user32.BringWindowToTop(hwnd)
        result = _user32.SetForegroundWindow(hwnd)

        if result == 0:
            # Step 4: Fallback - use undocumented SwitchToThisWindow
            # (BOOL SwitchToThisWindow(HWND, BOOL fAltTab))
            logger.debug(
                f"SetForegroundWindow failed (0x{hwnd:08X}), trying SwitchToThisWindow"
            )
            _user32.SwitchToThisWindow(hwnd, True)

        time.sleep(0.08)

        fg_after = _user32.GetForegroundWindow()
        success = fg_after == hwnd
        if not success:
            logger.debug(
                f"Focus failed: wanted 0x{hwnd:08X}, got 0x{fg_after:08X}"
            )
        return success

    except Exception as e:
        logger.debug(f"_force_foreground error: {e}")
        return False


def find_game_window() -> int | None:
    """Find the game window handle by title keyword."""
    global _game_hwnd, _user32
    _init_user32()

    title_keyword = config.get("game_window.title_keyword", "异环")
    found_hwnd = ctypes.c_void_p(0)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_callback(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        length = _user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        if title_keyword in (buf.value or ""):
            nonlocal found_hwnd
            found_hwnd.value = hwnd
            return False
        return True

    _user32.EnumWindows(enum_callback, 0)
    _game_hwnd = found_hwnd.value if found_hwnd.value else None

    if _game_hwnd:
        logger.debug(f"Game window found: 0x{_game_hwnd:08X}")
    else:
        logger.debug(f"No window with '{title_keyword}' found")

    return _game_hwnd


def focus_game_window() -> bool:
    """Bring the game window to the foreground.

    Sends a simulated Alt key first to gain foreground activation rights,
    then switches focus to the game. Must be called BEFORE each keyboard
    input to ensure keys go to the game, not the bot GUI.

    Returns:
        True if the game window now has focus.
    """
    global _game_hwnd, _user32
    _init_user32()

    if _game_hwnd is None:
        find_game_window()

    if _game_hwnd is None:
        return False

    return _force_foreground(_game_hwnd)


def is_game_focused() -> bool:
    """Check if the game window currently has focus."""
    global _game_hwnd, _user32
    _init_user32()

    if _game_hwnd is None:
        return False

    try:
        fg = _user32.GetForegroundWindow()
        return fg == _game_hwnd
    except Exception:
        return False
