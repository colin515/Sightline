# Sightline Development Progress

> Live status log updated after every phase and continuous improvement cycle.

## Phase Status

| Phase | Description | Status | Notes |
|---|---|---|---|
| **Phase 1** | Deep Reverse-Engineering of Freefall (`v0.3.0`) | ✅ Completed | Audited in `docs/FREEFALL_AUDIT.md`; key Qwen3.5 `norm1000`, Windows UIA/SendInput, safety, and overlay gaps documented |
| **Phase 2** | Architecture & Repository Design | ✅ Completed | Designed `docs/ARCHITECTURE.md`, `pyproject.toml`, config schema, typed models & interfaces |
| **Phase 3** | Core Modules (Brain, Voice, Overlay, Win32, Tray/CLI) | ✅ Completed | All subsystems implemented with strict typing and zero stubs |
| **Phase 4** | Real Sandbox Testing, Live Models, Headless Qt GUI & E2E Sims | 🔄 In Progress | Installing deps, running real Qt/Xvfb overlay tests, STT tests, and E2E sims |
| **Phase 5** | Single All-in-One Windows Installer (`SightlineSetup.exe`) | ⏳ Pending | PyInstaller + Inno Setup + PowerShell runtime bootstrapper |
| **Phase 6** | Real Windows CI Build & Verification (`windows-latest`) | ⏳ Pending | Native Windows tests + `SightlineSetup.exe` Actions artifact |
| **Phase 7** | Polished README & First-Run Onboarding UX | ⏳ Pending | — |
| **Phase 8+** | Continuous Hardening, Fuzzing, Benchmarks & Polish Loop | ⏳ Pending | — |

## Metrics & Benchmarks
- **Test suite:** Not yet run
- **Coverage:** —
- **Ruff / Mypy:** —
- **Windows CI (`windows-latest`):** Not yet configured
- **`SightlineSetup.exe` Artifact:** Not yet built

## Commit History
- *(Phase 1 initial commit pending)*

## Backlog / Next Actions
1. Design clean modular architecture in `docs/ARCHITECTURE.md` and commit project skeleton.
2. Implement `sightline/brain/` (`instant.py`, `uia_tree.py`, `capture.py`, `parser.py`, `ollama_client.py`, `diff_verifier.py`, `safety.py`, `agent_loop.py`).
3. Implement `sightline/win32/`, `sightline/voice/`, `sightline/overlay/`, `sightline/ui/`, `sightline/cli.py`.
4. Install dependencies, test real PySide6 rendering under Xvfb, test real ONNX STT on synthesized WAVs, test Ollama API compatibility, and run full E2E simulation suite.
5. Package with PyInstaller + Inno Setup and verify green `windows-latest` GitHub Actions CI + `SightlineSetup.exe` artifact.
6. Enter continuous improvement loop: adversarial fuzzing, prompt-injection hardening, latency benchmarks, overlay visual polish, and installer recovery hardening.
