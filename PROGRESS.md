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
| **Phase 6** | Real Windows CI Build & Verification (`windows-latest`) | 🔄 In Progress | Fixed Windows `mypy` UIA `GetPattern(PatternId)` typing; triggering verified Windows CI build |
| **Phase 7** | Polished README & First-Run Onboarding UX | ✅ Completed | Wrote `README.md` with Mermaid architecture, RTX 3060 Ti VRAM budget, Freefall comparison, and 1-click install guide |
| **Phase 8+** | Continuous Hardening, Fuzzing, Benchmarks & Polish Loop | 🔄 In Progress | Cycle 1: 9.4× faster 2560×1440 capture (`97.8ms -> 10.45ms`), `bench/benchmark_suite.py`, 10 adversarial/fuzz tests |

## Metrics & Benchmarks
- **Test suite:** 88 passed, 0 failed, 0 warnings (`pytest`, including real PySide6 overlay PNG pixel assertions & adversarial fuzzing)
- **Ruff / Mypy:** 0 ruff errors, 0 mypy errors (Linux + `--platform win32`)
- **InstantRouter latency:** `0.013 ms` mean / `0.042 ms` p99 (target <2 ms)
- **2560×1440 → 1280×720 capture + mask + diff + JPEG:** `10.45 ms` mean / `8.35 ms` min (target <15 ms; down from `97.84 ms`!)
- **UIA pruning (350 → 80 elements):** `4.39 ms`, ~827 tokens
- **Prompt & Safety 36-scenario benchmark:** `100.0%` (36/36), `0.41 ms` time-to-first-action
- **Live CPU STT:** Parakeet TDT 0.6B v3 ONNX CPU (~263 ms/utterance) & faster-whisper int8 CPU verified on spoken WAVs
- **Windows CI (`windows-latest`):** Pushing fix & watching live Windows build + `SightlineSetup.exe` artifact

## Commit History
- *(Phase 1 initial commit pending)*

## Backlog / Next Actions
1. Design clean modular architecture in `docs/ARCHITECTURE.md` and commit project skeleton.
2. Implement `sightline/brain/` (`instant.py`, `uia_tree.py`, `capture.py`, `parser.py`, `ollama_client.py`, `diff_verifier.py`, `safety.py`, `agent_loop.py`).
3. Implement `sightline/win32/`, `sightline/voice/`, `sightline/overlay/`, `sightline/ui/`, `sightline/cli.py`.
4. Install dependencies, test real PySide6 rendering under Xvfb, test real ONNX STT on synthesized WAVs, test Ollama API compatibility, and run full E2E simulation suite.
5. Package with PyInstaller + Inno Setup and verify green `windows-latest` GitHub Actions CI + `SightlineSetup.exe` artifact.
6. Enter continuous improvement loop: adversarial fuzzing, prompt-injection hardening, latency benchmarks, overlay visual polish, and installer recovery hardening.
