# Sightline

> **100% Local, \$0, Windows-Native Desktop AI Assistant powered by Ollama (`qwen3.5:9b`) and CPU-only OpenAI Whisper small.**

Sightline sees your screen, reads the Windows UI Automation accessibility tree, draws crisp click-through anti-aliased overlays directly over any Windows app without stealing focus, accepts local push-to-talk voice commands, and controls apps safely through a hardcoded Python `SafetyGate` + global **Double-`Esc`** kill switch.

**Zero cloud APIs. Zero telemetry. One single installer (`SightlineSetup.exe`).**

---

## One-Click Install (Windows 10 / 11 x64)

1. Download **`SightlineSetup.exe`** (and optional `SHA256SUMS.txt`) from the latest [GitHub Release (`v0.1.4`)](https://github.com/colin515/Sightline/releases/latest) or the latest green **`Windows Build, Test & Installer`** run in [GitHub Actions](https://github.com/colin515/Sightline/actions) (`SightlineSetup-Windows-x64` artifact).
2. Run **`SightlineSetup.exe`** (English & German installer UI, MIT licensed) — zero manual terminal setup required. It automatically:
   - Installs standalone **`Sightline.exe`** (GUI tray + overlay) and **`SightlineCLI.exe`** (console diagnostics/CLI) to `%LocalAppData%\Sightline` (no Python required, full CPU Voice STT bundled) + Start Menu & optional Desktop/Startup shortcuts.
   - Detects your NVIDIA GPU & VRAM (`nvidia-smi` / WMI) and checks available disk space (~10 GB recommended).
   - Silently installs **Ollama for Windows** if not already installed.
   - Configures persistent **8 GB VRAM** optimization environment variables and restarts Ollama cleanly:
     - `OLLAMA_KV_CACHE_TYPE=q4_0`
     - `OLLAMA_NUM_PARALLEL=1`
     - `OLLAMA_MAX_LOADED_MODELS=1`
   - Pulls **`qwen3.5:9b`** (resumable retry on network drops).
   - Downloads & SHA-256 verifies **OpenAI Whisper small (int8 CPU)** speech files into `%LocalAppData%\Sightline\models\stt\`.
   - Runs `SightlineCLI.exe doctor --json` and opens **Set up Sightline**, where you can check local services, set up models, try Guide mode, or copy the diagnostics report.

> Every push to `main` compiles `SightlineSetup.exe` on `windows-latest` and runs an automated **end-to-end silent install → installed CLI verification → silent uninstall** smoke test. Pushing a `v*` tag automatically publishes a GitHub Release with `SightlineSetup.exe` and `SHA256SUMS.txt`.

---

## Architecture

```mermaid
flowchart LR
    Voice["Push-to-Talk (Ctrl+Space)<br/>Whisper small (CPU int8)"] --> Instant["InstantRouter<br/>130+ EN & DE/CH Zero-LLM, Zero-Capture (<1 ms)"]
    Voice -. "Speculative Warm-Up" .-> Ollama["Local Ollama<br/>qwen3.5:9b (Q4_K_M + q4_0 KV)"]
    Instant -- "Matched" --> Safety["Hardcoded SafetyGate<br/>Modes + LOLBin/Shell/Homoglyph Defense + Double-Esc"]
    Instant -- "Complex Goal" --> Loop["AgentLoop Orchestrator<br/>Turn-0 UIA Reuse + 1-Turn Guide + think=True"]
    Capture["Screen Capture (mss)<br/>1280px (~7.5 ms) + Hot-Plug Retry + Password Mask"] --> Loop
    UIA["Windows UIA Tree (#1..#N)<br/>Focus + Qwen3 Token Sanitizer + Pre-Click Re-Verify"] --> Loop
    Loop <--> Ollama
    Ollama -- "Streaming Tokens" --> Parser["StreamingLineParser<br/>14 Strict Verbs + norm1000 + Paths"]
    Parser --> Safety
    Safety -- "Approved Input" --> Win32["Win32 SendInput + Strict UIA Background<br/>100% 64-Bit ctypes + Clipboard Retry + UIPI Guidance"]
    Safety -- "Annotations / Ripples / Confirm Card" --> Overlay["PySide6 Click-Through Overlay<br/>WDA_EXCLUDEFROMCAPTURE + Hot-Plug Monitor Sync"]
    Win32 --> Verifier["DiffVerifier<br/>UIA Hash + Crop & Frame Diff -> think=True"]
    Verifier --> Loop
```

---

## Hardware & 8 GB VRAM Optimization (RTX 3060 Ti Baseline)

| Component | Target Budget | How Sightline Keeps It Fast & Inside 8 GB VRAM |
|---|---|---|
| **`qwen3.5:9b` (Q4_K_M + vision projector)** | ~6.6 GB VRAM | Loaded locally via native Ollama `/api/chat` (`keep_alive="15m"`), auto-restarts on loopback crash, verified 100% GPU-resident via `/api/ps` |
| **KV Cache (`num_ctx=8192`)** | ~0.5–0.8 GB VRAM | `OLLAMA_KV_CACHE_TYPE=q4_0`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` (checked via env + Windows `HKCU\Environment`) |
| **Adaptive Thinking Latency** | Fast turns vs Recovery | `think: false` (`temperature=0.1`) for snappy single-step actions + 1-turn Guide Mode auto-completion; automatically enables `think: true` for multi-step chains and `DiffVerifier` recovery |
| **Speech-to-Text (OpenAI Whisper small)** | **0 MB VRAM** | Multilingual speech recognition via faster-whisper on CPU. Setup verifies the model files and Sightline preloads them locally. |
| **Display & DPI** | Any resolution / 100%–200% DPI | `PER_MONITOR_AWARE_V2` manifest, 2560×1440 → 1280×720 in **~7.5 ms** on Windows, automatic `mss` hot-plug recovery, bidirectional `norm1000` ↔ physical multi-monitor coordinates |

---

## How Sightline Improves on Freefall (`v0.3.0`)

See [`docs/FREEFALL_AUDIT.md`](docs/FREEFALL_AUDIT.md) for the full technical breakdown. Highlights:

- **First-Class Windows Native GUI & Overlays:** Freefall's Windows client is a headless dry-run CLI with no screen drawing ("macOS only") and auto-denies all confirmations. Sightline ships a full PySide6 click-through multi-monitor overlay (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE` so captures never see Sightline's own UI), thin amber Dry-Run previews, animated click ripples, 350 ms anti-typeahead interactive confirmation modals, system tray (double-click to open Command Palette), live hotkey reloading, and working **Drive** mode.
- **Always-On Windows UIA + Pre-Click Re-Verification:** Extracts prioritized `#1..#N` UIA elements across all modes, reuses the initial snapshot on turn 0 (saving ~50–150 ms per VLM task), skips screen capture altogether on coordinate-free instant commands, supports `click #id right`, `double_click #id`, and `type "..." submit=true target=#id`, re-verifies bounds before acting, and enforces strict non-hijacking cursor isolation in **Background** mode.
- **Eliminates Missed Clicks, Broken Double-Clicks & Unsubmitted Forms:** Calibrated 45 ms Win32 `SendInput` double-clicks, PTT modifier-release guards, exact notch scrolling (fixing Freefall's 3× Python scroll bug), 100% 64-bit-safe Win32 ctypes & 4-attempt clipboard retry with save/restore for long text, CRLF/Tab/UTF-16 emoji typing, immediate Windows UIPI Administrator guidance, synthetic `SIGHTLINE_INPUT_TAG` hotkey exclusion, and post-action **`DiffVerifier`** (UIA tree hash + local target crop diff + global frame diff + spatial oscillation breaker).
- **Hardened Against Windows Shell Obfuscation, LOLBins, Homoglyphs & Webpage Prompt Injection:** De-obfuscates `^` carets, PowerShell backticks, quote concatenation (`'Remove'+'-Item'`), `-EncodedCommand`, Windows LOLBins (`certutil -urlcache`, `bitsadmin /transfer`, `net user /delete`, `takeown /f`), split-typed commands across turns, folds Cyrillic/Greek homoglyphs (`Dеlеtе Account`, `rм -rf`), neutralizes Qwen3 `<|im_start|>`/`<|im_end|>` token smuggling, protects EN + German/Swiss-German destructive UI actions, masks UIA `IsPassword` rectangles in screenshots, redacts Bearer/GitHub/JWT secrets from logs, and rejects overlay phishing text.

---

## Safety Modes & Hotkeys

| Mode | Mouse / Keyboard Input | Overlay Annotations | Best For |
|---|---|---|---|
| **`guide`** *(default)* | **Hard-blocked in code** | Thin outlines, straight arrows, dimmed spotlights, compact tags | Learning complex UIs, visual tutorials, zero-risk guidance |
| **`dry_run`** | **None (visual preview only)** | Thin amber preview boxes & action labels | Testing new workflows safely before executing |
| **`background`** | **Strictly** Windows UIA `Invoke`/`Value` patterns (never hijacks cursor) | Status pill + annotations | Clicking/filling controls without touching your physical mouse |
| **`drive`** | Full Win32 `SendInput` + UIA + `DiffVerifier` | Full annotations + click ripples + interactive Confirm modal | Full hands-free local automation |

### Changing a command while Sightline works

Hold **Ctrl + Space** again to stop the current task immediately. Speak the replacement and release the keys. Transcription runs locally. The new command starts after recognition, so response time depends on your CPU and model speed.

For hands-free interruption, turn on **Settings → Voice & hotkeys → Interrupt by voice**. Start the first task with push-to-talk. During that task Sightline listens for another utterance, stops on sustained microphone activity and transcribes after about half a second of quiet. This setting is off by default. Background noise can interrupt a task, and other voices can give commands. Use it in a private space. **Double Esc** stops listening and cancels pending work.

Guide points to controls without sending input. Drive checks the screen after launch and asks for help if it keeps repeating the same action. For “Open Roblox Studio and make a new game”, Sightline looks for a new place in the editor. Sign-in, loading delays or inaccessible editor controls can prevent verification. Creating a local place does not require publishing it.

Use the Windows Actions build for this revision to get these changes. Older installers do not include the new controls. Run **Set up models** to install the verified Whisper pack. Existing configurations using `auto` prefer that pack when present. An explicit `parakeet_onnx` choice remains available.

### Hotkey Cheat Sheet
- **`Ctrl + Space`** *(configurable — reloads live on Save)* — Hold for Push-to-Talk local voice command (130+ English & German/Swiss-German instant commands + speculative Ollama warm-up).
- **`Ctrl + Shift + Space`** *(or double-click Tray icon)* — Open the always-on-top **Text Command Palette** from any Windows app.
- **`Esc` × 2 (within 1.0 s)** — Global instant **Kill Switch**: aborts in-flight LLM streaming, stops typing/waits, clears queued actions, and flashes `STOPPED`.

---

## CLI & Developer Usage

```powershell
# Launch full desktop Tray + Click-Through Overlay + Hotkeys
sightline

# Run full hardware, VRAM, Ollama, Whisper STT, mic, and DPI health check
sightline doctor
sightline doctor --json --offline

# Execute a single command from terminal
sightline run --mode guide --text "Highlight the search bar and explain the top menu"
sightline run --mode drive --text "Scroll down 5"

# Run built-in end-to-end agent & safety simulation suite
sightline simulate --headless

# Build SightlineSetup.exe locally on Windows
.\installer\build_installer.ps1
```

## Documentation
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System topology, coordinate math, 14-verb streaming grammar, IPC protocol, and security model.
- [`docs/FREEFALL_AUDIT.md`](docs/FREEFALL_AUDIT.md) — Reverse-engineering audit of Freefall v0.3.0.
- [`DECISIONS.md`](DECISIONS.md) — Autonomous engineering decisions log.
- [`PROGRESS.md`](PROGRESS.md) — Live phase status, benchmarks, and CI history.


## Rendered previews and verification

These are PySide6 offscreen renders. The file browser is a test scene. The Doctor and Settings screens use an illustrative RTX 3060 Ti fixture. The DPI sheet uses Qt device pixel ratios with a simulated left display. Confirm native mixed-DPI placement on your own monitors.

Run `python -m scripts.verify` and then `python -m scripts.capture_all_previews` from the project root with `QT_QPA_PLATFORM=offscreen`. The [reports](docs/verification/) include Linux JUnit, coverage, tool output, timings and card bounds checks. Windows runs upload separate verification reports and an installer. Manual workflow dispatch also runs an online installation on a fresh runner and downloads both models.

### Guide mode crowded

![Guide mode crowded](docs/previews/01_guide_mode_crowded_glass.png)

### Dry run preview

![Dry run preview](docs/previews/02_dry_run_preview_glass.png)

### Drive mode active

![Drive mode active](docs/previews/03_drive_mode_active_glass.png)

### Safety confirm modal

![Safety confirm modal](docs/previews/04_safety_confirm_modal_glass.png)

### Settings model VRAM

![Settings model VRAM](docs/previews/05_settings_model_vram_glass.png)

### Settings voice hotkeys

![Settings voice hotkeys](docs/previews/06_settings_voice_hotkeys_glass.png)

### Onboarding doctor

![Onboarding doctor](docs/previews/07_onboarding_doctor_glass.png)

### DPI scaling matrix

![DPI scaling matrix](docs/previews/08_dpi_scaling_matrix_glass.png)

### Collision stress test

![Collision stress test](docs/previews/09_collision_stress_test_glass.png)

### Test results dashboard

![Test results dashboard](docs/previews/10_test_results_dashboard_glass.png)
