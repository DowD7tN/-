# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for 异环 Auto-Fishing Bot.

Build command:
    pip install pyinstaller
    pyinstaller fishing_bot.spec

Output will be in ./dist/异环自动钓鱼助手/
The config/ folder and templates are copied alongside the exe for user editing.
"""
import os
import sys
from pathlib import Path

# Project root is where this spec file lives
PROJECT_ROOT = os.path.abspath(SPECPATH)

# Collect template .png files
templates_dir = os.path.join(PROJECT_ROOT, "config", "templates")
template_datas = []
if os.path.isdir(templates_dir):
    for f in os.listdir(templates_dir):
        if f.endswith(".png"):
            src = os.path.join(templates_dir, f)
            # Bundle to config/templates/ inside the package
            template_datas.append((src, os.path.join("config", "templates")))

block_cipher = None

a = Analysis(
    [os.path.join(PROJECT_ROOT, "main.py")],
    pathex=[PROJECT_ROOT],
    binaries=[],
    datas=[
        # Config file
        (os.path.join(PROJECT_ROOT, "config", "settings.json"),
         os.path.join("config")),
        # Arduino config (if present)
        (os.path.join(PROJECT_ROOT, "config", "arduino"),
         os.path.join("config", "arduino")),
    ] + template_datas,
    hiddenimports=[
        # OpenCV
        "cv2",
        "cv2.data",
        "cv2.ml",
        "cv2.dnn",
        # numpy
        "numpy",
        "numpy.core._methods",
        "numpy.lib.format",
        # PIL / Pillow
        "PIL",
        "PIL.Image",
        "PIL.ImageTk",
        "PIL.ImageDraw",
        "PIL.ImageFilter",
        # Screen capture
        "mss",
        "mss.windows",
        # Input
        "pydirectinput",
        # Serial (optional, for Arduino)
        "serial",
        "serial.tools",
        "serial.tools.list_ports",
        # tkinter (GUI)
        "tkinter",
        "tkinter.ttk",
        "tkinter.messagebox",
        # Project modules (ensure all are collected)
        "src",
        "src.core",
        "src.detection",
        "src.gui",
        "src.input",
        "src.utils",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Exclude heavy/unused packages to reduce size
        "matplotlib",
        "scipy",
        "pandas",
        "jedi",
        "IPython",
        "debugpy",
        "pydevd",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="异环自动钓鱼助手",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,           # Show console for log output
    icon=None,              # Set to .ico path to add icon
    # Request admin privileges on launch
    uac_admin=True,
)

# Collect all output into a clean directory
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="异环自动钓鱼助手",
)
