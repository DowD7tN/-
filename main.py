#!/usr/bin/env python3
"""Auto-Fishing Bot for 异环 (PC Game).

Entry point for the auto-fishing bot. Supports both GUI mode (default)
and headless mode (--headless).

Usage:
    python main.py                        # Launch GUI mode
    python main.py --headless             # Run without GUI (terminal only)
    python main.py --config path/to/config.json  # Use custom config path

Configuration:
    Edit config/settings.json to set ROIs, key mappings, and timing
    parameters. Use the GUI's ROI Config tab for visual configuration.

Quick Start:
    1. Install dependencies: pip install -r requirements.txt
    2. Run: python main.py
    3. Go to "ROI Config" tab → Capture Screen → Draw rectangles
    4. Go to "Templates" tab → Select key → Test Match (captures template)
    5. Press Start on the Control tab
"""
import argparse
import os
import sys


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Auto-Fishing Bot for 异环",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py                          # GUI mode
  python main.py --headless               # Headless mode
  python main.py --config my_config.json  # Custom config
        """,
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run without GUI (terminal-only mode)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to custom settings.json (default: config/settings.json)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default=None,
        help="Override log level from config",
    )
    return parser.parse_args()


def _ensure_admin():
    """If not running as Administrator, re-launch with elevated privileges."""
    if sys.platform != "win32":
        return
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():
        return  # Already admin

    # Re-launch as admin
    import ctypes.wintypes
    script = os.path.abspath(sys.argv[0])
    params = " ".join(sys.argv[1:])
    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, f'"{script}" {params}', None, 1
    )
    sys.exit(0)


def _get_project_root() -> str:
    """Return the project root directory (works both source and frozen)."""
    if getattr(sys, "frozen", False):
        # PyInstaller onefile: _MEIPASS is the temp extraction directory
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return meipass
        # PyInstaller onedir: data is in _internal/ alongside the .exe
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        internal = os.path.join(exe_dir, "_internal")
        if os.path.isdir(internal):
            return internal
        return exe_dir
    else:
        # Source run: main.py is in the project root
        return os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    """Main entry point."""
    _ensure_admin()

    args = parse_args()

    # Determine project root and config path
    project_root = _get_project_root()
    os.chdir(project_root)

    if args.config:
        config_path = os.path.abspath(args.config)
    else:
        config_path = os.path.join(project_root, "config", "settings.json")

    if not os.path.isfile(config_path):
        print(f"ERROR: Config file not found: {config_path}")
        print("Please create config/settings.json or specify a custom path with --config")
        sys.exit(1)

    # Initialize logging early
    from src.utils.config_manager import ConfigManager
    from src.utils.logger import LogManager

    config = ConfigManager()
    if not config.load(config_path):
        print("WARNING: Failed to load config, using defaults")

    log_manager = LogManager()
    log_dir = config.get("debug.log_dir", "./logs")
    log_level = args.log_level or config.get("debug.log_level", "INFO")
    log_to_file = config.get("debug.log_to_file", True)

    log_manager.setup(
        log_dir=log_dir,
        log_level=log_level,
        log_to_file=log_to_file,
    )

    logger = log_manager.get_logger(__name__)
    logger.info("=" * 60)
    logger.info("Auto-Fishing Bot for 异环")
    logger.info(f"Config: {config_path}")
    logger.info(f"Mode: {'Headless' if args.headless else 'GUI'}")
    logger.info("=" * 60)

    # Launch the app
    from src.gui.app import FishingBotApp

    app = FishingBotApp(config_path=config_path, headless=args.headless)
    app.run()


if __name__ == "__main__":
    main()
