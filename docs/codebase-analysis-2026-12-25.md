# Coco Codebase Analysis (2026-12-25)

Consolidated read-only audit from the engineering pipeline (`pm`, `architect`, `backend`, `reviewer`, `qa`) after reverting the cloud-offload experiment.

**Current state:**
- Cloud-offload edits in `agent.py`, `desktop_app.py`, `job_fit.py`, `job_tracker.py`, `coco.bat`, and tests are **reverted**.
- Earlier uncommitted work remains intact: `files_server.py` (with `preview_move_items` + `scan_folder(depth=...)`), `system_server.py`, `mcp_servers.json` (`files`/`system` + vision `--preload` removed & `COCO_VISION_IDLE_MIN=5`), `window.py` (`BG_IDLE_SECONDS = 180` guard), and prior branch files.
- **No source files were modified** during this analysis.

---

## 1. System Architecture & Runtime Map

```
coco.bat  OR  pythonw src/loop/desktop_app.py (Start Menu shortcut, mutex Local\Coco.DesktopApp)
  ├── Docker: coco-searxng                 HTTP 127.0.0.1:8888 (optional web search)
  ├── llama-server.exe (main LLM)          HTTP 127.0.0.1:8642/v1 (Qwen4-35B-A3B-Heretic-Q4_K_M.gguf)
  │     Flags: -np 1 -c 32768 -fa off -ngl 99 --n-cpu-moe 40
  │            -ot per_layer_token_embd=CPU --load-mode mmap --lazy-mode on
  │            --sleep-idle-seconds 1800 --slot-save-path %LOCALAPPDATA%\coco\slots
  │            --chat-template-file src\loop\chat_templates\qwen4-coco.jinja
  └── Python main process (agent.py or window.py via desktop_app.py)
        ├── Agent loop & guards (agent.py) + coding worker (code_worker.py -> same 8642)
        ├── Job HTTP server (job_apply_server.py) -> HTTP 127.0.0.1:8765 (Chrome extension)
        ├── Speech threads (speech/): Mic -> Listener (KWS + Silero VAD + Smart Turn + Parakeet STT)
        │                             Speaker (PocketTTS / Kokoro) + 60 Hz lip-sync + emotion
        ├── WebView2 UI (pywebview):
        │     ├── Main window: ui/index.html (1120×720, Three.js + three-vrm)
        │     └── Mascot window (lazy on minimize): ui/mascot.html (320×580, Win32 SetWindowRgn)
        └── MCP Host (mcp_host.py) — up to 10 local stdio + 2 remote HTTPS servers:
              ├── jobs, personal, gmail, stackoverflow, files, system (Python)
              ├── notes, web (npx Node.js)
              ├── github (github-mcp-server.exe, Go binary)
              ├── deepwiki, context7 (remote HTTPS)
              └── screen (Python) -> child llama-server.exe (VisionWorker, Qwen3-VL-8B-Instruct, CPU-only)
```

---

## 2. Resource & Memory Budget

| Component | On-Disk Size | Runtime RAM / CPU / VRAM Notes |
|---|---:|---|
| **Main LLM (`llama-server`)** | **34.3 GB** (`Qwen4-35B-A3B-Heretic-Q4_K_M.gguf`) | Small layers in 8 GB VRAM (`-ngl 99`), experts in RAM (`--n-cpu-moe 40`), 14 GB `per_layer_token_embd` lazy-mmapped. Observed `WS = 18.63 GB` (`7.14 GB` private + `11.5 GB` mmap pages). Sleeps after 30 min idle (`7.5 GB → 0.6 GB`). |
| **Vision LLM (`screen_server` child)** | `Qwen3-VL-8B` + `mmproj-F16` (HF cache) | CPU-only (`-ngl 0 --no-mmproj-offload`), **~2.7–6 GB** RAM while warm. Default `VISION_IDLE_S = 30 min` in `screen_server.py`; uncommitted `mcp_servers.json` edit removes `--preload` and sets `COCO_VISION_IDLE_MIN=5`. |
| **Speech (`pythonw`, in-process)** | **~1.1 GB** models total (`Parakeet` 630.7 MB, `PocketTTS` 417.7 MB, `Kokoro` 115 MB, `Smart Turn` 8.3 MB, `KWS` 5.1 MB, `VAD` 0.6 MB) | Loaded eagerly **before** tool startup in `window.py` `_start_agent()`. Observed `pythonw` commit **`3.29 GB`** (`WS = 0.74 GB`, ~11% of 1 CPU core continuously). |
| **WebView2 & 3D Avatar** | `coco.vrm`: **20.7 MB** | Only one avatar renders at a time (main pauses when minimized). Main capped at `30 fps`, `pixelRatio ≤ 1.5`. Unified `1/120 s` fixed-substep XPBD physics (`physics.js`, `coat_cloth.js`). |
| **MCP Servers** | 10 local stdio + 2 HTTPS | Each Python server spawns its own interpreter process (no shared pool) + 2 `npx` Node.js wrappers + 1 Go binary. |
| **Other host processes (observed)** | — | `java.exe` ×2 (`2.22 GB` + `0.38 GB` commit) + `mysqld.exe` (`0.57 GB`) running as background Windows services. |

**Why the PC feels sluggish:** On **32 GB RAM / 8 GB VRAM**, `Qwen4-35B-A3B` (`18.6 GB` WS) + `pythonw` (`3.3 GB` commit) + vision `Qwen3-VL-8B` (`2.7–6 GB`) + background services (`3.2 GB`) + desktop apps push total commit over physical RAM (`34.06 GB / 31.91 GB`, `~0.74 GB` free), causing Windows pagefile thrashing and dropping generation from `~16 tok/s` down to **`6.4 tok/s`**.

---

## 3. Feature Status (Daily AI Assistant)

**Works well today:**
- Voice-first desktop loop (wake word, STT, TTS, lip-sync) + text/speak modes.
- Core MCP tools: `notes`, `personal` memory, `gmail` (read-only), `github` (read-only), `web` (SearXNG), `jobs`, `screen` (Win32/UIA/OCR + vision).
- Strong prompt-cache engineering (`-np 1`, frozen system prompt, `qwen4-coco.jinja` late tools, slot save/restore, `BG_IDLE_SECONDS = 180` guard).
- Unified XPBD physics overhaul, idle/sitting toggle, async PBO mascot cutout, taskbar/window perching.

**Partial / fragile (uncommitted or needs attention):**
- `files_server.py` (custom topic moves via `preview_move_items` + `scan_folder(depth=...)`) and `system_server.py` are implemented and unit-tested, **not yet live-restarted/tested with Coco**.
- Tool routing reliability: Qwen4 still makes stray/wrong tool calls on complex requests (`logs/2026-12-25.jsonl`).
- `persona.md` vs actual capabilities & duplicate `memory.md` (see Critical/High findings below).
- `code_server.py` is complete but disabled by default.

**Missing for daily assistant use:**
- Calendar, reminders/timers/alarms, proactive follow-ups.
- Recycle-Bin / safe delete tool (only move/organize).
- Outbound email drafting/sending (`gmail` is strictly read-only).

---

## 4. Key Findings by Severity

### CRITICAL / HIGH
1. **Guardrail silently discards expensive answers (`agent.py:1150–1225`):** In `logs/2026-12-25.jsonl` (`10:18:55`), after **15 tool calls, 2,062 generated tokens, and 154.5 s**, `claim_blocked: true` (`ungrounded == "write"`) wiped the entire reply and replaced it with `"I didn't manage to change the file. Tell me which one and I'll try again."`.
2. **Duplicate `memory.md` & contradictory `persona.md`:** `agent.py` loads root `memory.md`, leaving `src/loop/memory.md` (which documents desktop walking/sitting) **unused**. Meanwhile `src/loop/persona.md:37–39` still says *"you can't wave, point or raise your hands on request"*, causing Coco to refuse movement she can actually do.
3. **Eager speech/vision loading blocks startup & burns RAM:** `window.py` loads all speech models synchronously *before* MCP tools start, and `screen_server.py` defaults to `30 min` idle (with `--preload` previously on in `mcp_servers.json`).
4. **Hardcoded `llama.cpp` version path (`mcp_servers.json:282`):** `"{root}/llama-b13171-bin-win-vulkan-x64/llama-server.exe"` will silently break `screen_server.py` on upgrade (`coco.bat` and `desktop_app.py` glob `llama-*`).
5. **Cloth solver wasted GPU/CPU work (`coat_cloth.js:431–441, 510–515, 540–580`):** `solveSubstep` recomputes `pRest.applyMatrix4(hips.matrixWorld)` on every XPBD iteration (12× redundant/frame), calls full-mesh `computeVertexNormals()` every substep, and runs brute-force `O(hair × cloth)` `pushHair()`.
6. **Streamed markdown DOM thrashing (`app.js:320–326`):** `current.text.innerHTML = md(current.raw)` re-parses the full reply and replaces DOM nodes every 50 ms batch (`O(n²)`, breaks text selection mid-stream).
7. **Silent exception swallowing for job server (`window.py:1402–1404`):** `except Exception: self._jobs_server = None` hides import/bind failures completely.
8. **WebGL2 PBO leak & unused buffers (`mascot.html:278–325`):** `pbo` / `pboFence` are not deleted on `webglcontextlost`, and `mapBuffer()` still allocates unused legacy buffers (`bytes`, `pixels`, `colCell`, `rowCell`).
9. **Shared `ctypes.windll` mutation:** `screen_server.py:147–156, 365–368`, `desktop_app.py:140, 183–189`, and `window.py:1545` mutate or call shared `ctypes.windll.*` directly instead of private `ctypes.WinDLL(..., use_last_error=True)` handles.
10. **Path quoting fragility (`coco.bat:108`):** PowerShell `-FilePath '%LLAMA_SERVER%' -ArgumentList '%LLAMA_ARGS%'` breaks if any path contains an apostrophe.

### MEDIUM
- **Overgrown monoliths:** `window.py` (1,437 non-blank lines), `agent.py` (1,362 lines), `files_server.py` (1,026 lines), `screen_server.py` (788 lines).
- **Duplicated config & constants:** `PORT=8642` in 3 places (`desktop_app.py` regex-parses `coco.bat`), `MASCOT_WIDTH=320` vs stale `260` comments, `OWN_TITLE`/`SHELL_CLASSES` in 3 files, `DEFAULT_SUBSTEP` in 3 JS files.
- **`job_tracker.py` lock contention:** Holds `_lock` across up to 200 sequential LLM calls and re-reads `applications.csv` on every email, blocking UI stage updates.
- **`speech/session.py` `close()` bug:** Does not stop `Listener` thread; `Mic.__iter__` can reopen the mic after `close()`.
- **`speech/speaker.py` stop/synth race:** `_synth_loop()` appends finished audio without re-checking `generation == self.generation` under lock.
- **`window.py` shutdown gaps:** Doesn't shut down `_jobs_server`, untracked `threading.Timer(5, ...)` in `check_email()`, and untracked `find_jobs()` subprocesses.
- **`agent.py` `prompt_version()` & `unasked_new_file()`:** Recomputes SHA-256 of prompt + tools every turn; runs `NOTES_DIR.rglob("*")` on every new-file attempt.
- **Tight coupling to `three-vrm` internals (`body.js`, `coat_cloth.js`):** Mutates private `_sortedJoints`, `_currentTail`, `_boneAxis`, etc.; repeated regex tests inside inner collision loop.
- **Coincident vertex welding (`coat_cloth.js:198–214`):** `Math.round(x * 1000)` grid can miss seam pairs across rounding boundaries.
- **Background noise in `logs/coco-app.log`:** `WinError 10055` socket exhaustion, `WinError 32` WebView2 lock, `RuntimeWarning: coroutine 'MCPHost._run' was never awaited`, `pocket_tts` >50-token skip warning.

### LOW (Dead Code & Stale Docs)
- **Dead code in `body.js` (~220 lines):** `springCoatSkirt()` and `addSkirtColliders()` are superseded by `createCoatCloth` + `disableCoatSkirtJoints`.
- **Stale comments:** `agent.py` (`-c 16384`, `the 30B model`), `screen_server.py` (`5 idle minutes`), `attachments.py` (`16k`), `mascot_brain.py`/`window_edges.py`/`screen_point.py` (`260` width).
- **Duplicated logic:** `code_worker.py` `run()` and `run_change()` duplicate the LLM loop; `window.py` triggers `react()` in both `Api.send()` and `_mouth()`.

---

## 5. Test & Eval Coverage Summary

- **Suite size:** 34 `test_*.py` files (**857 tests**) under `src/loop/tests/`, plus 12 eval/bench scripts under `src/loop/evals/`.
- **Strong coverage:** `agent` guards/streaming/speed fixes, `window` core + Playwright pages (`avatar`, `mascot`, `window`), `mcp_host`, `code_server`/`code_worker`, `screen_server` (mocked), job pipeline.
- **Major gaps:**
  - `desktop_app.py`: only 8 tests (`already_running`, `start_web_search`, `main()`, real `port_owner` untested).
  - `speech/tts.py` & `speech/turn.py`: never imported in `tests/`; zero RAM/leak tests for voice models.
  - `files_server.py` & `system_server.py`: no end-to-end MCP subprocess round-trip test.
  - No automated live E2E test wiring app + MCP + LLM + voice/vision together.
- **Brittle spots:** 13 skips in `test_avatar_page.py` (gated on Playwright + git-ignored VRM/FBX assets), 8 `time.sleep`-based timing assertions.

**Top 5 gates to keep before major refactors:**
1. `test_agent_guards.py` + `test_streaming.py` + `test_speed_fixes.py`
2. `test_window.py` + `test_window_page.py` + `test_mascot_page.py`
3. `test_mcp_host.py` + `test_code_server.py` + `test_screen_server.py`
4. `evals/evals.py --repeat 3`
5. `evals/speed_bench.py` + `evals/vision_evals.py`

---

## 6. Clear Paths Forward (For Discussion)

| Path | What it solves | Main tradeoff |
|---|---|---|
| **A. Stabilize current local stack (lowest effort, immediate wins)** | Fix `claim_blocked` wiping answers, merge `src/loop/memory.md` into root `memory.md` + update `persona.md`, live-test/commit `files_server.py` & `system_server.py`, disable unused MCP servers/background services, fix `speech/session.py` close + `pocket_tts` chunk length + `mcp_servers.json` hardcoded llama path. | Keeps Qwen4-35B's `~16 tok/s` speed ceiling and tight 32 GB RAM budget. |
| **B. Leaner local setup (medium effort)** | Path A + swap/test `Qwen3-30B-A3B` (drops the 14 GB n-gram table) or `Qwen4` `IQ4_XS` quant, lazy-load voice models, trim `coat_cloth.js` hot loop & dead `body.js` code. | Still bounded by 8 GB VRAM / 32 GB RAM for thinking quality. |
| **C. Hybrid / hardware upgrade (biggest UX leap)** | Either upgrade RAM **32 → 64 GB** (eliminates pagefile thrashing while keeping 100% local) **or** offload only the LLM brain later when you're ready. | Costs money (RAM upgrade or ~$0.50–$4/mo API) or trades local-only privacy. |

### Open Questions to Decide Together
1. **Primary goal right now:** Do you want to **fix the bugs & stabilize Path A first** (so Coco stops throwing away answers, knows she can walk/sit, and uses the new `files`/`system` tools cleanly), or tackle RAM/speed first?
2. **Startup / RAM:** Are you okay keeping voice models eager, or should voice load lazily (or only when `--voice` is used)?
3. **Hardware vs cloud:** Longer term, do you prefer **100% local** (consider 64 GB RAM or testing `Qwen3-30B-A3B`) or revisiting an optional cloud backend later?
4. **Cleanup:** Should we commit the already-tested `files_server.py`, `system_server.py`, `window.py` guard, and `mcp_servers.json` updates once you've live-tested them?
