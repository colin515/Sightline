# Sightline Development Progress

> Live status log updated after every phase and continuous improvement cycle.

## Phase Status

| Phase | Description | Status | Notes |
|---|---|---|---|
| **Phase 1** | Deep Reverse-Engineering of Freefall (`v0.3.0`) | ✅ Completed | Audited in `docs/FREEFALL_AUDIT.md`; key Qwen3.5 `norm1000`, Windows UIA/SendInput, safety, and overlay gaps documented |
| **Phase 2** | Architecture & Repository Design | ✅ Completed | Designed `docs/ARCHITECTURE.md`, `pyproject.toml`, config schema, typed models & interfaces |
| **Phase 3** | Core Modules (Brain, Voice, Overlay, Win32, Tray/CLI) | ✅ Completed | All subsystems implemented with strict typing and zero stubs |
| **Phase 4** | Real Sandbox Testing, Live Models, Headless Qt GUI & E2E Sims | ✅ Completed | 78 passed (0 failed), live PySide6 overlay PNG pixel assertions, live CPU STT (Parakeet V3 ONNX + faster-whisper), 0 ruff / 0 mypy |
| **Phase 5** | Single All-in-One Windows Installer (`SightlineSetup.exe`) | ✅ Completed | PyInstaller spec, PerMonitorV2 manifest, generated `.ico`, `SightlineSetup.iss`, automated `setup_runtime.ps1`, `build_installer.ps1` |
| **Phase 6** | Real Windows CI Build & Verification (`windows-latest`) | ✅ Completed | **GREEN** (run `50921162417`): 97/97 native Windows tests passed, `SightlineSetup.exe` compiled & uploaded (`SightlineSetup-Windows-x64`) |
| **Phase 7** | Polished README & First-Run Onboarding UX | ✅ Completed | Wrote `README.md` with Mermaid architecture, RTX 3060 Ti VRAM budget, Freefall comparison, and 1-click install guide |
| **Phase 8+** | Continuous Hardening, Fuzzing, Benchmarks & Polish Loop | 🔄 In Progress | Cycle 8: multi-step `enable_thinking=True` auto-detection, background CPU Parakeet preload, active `[Esc×2]` pill badge, and 350 ms anti-typeahead confirmation tests |

## Metrics & Benchmarks
- **Test suite:** 140 tests (all passing on Linux + real `windows-latest` CI), 0 failed, 0 warnings
- **Ruff / Mypy:** 0 ruff errors, 0 mypy errors (Linux + real Windows)
- **InstantRouter latency:** `0.013 ms` mean / `0.042 ms` p99 (target <2 ms) — 110+ EN + DE/CH zero-LLM commands
- **2560×1440 → 1280×720 capture + mask + diff + JPEG:** **`7.54 ms` on Windows** / `10.45 ms` on Linux (target <15 ms; down from `97.84 ms`!)
- **UIA pruning (350 → 80 elements):** `4.39 ms`, ~827 tokens
- **Prompt & Safety 36-scenario benchmark:** `100.0%` (36/36), `0.41 ms` time-to-first-action
- **Live Ollama (`v0.40.25`) + `qwen3.5:0.8b` multimodal test:** Verified real `/api/chat` JPEG streaming, `OLLAMA_KV_CACHE_TYPE=q4_0`, `think=False` vs `think=True` toggling, and live `AgentLoop` Guide execution
- **Live CPU STT:** Parakeet TDT 0.6B v3 ONNX CPU (~263 ms/utterance, offline SHA-256 verified) & faster-whisper int8 CPU verified on spoken WAVs
- **Windows CI (`windows-latest`):** ✅ GREEN (`50925686656` — 5 consecutive green Windows builds, `SightlineSetup.exe` `122.17 MB` live)

## Commit History
- `1fca221` — Phase 1: Freefall v0.3.0 audit, `DECISIONS.md`, `PROGRESS.md`
- `19159c2` — Phase 2: `docs/ARCHITECTURE.md`, `pyproject.toml`, typed models, config, protocols
- `0141546` — Phase 3a: Win32 DPI, `SendInput`/UIA driver, global hotkey listener
- `9131c86` — Phase 3b: Complete Brain subsystem (8 modules)
- `1d31f68` — Phase 3c: PySide6 click-through overlay, collision solver, loopback IPC
- `e9ade17` — Phase 3d: CPU Parakeet/Whisper STT, Doctor, Tray/Onboarding, Simulator, CLI
- `50a3e04` — Phases 4–6: Test & E2E suite, Windows installer, `windows-latest` CI
- `411996e` — Phase 7 & Cycle 1: `README.md`, `bench/benchmark_suite.py` (`10.45 ms` capture), fuzz tests
- `49c78b5` — Cycle 2: 64-bit Win32 HWND fix, `DesktopRuntime`, `QtDirectOverlayBridge`, Ollama crash recovery, Command Palette
- `033606a` — Cycle 3: Stale pre-click abort, prompt-header anti-spoofing, `ConnectTimeout` recovery, Background/Dry-Run/telemetry tests
- Cycle 4 — Bundled CPU Voice STT in `SightlineSetup.exe`, dual GUI/CLI EXEs, pinned SHA-256 Parakeet V3, live Qwen3.5 prompt/parser polish (GREEN Windows CI `50922300422`)
- Cycle 5 — Manifest `PerMonitorV2` detection, PTT modifier-release guard, Onboarding `QProgressBar`, `DiffVerifier`/IPC/Parser edge-case tests (GREEN Windows CI `50923455883`)
- Cycle 6 — 33 German/Swiss-German instant commands, Settings Live VRAM Monitor, Onboarding Auto-Setup button (GREEN Windows CI `50924568112`)
- Cycle 7 — Win32 Named Mutex single-instance guard, German/Swiss-German `SafetyGate` UI protection, global `Ctrl+Shift+Space` Command Palette hotkey (GREEN Windows CI `50925686656`)
- *(Cycle 8 pushing now)*

## Backlog / Next Actions
1. Design clean modular architecture in `docs/ARCHITECTURE.md` and commit project skeleton.
2. Implement `sightline/brain/` (`instant.py`, `uia_tree.py`, `capture.py`, `parser.py`, `ollama_client.py`, `diff_verifier.py`, `safety.py`, `agent_loop.py`).
3. Implement `sightline/win32/`, `sightline/voice/`, `sightline/overlay/`, `sightline/ui/`, `sightline/cli.py`.
4. Install dependencies, test real PySide6 rendering under Xvfb, test real ONNX STT on synthesized WAVs, test Ollama API compatibility, and run full E2E simulation suite.
5. Package with PyInstaller + Inno Setup and verify green `windows-latest` GitHub Actions CI + `SightlineSetup.exe` artifact.
6. Enter continuous improvement loop: adversarial fuzzing, prompt-injection hardening, latency benchmarks, overlay visual polish, and installer recovery hardening.
