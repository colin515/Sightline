# Sightline Architecture

**Sightline** is a 100% local, zero-cloud, Windows 10/11 desktop AI assistant engineered for **NVIDIA RTX 3060 Ti (8 GB VRAM)**, **16 GB RAM**, and **2560×1440 / multi-DPI** monitors, powered by **Ollama (`qwen3.5:9b`, Q4_K_M)** and **CPU-only Parakeet TDT 0.6B v3 ONNX** speech-to-text.

---

## 1. System Topology

```mermaid
flowchart TD
    subgraph UserInput["User Input Layer"]
        PTT["Push-to-Talk (Ctrl+Space)"]
        Text["Text Command / Tray / CLI"]
        Kill["Global Double-Esc Kill Switch"]
    end

    subgraph Voice["sightline/voice/"]
        STT["stt.py (Parakeet V3 ONNX CPU / faster-whisper int8 CPU)"]
    end

    subgraph Brain["sightline/brain/"]
        Instant["instant.py (60+ Deterministic Zero-LLM Commands)"]
        Capture["capture.py (mss + Frame Diff + 1280px Downscale + Password Mask)"]
        UIA["uia_tree.py (Win32 UIA #1..#N + Focus + Pre-Click Re-Verify)"]
        Ollama["ollama_client.py (Native /api/chat + think Toggle + /api/ps VRAM)"]
        Parser["parser.py (Streaming LineParser + norm1000 Grid)"]
        Safety["safety.py (Hardcoded SafetyGate + TypedLine + Confirm)"]
        Verifier["diff_verifier.py (UIA Hash + Patch & Frame Diff + Loop Breaker)"]
        Loop["agent_loop.py (Orchestrator + Redacted JSONL Logs)"]
    end

    subgraph Win32["sightline/win32/"]
        DPI["dpi.py (PER_MONITOR_AWARE_V2 + Multi-Monitor Geometry)"]
        Driver["input_driver.py (SendInput + Calibrated Double-Click + UIA Background)"]
        Hooks["hotkeys.py (Dedicated Kill-Switch & PTT Listener)"]
    end

    subgraph OverlayUI["sightline/overlay/ & sightline/ui/"]
        IPC["protocol.py (Localhost Async JSON IPC)"]
        Layout["layout.py (Collision-Avoiding Callout Solver)"]
        Overlay["overlay_app.py (PySide6 Click-Through + WDA_EXCLUDEFROMCAPTURE)"]
        Tray["tray.py & doctor.py (Tray, Mode Switch, Settings, Onboarding, Doctor)"]
    end

    PTT --> STT
    PTT -. "Speculative Warm-Up (keep_alive)" .-> Ollama
    STT --> Loop
    Text --> Loop
    Kill --> Safety
    Kill --> Driver
    Loop --> Instant
    Instant -- "Matched" --> Safety
    Loop --> Capture
    Loop --> UIA
    Loop <--> Ollama
    Ollama -- "Streaming Chunks" --> Parser
    Parser --> Safety
    Safety -- "Approved Input" --> Driver
    Safety -- "Overlay / Confirm Card" --> IPC
    IPC <--> Overlay
    Overlay --> Layout
    Driver --> Verifier
    Verifier -- "No-Op / Unsubmitted / Oscillation -> think=True" --> Loop
    DPI --> Capture
    DPI --> UIA
    DPI --> Driver
    DPI --> Overlay
```

---

## 2. 8 GB VRAM & Latency Budget (RTX 3060 Ti + i5-11400F)

| Resource | Allocation | Mechanism |
|---|---|---|
| `qwen3.5:9b` weights (Q4_K_M + mmproj) | ~6.6 GB VRAM | Loaded via Ollama `keep_alive="15m"` |
| KV Cache (8K–12K context) | ~0.5–0.8 GB VRAM | `OLLAMA_KV_CACHE_TYPE=q4_0`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` |
| VRAM Headroom (DWM + Qt overlay) | ~0.6–0.9 GB VRAM | Verified live via `GET /api/ps` (`size_vram == size`) |
| Parakeet TDT 0.6B v3 ONNX (int8) | ~0.7 GB System RAM, **0 MB VRAM** | Strictly `CPUExecutionProvider`, `intra_op_num_threads = min(4, cpu_count)` |
| Fast single-step turn | `think: false`, `temperature: 0.1` | Disables chain-of-thought overhead on straightforward clicks/types/annotations |
| Failure recovery / complex multi-step | `think: true`, `temperature: 0.15` | Automatically escalated by `agent_loop.py` when `diff_verifier.py` reports a no-op, missed double-click, focus error, or oscillation |

---

## 3. Coordinate Systems & Multi-Monitor DPI Math

Sightline uses **three explicit, strongly-typed coordinate spaces** managed by `sightline/win32/dpi.py` and `sightline/brain/capture.py`:

1. **Physical Virtual Screen Space (`PhysicalPoint` / `PhysicalRect`):**
   - Native Windows pixels across the entire virtual desktop (`SM_XVIRTUALSCREEN`, `SM_YVIRTUALSCREEN`, `SM_CXVIRTUALSCREEN`, `SM_CYVIRTUALSCREEN`).
   - Supports negative coordinates on left/top secondary monitors (e.g., `-1920..0`).
   - Process sets `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` on startup (graceful fallback if already set).
   - Win32 `SendInput` maps `(x, y)` to normalized absolute `0..65535` via `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK`:
     ```python
     nx = round((x - vscreen.left) * 65535 / max(1, vscreen.width - 1))
     ny = round((y - vscreen.top) * 65535 / max(1, vscreen.height - 1))
     ```
2. **Model Image Space (`FramePoint`):**
   - Active monitor capture is downscaled preserving aspect ratio so `max(w, h) <= 1280` (e.g., `2560×1440 → 1280×720`, exact 2× factor).
3. **Qwen3.5 Normalized Grid (`Norm1000`, `0..1000`):**
   - `qwen3.5:9b` natively grounds points on `[0, 1000] × [0, 1000]`.
   - Bidirectional conversion with pixel-center rounding:
     ```python
     px = monitor.left + round((clamp(gx, 0, 1000) / 1000.0) * (monitor.width - 1))
     py = monitor.top  + round((clamp(gy, 0, 1000) / 1000.0) * (monitor.height - 1))
     ```
   - Preferred targeting is always **UIA `#id`** (`#1..#N`), whose live bounding box is re-verified in physical pixels right before clicking!

---

## 4. Strict Streaming Action Grammar (`sightline/brain/parser.py`)

`LineParser` parses tokens incrementally on every newline so action `#1` begins safety assessment and execution while `qwen3.5:9b` is still streaming line `#2`:

| Command | Syntax | Description |
|---|---|---|
| `click` | `click <#id \| x y> [left\|right\|middle]` | Click UIA element (re-verified) or `norm1000` coordinate |
| `double_click` | `double_click <#id \| x y>` | Calibrated 45 ms double-click (with `WM_LBUTTONDBLCLK` in background) |
| `type` | `type "<text>" [submit=true\|false] [target=#id]` | Focus optional `#id`, type Unicode reliably, optionally press Enter |
| `hotkey` | `hotkey <keys>` | Layout-aware chord (e.g., `ctrl+l`, `alt+f4`, `win+left`) |
| `scroll` | `scroll <up\|down\|left\|right> <amount>` | Accurate Win32 wheel notch scroll (`amount * 120`) |
| `focus` | `focus "<app_or_window>"` | Bring window/process to foreground or launch app |
| `draw_box` | `draw_box <#id \| x y w h> "<label>" [color] [duration]` | Glowing anti-aliased bounding box with badge |
| `draw_arrow` | `draw_arrow <from_id to_id \| x1 y1 x2 y2> "<label>" [color] [duration]` | Curved vector arrow with arrowhead & label |
| `highlight` | `highlight <#id \| x y w h> "<note>" [duration]` | Dimmed-backdrop region spotlight with note |
| `callout` | `callout <#id \| x y> "<text>" [duration]` | Rounded floating card with smart collision avoidance |
| `clear_overlays` | `clear_overlays` | Fade out and clear all active annotations |
| `wait` | `wait <ms>` | Pause (bounded `50..5000 ms`, cancellable by kill switch) |
| `ask` | `ask "<question>"` | Pause and ask user via overlay pill/card |
| `done` | `done "<summary>"` | Complete task (rejected if post-action verifier saw an unresolved no-op) |

---

## 5. Hardcoded Safety Model (`sightline/brain/safety.py`)

1. **Four Enforced Modes:**
   - `guide`: Overlay annotations (`draw_box`, `draw_arrow`, `highlight`, `callout`, `clear_overlays`, `ask`, `done`) ONLY. All input verbs are hard-blocked in code.
   - `dry_run`: Visually previews every planned click/double-click/type/hotkey on the overlay without executing OS input.
   - `background`: Uses Windows UIA `InvokePattern`/`TogglePattern`/`SelectPattern`/`ValuePattern` without hijacking the physical mouse cursor.
   - `drive`: Full Win32 `SendInput` + UIA control with pre-click re-verification and post-action diff verification.
2. **Hard Deny & Shell De-Obfuscation:**
   - Strips invisible Unicode (`Cf`), `cmd.exe` carets (`^`), PowerShell backticks (`` ` ``), quote splitting, `%var%` splitting, and string-concat calls.
   - Blocks destructive shell commands (`rm -rf`, `del /s /q`, `rd /s`, `rmdir`, `format`, `diskpart`, `bcdedit`, `reg delete`, `vssadmin delete`, `cipher /w`, `Remove-Item -Recurse`, `iex`/`Invoke-Expression`, `-EncodedCommand`, Defender disabling, `curl|iex`).
   - Tracks a cross-command `TypedLine` buffer (up to 4,000 chars) so split payloads across multiple `type` lines are caught before `Enter`.
3. **Mandatory Confirmation Modal:**
   - Destructive UI targets (Delete, Remove, Permanently Delete, Empty Trash, Format, Uninstall, Send, Submit Order, Pay, Checkout, Purchase, Transfer, Close Unsaved, Shutdown/Restart).
   - Destructive/close/system hotkeys (`Alt+F4`, `Ctrl+W`, `Ctrl+Q`, `Ctrl+F4`, `Shift+Delete`, `Win+R`, `Win+L`).
   - Interactive overlay confirmation card temporarily toggles click-through only on the modal rect, drains pre-typed input, and waits for explicit user click (Yes/No) or explicit timeout (fail-closed: deny).
4. **Global Double-`Esc` Kill Switch:**
   - Pressing `Esc` twice within `1.0 s` immediately sets `KillSwitch.triggered`, aborts in-flight streaming LLM generation, cancels typing/waits, clears queued actions, and flashes `"STOPPED"` on the overlay pill.
5. **Prompt Injection & Phishing Defense:**
   - UIA element names/values are stripped of invisible chars and wrapped as untrusted screen data (`<untrusted_ui_elements>`).
   - Overlay text requesting passwords, PINs, or 2FA codes is hard-rejected (`asks_for_secret`).
   - UIA `IsPassword` rectangles are blacked out in screenshots before reaching the model or debug logs.

---

## 6. Localhost Overlay IPC Protocol (`sightline/overlay/protocol.py`)

Newline-delimited JSON over loopback TCP (`127.0.0.1`, ephemeral or configured port `47821`, strictly loopback, authenticated with a per-session random `session_token`):

- **Brain → Overlay messages:**
  - `overlay.draw`: `{id, kind: "box"|"arrow"|"highlight"|"callout", rect, from_pt, to_pt, text, color, duration_ms}`
  - `overlay.clear`: `{ids?: [...]}`
  - `overlay.status`: `{state: "idle"|"listening"|"thinking"|"acting"|"guide"|"confirm"|"stopped"|"error", mode, text}`
  - `overlay.confirm`: `{request_id, title, action_summary, reason, risk_level, timeout_s}`
- **Overlay → Brain messages:**
  - `confirm.response`: `{request_id, approved: bool}`
  - `control.stop`: `{reason: "pill_button"|"double_esc"}`
  - `control.mode`: `{mode: "guide"|"dry_run"|"background"|"drive"}`

---

## 7. Package Structure

```text
Sightline/
├── docs/
│   ├── FREEFALL_AUDIT.md
│   └── ARCHITECTURE.md
├── sightline/
│   ├── __init__.py
│   ├── config.py              # Typed config & 8 GB VRAM defaults
│   ├── models.py              # Core dataclasses (Rect, UIElement, Action, ScreenFrame, ...)
│   ├── interfaces.py          # Platform protocols (InputDriver, UIAProvider, ScreenCapturer, ...)
│   ├── cli.py                 # sightline / doctor / run / simulate entrypoints
│   ├── brain/
│   │   ├── instant.py         # 60+ deterministic zero-LLM Windows/browser commands
│   │   ├── uia_tree.py        # Windows UIA extractor, pruning, focus, pre-click re-verify
│   │   ├── capture.py         # mss capture, frame diff, 1280px downscale, coord mapping, password mask
│   │   ├── parser.py          # Streaming line-by-line parser + norm1000 + secret guard
│   │   ├── ollama_client.py   # Native Ollama client (/api/chat, /api/ps, think toggle, warm-up)
│   │   ├── diff_verifier.py   # Post-action UIA + crop + frame diff & spatial oscillation breaker
│   │   ├── safety.py          # Hardcoded SafetyGate, shell de-obfuscation, TypedLine, KillSwitch
│   │   └── agent_loop.py      # Full orchestrator + redacted JSONL telemetry
│   ├── voice/
│   │   └── stt.py             # CPU-only Parakeet TDT 0.6B v3 ONNX + faster-whisper fallback + VAD
│   ├── overlay/
│   │   ├── protocol.py        # Localhost asyncio JSON IPC server/client
│   │   ├── layout.py          # Smart non-overlapping callout layout solver
│   │   └── overlay_app.py     # PySide6 click-through multi-monitor overlay + confirm card + pill
│   ├── win32/
│   │   ├── dpi.py             # PER_MONITOR_AWARE_V2 + multi-monitor geometry
│   │   ├── input_driver.py    # Win32 SendInput + calibrated double-click + UIA background
│   │   └── hotkeys.py         # Global double-Esc & push-to-talk hotkey listener
│   └── ui/
│       ├── doctor.py          # System/GPU/VRAM/Ollama/STT/Mic/DPI health diagnostics
│       └── tray.py            # System tray, Settings/VRAM monitor, First-Run Onboarding
├── installer/
│   ├── sightline.spec         # PyInstaller bundle spec
│   ├── sightline.manifest     # DPI-aware Windows manifest
│   ├── SightlineSetup.iss     # All-in-one Inno Setup script
│   ├── setup_runtime.ps1      # Automated Ollama + 8 GB VRAM env + qwen3.5:9b + Parakeet V3 setup
│   └── build_installer.ps1    # Single-command local build script
├── tests/                     # Unit, integration, headless Qt GUI, STT, E2E sims, fuzzing
├── bench/                     # Latency & prompt accuracy benchmark suite
└── .github/workflows/
    └── windows-build-and-test.yml
```
