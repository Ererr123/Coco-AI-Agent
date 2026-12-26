# Coco Session Summary — 2026-12-25

## 1. Committed & Pushed (`origin/coco-movement`, `4224eb0`)

Committed and pushed 33 files (no `Co-Authored-By` tag):

### Unified Fixed-Timestep XPBD Physics Overhaul (7-Agent Pipeline)
- **Ticket / Design:** `docs/tickets/unified-physics.md`, `docs/designs/unified-physics.md`
- **`src/loop/ui/physics.js` (new):** Single `1/120 s` accumulator (`maxDt = 0.1`, `maxSubsteps = 8`, backlog drop) orchestrating hair/bust (`springs.runSubstep`), lower-coat XPBD cloth (`coatCloth.solveSubstep`), velocity-neutral `pushHair()`, and once-per-frame `writeBack()` with a `0.15 m` hips teleport guard. Syncs `vrm.scene.updateMatrixWorld(true)` once per frame instead of per substep.
- **`src/loop/ui/coat_cloth.js` (new):** Vertex-level XPBD cloth solver on `Body_(merged)_1` (439 lower-coat verts, 425 welded particles, 1,187 stretch constraints, 1,102 bend constraints, 11 full-radius capsules). Includes Lagrange multipliers reset per substep, `dt`-scaled damping, clamped tether, edge max-stretch (`1.15`) + hips LRA clamp (`0.18 m`), alternating post-collision leg push + stretch clamp passes, NaN guards, `UpperLeg` pad `0.024`, cached `rSq`, and recoil-free `pushHair()` (shifts both `_currentTail` and `_prevTail`).
- **`src/loop/ui/body.js`:** Added idempotent `disableCoatSkirtJoints(vrm)` (retires 14 redundant VRoid `CoatSkirt` spring bones whose vertices were 99.9% hard-skinned to `UpperLeg`/`Hips`/`LowerLeg`). Exposed `runSubstep` and `hasNaN()` on `createSpringStepper`, hoisted scratch buffers, lowered `PBD_ITERATIONS` (`4 → 2`).
- **`src/loop/ui/avatar.js`:** Replaced split steppers with `createPhysics(T, vrm)`, `physics.settle(0.8, true)`, and `physics.step(d)`.
- **`coco.vrm` & `anims/`:** Untouched.

### Mascot Performance, Modes & Loading Ring
- **`src/loop/ui/mascot.html`:**
  - Replaced synchronous full-res `gl.readPixels()` (which caused a 169 ms GPU pipeline stall in profiling) with **WebGL2 async `PIXEL_PACK_BUFFER` + `fenceSync` readback** (with downsampled 2D fallback).
  - Stamped `.load-ring` into the Windows cutout region while `!ready` so the spinning ring is no longer clipped off in the small mascot form.
  - Added `#modeBtn` to toggle `idle` vs `sitting` mode.
- **`src/loop/mascot_brain.py` / `src/loop/window.py`:** Toggleable `idle`/`sitting` mode, preserved dropped `Y` position (no bottom snapping), and inward/outward `front`/`back` depth walking.
- **Verification:** `test_avatar_page` + `test_mascot_page` → **65/65 OK**.
- **Also included in `4224eb0`:** `.claude/agents/`, `docs/tickets/`, `docs/designs/`, `docs/coco-movement-summary.md` (local path redacted), `src/loop/ui/moves.js`, `src/loop/page_focus.py`, and related tests.

---

## 2. Uncommitted Work (Ready to Test & Commit)

### New MCP Assistant Servers (7-Agent Pipeline)
- **Ticket / Design:** `docs/tickets/files-and-system-servers.md`, `docs/designs/files-and-system-servers.md`
- **`src/loop/servers/files_server.py` (new):** Desktop & File Organizer (`coco-files`)
  - OneDrive-aware Known Folder resolution (`Desktop`, `Downloads`, `Documents`, `Pictures`), strict `Path.resolve()` + `is_relative_to()` containment, system-dir/`AppData` blocks, symlink/junction cycle protection (`visited: set[Path]`), no permanent deletes.
  - **Tools (6):** `scan_folder`, `preview_organize` (dry-run; `Screenshots` before `Images`; skips shortcuts/dotfiles/`desktop.ini`/subfolders), `apply_organize` (single-use `plan_id`, 15-min TTL, atomic `files_undo.json`), `undo_last_organize` (conflict-safe LIFO), `find_duplicates` (SHA-256, read-only), `disk_usage_breakdown`.
- **`src/loop/servers/system_server.py` (new):** App Launcher, Window Manager & System Controls (`coco-system`)
  - Private `ctypes.WinDLL(..., use_last_error=True)` handles with explicit `argtypes`/`restype` (no shared `ctypes.windll` mutation).
  - **Tools (7):** `system_status` (optional `psutil` + Win32 fallback), `list_app_windows` (avoids collision with `screen.list_windows`), `manage_window` (`focus`, `minimize`, `maximize`, `restore`, `snap_left`, `snap_right`, `snap_full`), `open_app` (allowlisted argv, `shell=False`), `open_folder` (`profile_dir`-contained), `open_url` (`http`/`https` only), `media_control`.
- **`src/loop/mcp_servers.json`:** Registered both under `servers` (`enabled: false`, `log_payloads: false`, `untrusted_content: true`) and lazy `tool_groups` (`files`, `system`). Total: 56 tools, zero duplicates.
- **`src/loop/mcp_servers.local.json` (git-ignored):** Enabled `"files": {"enabled": true}` and `"system": {"enabled": true}` — verified both start cleanly in `logs/mcp-servers.log`.
- **Tests:** `src/loop/tests/test_files_server.py`, `src/loop/tests/test_system_server.py` → **34 passed, 1 skipped** (Windows symlink privilege; mocked symlink escape test passed).

### LLM Lag Diagnosis & Background Slot Guard
- **Root causes found:**
  1. **Background KV-cache thrashing:** `job_tracker.py` and `job_fit.py` called `llama-server`'s single `-np 1` slot while chatting, wiping the ~7k-token chat cache and triggering 2–3 minute stalls.
  2. **System RAM exhaustion (`99.6%` used):** ~20 GB of compressed/kernel/cached memory pushed `llama-server` into the pagefile (`12–16 tok/s` prompt eval → startup timeout).
- **Fix applied (`src/loop/window.py`):** Added `BG_IDLE_SECONDS = 180`, `self._last_chat`, and `_chat_is_active()` so automatic `_email_checks()`, `_daily_jobs()`, and the email catch-up timer defer while replying/speaking or within 3 minutes of the last message. (`test_window` → **87/87 OK**.)
- **`coco.bat`:** Briefly tested `--load-mode none` (which forced Qwen4's 14 GB lazy table into RAM and caused paging) and **immediately reverted to `--load-mode mmap`**.
- **Model decision:** Stay on `Qwen4-35B-A3B-Heretic-Q4_K_M.gguf` (dense 9B models were already rejected at `17.7/20`–`19/20` in `docs/phase-4-speed.md`). Optional future quant upgrade: `IQ4_XS` (~2–3 GB smaller).

---

## 3. Immediate Next Steps
1. **Reboot Windows** (or run `wsl --shutdown` and close Docker/Coco) to clear the `99.6%` RAM usage so `llama-server` returns to `~130+ tok/s`.
2. **Reopen Coco** and verify:
   - Smooth mascot motion (async PBO readback), spinning loading ring, and clean standing/sitting coat drape.
   - New tools live: *"what are my current system stats?"*, *"preview organizing my desktop"*, *"find duplicate files in downloads"*, *"snap Chrome to the left"*.
3. When satisfied, commit and push the uncommitted `files_server.py`, `system_server.py`, `mcp_servers.json`, `window.py` cache guard, and new tests (leaving unrelated earlier branch files unstaged unless requested).
