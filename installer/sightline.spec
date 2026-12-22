# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification producing self-contained Windows bundle:
- dist/Sightline/Sightline.exe     (Windowed GUI Tray + Click-Through Overlay, zero CMD window)
- dist/Sightline/SightlineCLI.exe  (Console CLI for `doctor --json`, `run`, `simulate`)
Both share one `_internal/` runtime directory with PySide6, Win32/UIA, and CPU Voice STT bundled.
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "installer" / "assets" / "sightline.ico"
MANIFEST_PATH = ROOT / "installer" / "sightline.manifest"

extra_datas = []
extra_binaries = []
extra_hidden = []

for pkg in ("onnx_asr", "onnxruntime", "faster_whisper", "ctranslate2", "sounddevice", "_sounddevice_data", "tokenizers"):
    try:
        extra_datas += collect_data_files(pkg)
    except Exception as exc:
        raise RuntimeError(f"Failed to collect {pkg}") from exc
    try:
        extra_binaries += collect_dynamic_libs(pkg)
    except Exception as exc:
        raise RuntimeError(f"Failed to collect {pkg}") from exc

for pkg in ("onnx_asr", "faster_whisper"):
    try:
        extra_hidden += collect_submodules(pkg)
    except Exception as exc:
        raise RuntimeError(f"Failed to collect {pkg}") from exc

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
    "sightline.win32.instance_lock",
    "sightline.ui.doctor",
    "sightline.ui.theme",
    "sightline.ui.tray",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtSvg",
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
    "onnxruntime",
    "sounddevice",
    *extra_hidden,
]

excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtPdf",
    "PySide6.Qt3DCore",
    "torch",
    "torchaudio",
]

a = Analysis(
    [str(ROOT / "sightline" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=extra_binaries,
    datas=extra_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

# 1. Windowed GUI executable (launched from Desktop / Start Menu / Windows Startup — no black CMD flash)
exe_gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Sightline",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
    manifest=str(MANIFEST_PATH) if MANIFEST_PATH.exists() else None,
)

# 2. Console CLI executable (clean stdout for `SightlineCLI.exe doctor --json`, `run`, `simulate`)
exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SightlineCLI",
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
    exe_gui,
    exe_cli,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Sightline",
)
