"""Sightline hardware, VRAM, Ollama, STT, microphone, and display DPI diagnostics (`sightline doctor`)."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from typing import Any

from sightline import __version__
from sightline.brain.ollama_client import OllamaClient
from sightline.config import SightlineConfig
from sightline.voice.stt import parakeet_ready, whisper_pack
from sightline.win32.dpi import ensure_dpi_aware, list_monitors


@dataclass(slots=True)
class DiagnosticCheck:
    """Single check item shown in CLI and first-run Onboarding UI."""

    name: str
    status: str  # "ok" | "warn" | "fail" | "skipped"
    detail: str
    fix_hint: str = ""


@dataclass(slots=True)
class DoctorReport:
    """Aggregated system health report."""

    version: str
    os_info: str
    python_version: str
    checks: list[DiagnosticCheck] = field(default_factory=list)
    gpu_name: str = ""
    gpu_vram_mb: int = 0

    @property
    def ok(self) -> bool:
        return not any(c.status == "fail" for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "os": self.os_info,
            "python": self.python_version,
            "ok": self.ok,
            "gpu_name": self.gpu_name,
            "gpu_vram_mb": self.gpu_vram_mb,
            "checks": [asdict(c) for c in self.checks],
        }


def _detect_nvidia_gpu() -> tuple[str, int]:
    """Query NVIDIA GPU name and total VRAM in MB via nvidia-smi if available."""
    if shutil.which("nvidia-smi") is None:
        return ("", 0)
    try:
        kwargs: dict[str, Any] = {
            "stderr": subprocess.DEVNULL,
            "text": True,
            "timeout": 5,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            **kwargs,
        ).strip()
        if not out:
            return ("", 0)
        first = out.splitlines()[0]
        parts = [p.strip() for p in first.split(",")]
        name = parts[0] if parts else ""
        vram_mb = int(float(parts[1])) if len(parts) > 1 and parts[1].replace(".", "", 1).isdigit() else 0
        return (name, vram_mb)
    except Exception:
        return ("", 0)


def _get_env_with_registry_fallback(name: str) -> str:
    """Return process env var, falling back to Windows HKCU\\Environment when unset in current shell."""
    val = os.environ.get(name, "")
    if val:
        return val
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                reg_val, _ = winreg.QueryValueEx(key, name)
                if isinstance(reg_val, str):
                    return reg_val.strip()
        except OSError:
            return ""
    return ""


async def run_doctor(config: SightlineConfig | None = None, offline: bool = False) -> DoctorReport:
    """Run comprehensive local diagnostics for Sightline."""
    cfg = config or SightlineConfig.load()
    dpi_mode = ensure_dpi_aware()
    report = DoctorReport(
        version=__version__,
        os_info=f"{platform.system()} {platform.release()} ({platform.machine()})",
        python_version=platform.python_version(),
    )

    # 1. Display & DPI check
    monitors = list_monitors()
    mon_desc = ", ".join(
        f"{m.name} {m.rect.width}x{m.rect.height} @{int(m.scale * 100)}%"
        for m in monitors
    )
    report.checks.append(
        DiagnosticCheck(
            name="Displays & DPI",
            status="ok",
            detail=f"{len(monitors)} display(s) ({dpi_mode}): {mon_desc}",
        )
    )

    # 2. GPU & VRAM check
    gpu_name, gpu_vram = _detect_nvidia_gpu()
    report.gpu_name = gpu_name
    report.gpu_vram_mb = gpu_vram
    if gpu_name:
        status = "ok" if gpu_vram >= 7500 else "warn"
        report.checks.append(
            DiagnosticCheck(
                name="NVIDIA GPU & VRAM",
                status=status,
                detail=f"{gpu_name} ({gpu_vram} MB VRAM)",
                fix_hint="" if status == "ok" else "8 GB+ VRAM recommended for qwen3.5:9b Q4_K_M.",
            )
        )
    else:
        report.checks.append(
            DiagnosticCheck(
                name="NVIDIA GPU & VRAM",
                status="warn",
                detail="nvidia-smi not detected (running without NVIDIA GPU telemetry)",
                fix_hint="Install NVIDIA Game Ready / Studio drivers for RTX GPU acceleration.",
            )
        )

    # 3. 8 GB VRAM Ollama environment optimization check (process env + Windows HKCU\Environment)
    kv = _get_env_with_registry_fallback("OLLAMA_KV_CACHE_TYPE")
    num_par = _get_env_with_registry_fallback("OLLAMA_NUM_PARALLEL")
    max_mod = _get_env_with_registry_fallback("OLLAMA_MAX_LOADED_MODELS")
    env_ok = (
        kv.lower() == cfg.ollama.expected_kv_cache_type
        and num_par == str(cfg.ollama.expected_num_parallel)
        and max_mod == str(cfg.ollama.expected_max_loaded_models)
    )
    report.checks.append(
        DiagnosticCheck(
            name="8 GB VRAM Ollama Env Vars",
            status="ok" if env_ok else "warn",
            detail=(
                f"OLLAMA_KV_CACHE_TYPE={kv or '(unset)'}, "
                f"OLLAMA_NUM_PARALLEL={num_par or '(unset)'}, "
                f"OLLAMA_MAX_LOADED_MODELS={max_mod or '(unset)'}"
            ),
            fix_hint=""
            if env_ok
            else "Set OLLAMA_KV_CACHE_TYPE=q4_0, OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1 and restart Ollama.",
        )
    )

    # 4. Ollama service & qwen3.5:9b model check
    if offline:
        report.checks.append(
            DiagnosticCheck(
                name="Ollama Service & Model",
                status="skipped",
                detail="Skipped in --offline mode",
            )
        )
    else:
        client = OllamaClient(cfg.ollama)
        try:
            health = await client.health()
        finally:
            await client.aclose()
        if not health["reachable"]:
            report.checks.append(
                DiagnosticCheck(
                    name="Ollama Service",
                    status="fail",
                    detail=f"Cannot reach Ollama at {cfg.ollama.base_url}",
                    fix_hint="Start Ollama (`ollama serve` or launch the Ollama app).",
                )
            )
        else:
            report.checks.append(
                DiagnosticCheck(
                    name="Ollama Service",
                    status="ok",
                    detail=f"Reachable at {cfg.ollama.base_url} ({len(health['installed_models'])} models)",
                )
            )
            if health["model_installed"]:
                vram_note = ""
                if health["vram_fully_resident"] is True:
                    vram_note = f" — 100% VRAM resident ({health['vram_bytes'] // (1024 * 1024)} MB)"
                elif health["vram_fully_resident"] is False:
                    vram_note = (
                        f" — WARNING: partial CPU spill ({health['vram_bytes'] // (1024 * 1024)} / "
                        f"{health['total_bytes'] // (1024 * 1024)} MB VRAM)"
                    )
                report.checks.append(
                    DiagnosticCheck(
                        name=f"Local Model ({cfg.ollama.model})",
                        status="warn" if health["vram_fully_resident"] is False else "ok",
                        detail=f"Installed{vram_note}",
                    )
                )
            else:
                report.checks.append(
                    DiagnosticCheck(
                        name=f"Local Model ({cfg.ollama.model})",
                        status="fail",
                        detail=f"Model '{cfg.ollama.model}' not pulled yet",
                        fix_hint=f"Run `ollama pull {cfg.ollama.model}` or re-run Sightline setup.",
                    )
                )

    # 5. Speech-to-Text (Parakeet V3 ONNX CPU / faster-whisper CPU)
    has_onnx_asr = importlib.util.find_spec("onnx_asr") is not None
    has_ort = importlib.util.find_spec("onnxruntime") is not None
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    parakeet_dir = cfg.voice.models_dir / "parakeet-tdt-0.6b-v3"
    parakeet_files = list(parakeet_dir.glob("*.onnx")) if parakeet_dir.exists() else []

    if cfg.voice.backend == "faster_whisper" or (cfg.voice.backend == "auto" and whisper_pack(cfg.voice)):
        stt_status = "ok" if has_whisper and whisper_pack(cfg.voice) else "warn"
        stt_detail = (
            f"OpenAI Whisper {cfg.voice.whisper_model_size} ready on CPU (int8)"
            if stt_status == "ok" else "Whisper runtime or local model pack missing. Run setup."
        )
    elif has_onnx_asr and has_ort and parakeet_ready(parakeet_dir):
        stt_status = "ok"
        stt_detail = f"Parakeet TDT 0.6B v3 ONNX ready on CPU ({len(parakeet_files)} .onnx files)"
    elif has_onnx_asr and has_ort:
        stt_status = "warn"
        stt_detail = "onnx-asr + onnxruntime installed (Parakeet V3 weights will download on first voice use)"
    elif has_whisper:
        stt_status = "ok"
        stt_detail = "faster-whisper CPU int8 fallback available"
    else:
        stt_status = "warn"
        stt_detail = "Optional local STT runtime not installed (text mode fully operational)"
    report.checks.append(
        DiagnosticCheck(
            name="Local Speech-to-Text (CPU)",
            status=stt_status,
            detail=stt_detail,
            fix_hint="" if stt_status == "ok" else "Install `sightline[voice]` or run SightlineSetup.exe.",
        )
    )

    # 6. Microphone availability
    if offline:
        report.checks.append(
            DiagnosticCheck(name="Microphone", status="skipped", detail="Skipped in --offline mode")
        )
    else:
        try:
            import sounddevice as sd  # type: ignore[import-untyped]

            devices = sd.query_devices()
            inputs = [d for d in devices if int(d.get("max_input_channels", 0)) > 0]
            if inputs:
                report.checks.append(
                    DiagnosticCheck(
                        name="Microphone",
                        status="ok",
                        detail=f"{len(inputs)} input device(s) detected (default: {inputs[0]['name']})",
                    )
                )
            else:
                report.checks.append(
                    DiagnosticCheck(
                        name="Microphone",
                        status="warn",
                        detail="No microphone input devices detected",
                    )
                )
        except Exception as exc:
            report.checks.append(
                DiagnosticCheck(
                    name="Microphone",
                    status="warn",
                    detail=f"Audio probe unavailable ({exc})",
                )
            )

    # 7. Disk space check (~10 GB needed for qwen3.5:9b + Parakeet V3 ONNX)
    try:
        probe_path = cfg.data_dir
        while not probe_path.exists() and probe_path.parent != probe_path:
            probe_path = probe_path.parent
        usage = shutil.disk_usage(probe_path)
        free_gb = usage.free / (1024**3)
        if free_gb >= 10.0:
            disk_status = "ok"
            disk_hint = ""
        elif free_gb >= 1.0:
            disk_status = "warn"
            disk_hint = "At least 10 GB free disk space is recommended for qwen3.5:9b + Parakeet V3."
        else:
            disk_status = "fail"
            disk_hint = "Critically low disk space (<1 GB free); free up space before running models."
        report.checks.append(
            DiagnosticCheck(
                name="Disk Space",
                status=disk_status,
                detail=f"{free_gb:.1f} GB free at {probe_path}",
                fix_hint=disk_hint,
            )
        )
    except OSError as exc:
        report.checks.append(
            DiagnosticCheck(
                name="Disk Space",
                status="warn",
                detail=f"Disk space probe unavailable ({exc})",
            )
        )

    # 8. PySide6 GUI & Windows UIA readiness
    has_pyside = importlib.util.find_spec("PySide6") is not None
    report.checks.append(
        DiagnosticCheck(
            name="Overlay GUI (PySide6)",
            status="ok" if has_pyside else "fail",
            detail="PySide6 Qt6 available" if has_pyside else "PySide6 missing",
        )
    )
    if sys.platform == "win32":
        has_uia = importlib.util.find_spec("uiautomation") is not None
        report.checks.append(
            DiagnosticCheck(
                name="Windows UI Automation",
                status="ok" if has_uia else "warn",
                detail="uiautomation installed" if has_uia else "uiautomation missing",
            )
        )

    return report


def format_doctor_report(report: DoctorReport) -> str:
    """Format a crisp human-readable diagnostics summary for terminal output."""
    icons = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]", "skipped": "[SKIP]"}
    lines = [
        f"Sightline Doctor v{report.version} — {report.os_info} | Python {report.python_version}",
        "-" * 74,
    ]
    for chk in report.checks:
        lines.append(f"{icons.get(chk.status, '[?]   ')} {chk.name:<28} {chk.detail}")
        if chk.fix_hint:
            lines.append(f"       -> Fix: {chk.fix_hint}")
    lines.append("-" * 74)
    lines.append("Overall Status: READY" if report.ok else "Overall Status: ACTION NEEDED")
    return "\n".join(lines)


def run_doctor_sync(config: SightlineConfig | None = None, offline: bool = False) -> DoctorReport:
    return asyncio.run(run_doctor(config=config, offline=offline))
