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
| **Phase 8+** | Continuous Hardening, Fuzzing, Benchmarks & Polish Loop | 🔄 In Progress | Cycles 45–46: Fixed Windows held-`Esc` OS key auto-repeat false-triggering Double-`Esc` kill switch (`hotkeys.py`), upgraded `OllamaClient.health()` to match quantized tags (`qwen3.5:9b-q4_K_M`) and prefer exact configured model VRAM over sibling models in `/api/ps`, expanded Windows LOLBin deny rules (`mshta`, `regsvr32 /i:https://`, `icacls /grant|/reset|/remove`), fixed `SightlineOverlayWindow` to auto-deny active confirmation modals on `overlay.clear` or superseding `overlay.confirm` (zero stalled futures), and repainted Onboarding progress bar before synchronous Doctor checks (**304 tests**, **25+ consecutive green Windows CI runs**) |

## Metrics & Benchmarks
- **Official GitHub Releases:** ✅ **[`v0.1.1` (Latest)](https://github.com/colin515/Sightline/releases/tag/v0.1.1)** & **[`v0.1.0`](https://github.com/colin515/Sightline/releases/tag/v0.1.0)** live with `SightlineSetup.exe` + `SHA256SUMS.txt`
- **Test suite:** **304 tests** (303 Linux + 304 native Windows CI), 0 failed, 0 warnings (`diff_verifier.py` **100%**, `layout.py` **100%**, `models.py` **99%**, `qt_bridge.py` **98%**, `capture.py` **97%**, `safety.py` **94%**, `parser.py` **93%**, `overlay_app.py` **93%**)
- **Ruff / Mypy:** 0 ruff errors, 0 mypy errors (Linux + `--platform win32` + real Windows)
- **InstantRouter latency:** `0.0157 ms` mean / `0.0628 ms` p99 (target <2 ms, **0 screen captures**) — 130+ EN + DE/CH zero-LLM commands
- **2560×1440 → 1280×720 capture + mask + diff + JPEG:** **`7.54 ms` on Windows** / `9.02–11.45 ms` on Linux (target <15 ms; down from `97.84 ms`!)
- **UIA pruning (350 → 80 elements):** `5.89 ms`, ~827 tokens (reused on VLM turn 0 — zero duplicate UIA walk!)
- **Prompt, Qwen3, Homoglyph, LOLBin & Voice 60-scenario benchmark:** **`100.0%` (60/60)**, `0.38 ms` time-to-first-action
- **Live Ollama (`v0.40.25`) + `qwen3.5:0.8b` multimodal regression:** `bench/verify_live_ollama.py` `all_passed: true` — Guide Mode completes in **1 turn (`status: "done"`)** + hardcoded `SafetyGate` blocks prompt injection with 0 OS inputs
- **Live CPU STT:** Parakeet TDT 0.6B v3 ONNX CPU (~263 ms/utterance, offline SHA-256 verified) & faster-whisper int8 CPU verified on spoken WAVs
- **Windows CI (`windows-latest`):** ✅ GREEN (`51005997326` — **25 consecutive green Windows builds**, German+English `SightlineSetup.exe` real silent install → installed CLI verify → silent uninstall PASSED!)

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
- Cycle 8 — Multi-step `enable_thinking=True` auto-detection, background CPU Parakeet preload, active `[Esc×2]` pill badge, 350 ms anti-typeahead confirmation tests (GREEN Windows CI `50926721714`)
- `5376d0a` — Cycle 9: 64-bit Win32 clipboard/focus ctypes hardening, UIPI detection, synthetic hotkey exclusion, concurrent-goal cancellation, Parakeet→Whisper fallback, 150-test suite (GREEN Windows CI `50928930534`)
- `d29fc6d` — Cycles 10–11: Dashed amber Dry-Run overlay + click ripple, Qwen3 token & homoglyph defense, 300-case DPI fuzzing, `%LOCALAPPDATA%` Parakeet path fix, `UninstallSilent` guard, `SHA256SUMS.txt`, real silent `SightlineSetup.exe` E2E install/uninstall CI (GREEN Windows CI `50929721749`)
- `c29f45c` — Cycles 12–13: Live `qwen3.5` regression script, Guide Mode single-turn auto-completion, `HKCU\Environment` fallback in `doctor.py`, `OllamaClient` restart lock & `thinking_chars` telemetry, `v*` GitHub Release workflow, 169-test suite (GREEN Windows CI `50996607174`)
- `a06b9ad` — Cycles 14–15: Drive-mode click ripples wired end-to-end, automatic 14-day telemetry log rotation, Onboarding **Copy Diagnostics JSON** button, live `qwen3.5:0.8b` single-turn `status: "done"` confirmation, 172-test suite (GREEN Windows CI `50997486163`)
- `5202651` — Cycles 16–17: Dynamic multi-monitor hot-plug overlay geometry sync, deep `capture.py` password-redaction & `uia_tree.py` pruning tests, 52-scenario benchmark (`100.0%`), 176-test suite (GREEN Windows CI `50997988534`)
- `5f93493` — Cycles 18–19: Timing-safe `OverlayIPCServer` token validation, non-dict/bad-UTF-8 frame filtering, fail-safe mid-confirmation disconnect denial, `README.md` + walkthrough refresh, 178-test suite (GREEN Windows CI `50998442667`)
- `42cd295` — Cycles 20–21: Crash-atomic `SightlineConfig.save` (`os.replace`), live Ollama `/api/ps` VRAM residency in `SettingsDialog`, 1-char-chunk `<think>` parser stress tests, 181-test suite (GREEN Windows CI `50998883463`)
- `78a6828` — Cycles 22–23: EN + DE/CH ASR hesitation filler stripping, natural German verb-final scroll (`nach unten scrollen`), file-in-app `_OPEN_APP_RE` guard, `SightlineTrayApp` tests, 197-test suite (GREEN Windows CI `50999356373`)
- `0404c0f` — Cycles 24–25: Fixed PySide6 `QMenu` dangling-pointer bug in `SightlineTrayApp`, explicit 64-bit `CloseHandle` in `SingleInstanceLock`, German search-bar `DiffVerifier` detection, native Windows Named Mutex contention & VK resolution tests, 209-test suite (GREEN Windows CI `50999872267`)
- `6f00201` — Cycle 26: Explicit `focus_not_found` recovery feedback + unified EOF-flush error handling in `AgentLoop` (`agent_loop.py` 82%), truncation/error/stuck-breaker tests, 212-test suite (GREEN Windows CI `51000233071`)
- `20299f1` — Cycle 27: Added MIT `LICENSE`, local `SHA256SUMS.txt` in `installer/build_installer.ps1`, tagged `v0.1.0`
- `6e9862a` — Cycles 28–31: Single-pass Windows path escape unquoting, `wait 1s` parsing, unquoted `ask`/`done`, globally closest `place_callout_rect` (`layout.py` 100%), 64-bit `HMONITOR`/`OpenProcess` ctypes, bounded PTT buffer + float32 stereo downmix, dynamic multi-line `highlight` & confirmation modal height, `OllamaClient` EOF/loopback checks, `setup_runtime.ps1` cleanup/port 11434 diagnostics, `hotkeys.py` Ctrl+letter/PTT guard, and **official `v0.1.0` GitHub Release published** (GREEN Windows CI `51002375264` & `51002380578`)
- `36a3cf0` — Cycles 32–33: Complete 64-bit Win32 ctypes sweep (`GetKeyboardLayout`, `VkKeyScanExW` signed `c_short`, `EnumWindows`), `CREATE_NO_WINDOW` GUI console-flash elimination (`doctor.py`, `input_driver.py`), custom-dir `setup_runtime.ps1` lookup in `tray.py`, expanded `SafetyGate` (`rm --recursive`, Windows LOLBins, buffer reset on deny), Bearer/GitHub/sk-/JWT telemetry redaction, idempotent `_shutdown()` in `cli.py`, clean `DesktopRuntime` event-loop close, live `qwen3.5:0.8b` re-verified (`all_passed: true`) — 241 tests (GREEN Windows CI `51003358364`)
- `29b825f` — Cycles 34–36: `key="quoted value"` tokenizer & parser support (`parser.py` 93%), full `DesktopRuntime` PTT voice pipeline test coverage (`runtime.py` 87%), `VoiceConfig.max_record_seconds` wired into `PushToTalkRecorder`, German locale + MIT `LicenseFile` in `SightlineSetup.iss`, and expanded **60/60 (`100.0%`)** benchmark suite — 269 tests (GREEN Windows CI `51004167826`)
- `d81b6f8` — Cycle 37: Eliminated redundant turn-0 Windows UIA COM tree walk (~50–150 ms saved per VLM command) and skipped unnecessary 2560×1440 screen capture on coordinate-free `InstantRouter` commands (0 captures on instant actions) — 270 tests (GREEN Windows CI `51004634783`)
- `a2e1a4f` — Cycle 38 (`v0.1.1`): Strict `OperationMode.BACKGROUND` cursor non-hijacking, immediate Windows UIPI elevated-window guidance in `AgentLoop`, targeted-type click ripples, `DEC-011`–`DEC-012`, **official `v0.1.1` GitHub Release published** (GREEN Windows CI `51005042642` & `51005046475`) — 271 tests
- `16ce725` — Cycles 39–40: 4-attempt `OpenClipboard` lock retry + 60 ms Electron settle, CRLF `\r` skip + `\t` `VK_TAB` dispatch + PTT modifier guard on `hotkey()`, always-on-top focused `CommandPaletteDialog`, tray double-click launch, and live `update_ptt_hotkey` reload on Settings save (GREEN Windows CI `51005530459`) — 272 tests
- `24f40d3` — Cycles 41–42: Added E2E Scenarios G (German multi-field form + Windows path + password mask + auto `think=True`) & H (strict Background UIA-only workflow), expanded German/Swiss-German `InstantRouter` to 130+ EN + DE/CH zero-LLM commands (GREEN Windows CI `51005997326`) — 284 tests
- `e23070a` — Cycles 43–44: `MssScreenCapturer` hot-plug recovery & `close()`, bounded 256 KiB loopback-only `OverlayIPCClient` broken-pipe & fail-closed confirmation hardening, `Disk Space` check in `doctor.py`, icon generator tests, `diff_verifier.py` **100%** & `capture.py` **97%**, refreshed `README.md` & `walkthrough.md` — 296 tests
- Cycles 45–46 — Windows held-`Esc` auto-repeat kill-switch suppression (`hotkeys.py`), `OllamaClient.health()` quantized tag & exact-first `/api/ps` VRAM selection, extended LOLBin rules (`mshta`/`regsvr32`/`icacls`), `SightlineOverlayWindow` auto-deny on `overlay.clear` & superseding `overlay.confirm`, Onboarding progress repaint — **304 tests**

## Active Continuous Improvement Backlog
1. **Cycles 47–48 — Live Ollama Regression Re-Run, `bench/benchmark_suite.py` Expansion (65+ Scenarios) & `v0.1.2` Release Preparation:** Re-verify live `qwen3.5:0.8b` end-to-end, expand benchmark scenarios with LOLBins/quoted kwargs/German instant commands, audit `installer/setup_runtime.ps1` & `sightline/cli.py`, and publish `v0.1.2` once all CI runs are green!
2. **Cycles 49+ — Continuous Fuzzing, Adversarial Prompt Testing, Overlay Polish & Windows CI Verification.**
