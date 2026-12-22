# Sightline Engineering Decisions Log

This file records autonomous architectural and engineering decisions made during development so every trade-off is transparent and traceable.

---

## DEC-001: Native Ollama `/api/chat` Protocol over OpenAI-Compatible Shims
- **Date:** 2026-12-21
- **Decision:** Communicate directly with Ollama's native REST API (`http://127.0.0.1:11434/api/chat`, `/api/tags`, `/api/show`, `/api/ps`) using `httpx` async streaming with `trust_env=False` (bypassing system proxies on loopback).
- **Rationale:** Native `/api/chat` gives clean, first-class control over `think: false | true` (`enable_thinking`), `keep_alive`, `options.num_ctx`, `options.temperature`, exact token/timing metrics (`eval_count`, `prompt_eval_duration`, `eval_duration`), and live VRAM residency inspection via `/api/ps` (`size_vram` vs `size`) to guarantee `qwen3.5:9b` stays 100% inside 8 GB VRAM on RTX 3060 Ti.

## DEC-002: Dual Coordinate Model — UIA `#id` First + Qwen3.5 `norm1000` Fallback
- **Date:** 2026-12-21
- **Decision:** Prefer numbered Windows UI Automation IDs (`#1..#N`) for all interactive actions and overlay anchors, and use Qwen3.5's native `0–1000` normalized grid (`norm1000`) for coordinate-based actions/drawings, mapped cleanly to physical virtual-screen pixels with per-monitor DPI awareness (`PER_MONITOR_AWARE_V2`).
- **Rationale:** Reverse-engineering Freefall confirmed Qwen3.5 natively grounds on a `0–1000` coordinate grid. Combining `#id` targeting (with pre-click bbox re-verification and `SendInput` center fallback) with `norm1000` coordinate mapping eliminates both off-by-scale errors and UIA-patternless widget failures.

## DEC-003: Single-Language Python + PySide6 Architecture for Windows-Only Velocity & Reliability
- **Date:** 2026-12-21
- **Decision:** Build Brain, Win32/UIA Driver, CPU ONNX Voice STT, PySide6 Overlay, and System Tray in one cohesive typed Python 3.12 codebase packaged into a standalone `Sightline.exe` via PyInstaller and wrapped in Inno Setup (`SightlineSetup.exe`).
- **Rationale:** Freefall split its codebase across Python, Swift, and Rust, leaving Windows as a crippled headless preview without overlays, tray UI, Drive mode, or confirmation modals. A unified Python + PySide6 + `ctypes` Win32/UIA stack delivers full native Windows overlays (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE`), low-latency localhost IPC, zero runtime Python dependency for end users via PyInstaller, and 100% testability on both Linux Xvfb and real `windows-latest` CI.

## DEC-004: Clean Platform Abstraction Boundaries (`PlatformBackend`)
- **Date:** 2026-12-21
- **Decision:** Encapsulate Win32 `SendInput`, `UIAutomation`, `EnumDisplayMonitors`/`GetDpiForMonitor`, and global low-level hotkeys behind strict typed Protocol interfaces (`InputDriver`, `UIAProvider`, `ScreenCapturer`, `HotkeyListener`), with real Windows ctypes/COM implementations in `sightline/win32/` and deterministic high-fidelity simulated adapters for cross-platform E2E tests and `sightline simulate`.
- **Rationale:** Ensures zero runtime stubs on Windows while enabling full end-to-end automated testing on Linux headless CI and native Windows integration tests on GitHub Actions `windows-latest`.

## DEC-005: CPU-Only Parakeet TDT 0.6B v3 ONNX + `faster-whisper` Int8 Fallback
- **Date:** 2026-12-21
- **Decision:** Run `onnx-asr` / `onnxruntime` strictly with `CPUExecutionProvider` (and bounded intra-op thread count) for Parakeet TDT 0.6B v3 (`nemo-parakeet-tdt-0.6b-v3`), falling back automatically to `faster-whisper` (`small`/`base`, `compute_type="int8"`, `device="cpu"`). Never allocate GPU VRAM for STT.
- **Rationale:** RTX 3060 Ti has 8 GB VRAM; `qwen3.5:9b` (Q4_K_M ~6.6 GB + q4_0 KV cache) needs the full VRAM headroom. Keeping STT on the i5-11400F CPU guarantees zero OOM or CPU-offload stalls in Ollama.

## DEC-006: Post-Action `DiffVerifier` + Adaptive `enable_thinking` Escalation
- **Date:** 2026-12-21
- **Decision:** Every mutating action (`click`, `double_click`, `type`, `hotkey`) is verified by combining UIA tree hash diff, local target-patch perceptual diff, and global frame diff. Fast single-step turns run with `enable_thinking=False`; on a detected no-op, focus failure, unsubmitted field, or spatial oscillation, the orchestrator automatically injects structured corrective feedback and toggles `enable_thinking=True` for recovery.
- **Rationale:** Keeps normal turns snappy (<2s on RTX 3060 Ti) while breaking the blind retry loops observed in Freefall.

## DEC-007: Overlay Rendering Safety & Collision Avoidance
- **Date:** 2026-12-21
- **Decision:** Apply `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on Windows so screen captures never see Sightline's own overlay. Run deterministic bounding-box collision avoidance on callout/label cards so annotations stay on-screen and never occlude each other or their target UI controls. Reject any overlay text attempting to solicit passwords/PINs/2FA codes.
- **Rationale:** Prevents visual feedback loops during multi-turn execution, keeps Guide mode readable even on dense 1440p layouts, and defends against webpage prompt injection.

## DEC-008: 64-Bit Win32 Clipboard/Window Safety & Synthetic Hotkey Exclusion
- **Date:** 2026-12-21
- **Decision:** Explicitly declare 64-bit `c_void_p`/`c_size_t`/`HWND` ctypes signatures on all Win32 clipboard (`GlobalAlloc`/`GlobalLock`/`GetClipboardData`/`SetClipboardData`) and window focus APIs, guard `double_click`/`type_text` against held PTT modifiers, detect UIPI partial `SendInput` returns, filter `SIGHTLINE_INPUT_TAG` events in `GlobalHotkeyListener` via `win32_event_filter`, and automatically fall back from Parakeet ONNX to `faster-whisper` CPU on runtime inference errors.
- **Rationale:** Without explicit 64-bit `restype`, ctypes truncates x64 HGLOBAL pointers to 32-bit `c_int` during long clipboard pastes (`>=80` chars). Filtering Sightline's own tagged synthetic `SendInput` events guarantees automated `Esc` or `Ctrl+Space` actions never self-trigger the kill switch or push-to-talk.

## DEC-009: Qwen3 Token/Homoglyph Defense & Real Silent Installer E2E CI
- **Date:** 2026-12-21
- **Decision:** Neutralize Qwen3 chat-template control tokens (`<|im_start|>`, `<|im_end|>`, `<|endoftext|>`, `<think>`) in UIA text sanitization, fold Cyrillic/Greek homoglyphs inside `SafetyGate` shell and UI-button rules, store Parakeet V3 strictly under `%LOCALAPPDATA%\Sightline\models\stt` regardless of custom install dir, and execute a real silent install → installed CLI verification → silent uninstall E2E smoke test of `SightlineSetup.exe` on every `windows-latest` CI run.
- **Rationale:** Defends against webpage-embedded Qwen3 template smuggling and homoglyph button spoofing (`Dеlеtе Account`), and proves the actual shipped `SightlineSetup.exe` installs, runs, and uninstalls cleanly on real Windows.

## DEC-010: Single-Turn Guide Mode Auto-Completion & HKCU Env Fallback
- **Date:** 2026-12-22
- **Decision:** When `OperationMode.GUIDE` draws one or more valid visual annotations cleanly (`draw_box`, `draw_arrow`, `highlight`, `callout`) without errors and the local VLM omits a trailing `done "..."` line, auto-complete cleanly in 1 turn rather than running a redundant Turn 2. In `doctor.py`, fall back to Windows `HKCU\Environment` registry reads for `OLLAMA_*` variables when unset in the current shell. Guard `OllamaClient.try_restart_ollama` with an `asyncio.Lock`.
- **Rationale:** Discovered during live `qwen3.5:0.8b` regression testing (`bench/verify_live_ollama.py`): because Guide Mode does not mutate screen state and Sightline's overlay is excluded from capture (`WDA_EXCLUDEFROMCAPTURE`), a second VLM turn receives an identical frame and wastes latency. HKCU fallback removes false-positive warnings immediately after installation before a Windows sign-out.

## DEC-011: Complete 64-Bit Win32 ctypes Audit, Strict Background-Mode Cursor Isolation & UIPI Escalation
- **Date:** 2026-12-22
- **Decision:** Explicitly declare 64-bit `argtypes`/`restype` on every Win32 `ctypes.windll` call across the entire repository (`HMONITOR`, `HWND`, `HKL`, `HANDLE`, signed `c_short` on `VkKeyScanExW`, `OpenProcess`/`QueryFullProcessImageNameW`/`CloseHandle`, `EnumWindows`, `EnumDisplayMonitors`), pass `CREATE_NO_WINDOW` (`0x08000000`) on all non-interactive GUI subprocess calls (`nvidia-smi`, `cmd /c start`), strictly forbid `OperationMode.BACKGROUND` from falling back to physical `SendInput` mouse/keyboard hijacking when `#id`/UIA patterns are unavailable, and immediately surface Windows UIPI (`last_uipi_blocked`) as an actionable Administrator guidance prompt instead of burning VLM retry turns.
- **Rationale:** Eliminates x64 handle truncation crashes, prevents jarring black console flashes from the windowed `Sightline.exe` tray app, guarantees Background mode honors its non-hijacking contract, and prevents wasted loops against elevated Windows UAC/Admin windows.

## DEC-012: Zero-Capture InstantRouter Fast Path & Turn-0 UIA Snapshot Reuse
- **Date:** 2026-12-22
- **Decision:** Skip 2560×1440 screen capture and JPEG encoding completely when `InstantRouter` handles coordinate-free commands (`scroll`, `hotkey`, `focus`, `clear_overlays`), and reuse the initial `UISnapshot` on Turn 0 of the VLM loop instead of walking the foreground Windows UIA COM tree twice.
- **Rationale:** Saves ~10–15 ms on every instant voice/text command (0 screen captures) and ~50–150 ms of redundant Windows UIA COM traversal on Turn 0 of every VLM command while preserving full `SafetyGate` foreground-process context.


## DEC-013 • Fail closed on lost targets and malformed streams

Keep foreground HWND and UIA runtime ID through pruning. Reject replacement controls, recheck after confirmation, and require a separate UIA submit button in Background. Abort malformed streams to avoid joining fragments into a new command.

## DEC-014 • Separate installation and runtime readiness
Return code 10 for an incomplete runtime after app installation. Preserve partial downloads and safe offline smoke checks. CLI runs deny actions needing interactive confirmation.

## DEC-015 • Input surfaces and geometry
Keep the full desktop window transparent to input. Give the confirmation card and draggable pill separate small input windows. Reserve all visible targets before placing cards and bound each card to its own display.

## DEC-016 • Test evidence
Keep desktop scenes and hardware fixtures separate from measured test data. Run the full online install on a fresh Windows runner for manual dispatch or a commit marked [verify-runtime]. Verify the artifact hash, model tag, quantization, environment and Doctor report.

## DEC-017 • Stop takes precedence over queued work
Use a generation counter to invalidate stale transcriptions and submissions. Only a fresh request can rearm the runtime. Limit inference to loopback, and use model-specific residency data. Keep optional Windows and IPC failures in debug logs.

## DEC-018 • Bootstrap provenance
Load the Windows PowerShell inbox modules explicitly. Keep Authenticode validation mandatory and generate a fresh Doctor report on each installation.

## DEC-019 • Worker-Thread COM, Background Identity & ShellExecuteW App Paths
Wrap `Win32InputDriver.background_invoke` and `background_set_value` in `UIAutomationInitializerInThread()` so COM/UIA calls from the `sightline-brain` daemon thread never fail with `CoInitialize has not been called`, and re-verify `element.runtime_id` before invoking or mutating values. In `focus_window`, prefer `os.startfile` (`ShellExecuteW`) for known app launches so Windows App Paths (`chrome.exe`, `msedge.exe`, `firefox.exe`, `winword.exe`, `excel.exe`, `outlook.exe`) and URI schemes (`ms-settings:`) resolve cleanly without `cmd.exe` flashes.

## DEC-020 • Focus-Renumbering-Immune DiffVerifier, Authenticated IPC Handshake & `done` Anti-Phishing
Match post-action typing targets in `DiffVerifier` by `(runtime_id, window_handle)` and `(role, name, rect)` before falling back to `#id`, so clicking `#2` (re-sorting it to `#1` in `uia_after`) still verifies text entry and detects unsubmitted search fields accurately. Require an authenticated `ipc.hello` / `ipc.hello_ack` handshake before adding TCP sockets to `OverlayIPCServer._writers` (blocking unauthenticated local eavesdropping on broadcasts), clear `_writer` on server disconnect so `is_connected` flips immediately, and synchronously enqueue `overlay.confirm_cancel` when `request_confirmation()` is cancelled. Extend `asks_for_secret()` anti-phishing enforcement to the `done` verb as well as `ask` and overlay labels.

## DEC-021 • Multi-Monitor Foreground Auto-Capture & Live Reconfiguration
When `AgentLoop.run()` is called with the default `monitor_index=0` on a multi-monitor Windows desktop, automatically detect which monitor hosts the foreground UIA window (focused control first, then majority of interactive element centers) and capture + map coordinates against that monitor so secondary/negative-coordinate displays work out-of-the-box. Wire `QScreen.geometryChanged` / `logicalDotsPerInchChanged` for live DPI/resolution sync, rebuild `OllamaClient._client` when `config.base_url` is edited in Settings, and use unique PID+UUID temp files in `SightlineConfig.save()` for concurrency-safe Windows atomic writes.


