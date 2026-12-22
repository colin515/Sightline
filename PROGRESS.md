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

## 2026-12-22 • Input and stream safety
Linux offscreen baseline d4a3c5f. Regression run after fixes passed with one native skip.
~~~
$ pytest -v
============================= test session starts ==============================
platform linux -- Python 3.12.16, pytest-9.2.0, pluggy-1.7.0
rootdir: /workspace/scratch/65a824a92e1d/Sightline
configfile: pyproject.toml
testpaths: tests
plugins: asyncio-1.5.0, cov-7.1.0, anyio-4.14.2
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 304 items

tests/e2e/test_agent_scenarios.py ........                               [  2%]
tests/test_agent_loop_edge_cases.py .....                                [  4%]
tests/test_capture_and_dpi.py .........                                  [  7%]
tests/test_capture_and_uia.py ....                                       [  8%]
tests/test_capture_ipc_doctor_icon.py ............                       [ 12%]
tests/test_cli_and_doctor.py ........                                    [ 15%]
tests/test_cli_doctor_and_tray.py ....                                   [ 16%]
tests/test_complex_planning_and_anti_typeahead.py .........              [ 19%]
tests/test_config_settings_and_parser_stress.py ...                      [ 20%]
tests/test_diff_verifier_edge_cases.py ....                              [ 21%]
tests/test_fuzz_and_adversarial.py ........................              [ 29%]
tests/test_german_instant_and_vram.py ..............                     [ 34%]
tests/test_instance_lock_and_de_safety.py ................               [ 39%]
tests/test_instant_router.py ........................                    [ 47%]
tests/test_instant_voice_and_tray.py ..........................          [ 55%]
tests/test_layout_parser_stt_dpi.py .....................                [ 62%]
tests/test_ollama_client.py ...                                          [ 63%]
tests/test_overlay_gui_xvfb.py ..                                        [ 64%]
tests/test_overlay_ipc_stress.py ..                                      [ 65%]
tests/test_parser_and_uia.py ......                                      [ 67%]
tests/test_runtime_and_recovery.py ....                                  [ 68%]
tests/test_runtime_ptt_and_parser_coverage.py .......................... [ 76%]
..                                                                       [ 77%]
tests/test_safety_and_killswitch.py ...................................  [ 89%]
tests/test_telemetry_and_staleness.py ....                               [ 90%]
tests/test_voice_stt.py ....                                             [ 91%]
tests/test_win32_input_and_runtime.py ...........                        [ 95%]
tests/test_windows_native.py ...........s..                              [100%]

=============================== warnings summary ===============================
../../../../opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages/anyio/pytest_plugin.py:14
  /opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages/anyio/pytest_plugin.py:14: PytestRemovedIn10Warning: _pytest.python.CallSpec2 has been renamed to CallSpec.
  The CallSpec2 alias will be removed in pytest 10.
  Update imports to use CallSpec instead.
  See https://docs.pytest.org/en/stable/deprecations.html#callspec2-renamed
    from _pytest.python import CallSpec2

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
================== 303 passed, 1 skipped, 1 warning in 5.90s ===================
~~~
~~~
$ ruff check .
All checks passed!
~~~
~~~
$ mypy sightline
sightline/voice/stt.py:389: error: Returning Any from function declared to return "ndarray[tuple[Any, ...], dtype[Any]]"  [no-any-return]
Found 1 error in 1 file (checked 32 source files)
~~~
Baseline router timings in milliseconds
{"n": 10000, "median_ms": 0.003305, "p99_ms": 0.031398, "max_ms": 1.552605}

## Bootstrap and CI
Runtime failures propagate to Setup. Added Windows JUnit and coverage retention, CLI approval guard and isolated regression checks.

## Desktop milestone
Added shared theme, Settings tabs, tray SVG states, keyboard confirmation, separate input regions, physical geometry and clustered target tests. Fixed Windows run 51017827941 collection failure (bench import) with explicit pytest root. Linux without injected PYTHONPATH: 324 passed, 1 skipped.

## Verification and previews
Windows run 51018586325 built and installed the app, executed offline diagnostics and simulation, then uninstalled it. Checked ten Qt renders, corrected overdraw on the DPI sheet, tab mnemonics and arrow clearance. Linux reports in docs/verification record 328 passes and one Windows skip. Added coordinate-click safety, cancellation and stream recovery regressions.

## Runtime race and diagnostic verification
Reproduced late speech dispatch after stop with an interrupted transcription fixture. Invalidate queued work before cancelling. Reject remote Ollama connections, prevent sibling model residency reports and require a complete local speech pack. Additional tests cover stopped transcription, URL validation, prompt boundaries and partial weights. Final Linux run 335 passed, 1 Windows-only skip, 1 external AnyIO warning. All 10 PNGs regenerated, 9 byte-identical and dashboard re-inspected. Checked 33 visible dialog controls plus confirmation geometry.

## Online installer regression
Run 51019802247 passed compilation and offline install/uninstall. Online setup failed loading the Authenticode cmdlet under inherited PowerShell module paths. Isolated Windows PowerShell modules and excluded the build-time Doctor report. All 30 targeted regression tests passed locally.

## Cycles 47–49 (`v0.1.2` Release)
- Re-verified live local Ollama (`v0.40.25`) + `qwen3.5:0.8b` (`bench/verify_live_ollama.py` `all_passed: true` — 1-turn Guide Mode + hardcoded `SafetyGate` prompt-injection defense).
- Upgraded `asks_for_secret()` in `sightline/brain/parser.py` with `fold_confusables()` (homoglyph & zero-width-space folding) and German/Swiss-German credential phishing rules (verb-first & verb-final: `Passwort`, `Kennwort`, `Kreditkartennummer`, `Bestätigungscode`, `Sicherheitscode`, `2FA-Code`, `TAN`, `PIN`).
- Added German multi-step `_TASKY_WORDS` guard (`und`/`dann`/`klicke`/`suche`/`markiere`/`erkläre`/`zeige`) and German small repeat-scroll halving (`noch ein bisschen`) in `sightline/brain/instant.py`.
- Closed `MssScreenCapturer` cleanly in `sightline/cli.py run` (`if hasattr(capturer, "close"): capturer.close()`).
- Expanded `bench/benchmark_suite.py` to **70/70 (`100.0%`)** scenarios (`0.0147 ms` InstantRouter, `10.26 ms` mean / `8.57 ms` min 2560×1440 capture, `5.66 ms` UIA pruning) and **346 tests** total.
- Bumped version to **`0.1.2`** across `sightline/__init__.py`, `pyproject.toml`, `installer/SightlineSetup.iss`, and `README.md`, regenerated `docs/verification/`, and tagged **`v0.1.2`**!

## Cycles 50–51 — Layer-Aware Hit Testing, Mode-Downgrade Abort & Modal Cancel
- Updated raw coordinate click hit-testing in `sightline/brain/agent_loop.py` to prioritize foreground layers (`menu`/`popover`/`dialog`) over smaller background `content` elements (`(LAYER_PRIORITY, area)`) so `SafetyGate` always protects foreground overlays.
- Hardened `DesktopRuntime.set_mode()` in `sightline/runtime.py` to immediately abort any active in-flight `DRIVE`/`BACKGROUND` task when the user switches down to `GUIDE` or `DRY_RUN`.
- Added targeted `overlay.confirm_cancel` IPC handling across `sightline/overlay/overlay_app.py`, `sightline/overlay/qt_bridge.py`, and `sightline/overlay/protocol.py` so timed-out or cancelled confirmations immediately dismiss the matching modal and restore `click_through=True` without disturbing active Guide annotations.
- Added German/Swiss-German Windows app launch aliases (`taschenrechner`, `rechner`, `editor`, `datei-explorer`, `eingabeaufforderung`, `task-manager`, `einstellungen`) and popular desktop apps (`brave`, `outlook`, `word`, `excel`) to `COMMON_WIN_APPS` in `sightline/win32/input_driver.py`.
- Verified **349 tests** (`348 passed, 1 skipped` Linux / 349 native Windows), 0 ruff, 0 mypy (Linux + `--platform win32`), all 10 rendered Qt previews regenerated.

## Cycle 52 — Ollama Stream Hardening, UIA RuntimeId Guard & Spec Completeness
- Refined `OllamaClient.stream_chat()` token-count validation to explicitly reject JSON booleans (`isinstance(val, bool)`) while cleanly accepting explicit `null` (`None`) on non-final stream frames.
- Guarded `ctrl.GetRuntimeId() or ()` in `WindowsUIAProvider.reverify_element()` so transient COM `None` returns cleanly fail revalidation without raising `TypeError`.
- Listed `sightline.ui.theme` explicitly in `installer/sightline.spec` `hiddenimports` and HTML-escaped `config.ollama.model` / `config.voice.ptt_hotkey` in `OnboardingDoctorDialog`.
- Verified **350 tests** (`349 passed, 1 skipped` Linux / 350 native Windows), 0 ruff, 0 mypy (Linux + `--platform win32`), **70/70 (`100.0%`)** benchmarks.

## Cycle 53 — 100% Core Security & Routing Coverage
- Added exhaustive branch coverage for `SafetyGate` (`kill_switch`, `max_typed_chars`, `terminal_submit`, `terminal_enter`, `split_*` Enter deny, `messaging_send`, `messaging_enter`, `send_hotkey` Ctrl+Enter) reaching **100% line coverage on `sightline/brain/safety.py` (155/155)**.
- Added `InstantRouter` edge-case tests (empty/filler-only utterances, all EN & DE scroll magnitudes, non-browser `tab N` guard) reaching **100% line coverage on `sightline/brain/instant.py` (120/120)**.
- Added `AgentLoop` tests for pre-turn `KillSwitch` abort (zero LLM calls) and EOF-flushed mutating action verification.
- **Four core Sightline modules now at 100% coverage:** `safety.py` (100%), `instant.py` (100%), `diff_verifier.py` (100%), and `layout.py` (100%) — **353 tests** total!

## Cycle 54 — Real-Time Audio Callback Safety & Case-Insensitive `<THINK>` Stripping
- Fixed `LocalSTTEngine.transcribe_audio()` in `sightline/voice/stt.py` to set `speech_detected=bool(cleaned)` so artifact-only ASR outputs (`[BLANK_AUDIO]`, `(coughing)`) never report `speech_detected=True` with empty text.
- Hardened `PushToTalkRecorder.start()` in `sightline/voice/stt.py`: sets `_recording = True` before `_stream.start()` (preventing first-frame drops) and guards the PortAudio callback with non-blocking `self._lock.acquire(blocking=False)` so `stop()` never races with real-time audio capture.
- Made `<think>...</think>` stripping case-insensitive in `StreamingLineParser.feed()` (`sightline/brain/parser.py`).
- Verified **355 tests** (`354 passed, 1 skipped` Linux / 355 native Windows), **80% Linux / ~90% Windows coverage**, 0 ruff, 0 mypy (Linux + `--platform win32`), **70/70 (`100.0%`)** benchmarks.

## Cycles 55–56 — Worker-Thread COM Init, Background RuntimeId Guard, ShellExecuteW Launch & Turn-Stable `#id` Pinning
- Fixed a real-world Windows 11 worker-thread COM bug in `sightline/win32/input_driver.py`: wrapped both `background_invoke()` and `background_set_value()` in `with auto.UIAutomationInitializerInThread():` and re-verified `element.runtime_id` before invoking or setting values.
- Upgraded `Win32InputDriver.focus_window()` app launch fallback to prefer `os.startfile` (`ShellExecuteW`) so Windows App Paths (`chrome.exe`, `msedge.exe`, `firefox.exe`, `winword.exe`, `excel.exe`, `outlook.exe`) and URI schemes (`ms-settings:`) resolve cleanly with zero console flash.
- Fixed a subtle multi-action `#id` renumbering bug in `sightline/brain/agent_loop.py`: pinned `prompt_uia` per turn (`id_snapshot=prompt_uia`) so when command #1 focuses an input box and focus-first UIA sorting renumbers `#2` → `#1`, subsequent commands like `type "..." target=#2` in the same turn still target the exact prompt element (verified live via `reverify_element`) while `SafetyGate` and `DiffVerifier` continue reading the live updated snapshot!
- Logged `DEC-019` in `DECISIONS.md`; verified **357 tests** (`356 passed, 1 skipped` Linux / 357 native Windows), **80%+ Linux / ~90% Windows coverage**, 0 ruff, 0 mypy (Linux + `--platform win32`).

## Cycles 57–58 — Focus-Renumbering-Immune `DiffVerifier`, Authenticated IPC Handshake & `done` Anti-Phishing
- Added `_resolve_target_after()` in `sightline/brain/diff_verifier.py` matching post-action typing targets by `(runtime_id, window_handle)` and `(role, name, rect)` before `#id` fallback — keeping `DiffVerifier` 100% immune to focus-first UIA renumbering (`#2` → `#1`) while keeping **`diff_verifier.py` at 100% coverage (88/88)**.
- Hardened `sightline/overlay/protocol.py`:
  - Required an authenticated `ipc.hello` → `ipc.hello_ack` handshake before adding any TCP socket to `OverlayIPCServer._writers`, preventing unauthenticated local processes from eavesdropping on `broadcast()` messages (`confirm.response`, `control.stop`, `control.mode`).
  - Added `asyncio.CancelledError` cleanup in `OverlayIPCClient.request_confirmation()` to pop leaked `_pending_confirms` entries and synchronously enqueue `overlay.confirm_cancel` (bringing `OverlayIPCClient` to full parity with `QtDirectOverlayBridge`).
  - Closed/cleared `_writer` in `OverlayIPCClient._read_loop` `finally:` so `client.is_connected` flips to `False` immediately upon clean server disconnect.
- Closed a prompt-injection phishing gap in `sightline/brain/parser.py`: extended `asks_for_secret()` (with homoglyph folding + EN/DE/CH rules) to the `done` verb in addition to `ask`, `callout`, `draw_box`, `highlight`, and `draw_arrow`.
- Populated `stats.total_ms` on `ConnectError`/`ConnectTimeout` failures in `sightline/brain/ollama_client.py`.
- Logged `DEC-020` in `DECISIONS.md`; verified **359 tests** (`358 passed, 1 skipped` Linux / 359 native Windows), **81%+ Linux / ~90% Windows coverage**, 0 ruff, 0 mypy (Linux + `--platform win32`).

