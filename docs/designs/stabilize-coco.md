# Design: Stabilize Coco (Path A Bug Fixes & Hardening)

**Slug:** `stabilize-coco`
**Ticket:** [docs/tickets/stabilize-coco.md](../tickets/stabilize-coco.md)
**Status:** Ready for Implementation (Backend & Frontend in parallel)

---

## 1. Design Summary

This design specifies minimal, surgical fixes for the 8 Path A reliability and performance items without changing models, adding cloud offload, modifying `coco.vrm` or `anims/`, or disturbing unrelated uncommitted work (`coco.bat`, `files_server.py`, `system_server.py`, `window.py` `BG_IDLE_SECONDS`, `mcp_servers.json` `files`/`system` entries).

All 8 items are independent and split into **two completely disjoint file sets** so Backend (items 1–7) and Frontend (item 8) can be implemented and verified in parallel with zero merge conflicts.

---

## 2. Architecture & Data Flow

```mermaid
flowchart LR
    subgraph Backend["Backend Agent (Items 1–7)"]
        A1["1. agent.py<br/>Preserve reply on claim_blocked"]
        A2["2. memory.md / persona.md<br/>(delete src/loop/memory.md)"]
        A3["3. mcp_servers.json +<br/>servers/screen_server.py<br/>Auto-discover llama-server.exe"]
        A4["4. speech/listen.py +<br/>speech/session.py<br/>Clean Listener/Mic stop"]
        A5["5. speech/speaker.py<br/>Recheck generation under lock"]
        A6["6. window.py<br/>Log & close _jobs_server"]
        A7["7. desktop_app.py<br/>Private WinDLL(use_last_error=True)"]
    end

    subgraph Frontend["Frontend Agent (Item 8)"]
        F1["8. ui/coat_cloth.js<br/>Cache restX/restY/restZ once/substep"]
    end
```

---

## 3. File Boundaries (Disjoint Parallel Tracks)

| Track | Items | Owned Implementation Files | Owned Test Files |
|---|---|---|---|
| **Backend** | 1–7 | `src/loop/agent.py`, `memory.md`, `src/loop/memory.md` (delete), `src/loop/persona.md`, `src/loop/mcp_servers.json`, `src/loop/servers/screen_server.py`, `src/loop/speech/listen.py`, `src/loop/speech/session.py`, `src/loop/speech/speaker.py`, `src/loop/window.py`, `src/loop/desktop_app.py` | `src/loop/tests/test_agent_guards.py`, `src/loop/tests/test_screen_server.py`, `src/loop/tests/test_speech.py`, `src/loop/tests/test_window.py`, `src/loop/tests/test_desktop_app.py` |
| **Frontend** | 8 | `src/loop/ui/coat_cloth.js` | `src/loop/tests/test_avatar_page.py` (optional regression check; read-only if existing tests suffice) |

**Never touch:** `src/loop/ui/avatar/coco.vrm`, `src/loop/ui/avatar/anims/*`, `src/loop/servers/files_server.py`, `src/loop/servers/system_server.py`, or any unrelated uncommitted hunks.

---

## 4. Exact Contracts & Minimal Changes

### Item 1: Preserve content on `claim_blocked` (`src/loop/agent.py`)
- **Lines:** [src/loop/agent.py:1203–1209](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/agent.py#L1203-L1209)
- **Contract:**
  - Keep `record["claim_blocked"] = True`.
  - Define distinct fallback/correction strings per `ungrounded` branch:
    - `"write"`: `"I didn't manage to change the file. Tell me which one and I'll try again."`
    - `"read"`: `"I couldn't read the file, so I can't tell you what's in it. Which one is it?"`
    - other (content mismatch): `"I got that wrong. Ask me again and I'll go through the file properly."`
  - If `reply.content` and `reply.content.strip()` is non-empty:
    - Preserve `reply.content.rstrip()` and append `"\n\n(" + note + ")"` (using an honest, brief correction note matching the branch, e.g.:
      - `"write"`: `"Note: I didn't actually change the file."`
      - `"read"`: `"Note: I haven't actually read the file."`
      - other: `"Note: that didn't match what's actually in the file."`
    - )
  - If `reply.content` is empty/whitespace-only:
    - Use the existing short fallback message verbatim.
- **Note:** Only modify the `if ungrounded:` block; do not alter `remember_pending`, `claims_action`, or `promises_later` blocks.

### Item 2: Reconcile duplicate `memory.md` and fix contradictory `persona.md`
- **Verification of references:** A repo-wide search across `src/loop/*.py`, `src/loop/tests/*.py`, and `src/loop/servers/*.py` confirms `src/loop/memory.md` is **never referenced anywhere**. `agent.py:42` sets `MEMORY_FILE = Path("memory.md")` (repo root), and `desktop_app.py:218` executes `os.chdir(REPO)`.
- **Minimal changes:**
  1. `memory.md` (repo root, under `## Facts`): add the unique bullet from `src/loop/memory.md:9`:
     ```markdown
     - When running as the desktop mascot (minimized window), you can walk around the taskbar in any direction, turn smoothly, sit/perch on open window title bars or the taskbar edge, stand back up, point at things on screen, react with expressions/gestures, and follow the mouse cursor with your eyes. Don't say you can't walk, sit, or move around.
     ```
  2. **Delete** `src/loop/memory.md` (no stub needed since nothing reads it).
  3. `src/loop/persona.md` ([lines 35–38](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/persona.md#L35-L38)): replace the contradictory sentence:
     - Old: `You don't steer it: you can't wave, point or raise your hands on request. If they ask, say so honestly; it isn't hooked up yet.`
     - New: `When you're on the desktop as the mascot, you can walk around the taskbar, turn smoothly, sit or perch on window title bars or the taskbar edge, stand back up, point at things on screen, react with expressions and gestures, and follow the cursor with your eyes. Be honest about anything beyond that.`
- **Contract:** Preserve all existing bullets in root `memory.md` and all other sections of `persona.md`.

### Item 3: Remove hardcoded `llama.cpp` version path (`src/loop/mcp_servers.json` & `src/loop/servers/screen_server.py`)
- **`src/loop/mcp_servers.json` ([lines 283–284](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/mcp_servers.json#L283-L284)):**
  - Remove `"--llama-server", "{root}/llama-b13171-bin-win-vulkan-x64/llama-server.exe"` from `servers.screen.args`.
  - Keep all other args (including `--log-dir`, `--preload`, `--uploads`) as they currently are in the working tree.
- **`src/loop/servers/screen_server.py` ([lines 406–426](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/servers/screen_server.py#L406-L426)):**
  - Add helper function:
    ```python
    def find_llama_server(repo: Path | None = None) -> str | None:
        root = repo or Path(__file__).resolve().parent.parent.parent
        found = sorted(root.glob("llama-*/llama-server.exe"))
        return str(found[-1]) if found else None
    ```
    (Matches `desktop_app.find_server()` glob semantics: sorted, latest match.)
  - In `VisionWorker._command()`:
    - Keep `model` and `mmproj` checks unchanged.
    - Resolve binary:
      ```python
      server_bin = self.llama_server if self.llama_server is not None else find_llama_server()
      if not (server_bin and os.path.isfile(server_bin)):
          if self.llama_server is not None:
              raise ToolError(f"llama-server not found at {self.llama_server}.")
          raise ToolError("llama-server not found (searched llama-*/llama-server.exe relative to the repo root).")
      ```
    - Pass `server_bin` as element 0 of the returned command list instead of `self.llama_server`.
  - When `--llama-server` is explicitly passed as `""` (empty string), treat as explicit invalid path and raise `ToolError` (because `"" is not None`). If omitted (`None`), auto-discover via `find_llama_server()`.
  - Optional: store `self._repo` or patch `find_llama_server` in tests for deterministic glob testing.

### Item 4: Stop `Listener` thread in `VoiceSession.close()` (`src/loop/speech/listen.py` & `src/loop/speech/session.py`)
- **`src/loop/speech/listen.py`:**
  - In `Mic.__init__()`: add `self._closed = threading.Event()`.
  - In `Mic.__iter__()`:
    - Change `while True:` to `while not self._closed.is_set():`.
    - Inside `except queue.Empty:`:
      - If `self._closed.is_set(): break` before yielding `MIC_LOST` or calling `self.reopen()`.
      - Guard `self.reopen()` with `if self._closed.is_set(): break`.
  - In `Mic.reopen()`: return `False` immediately if `self._closed.is_set()`.
  - In `Mic.close()`: call `self._closed.set()` first, then stop/close `self.stream` inside `try/except`, and unblock `self.chunks.put_nowait(None)` (so `Listener.run()` wakes immediately instead of waiting up to `MIC_LOST_AFTER = 2.0` s).
  - In `Listener.__init__()`: add `self._stop = threading.Event()` and `self._thread: threading.Thread | None = None`.
  - In `Listener.start()`: store `self._thread = thread` and return `thread`.
  - Add `Listener.stop(self, timeout: float = 2.0) -> None`:
    ```python
    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if hasattr(self.source, "close"):
            try:
                self.source.close()
            except Exception:
                pass
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)
    ```
  - In `Listener.run()`: check `if self._stop.is_set() or chunk is None: break` at the top of `for chunk in self.source:`. Also skip the post-loop final `_collect(final=True)` if `self._stop.is_set()` (don't emit a late command during shutdown).
- **`src/loop/speech/session.py` ([lines 272–276](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/speech/session.py#L272-L276)):**
  - In `VoiceSession.close()`:
    ```python
    def close(self) -> None:
        if self.listener:
            self.listener.stop()
        if self.mic:
            self.mic.close()
        self.speaker.wait(timeout=10)   ## Let her finish the last sentence ("Bye!")
        self.speaker.close()
    ```
  - Contract: safe when `self.listener` is `None`, safe when `self.mic` is `None`, and idempotent on repeated `close()` calls.

### Item 5: Re-check `generation` under lock in `Speaker._synth_loop()` (`src/loop/speech/speaker.py`)
- **Lines:** [src/loop/speech/speaker.py:186–199](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/speech/speaker.py#L186-L199)
- **Contract:**
  - After `samples = self.tts.synth(sentence)` completes:
    ```python
    with self.lock:
        if generation != self.generation:
            continue
        self.timings.append((sentence, time.perf_counter() - t0, len(samples) / self.tts.sample_rate))
        self.audio.put((generation, samples, sentence))
    ```
  - Also keep the initial `if generation != self.generation: continue` check before calling `self.tts.synth(sentence)` (read under `self.lock` is harmless/good, though CPython int read is atomic; checking under `self.lock` after synth is the required race fix).
  - Do not call `self._done_one(generation)` on stale discard (`stop()` already reset `self.pending = 0` and set `self.idle`).

### Item 6: Log `_jobs_server` startup errors and close on quit (`src/loop/window.py`)
- **Contract check on `job_apply_server.serve_in_background()`** ([src/loop/job_apply_server.py:652–667](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/job_apply_server.py#L652-L667)):
  - Returns `ThreadingHTTPServer | None` (returns `None` if `jobs.csv` is absent or port bind raises `OSError`).
  - `ThreadingHTTPServer` supports `.shutdown()` and `.server_close()`.
- **Minimal changes in `src/loop/window.py`:**
  1. `App.__init__()` (near line 794): initialize `self._jobs_server = None`.
  2. `App.run()` ([lines 1555–1562](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/window.py#L1555-L1562)):
     ```python
     except Exception:
         logging.getLogger("coco.jobs").exception("Failed to start job_apply_server")
         self._jobs_server = None
     ```
     (Follows the exact `logging.getLogger("coco.mascot").exception(...)` convention already used at lines 1005, 1027, 1472 of `window.py`.)
  3. `App.quit()` ([lines 1511–1522](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/window.py#L1511-L1522)):
     - Before returning (or right after stopping flag is set, and even if `self.windows` is empty? Keep guarded once via popping `server = getattr(self, "_jobs_server", None); self._jobs_server = None`):
       ```python
       server, self._jobs_server = getattr(self, "_jobs_server", None), None
       if server is not None:
           try:
               server.shutdown()
           except Exception:
               logging.getLogger("coco.jobs").exception("Failed to shut down job_apply_server")
           try:
               server.server_close()
           except Exception:
               logging.getLogger("coco.jobs").exception("Failed to close job_apply_server")
       ```
     - Note: execute the server shutdown block **before** the early-return check only if `self._jobs_server` is still non-None, or inside `quit()` unconditionally whenever `self._jobs_server is not None` so a `quit()` called after `stopping.set()` still closes it.

### Item 7: Use private `WinDLL` with `use_last_error=True` in `already_running()` (`src/loop/desktop_app.py`)
- **Lines:** [src/loop/desktop_app.py:186–194](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/desktop_app.py#L186-L194)
- **Contract:**
  ```python
  def already_running() -> bool:
      """One Coco at a time. A second start brings the first one's window forward instead."""
      from ctypes import wintypes
      kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
      kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
      kernel32.CreateMutexW.restype = wintypes.HANDLE
      kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
      if ctypes.get_last_error() != 183:   ## ERROR_ALREADY_EXISTS
          return False
      hwnd = ctypes.windll.user32.FindWindowW(None, "Coco")
      if hwnd:
          ctypes.windll.user32.ShowWindow(hwnd, 9)        ## SW_RESTORE
          ctypes.windll.user32.SetForegroundWindow(hwnd)
      return True
  ```
- **Contract note:** Never mutates global `ctypes.windll.kernel32`. Note that `ctypes.WinDLL` is only called on Windows; tests mock `ctypes.WinDLL`, `ctypes.get_last_error`, and `ctypes.windll.user32` (with `create=True` if needed on non-Windows).

### Item 8: Cache `hips.matrixWorld`-transformed rest points once per substep (`src/loop/ui/coat_cloth.js`) — Frontend
- **Lines:**
  - Buffer allocation near [src/loop/ui/coat_cloth.js:285](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/ui/coat_cloth.js#L285)
  - Step 1 loop at [src/loop/ui/coat_cloth.js:370–395](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/ui/coat_cloth.js#L370-L395)
  - Step 2 LRA clamp loop at [src/loop/ui/coat_cloth.js:450–462](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/ui/coat_cloth.js#L450-L462)
    *(Note: ticket cites line 449; in the current file the `pRest.set(...).applyMatrix4(hips.matrixWorld)` inside step 2 is at line 452.)*
- **Contract (zero per-frame allocations, fixed `1/120 s` substep XPBD unchanged):**
  1. Alongside `preSolveX/preSolveY/preSolveZ` (line 285), pre-allocate:
     ```javascript
     const restX = new Float32Array(U), restY = new Float32Array(U), restZ = new Float32Array(U);
     ```
  2. In `solveSubstep(h)`, step 1 loop (`for (let u = 0; u < U; u++)`):
     - Compute `pRest.set(hipsLocalRest[u * 3], hipsLocalRest[u * 3 + 1], hipsLocalRest[u * 3 + 2]).applyMatrix4(hips.matrixWorld);` **once**.
     - Store `const rx = restX[u] = pRest.x, ry = restY[u] = pRest.y, rz = restZ[u] = pRest.z;`.
     - Use `rx, ry, rz` for both the pinned/non-finite reset and the rest-shape tether.
  3. In `solveSubstep(h)`, step 2 LRA clamp loop (lines 450–462):
     - Remove the redundant `pRest.set(...).applyMatrix4(hips.matrixWorld)`.
     - Read `const rx = restX[u], ry = restY[u], rz = restZ[u];` and compute `dx = px[u] - rx, dy = py[u] - ry, dz = pz[u] - rz`, clamping to `rx + dx * s`, etc.
  4. Do **not** modify `reset()`, `pushHair()`, `computeVertexNormals()`, or the `1/120 s` substep accumulator.
- **Numerical equivalence:** Exact bit-for-bit identity since `hips.matrixWorld` does not change within a substep.

---

## 5. Verification Plan

### Backend Unit Tests (run from `src/loop/`)
```powershell
python -m unittest tests.test_agent_guards tests.test_streaming tests.test_speed_fixes tests.test_screen_server tests.test_speech tests.test_window tests.test_desktop_app -v
```

Required new unit tests:
1. **`tests/test_agent_guards.py`** (Item 1):
   - Non-empty `reply.content` with `ungrounded == "write"`, `"read"`, and content-mismatch preserves original content, appends correction note, and sets `record["claim_blocked"] = True`.
   - Empty / whitespace-only `reply.content` falls back to the short fallback string for all three branches.
2. **`tests/test_screen_server.py`** (Item 3):
   - Explicit valid `--llama-server` path succeeds.
   - Explicit missing `--llama-server` path raises `ToolError`.
   - Omitted (`None`) path resolves via `llama-*/llama-server.exe` glob (picking latest sorted match).
   - Omitted (`None`) path with no match raises `ToolError`.
3. **`tests/test_speech.py`** (Items 4 & 5):
   - `VoiceSession.close()` stops `listener` and closes `mic`, prevents `Mic.__iter__` from reopening after close, and is a safe no-op when `listener` is `None` or called twice.
   - `Speaker._synth_loop()` discards stale synthesized audio (never puts on `self.audio` or appends to `self.timings`) when `stop()` bumps `self.generation` while `tts.synth()` is in flight.
4. **`tests/test_window.py`** (Item 6):
   - `App.__init__` initializes `self._jobs_server = None`.
   - `App.run()` logs startup exceptions from `job_apply_server.serve_in_background` via `coco.jobs` logger and leaves `_jobs_server = None`.
   - `App.quit()` calls `shutdown()` and `server_close()` on `_jobs_server`, tolerating exceptions from either.
5. **`tests/test_desktop_app.py`** (Item 7):
   - `already_running()` uses `ctypes.WinDLL("kernel32", use_last_error=True)` and returns `True` + restores/focuses window when `ctypes.get_last_error() == 183`.
   - Returns `False` without calling `FindWindowW` when `ctypes.get_last_error() != 183`.

### Frontend Checks (Item 8)
```powershell
node --check src/loop/ui/coat_cloth.js
```
Run from `src/loop/`:
```powershell
python -m unittest tests.test_avatar_page -v
```
*(Note: `test_avatar_page.py` skips Playwright tests if `playwright` is not installed and skips `coco.vrm`-dependent checks if the model file is absent; report skipped tests explicitly.)*

---

## 6. Edge Cases & Risks

| Risk / Edge Case | Mitigation |
|---|---|
| `Mic.close()` pushes `None` sentinel into `self.chunks` | `Listener.run()` already treats `chunk is None` as end-of-stream and breaks cleanly; `self._stop.is_set()` additionally prevents final `_collect(final=True)` from emitting a command during shutdown. |
| `VoiceSession.close()` called from inside the listener thread | `Listener.stop()` guards `thread is not threading.current_thread()` before calling `thread.join()`. |
| `Speaker._synth_loop()` race between `stop()` and `audio.put()` | Holding `self.lock` across both `generation != self.generation` check and `timings.append` + `audio.put` eliminates the race completely. |
| `window.py` `App.quit()` called before `App.run()` or twice | `self._jobs_server = None` in `__init__` and clearing `self._jobs_server = None` before calling `shutdown()`/`server_close()` guarantees idempotency. |
| Uncommitted edits in `window.py` and `mcp_servers.json` | Backend agent edits only the targeted lines and verifies `git diff` does not revert unrelated changes. |
| `coat_cloth.js` line drift (`449` in ticket vs `452` on disk) | Frontend agent targets the LRA clamp loop inside `solveSubstep()` by code context, not blind line number. |
| `src/loop/mcp_servers.json` `--preload` discrepancy | Ticket risk table mentioned uncommitted `--preload` removal, though current file still has `--preload`. Backend leaves `--preload` as-is and only removes `--llama-server` and its path arg. |
