"""Cross-platform path resolution for both source and frozen (PyInstaller) runs.

When running from source, paths are resolved relative to the project root
(the directory containing main.py). When frozen (packaged as .exe), paths
are resolved against sys._MEIPASS first (bundled data), with the executable's
directory as fallback for user-overridable files like config.
"""
import os
import sys


def get_project_root() -> str:
    """Return the absolute path to the project root directory.

    - Source run: 2 levels up from this file (src/utils/paths.py → project root)
    - Frozen run (onefile): sys._MEIPASS temp extraction directory
    - Frozen run (onedir): _internal/ directory alongside the .exe
    """
    if getattr(sys, "frozen", False):
        # PyInstaller onefile: _MEIPASS is the temp extraction directory
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return meipass
        # PyInstaller onedir: data is in _internal/ alongside the exe
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        internal = os.path.join(exe_dir, "_internal")
        if os.path.isdir(internal):
            return internal
        return exe_dir
    else:
        # Source run: paths.py is at src/utils/paths.py, project root is 2 levels up
        return os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "..")
        )


def get_config_path(filename: str = "settings.json") -> str:
    """Return the absolute path to a config file.

    When frozen, checks the exe directory first so users can edit config
    without rebuilding. Falls back to bundled data inside the package.
    """
    if getattr(sys, "frozen", False):
        # User-overridable copy alongside the .exe takes priority
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        exe_path = os.path.join(exe_dir, "config", filename)
        if os.path.isfile(exe_path):
            return exe_path
    return os.path.join(get_project_root(), "config", filename)


def get_template_dir() -> str:
    """Return the absolute path to the template images directory.

    When frozen, checks the exe directory first for user-customized templates.
    Falls back to bundled data.
    """
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        exe_path = os.path.join(exe_dir, "config", "templates")
        if os.path.isdir(exe_path):
            return exe_path
    return os.path.join(get_project_root(), "config", "templates")


def get_template_path(name: str) -> str:
    """Return the absolute path to a specific template image."""
    return os.path.join(get_template_dir(), name)


def get_log_dir() -> str:
    """Return the absolute path to the logs directory.

    When frozen, writes logs alongside the .exe (not in temp directory).
    """
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "logs")
    return os.path.join(get_project_root(), "logs")


def get_screenshot_dir() -> str:
    """Return the absolute path to the debug screenshots directory.

    When frozen, saves screenshots alongside the .exe.
    """
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "debug_screenshots")
    return os.path.join(get_project_root(), "debug_screenshots")


# Cache the project root at import time
_PROJECT_ROOT: str = get_project_root()
