# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification producing self-contained Windows bundle dist/Sightline/Sightline.exe."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "installer" / "assets" / "sightline.ico"
MANIFEST_PATH = ROOT / "installer" / "sightline.manifest"

hiddenimports = [
    "sightline",
    "sightline.cli",
    "sightline.config",
    "sightline.models",
    "sightline.interfaces",
    "sightline.simulator",
    "sightline.runtime",
    "sightline.brain.instant",
    "sightline.brain.uia_tree",
    "sightline.brain.capture",
    "sightline.brain.parser",
    "sightline.brain.ollama_client",
    "sightline.brain.diff_verifier",
    "sightline.brain.safety",
    "sightline.brain.agent_loop",
    "sightline.voice.stt",
    "sightline.overlay.protocol",
    "sightline.overlay.layout",
    "sightline.overlay.overlay_app",
    "sightline.overlay.qt_bridge",
    "sightline.win32.dpi",
    "sightline.win32.input_driver",
    "sightline.win32.hotkeys",
    "sightline.ui.doctor",
    "sightline.ui.tray",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "httpx",
    "httpcore",
    "anyio",
    "mss",
    "PIL",
    "numpy",
    "pydantic",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "comtypes",
    "uiautomation",
]

a = Analysis(
    [str(ROOT / "sightline" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "scipy", "PySide6.QtWebEngine", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtPdf", "PySide6.Qt3DCore"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Sightline",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
    manifest=str(MANIFEST_PATH) if MANIFEST_PATH.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Sightline",
)
