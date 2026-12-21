# Sightline

> **100% Local, \$0, Windows-Native Desktop AI Assistant powered by Ollama (`qwen3.5:9b`) and CPU-only Parakeet TDT 0.6B v3 ONNX.**

Sightline sees your screen, reads the Windows UI Automation accessibility tree, draws crisp click-through anti-aliased overlays directly over any Windows app without stealing focus, accepts local push-to-talk voice commands, and controls apps safely through a hardcoded Python `SafetyGate` + global **Double-`Esc`** kill switch.

**Zero cloud APIs. Zero telemetry. One single installer (`SightlineSetup.exe`).**

---

## One-Click Install (Windows 10 / 11 x64)

1. Open the latest green **`Windows Build, Test & Installer`** run in [GitHub Actions](https://github.com/colin515/Sightline/actions) and download the **`SightlineSetup-Windows-x64`** artifact (`SightlineSetup.exe`).
2. Run **`SightlineSetup.exe`** — zero manual terminal setup required. It automatically:
   - Installs standalone `Sightline.exe` to `%LocalAppData%\Sightline` (no Python required) + Start Menu & optional Desktop/Startup shortcuts.
   - Detects your NVIDIA GPU & VRAM (`nvidia-smi` / WMI) and checks available disk space (~10 GB recommended).
   - Silently installs **Ollama for Windows** if not already installed.
   - Configures persistent **8 GB VRAM** optimization environment variables and restarts Ollama cleanly:
     - `OLLAMA_KV_CACHE_TYPE=q4_0`
     - `OLLAMA_NUM_PARALLEL=1`
     - `OLLAMA_MAX_LOADED_MODELS=1`
   - Pulls **`qwen3.5:9b`** (resumable retry on network drops).
   - Downloads & verifies **Parakeet TDT 0.6B v3 ONNX (int8 CPU)** speech files into `%LocalAppData%\Sightline\models\stt\`.
   - Runs `Sightline.exe doctor --json` and opens the First-Run Diagnostic & **Test Guide Mode** window.

---

## Architecture

```mermaid
flowchart LR
    Voice["Push-to-Talk (Ctrl+Space)<br/>Parakeet V3 ONNX (CPU) / faster-whisper"] --> Instant["InstantRouter<br/>60+ Zero-LLM Commands (<1 ms)"]
    Voice -. "Speculative Warm-Up" .-> Ollama["Local Ollama<br/>qwen3.5:9b (Q4_K_M + q4_0 KV)"]
    Instant -- "Matched" --> Safety["Hardcoded SafetyGate<br/>Modes + Shell De-obfuscation + Double-Esc"]
    Instant -- "Complex Goal" --> Loop["AgentLoop Orchestrator"]
    Capture["Screen Capture (mss)<br/>1280px Downscale + Diff + Password Mask"] --> Loop
    UIA["Windows UIA Tree (#1..#N)<br/>Focus + Pre-Click Re-Verify"] --> Loop
    Loop <--> Ollama
    Ollama -- "Streaming Tokens" --> Parser["StreamingLineParser<br/>14 Strict Verbs + norm1000"]
    Parser --> Safety
    Safety -- "Approved Input" --> Win32["Win32 SendInput + UIA Background<br/>Calibrated Double-Click + DPI Aware"]
    Safety -- "Annotations / Confirm Card" --> Overlay["PySide6 Click-Through Overlay<br/>WDA_EXCLUDEFROMCAPTURE + Collision Avoidance"]
    Win32 --> Verifier["DiffVerifier<br/>UIA Hash + Crop & Frame Diff -> think=True"]
    Verifier --> Loop
```

---

## Hardware & 8 GB VRAM Optimization (RTX 3060 Ti Baseline)

| Component | Target Budget | How Sightline Keeps It Fast & Inside 8 GB VRAM |
|---|---|---|
| **`qwen3.5:9b` (Q4_K_M + vision projector)** | ~6.6 GB VRAM | Loaded locally via native Ollama `/api/chat` (`keep_alive="15m"`), verified 100% GPU-resident via `/api/ps` |
| **KV Cache (`num_ctx=8192`)** | ~0.5–0.8 GB VRAM | `OLLAMA_KV_CACHE_TYPE=q4_0`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` |
| **Adaptive Thinking Latency** | Fast turns vs Recovery | `think: false` (`temperature=0.1`) for snappy single-step actions; automatically escalates to `think: true` only when `DiffVerifier` detects a missed click, missed double-click, focus issue, or oscillation |
| **Speech-to-Text (Parakeet TDT 0.6B v3)** | **0 MB VRAM** (~0.7 GB RAM) | Strictly `CPUExecutionProvider` on your CPU (e.g. i5-11400F) with automatic `faster-whisper` int8 CPU fallback |
| **Display & DPI** | Any resolution / 100%–200% DPI | `PER_MONITOR_AWARE_V2`, 2560×1440 → 1280×720 downscale, bidirectional `norm1000` ↔ physical multi-monitor coordinates (including negative secondary monitor origins) |

---

## How Sightline Improves on Freefall (`v0.3.0`)

See [`docs/FREEFALL_AUDIT.md`](docs/FREEFALL_AUDIT.md) for the full technical breakdown. Highlights:

- **First-Class Windows Native GUI & Overlays:** Freefall's Windows client is a headless dry-run CLI with no screen drawing ("macOS only") and auto-denies all confirmations. Sightline ships a full PySide6 click-through multi-monitor overlay (`WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE` so captures never see Sightline's own UI), system tray, interactive clickable confirmation modals, and working **Drive** mode.
- **Always-On Windows UIA + Pre-Click Re-Verification:** Extracts prioritized `#1..#N` UIA elements across all modes, supports `click #id right`, `double_click #id`, and `type "..." submit=true target=#id`, re-verifies bounds before acting, and falls back to verified-center `SendInput` when custom Chromium/Electron widgets lack `InvokePattern`.
- **Eliminates Missed Clicks, Broken Double-Clicks & Unsubmitted Forms:** Calibrated 45 ms Win32 `SendInput` double-clicks, exact notch scrolling (fixing Freefall's 3× Python scroll bug), fast clipboard paste with save/restore for long text, and post-action **`DiffVerifier`** (UIA tree hash + local target crop diff + global frame diff + spatial oscillation breaker).
- **Hardened Against Windows Shell Obfuscation & Webpage Prompt Injection:** De-obfuscates `^` carets, PowerShell backticks, quote concatenation (`'Remove'+'-Item'`), `-EncodedCommand`, split-typed commands across turns, strips invisible Unicode `Cf` characters, masks UIA `IsPassword` rectangles in screenshots, and rejects overlay phishing text asking for passwords/2FA codes.

---

## Safety Modes & Hotkeys

| Mode | Mouse / Keyboard Input | Overlay Annotations | Best For |
|---|---|---|---|
| **`guide`** *(default)* | **Hard-blocked in code** | Boxes, curved arrows, dimmed spotlights, callouts | Learning complex UIs, visual tutorials, zero-risk guidance |
| **`dry_run`** | **None (visual preview only)** | Previews exact target boxes/actions | Testing new workflows safely before executing |
| **`background`** | Windows UIA `Invoke`/`Value` patterns only | Status pill + annotations | Clicking/filling controls without hijacking your cursor |
| **`drive`** | Full Win32 `SendInput` + UIA + `DiffVerifier` | Full annotations + interactive Confirm modal | Full hands-free local automation |

### Hotkey Cheat Sheet
- **`Ctrl + Space`** *(configurable)* — Hold for Push-to-Talk local voice command (English & German/Swiss-German instant commands + speculative Ollama warm-up).
- **`Ctrl + Shift + Space`** — Open the quick **Text Command Palette** from any Windows app.
- **`Esc` × 2 (within 1.0 s)** — Global instant **Kill Switch**: aborts in-flight LLM streaming, stops typing/waits, clears queued actions, and flashes `STOPPED`.

---

## CLI & Developer Usage

```powershell
# Launch full desktop Tray + Click-Through Overlay + Hotkeys
sightline

# Run full hardware, VRAM, Ollama, Parakeet STT, mic, and DPI health check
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
