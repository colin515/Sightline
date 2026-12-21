# Freefall Reverse-Engineering Audit (`v0.3.0`)

> **Scope:** Read-only architectural study of `walidboulanouar/freefall` (cloned locally to `/tmp/freefall-ref`, never copied or committed into Sightline). Every insight below informs how **Sightline** is built cleanly from scratch as a 100% local, Windows-native desktop AI assistant powered by Ollama (`qwen3.5:9b`).

---

## 1. Deterministic Instant Router (`src/freefall/instant.py`)

### Mechanics
- **Entry point:** `Session.start()` (`server/session.py:1114`) invokes `instant.match()` *before* any LLM call or API key check. Matches dispatch via `NoModel()` and `SessionBrain.raw()` (`server/dispatch.py:656`), bypassing planner inference while still passing through `SafetyGate` and mode checks.
- **Normalization:** Rejects multiline strings or inputs > 2,016 chars; strips polite wrappers (`please`, `hey freefall`, `can you`, `could you`).
- **Command coverage:**
  - `open <url/domain>` (evaluated before punctuation stripping to preserve spoken domains like `"Amazon.com."`).
  - Browser shortcuts (`_SHORTCUT_PHRASES`, English + Spanish): `find`, `back`, `go forward`, `reload`, `new tab`, `undo`. Guarded by `BROWSER_ONLY` + `is_browser(app)` (24 known browser names) so `"open the find bar"` does not falsely fall through to `open "find bar"` outside a browser.
  - Scrolling: `scroll up|down [N|a little|a lot|more]`, half/N-page scroll (`0.85 * frame_height`), and repeat-within-15s (`last_scroll`).
  - Navigation: `next/previous tab`, `zoom in/out`, `press <chord>` (≤5 tokens), `type <text>` (rejecting task-like connectors like `and`/`then`/`into`), `open <app>` (≤4 words), and `[double|right] click [here|there|it]` (requires push-to-talk pointer coordinates).
- **Hidden latency inside "instant" path:** Although matching is <1 ms, `Session.run_instant()` still awaits a fresh frame, waits up to `300 ms` in `ElementStore.wait_for()`, runs `SafetyGate`, and for scrolls blocks up to `1.5 s` in `screen_moved()`.

### How Sightline Beats It
- Expand deterministic zero-LLM coverage to **60+ Windows & browser commands** (window snapping `Win+Left/Right/Up`, minimize/maximize, virtual desktops, Alt+Tab, Task Manager, media/volume mute/up/down, copy/paste/cut/select-all/save/redo, clear overlays, stop/cancel, switch mode, etc.).
- Execute truly zero-overhead (<2 ms) for safe deterministic actions (e.g., scroll, volume, next tab, clear overlays) without waiting 300 ms for a full UIA scrape or blocking 1.5 s on frame diffing, while still passing destructive/close commands (`close tab`, `close window`, `quit`) through `SafetyGate`.

---

## 2. Accessibility UI Table, Streaming `LineParser`, & Pre-Click Re-Verification

### Numbered Accessibility UI Table (`src/freefall/elements.py`)
- Elements are numbered `#1..#N` sorted by overlay layer priority (`menu`, `popover`, `sheet`, `dialog`), then actionable enabled, actionable disabled, and static, in top-to-bottom reading order (`y // 8, x`).
- Wire cap: `MAX_WIRE_ELEMENTS = 300`, prompt cap: `MAX_ELEMENTS = 150`.
- `_clean_text()` strips Unicode `Cf` invisible format characters (e.g., zero-width spaces `\u200b`) so malicious UI labels like `"Se\u200bnd"` cannot evade safety filters.
- Prompt format: `#2 button "Search" = "val" (disabled) (in open dialog) @734,144`.
- **Major gap:** Full-screen sessions receive **zero** accessibility elements (`session.py:1008` requires a single bound `target_app`). On Windows, `clients/windows/src/uia.rs` re-walks up to 3,000 UIA nodes twice per action and never reports `ax_focus` or `frontmost_bundle`.

### Streaming `LineParser` (`src/freefall/commands.py`)
- `LineParser.feed(chunk)` splits streaming tokens on `\n` and emits validated `Command` objects immediately while the LLM is still generating line 2, 3, etc.
- Strips markdown bullets, numbered prefixes, backticks, smart quotes, and `fn(a, b)` parentheses.
- Concurrent pipeline in `Brain._turn()` (`brain/loop.py:1724`): each completed line immediately spawns `gate.assess()` and enters an `asyncio.Queue` consumed by `dispatcher()`.
- **Truncation safety:** If the stream ends due to `max_tokens` (`truncated=True`), any unterminated trailing line is discarded so half-emitted coordinates (`click 640 3`) never execute.
- **Qwen3.5 Coordinate Space Discovery (`commands.py:708`, `tests/test_model_space_qwen35_holo_1509.py`):**
  - Qwen3.5 (`qwen3.5:9b`) natively outputs grounding coordinates on a **`0–1000` normalized grid** (`NORM1000`), NOT raw frame pixels!
  - Freefall converts `grid_to_px(v, size) = int(clamp(v, 0, 999) / 1000 * size)` (note: `int()` truncation adds bias; rounding with center offset is cleaner).

### Pre-Click Bounding-Box Re-Verification
- **Coordinate commands (`server/dispatch.py:84`):** Only checks staleness if `now - frame.t > 1.5s` by comparing exact byte equality on a 17×17 JPEG crop — blind during the first 1.5s and overly sensitive to JPEG noise/cursor blink after 1.5s.
- **Element commands (`#N`):** Re-reads live bounding box and compares `role`, `name`, and rect within `±1 px`. On Windows, `uia.rs` re-walks the entire subtree and **hard-fails** with `bad_command: element has no press action` if a control lacks `InvokePattern`/`TogglePattern`/`SelectPattern` (no coordinate click fallback!).

### How Sightline Beats It
- Extract a compact, prioritized Windows UIA table in **ALL modes** (foreground window + open popups/menus/dialogs) with `GetFocusedElement` and `IsPassword` metadata.
- Allow **`click #id [left|right|middle]`**, **`double_click #id`**, **`type "..." submit=true target=#id`**, and overlay primitives (`draw_box #id`, `draw_arrow #id #id`, `highlight #id`, `callout #id`) directly by element ID!
- Re-verify element bounding boxes immediately before every click with adaptive tolerance and **automatic verified-center `SendInput` fallback** when a Windows UIA element lacks `InvokePattern` (e.g., Chromium/Electron/WinUI custom controls).
- Support Qwen3.5's native `0–1000` normalized coordinate grid AND exact bidirectional downscaled-frame ↔ physical multi-monitor DPI coordinate mapping with proper rounding.

---

## 3. Screen Capture Diffing & Speculative Startup

### Capture (`src/freefall/capture/`)
- Polls at 4 FPS (`250 ms`), caps longest edge to `1280 px` (CPU Pillow `BILINEAR`), JPEG quality 70.
- `ChangeGate` (`capture/gate.py`): computes `96×60` grayscale Mean Absolute Difference (MAD, `threshold = 1.5`, `heartbeat_s = 2.0`).
- `MSSBackend` creates a **brand-new `mss.MSS()` handle on every single grab** on Windows.
- `FrameRing` uses a monotonic `changes` counter (working around Windows' coarse 15.6 ms system clock).
- **Password masking:** Only implemented on macOS (`SecureFieldMask.swift`); missing on Windows.

### Speculative Startup & Local Speech (`src/freefall/audio/`)
- `local_speech.py` runs `parakeet:v3` via `onnx-asr` + `onnxruntime` on `CPUExecutionProvider` (≤4 threads), pinned to Python 3.12–3.13, behind a **single non-cancellable `threading.Lock()`**.
- `EarlyTranscriber` (`audio/early.py`) triggers speculative STT after a `250 ms` quiet pause. **Critical flaw:** if the user pauses briefly mid-sentence and resumes speaking, the discarded speculative CPU ONNX run cannot be cancelled and holds the lock, *blocking* the final real transcription and doubling latency!
- `EnergyVAD` uses pure RMS dBFS energy gating (no noise floor robustness beyond simple EMA + 750 ms escape).

### How Sightline Beats It
- Reuse persistent thread-local `mss` instance + smart `2560×1440 → 1280×720` Lanczos/Area downscaling with fast perceptual + structural diffing (<15 ms) and `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on Sightline's overlay so it never self-occludes captures.
- Mask UIA `IsPassword` rectangles in captured frames before passing images anywhere.
- **True speculative LLM warm-up:** The instant push-to-talk starts, fire an async lightweight Ollama warm-up (`keep_alive` + VRAM check) in parallel while recording audio — zero contention with CPU-only Parakeet V3 ONNX STT! Avoid speculative lock-blocking STT runs that stall the final utterance.

---

## 4. Safety Gates & Operating Modes (`src/freefall/safety/`)

### What Freefall Gets Right (Patterns to Adopt & Strengthen)
- **Hardcoded Python `SafetyGate`** (never prompt-only) with ordered evaluation: Hard Deny → Always-Confirm → Fast Path → Risk Classifier → Name/Dialog Floor.
- **Windows shell obfuscation defense (`gate.py`):** Strips invisible Unicode marks, `cmd.exe` caret `^`, PowerShell backtick `` ` ``, quote splitting, string concatenation (`& ('Remove'+'-Item')`), `%var%` splitting, `-EncodedCommand` variants (including en/em-dash), Defender tampering (`Set/Add-MpPreference`), and denies `del`, `rd`, `rmdir`, `diskpart`, `format`, `reg delete`, `vssadmin delete`, `bcdedit`, `shutdown`, `taskkill`, `iex`, `Remove-Item`.
- **Cross-command `TypedLine` buffer:** Accumulates typed fragments across commands and re-checks on Enter so split payloads (`type "rm "` + `type "-rf /"` + `Enter`) are caught.
- **Always-confirm close/quit & send combos:** `Alt+F4`, `Ctrl+W`, `Ctrl+Q`, `Ctrl+F4`, `Shift+Delete`, `Ctrl+Enter`, `Win+R`, `Win+L`.
- **Overlay anti-phishing (`draw.py:120`):** `asks_for_secret()` refuses drawing overlay text that requests passwords, PINs, or 2FA codes; strips clickable links.
- **Double-Esc kill switch (`killswitch.py`)** + process lock (`acting.lock`).

### Freefall's Safety & Windows Gaps
1. **Windows confirmation deadlock:** `clients/core/src/session.rs` defaults to `ConfirmPolicy::Deny` and has no confirmation UI — every `confirm.request` is automatically denied on Windows.
2. **Broken Windows fast path:** `FAST_INPUT_ROLES` only includes macOS `AXTextField`/`AXSearchField`, never Windows `"field"`.
3. **macOS-only `EDITOR_APPS`:** Pressing Enter in Windows Notepad or VS Code falsely triggers send-confirmation prompts.
4. **`WH_KEYBOARD_LL` GIL timeout & mouse bump:** Python ctypes hook callbacks under the GIL risk silent Windows unhooking (`LowLevelHooksTimeout`), and `WM_MOUSEMOVE` aborts typing on 1 px mouse jitter.
5. **UIPI elevation blind spot:** Non-elevated keyboard hooks miss Esc when an admin window is focused.

### How Sightline Beats It
- Ship a **real clickable interactive confirmation card** directly on Sightline's PySide6 overlay (temporarily clearing `WS_EX_TRANSPARENT` *only* while confirmation is active, with safe focus protection so typeahead keys never self-approve) PLUS an always-accessible emergency Stop pill button alongside the double-`Esc` kill switch.
- Include Windows-native safe editor rules (`notepad.exe`, `Code.exe`, `WindowsTerminal.exe` for non-destructive lines) and Windows UIA role support.
- Protect against **prompt injection hidden in UIA labels/webpages** by delimiting UIA text as untrusted data and sanitizing control/injection directives before feeding `qwen3.5:9b`.

---

## 5. Freefall's Concrete Weaknesses That Sightline Explicitly Eliminates

| Weakness in Freefall v0.3.0 | Root Cause in Freefall | Sightline's Solution |
|---|---|---|
| **Windows is a crippled headless preview** | No Windows overlay/drawing ("macOS only"), `--mode drive` explicitly blocked, no tray/GUI, confirms auto-denied | First-class Windows-only PySide6 click-through overlay (`WS_EX_TRANSPARENT \| WS_EX_LAYERED \| WS_EX_TOPMOST \| WS_EX_NOACTIVATE` + `WDA_EXCLUDEFROMCAPTURE`), tray app, onboarding/doctor UI, interactive confirm cards, full `guide`/`dry_run`/`background`/`drive` modes |
| **Missed clicks & coordinate drift** | Full-screen has no AX table; 1.5s blind `stale()` window; no `click #id right` / `double #id`; Windows UIA hard-fails without `InvokePattern` | Always-on Windows UIA extraction + `#id` support for click/right-click/double-click/type/draw + pre-click bbox re-verify + verified-center `SendInput` fallback + proper `norm1000` rounding |
| **Broken double-clicks** | 0 ms gap between clicks in `plan_events`; `WindowsBackend` ignores `click_state`; Rust background never sends `WM_LBUTTONDBLCLK` | Explicit `double_click` driver using calibrated 45 ms inter-click gap (below Windows `GetDoubleClickTime()`) + `WM_LBUTTONDBLCLK` in background + post-action verification |
| **Typing without submitting & broken web inputs** | No `submit=true` on `type`; Windows `ValuePattern.SetValue` skips DOM key events (breaks React/Vue); 15 ms/char sleep blocks asyncio loop for 304 ms/chunk | Native `type "<text>" submit=true target=#id`; real Win32 `SendInput` Unicode typing with layout-aware keys, async cancellable pacing + clipboard paste fast-path (with save/restore) for long strings; `diff_verifier` detects unsubmitted text fields |
| **3× Windows scroll bug** | `events.py` divides by 40, then `windows.py` multiplies by `WHEEL_DELTA=120` (3× too much) | Clean notch-based `SendInput` `MOUSEEVENTF_WHEEL` / `MOUSEEVENTF_HWHEEL` (`amount * 120` directly, tested against exact Win32 values) |
| **Multi-turn looping & hallucinated coords** | Exact-string repeat check fooled by 1 px oscillation (`500,300` → `501,300`) or clock ticks; stateless prompt drops action-effect trace; Drive errors kill the entire run | `diff_verifier.py` combines UIA tree hash + local target crop diff + global perceptual diff; semantic/spatial repeat detector (catches ≤12 px oscillation & repeated no-op intents); automatic `enable_thinking=True` escalation on failure/recovery |
| **8 GB VRAM spill & slow Ollama turns** | Sends generic OpenAI-compatible payload; no VRAM env setup; no `/api/ps` monitoring; default `qwen3-vl:4b` manual pull | Native Ollama `/api/chat` client tuned for `qwen3.5:9b` (`enable_thinking=False` fast path, `True` recovery), `/api/ps` VRAM monitor, and single-click `SightlineSetup.exe` that auto-configures `OLLAMA_KV_CACHE_TYPE=q4_0`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` |
| **No real one-click local AI setup** | Freefall requires manual `ollama pull`, manual `setx`, and separate speech model setup | Single `SightlineSetup.exe` bundles PyInstaller app, installs Ollama silently, configures 8 GB VRAM env vars, pulls `qwen3.5:9b`, downloads & verifies Parakeet V3 ONNX CPU files, and runs `Sightline doctor` |
