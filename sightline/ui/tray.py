"""System tray application, Settings/VRAM monitor, First-Run Onboarding, and Guide Mode demo."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QSystemTrayIcon,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from sightline import __app_name__, __version__
from sightline.brain.ollama_client import is_local_endpoint
from sightline.config import SightlineConfig
from sightline.models import OperationMode, OverlayState, Rect
from sightline.overlay.overlay_app import SightlineOverlayWindow
from sightline.ui.doctor import _get_env_with_registry_fallback, run_doctor
from sightline.ui.theme import ACCENTS, ALERT, MUTED, STYLE


def build_sightline_icon(size: int = 64, state: str = "idle") -> QIcon:
    color = {
        "idle": ACCENTS["guide"],
        "listening": ACCENTS["background"],
        "active": ACCENTS["drive"],
        "error": ALERT,
    }.get(state, ALERT)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
    <rect x="2" y="2" width="60" height="60" rx="17" fill="#101721"/>
    <g stroke="{color}" stroke-width="5" fill="none" stroke-linecap="round">
    <circle cx="32" cy="32" r="18"/><path d="M32 7v11M32 46v11M7 32h11M46 32h11"/></g>
    <circle cx="32" cy="32" r="6" fill="{color}"/></svg>"""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    return QIcon(pm)


def export_icon_png(target: Path, size: int = 256) -> Path:
    """Export the programmatic Sightline icon as PNG (used for Windows installer/ICO packaging)."""
    icon = build_sightline_icon(size=size)
    target.parent.mkdir(parents=True, exist_ok=True)
    icon.pixmap(size, size).save(str(target), "PNG")
    return target


class OnboardingDoctorDialog(QDialog):
    """First-run onboarding, live diagnostics ('Doctor'), progress bar, and 'Test Guide Mode' tutorial."""

    def __init__(
        self,
        config: SightlineConfig,
        on_test_guide: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setStyleSheet(STYLE)
        self.config = config
        self._on_test_guide = on_test_guide

        self.setWindowTitle(f"{__app_name__} v{__version__} — First-Run Setup & Diagnostics")
        self.resize(940, 620)
        self.setWindowIcon(build_sightline_icon())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        header = QLabel(
            f"<h3>{__app_name__} v{__version__}</h3>"
            f"100% Local Windows AI Assistant &bull; Ollama <code>{escape(config.ollama.model)}</code> &bull; CPU Parakeet V3 ONNX"
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        tips = QLabel(
            f"Push-to-Talk: <b>{escape(config.voice.ptt_hotkey.upper())}</b> &nbsp;|&nbsp; "
            "Emergency Kill Switch: <b>Double-Esc</b> &nbsp;|&nbsp; Zero Cloud APIs"
        )
        tips.setObjectName("hint")
        layout.addWidget(tips)

        self.status_banner = QLabel("Checking local runtime readiness…")
        layout.addWidget(self.status_banner)

        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.diag_output = QTextEdit()
        self.diag_output.setReadOnly(True)
        self.diag_output.setPlaceholderText("Running local diagnostics…")
        layout.addWidget(self.diag_output)

        btn_row = QHBoxLayout()
        self.refresh_btn = QPushButton("Re-run Doctor")
        self.refresh_btn.clicked.connect(self.refresh_diagnostics)
        btn_row.addWidget(self.refresh_btn)

        self.setup_btn = QPushButton("Set up models")
        self.setup_btn.clicked.connect(self._launch_runtime_setup)
        btn_row.addWidget(self.setup_btn)

        self.demo_btn = QPushButton("Try Guide Mode Demo")
        self.demo_btn.clicked.connect(self._run_guide_demo)
        btn_row.addWidget(self.demo_btn)

        self.copy_btn = QPushButton("Copy Diagnostics")
        self.copy_btn.clicked.connect(self.copy_diagnostics_json)
        btn_row.addWidget(self.copy_btn)

        self.close_btn = QPushButton("Start Sightline")
        self.close_btn.setObjectName("primary")
        self.close_btn.setDefault(True)
        self.close_btn.clicked.connect(self._finish_onboarding)
        btn_row.addWidget(self.close_btn)
        layout.addLayout(btn_row)

        self._last_report_json: str = "{}"
        QTimer.singleShot(50, self.refresh_diagnostics)

    def copy_diagnostics_json(self) -> str:
        """Copy the latest diagnostics report JSON to the system clipboard."""
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(self._last_report_json)
        self.status_banner.setText("Copied diagnostics JSON to clipboard.")
        return self._last_report_json

    def _launch_runtime_setup(self) -> None:
        """Launch bundled setup_runtime.ps1 on Windows to pull missing Ollama/Parakeet models."""
        import subprocess
        import sys
        from pathlib import Path

        candidates: list[tuple[Path, Path]] = []
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates.append((exe_dir / "installer" / "setup_runtime.ps1", exe_dir))
        candidates.append(
            (self.config.data_dir / "installer" / "setup_runtime.ps1", self.config.data_dir)
        )

        matched = next(((s, d) for s, d in candidates if s.exists()), None)
        if sys.platform == "win32" and matched is not None:
            script, install_dir = matched
            subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                    "-InstallDir",
                    str(install_dir),
                ]
            )
            self.status_banner.setText(
                "Launched runtime installer in PowerShell — click Re-run Doctor once finished."
            )
        else:
            self.status_banner.setText(
                f"Run `ollama pull {self.config.ollama.model}` (or re-run SightlineSetup.exe) to install missing models."
            )

    def refresh_diagnostics(self) -> None:

        self.progress_bar.setValue(25)
        self.status_banner.setText("Checking GPU, 8 GB VRAM env vars, Ollama, Parakeet STT, and DPI…")
        self.diag_output.setPlainText("Running diagnostics…")
        QApplication.processEvents()
        try:
            try:
                asyncio.get_running_loop()
                has_running_loop = True
            except RuntimeError:
                has_running_loop = False
            if has_running_loop:
                self.progress_bar.setValue(100)
                self.status_banner.setText("Ready (async loop active)")
                self.diag_output.setPlainText("Diagnostics deferred while async event loop is active.")
                return
            report = asyncio.run(run_doctor(self.config, offline=False))
            self._last_report_json = json.dumps(report.to_dict(), indent=2)
            passed = sum(1 for c in report.checks if c.status in ("ok", "skipped"))
            total = max(1, len(report.checks))
            pct = round(100 * passed / total)
            self.progress_bar.setValue(pct)
            if report.ok:
                self.status_banner.setText(f"Checks complete  ·  {passed}/{total} passed or skipped")
            else:
                self.status_banner.setText(f"Action needed  ·  {passed}/{total} passed or skipped")
            rows = []
            for check in report.checks:
                color, mark = {
                    "ok": (ACCENTS["drive"], "✓ PASS"),
                    "warn": (ACCENTS["dry_run"], "! WARN"),
                    "fail": (ALERT, "× FAIL"),
                }.get(check.status, (MUTED, "– SKIP"))
                hint = f"<br>{escape(check.fix_hint)}" if check.fix_hint else ""
                rows.append(
                    f'<tr><td width="90" style="color:{color}">{mark}</td>'
                    f'<td width="210"><b>{escape(check.name)}</b></td>'
                    f'<td style="color:{MUTED}">{escape(check.detail)}{hint}</td></tr>'
                )
            self.diag_output.setHtml('<table cellpadding="8" width="100%">' + "".join(rows) + "</table>")
        except Exception as exc:
            self.progress_bar.setValue(0)
            self.status_banner.setText("⚠ Diagnostic check encountered an error")
            self.diag_output.setPlainText(f"Diagnostic error: {exc}")

    def _run_guide_demo(self) -> None:
        if self._on_test_guide is not None:
            self._on_test_guide()

    def _finish_onboarding(self) -> None:
        self.config.onboarding_completed = True
        self.config.save()
        self.accept()


class SettingsDialog(QDialog):
    """Settings, Hotkey configuration, and Live GPU/VRAM residency monitor window."""

    def __init__(self, config: SightlineConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(STYLE)
        self.config = config
        self.setWindowTitle(f"{__app_name__} Settings & VRAM Monitor")
        self.setMinimumWidth(480)
        self.setWindowIcon(build_sightline_icon())

        self.resize(820, 510)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        title = QLabel("Sightline settings")
        title.setObjectName("title")
        layout.addWidget(title)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        def page(name: str) -> QFormLayout:
            widget = QWidget()
            self.tabs.addTab(widget, name)
            form = QFormLayout(widget)
            form.setContentsMargins(20, 20, 20, 20)
            form.setVerticalSpacing(12)
            form.setHorizontalSpacing(18)
            return form

        form = page("General")
        self.mode_box = QComboBox()
        for m in OperationMode:
            self.mode_box.addItem(m.value, m)
        self.mode_box.setCurrentText(config.safety.default_mode.value)
        form.addRow("Default Mode:", self.mode_box)

        form.addRow(QLabel("Double-tap Esc to stop Sightline at any time."))
        form = page("Model && VRAM")
        self.model_edit = QLineEdit(config.ollama.model)
        form.addRow("Ollama model", self.model_edit)

        self.url_edit = QLineEdit(config.ollama.base_url)
        form.addRow("Ollama URL", self.url_edit)

        self.hotkey_edit = QLineEdit(config.voice.ptt_hotkey)
        self.hotkey_edit.setObjectName("mono")
        metadata = QFrame()
        metadata.setObjectName("metadata")
        grid = QGridLayout(metadata)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        settings = (
            ("OLLAMA_KV_CACHE_TYPE", "q4_0"),
            ("OLLAMA_NUM_PARALLEL", "1"),
            ("OLLAMA_MAX_LOADED_MODELS", "1"),
        )
        for row, (key, value) in enumerate(settings):
            actual = _get_env_with_registry_fallback(key)
            state = "configured" if actual == value else "missing"
            setting = QLabel(f"{key}={value}")
            setting.setObjectName("mono")
            dot = QLabel("●")
            dot.setObjectName("dot")
            dot.setProperty("state", state)
            status = QLabel("Configured" if actual == value else f"Current value   {actual or 'unset'}")
            status.setTextFormat(Qt.TextFormat.PlainText)
            status.setProperty("state", state)
            status.setWordWrap(True)
            grid.addWidget(setting, row, 0)
            grid.addWidget(dot, row, 1)
            grid.addWidget(status, row, 2)
        form.addRow("Environment", metadata)

        self.vram_label = QLabel("Click 'Check VRAM' to inspect GPU & Ollama residency.")
        self.vram_label.setWordWrap(True)
        self.vram_label.setObjectName("mono")
        summary = QWidget()
        telemetry = QHBoxLayout(summary)
        telemetry.setContentsMargins(0, 0, 0, 0)
        telemetry.setSpacing(12)
        telemetry.addWidget(self.vram_label, 1)
        vram_btn = QPushButton("Check VRAM")
        vram_btn.clicked.connect(lambda _checked=False: self.refresh_vram_status())
        telemetry.addWidget(vram_btn)
        form.addRow("GPU / VRAM", summary)
        form = page("Voice && Hotkeys")
        form.addRow("Push to talk", self.hotkey_edit)
        self.recorder = QKeySequenceEdit()
        self.recorder.setMaximumSequenceLength(1)
        self.recorder.editingFinished.connect(self._record)
        form.addRow("Record shortcut", self.recorder)
        form.addRow(QLabel("Select the recorder and press a shortcut. Save to apply it."))
        form.addRow("Speech recognition", QLabel("Parakeet V3   /   Local CPU inference"))
        stop = QLabel("Esc × 2")
        stop.setObjectName("mono")
        form.addRow("Emergency stop", stop)
        form = page("Safety Modes")
        for mode, detail in zip(
            OperationMode,
            [
                dict(
                    guide="Annotations only",
                    dry_run="Preview input without sending it",
                    background="UI Automation only",
                    drive="Mouse and keyboard with safety checks",
                )[m.value]
                for m in OperationMode
            ],
            strict=True,
        ):
            form.addRow(
                QLabel(f'<b style="color:{ACCENTS[mode.value]}">{mode.value.upper()}</b>'),
                QLabel(detail),
            )
        form = page("Diagnostics")
        self.diag_label = QLabel("Run local checks and copy the report as JSON.")
        form.addRow(self.diag_label)
        copy = QPushButton("Copy Diagnostics")
        copy.clicked.connect(self._copy)
        form.addRow(copy)
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        save_btn = QPushButton("Save")
        save_btn.clicked.connect(self._save)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        save_btn.setObjectName("primary")
        save_btn.setDefault(True)
        layout.addLayout(btn_row)

    def _record(self) -> None:
        keys = self.recorder.keySequence().toString().lower().replace("meta", "win")
        if keys:
            self.hotkey_edit.setText(keys)

    def _copy(self) -> None:
        try:
            asyncio.get_running_loop()
            self.diag_label.setText("Diagnostics copy deferred while async loop active.")
            return
        except RuntimeError:
            pass
        report = asyncio.run(run_doctor(self.config, offline=False))
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(json.dumps(report.to_dict(), indent=2))
        self.diag_label.setText("Copied local diagnostics to the clipboard.")

    def refresh_vram_status(self, offline: bool = False) -> None:
        """Query local GPU telemetry and live Ollama `/api/ps` VRAM residency."""
        try:
            asyncio.get_running_loop()
            self.vram_label.setText("VRAM check deferred while async loop active.")
            return
        except RuntimeError:
            pass
        report = asyncio.run(run_doctor(self.config, offline=offline))
        gpu_part = (
            f"{report.gpu_name} ({report.gpu_vram_mb} MB VRAM)"
            if report.gpu_name
            else "No NVIDIA GPU telemetry detected"
        )
        model_chk = next(
            (c for c in report.checks if c.name.startswith("Local Model")),
            None,
        )
        service=next((c for c in report.checks if c.name.startswith("Ollama Service")),None)
        ollama_part = f"\n{model_chk.detail}" if model_chk else f"\n{service.detail}" if service else ""
        self.vram_label.setText(
            f"{gpu_part}   ·   KV cache target: {self.config.ollama.expected_kv_cache_type}{ollama_part}"
        )

    def _save(self) -> None:
        endpoint = self.url_edit.text().strip() or "http://127.0.0.1:11434"
        if not is_local_endpoint(endpoint):
            self.tabs.setCurrentIndex(1)
            self.url_edit.setFocus()
            self.vram_label.setText("Use localhost, 127.0.0.1 or [::1] for local inference.")
            return
        self.config.safety.default_mode = OperationMode(self.mode_box.currentText())
        self.config.ollama.model = self.model_edit.text().strip() or "qwen3.5:9b"
        self.config.ollama.base_url = endpoint
        self.config.voice.ptt_hotkey = self.hotkey_edit.text().strip() or "ctrl+space"
        self.config.save()
        self.accept()


class CommandPaletteDialog(QDialog):
    """Lightweight text input prompt for sending goals to Sightline without voice."""

    def __init__(self, mode: OperationMode, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(STYLE)
        self.setWindowTitle(f"Ask {__app_name__} ({mode.value.replace('_', '-').upper()})")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumWidth(480)
        self.setWindowIcon(build_sightline_icon())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText('e.g., "Highlight the search bar" or "Open YouTube Settings"')
        layout.addWidget(self.input_edit)

        row = QHBoxLayout()
        run_btn = QPushButton("Run")
        run_btn.setObjectName("primary")
        run_btn.setDefault(True)
        run_btn.clicked.connect(self.accept)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(run_btn)
        row.addWidget(cancel_btn)
        layout.addLayout(row)

    @property
    def command_text(self) -> str:
        return self.input_edit.text().strip()


class SightlineTrayApp:
    """Coordinates System Tray menu, Overlay window, Command Palette, Settings, and Onboarding."""

    def __init__(
        self,
        config: SightlineConfig,
        overlay: SightlineOverlayWindow,
        on_mode_change: Callable[[OperationMode], None] | None = None,
        on_submit_command: Callable[[str], None] | None = None,
        on_settings_saved: Callable[[SightlineConfig], None] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.overlay = overlay
        self._on_mode_change = on_mode_change
        self._on_submit_command = on_submit_command
        self._on_settings_saved = on_settings_saved
        self._on_quit = on_quit
        self._current_mode = config.safety.default_mode
        self._active_palette: CommandPaletteDialog | None = None

        self.tray = QSystemTrayIcon(build_sightline_icon())
        self.tray.setToolTip(f"{__app_name__} v{__version__} ({self._current_mode.value})")
        self.tray.activated.connect(self._on_tray_activated)

        self._icons = {
            s: build_sightline_icon(state=s) for s in ("idle", "active", "listening", "error")
        }
        self._menu = QMenu()
        self._menu.setStyleSheet(STYLE)
        self._state_timer = QTimer(self.tray)
        self._state_timer.timeout.connect(self._refresh_icon)
        self._state_timer.start(250)
        menu = self._menu
        ask_act = QAction("Ask Sightline (Text)…", menu)
        ask_act.triggered.connect(self.show_command_palette)
        menu.addAction(ask_act)

        mode_menu = menu.addMenu("Mode")
        self._mode_actions: dict[OperationMode, QAction] = {}
        for mode in OperationMode:
            act = QAction(mode.value.replace("_", " ").title(), menu)
            act.setCheckable(True)
            act.setChecked(mode == self._current_mode)
            act.triggered.connect(lambda _checked=False, m=mode: self.set_mode(m))
            mode_menu.addAction(act)
            self._mode_actions[mode] = act

        menu.addSeparator()
        demo_act = QAction("Try Guide Mode Demo", menu)
        demo_act.triggered.connect(self.trigger_guide_demo)
        menu.addAction(demo_act)

        doctor_act = QAction("Diagnostics / Doctor…", menu)
        doctor_act.triggered.connect(self.show_onboarding)
        menu.addAction(doctor_act)

        settings_act = QAction("Settings…", menu)
        settings_act.triggered.connect(self.show_settings)
        menu.addAction(settings_act)

        menu.addSeparator()
        clear_act = QAction("Clear Overlays", menu)
        clear_act.triggered.connect(
            lambda: self.overlay.apply_ipc_message({"type": "overlay.clear", "data": {}})
        )
        menu.addAction(clear_act)

        quit_act = QAction("Quit Sightline", menu)
        quit_act.triggered.connect(self._quit)
        menu.addAction(quit_act)

        self.tray.setContextMenu(self._menu)
        self.tray.show()

    def _refresh_icon(self) -> None:
        state = self.overlay._status_state
        name = (
            "idle"
            if state == OverlayState.IDLE
            else "listening"
            if state == OverlayState.LISTENING
            else "error"
            if state in (OverlayState.ERROR, OverlayState.STOPPED, OverlayState.CONFIRM)
            else "active"
        )
        if self.tray.icon().cacheKey() != self._icons[name].cacheKey():
            self.tray.setIcon(self._icons[name])

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_command_palette()

    def show_command_palette(self) -> None:
        if self._active_palette is not None:
            self._active_palette.raise_()
            self._active_palette.activateWindow()
            self._active_palette.input_edit.setFocus()
            return
        dlg = CommandPaletteDialog(self._current_mode)
        self._active_palette = dlg
        try:
            dlg.raise_()
            dlg.activateWindow()
            dlg.input_edit.setFocus()
            if dlg.exec() and dlg.command_text and self._on_submit_command is not None:
                self._on_submit_command(dlg.command_text)
        finally:
            self._active_palette = None

    def set_mode(self, mode: OperationMode) -> None:
        self._current_mode = mode
        for m, act in self._mode_actions.items():
            act.setChecked(m == mode)
        self.tray.setToolTip(f"{__app_name__} v{__version__} ({mode.value})")
        self.overlay.apply_ipc_message(
            {
                "type": "overlay.status",
                "data": {"state": OverlayState.IDLE.value, "mode": mode.value, "text": "Ready"},
            }
        )
        if self._on_mode_change is not None:
            self._on_mode_change(mode)

    def trigger_guide_demo(self) -> None:
        """Draw a crisp interactive Guide Mode showcase centered in physical pixels on primary display."""
        target_rect = (
            self.overlay._monitors[0]
            if self.overlay._monitors
            else self.overlay._virtual_rect
        )
        cx, cy = target_rect.center_x, target_rect.center_y
        box = Rect(cx - 180, cy - 70, 360, 140)
        self.overlay.apply_ipc_message(
            {
                "type": "overlay.status",
                "data": {"state": OverlayState.GUIDE.value, "mode": "guide", "text": "Guide Mode Demo"},
            }
        )
        self.overlay.apply_ipc_message(
            {
                "type": "overlay.draw",
                "data": {
                    "id": "demo-box",
                    "kind": "box",
                    "rect": box.to_dict(),
                    "text": "1. Sightline Guide Highlight",
                    "color": ACCENTS["guide"],
                    "duration_ms": 5500,
                },
            }
        )
        self.overlay.apply_ipc_message(
            {
                "type": "overlay.draw",
                "data": {
                    "id": "demo-callout",
                    "kind": "callout",
                    "x": box.right,
                    "y": box.center_y,
                    "target_rect": box.to_dict(),
                    "text": "Click-through anti-aliased overlay — zero focus stolen! Press Double-Esc anytime to stop.",
                    "color": "#38BDF8",
                    "duration_ms": 5500,
                },
            }
        )

    def show_onboarding(self) -> None:
        dlg = OnboardingDoctorDialog(self.config, on_test_guide=self.trigger_guide_demo)
        dlg.exec()

    def show_settings(self) -> None:
        dlg = SettingsDialog(self.config)
        if dlg.exec():
            self.set_mode(self.config.safety.default_mode)
            if self._on_settings_saved is not None:
                self._on_settings_saved(self.config)

    def _quit(self) -> None:
        self._state_timer.stop()
        self.tray.hide()
        if self._on_quit is not None:
            self._on_quit()
        app = QApplication.instance()
        if app is not None:
            app.quit()
