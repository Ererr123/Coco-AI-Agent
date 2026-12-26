# Ticket: Stabilize Coco (Path A Bug Fixes & Hardening)

**Slug:** `stabilize-coco`
**Source Audit:** [codebase-analysis-2026-12-25.md](../codebase-analysis-2026-12-25.md) (Path A)
**Status:** Ready for Architect

---

## Goal

Stabilize the current local Coco stack with eight targeted, low-risk bug fixes and reliability improvements—without changing models, adding cloud offload, modifying 3D assets, or altering existing uncommitted work.

---

## User Story

As **Palmtree (Coco's daily desktop user)**,
I want Coco to **preserve useful partial answers instead of wiping them on guardrail trips, know her actual desktop movement capabilities from a single memory source, survive `llama.cpp` upgrades, shut down voice and local HTTP resources cleanly, surface job-server startup failures, avoid shared Win32 `ctypes` state races, and spend less CPU per frame in the coat cloth solver**,
so that **Coco is more honest, reliable, and responsive on my 32 GB RAM / 8 GB VRAM local machine**.

---

## Acceptance Criteria

### 1. Preserve content on `claim_blocked` (`src/loop/agent.py`)
- **AC-1.1:** In [agent.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/agent.py#L1199-L1215), when `ungrounded` triggers after retries (`record["claim_blocked"] = True`), the agent MUST NOT discard a non-empty `reply.content` and replace it wholesale with a generic one-liner.
- **AC-1.2:** When `reply.content.strip()` is non-empty, preserve the generated content and append a short, honest correction note (distinct for `"write"`, `"read"`, and content-mismatch cases) stating that the file was not actually changed / read / matched.
- **AC-1.3:** When `reply.content.strip()` is empty, fall back to the existing short fallback message.
- **AC-1.4:** `record["claim_blocked"] = True` continues to be recorded for logging/evals.
- **AC-1.5:** Unit tests in `src/loop/tests/test_agent_guards.py` verify both non-empty preservation + appended correction and empty fallback for all `ungrounded` branches.

### 2. Reconcile duplicate `memory.md` and fix contradictory `persona.md`
- **AC-2.1:** Confirm root [memory.md](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/memory.md) (the file actually loaded by `agent.py`) contains the unique fact currently trapped in [src/loop/memory.md](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/memory.md#L9) (desktop mascot walking, turning, sitting/perching on title bars/taskbar, standing back up, pointing, expressions/gestures, eye tracking).
- **AC-2.2:** Remove or clearly deprecate/redirect the unused duplicate `src/loop/memory.md` (with no loss of unique facts; architect to decide delete vs stub if any test/script references it).
- **AC-2.3:** Update the contradictory lines in [src/loop/persona.md](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/persona.md#L35-L38) (*"You don't steer it: you can't wave, point or raise your hands on request. If they ask, say so honestly; it isn't hooked up yet."*) so Coco's persona accurately reflects what she can do on the desktop mascot (walk, turn, sit/perch, stand, point, expressions/gestures, eye tracking) without claiming unimplemented capabilities.
- **AC-2.4:** Existing tests referencing `memory.md` / `persona.md` pass without regression.

### 3. Remove hardcoded `llama.cpp` version path (`src/loop/mcp_servers.json` & `src/loop/servers/screen_server.py`)
- **AC-3.1:** In [src/loop/mcp_servers.json](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/mcp_servers.json#L283-L284), remove the hardcoded `{root}/llama-b13171-bin-win-vulkan-x64/llama-server.exe` path from `servers.screen.args` (and note any uncommitted `--preload` removal is preserved as-is).
- **AC-3.2:** In [src/loop/servers/screen_server.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/servers/screen_server.py#L406-L426) (`VisionWorker` / `main()`), when `--llama-server` is omitted or not explicitly pinned, auto-discover the binary by globbing `llama-*/llama-server.exe` relative to the repo root (sorted, picking the latest match—matching `find_server()` in [desktop_app.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/desktop_app.py#L54-L56) and `coco.bat`).
- **AC-3.3:** When `--llama-server` IS explicitly passed, continue to honor that exact path and report a clear `ToolError` if missing.
- **AC-3.4:** Unit tests in `src/loop/tests/test_screen_server.py` cover: (a) explicit valid path, (b) explicit missing path error, (c) omitted path resolving via `llama-*/llama-server.exe` glob, and (d) omitted path with no match raising a clear `ToolError`.

### 4. Stop `Listener` thread in `VoiceSession.close()` (`src/loop/speech/session.py`)
- **AC-4.1:** Add a clean stop mechanism on `Listener` (in `src/loop/speech/listen.py`) if not already present, ensuring its loop exits promptly and does not reopen the mic via `Mic.__iter__` after stop is requested.
- **AC-4.2:** In [VoiceSession.close()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/speech/session.py#L272-L276), stop `self.listener` (and join briefly with a timeout if appropriate) before/alongside closing `self.mic`, so `Mic.__iter__` cannot reopen the microphone after `close()`.
- **AC-4.3:** Calling `close()` when `self.listener` is `None` (text/speak-only mode) or calling `close()` more than once is a safe no-op.
- **AC-4.4:** Add a unit test verifying `close()` stops the listener and prevents reopening the mic.

### 5. Re-check `generation` under lock in `Speaker._synth_loop()` (`src/loop/speech/speaker.py`)
- **AC-5.1:** In [Speaker._synth_loop()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/speech/speaker.py#L186-L199), after `self.tts.synth(sentence)` finishes, acquire `self.lock` and re-check `generation == self.generation` before appending to `self.timings` and putting `(generation, samples, sentence)` onto `self.audio`.
- **AC-5.2:** If `generation != self.generation`, discard the synthesized audio silently without enqueueing it or altering `self.pending`/`self.idle`.
- **AC-5.3:** Add a unit test simulating `stop()` called while `tts.synth()` is in flight and asserting the stale audio is never placed on `self.audio`.

### 6. Log `_jobs_server` startup errors and close on quit (`src/loop/window.py`)
- **AC-6.1:** In [App.run()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/window.py#L1555-L1562), instead of silently swallowing `except Exception: self._jobs_server = None`, log the exception (e.g., via `logging` / app error log consistent with `window.py` conventions) so import or port-bind failures are diagnosable.
- **AC-6.2:** In [App.quit()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/window.py#L1511-L1522), shut down / close `self._jobs_server` cleanly if it was started (guarded against `None` and exceptions so shutdown still completes).
- **AC-6.3:** Verify `self._jobs_server` is initialized to `None` before `run()` so `quit()` is safe even if called early.
- **AC-6.4:** Unit tests in `src/loop/tests/test_window.py` verify startup failure is logged (not silently lost) and `quit()` invokes shutdown/close on `_jobs_server`.

### 7. Use private `WinDLL` with `use_last_error=True` in `already_running()` (`src/loop/desktop_app.py`)
- **AC-7.1:** In [already_running()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/desktop_app.py#L186-L194), replace `ctypes.windll.kernel32.CreateMutexW(...)` + `ctypes.windll.kernel32.GetLastError()` with a private `kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)` handle and `ctypes.get_last_error()`.
- **AC-7.2:** Set `argtypes` / `restype` on `CreateMutexW` if helpful for safety/clarity without mutating shared `ctypes.windll.kernel32`.
- **AC-7.3:** Return `True` when `ctypes.get_last_error() == 183` (`ERROR_ALREADY_EXISTS`) and keep the existing bring-window-forward behavior.
- **AC-7.4:** Add unit test(s) covering both `last_error == 183` (returns `True`, focuses existing window) and `last_error != 183` (returns `False`) using mocks so tests run cleanly without interfering with a real running Coco instance.

### 8. Cache `hips.matrixWorld`-transformed rest points once per substep (`src/loop/ui/coat_cloth.js`)
- **AC-8.1:** In [solveSubstep()](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/ui/coat_cloth.js#L354-L459), compute `pRest = hipsLocalRest * hips.matrixWorld` for each vertex `u` **once per substep** (into pre-allocated typed arrays, e.g., `restX`/`restY`/`restZ`—no per-frame heap allocations) instead of calling `pRest.set(...).applyMatrix4(hips.matrixWorld)` again inside the XPBD iteration loop (currently at [line 449](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/ui/coat_cloth.js#L449)).
- **AC-8.2:** Reuse the cached `(restX[u], restY[u], restZ[u])` in both step 1 (pinned vertices & rest-shape tether) and step 2 (anchor LRA clamp across all XPBD iterations).
- **AC-8.3:** Cloth simulation behavior is numerically identical (no visual drift or regression in `coat_cloth.js` / avatar tests).

---

## Dependencies & Risks

| Risk / Dependency | Mitigation |
|---|---|
| Existing uncommitted work in `window.py` (`BG_IDLE_SECONDS = 180`), `mcp_servers.json` (`files`/`system`, vision `--preload` removed, `COCO_VISION_IDLE_MIN=5`), `files_server.py`, and `system_server.py` | Keep diffs minimal and surgical around the target lines; do not revert or alter unrelated uncommitted changes. |
| `src/loop/agent.py` `claim_blocked` change alters prompt/eval behavior on ungrounded write turns | Re-run `test_agent_guards.py`, `test_streaming.py`, and `test_speed_fixes.py` to confirm no guard regressions. |
| `src/loop/speech/listen.py` may need a stop `Event` checked inside `Mic.__iter__` | Architect should confirm minimal change in `listen.py` so `VoiceSession.close()` cleanly interrupts blocking reads without deadlocking. |
| `job_apply_server.serve_in_background()` return type | Verify the exact object returned (e.g., `ThreadingHTTPServer` with `.shutdown()` / `.server_close()`) before calling close in `window.py`. |
| `test_avatar_page.py` skips Playwright tests if assets/browser are absent | Verify `coat_cloth.js` syntax and run available JS/Playwright checks; report any skipped tests clearly. |

---

## Out of Scope

Explicitly excluded from this ticket:
- **No model switch** (keep `Qwen4-35B-A3B-Heretic-Q4_K_M.gguf` and `Qwen3-VL-8B-Instruct`).
- **No cloud offload** or external LLM API integration.
- **No git committing or pushing.**
- **No touching `coco.vrm` or anything under `anims/`.**
- No eager-vs-lazy voice model refactor (Path B).
- No `app.js` incremental markdown streaming rewrite or `mascot.html` PBO refactor (separate follow-up ticket).
- No `body.js` dead code removal or `coat_cloth.js` `computeVertexNormals()`/`pushHair()` algorithm changes beyond caching `hips.matrixWorld` rest points.
- No changes to `files_server.py` or `system_server.py`.

---

## Handoff to Architect

Please review the 8 acceptance criteria above and produce a concise implementation plan covering:
1. Exact function/line changes for `agent.py`, `memory.md` / `src/loop/memory.md` / `src/loop/persona.md`, `mcp_servers.json` / `screen_server.py`, `speech/session.py` (+ `speech/listen.py` stop flag), `speech/speaker.py`, `window.py` (+ `job_apply_server` return contract), `desktop_app.py`, and `ui/coat_cloth.js`.
2. Confirm whether any file or test imports or reads `src/loop/memory.md` directly before deciding between deleting it vs leaving a redirect stub.
3. Exact unit tests to add/update for `backend` and `frontend`, and the verification test commands for `qa`.
