# Ticket: LLM-Driven Desktop Organizing (`move_items` & Smart Workflow)

## Ticket Title & Goal

**Title:** Add direct `move_items` tool and update tool routing for LLM-driven desktop organizing (≤ 10 top-level folders)

**Goal:** Let Coco use her own reasoning ("her brain") to inspect a user's Desktop (or other allowlisted folder), design **at most 10 clean topic folders** tailored to the actual contents (including `To Delete/` for junk, empties, and duplicates), and execute the moves immediately in a single undoable batch—without forced `preview → plan_id → apply` friction and without relying on dumb extension-only sorting.

---

## User Story

As a Coco user with a cluttered Desktop (e.g. ~56 folders plus loose files), I want to say "organize my desktop" and have Coco inspect what's actually there, design a smart layout of **no more than 10 folders**, create those folders, and move both files and folders into them right away—while putting anything disposable in `To Delete/` and letting me undo the entire batch with one call if I change my mind.

---

## Repo Context (Grounded Facts)

- `src/loop/servers/files_server.py` (1365 lines) implements the `coco-files` MCP server with:
  - Allowlisted roots via `resolve_default_roots()` (OneDrive-aware Windows Known Folders: `Desktop`, `Downloads`, `Documents`, `Pictures`) and `PathGuard` (`resolve_dir`, `ensure_contained`, system-path blocking).
  - `FileOps` injectable filesystem adapter for unit testing.
  - Safety constants: `IGNORED_FILENAMES = {"desktop.ini"}`, `SHORTCUT_EXTENSIONS = {".lnk", ".url", ".desktop"}`, `FILE_ATTRIBUTE_HIDDEN = 0x2`, `FILE_ATTRIBUTE_SYSTEM = 0x4`, `TO_DELETE_DIR = "To Delete"`.
  - `_collision_free_dest()` (`stem (N).ext`) and `UndoLog` persisting atomic batches to `%APPDATA%\coco\files_undo.json` (max `MAX_UNDO_BATCHES = 50`).
  - `scan_folder(folder="Desktop", include_hidden=False, max_items=200, depth=1)` (lines 817–897): currently defaults to `max_items=200` and caps at `limit = min(max_items, 500)`, with `max_depth = min(depth, 3)`. On a Desktop with ~56 folders plus files inside them at `depth=2`, 200 entries easily truncates mid-list before Coco can see the full picture.
  - `preview_move_items(moves: list[dict[str, str]], folder: str = "Desktop")` (lines 977–1077): already validates relative paths, `PathGuard` containment, self-move/into-subfolder guards, duplicate sources, and collision-free destinations, but forces a two-step `plan_id` → `apply_organize` round-trip.
  - `auto_organize` (lines 663–815): one-step deterministic extension-based sorter that leaves non-empty folders untouched.
  - `undo_last_organize()` (lines 1134–1175): reverses the most recent un-undone batch in `files_undo.json` without overwriting conflicts.
- `src/loop/mcp_servers.json` (lines 43–48, 376–404):
  - `tool_groups.files.description` currently promotes one-step automatic organizing.
  - `servers.files.tools.auto_organize.description` explicitly marks `auto_organize` as `"DEFAULT tool for organizing a folder (e.g. 'organize my desktop'…)"`.
  - `scan_folder` and `preview_move_items` currently have empty `{}` overrides.

---

## Acceptance Criteria

1. **New direct `move_items` tool in `src/loop/servers/files_server.py`**
   - Accepts `moves: list[dict[str, str]]` where each entry is `{"item": "<relative file or folder>", "dest_folder": "<target folder name>"}`, plus `folder: str = "Desktop"`.
   - Auto-creates every needed `dest_folder` inside the resolved target folder (may optionally accept `create_folders: list[str] | None = None` for explicitly creating empty topic folders if needed).
   - Executes **immediately in one step** — no `preview_organize` / `preview_move_items` / `plan_id` / `apply_organize` round-trip required.
   - Returns a concise human-readable summary listing: total moved, folders created / destination counts, any collision renames, any skipped/errored items with reasons, and the batch ID / `undo_last_organize()` hint.

2. **Moves both files and folders safely (no permanent deletes)**
   - Moves both loose files and folders chosen by Coco (including `.lnk`/`.url`/`.desktop` shortcuts if Coco explicitly specifies them in `moves`, or controlled by an explicit safe default/parameter as decided by the architect).
   - **Never** touches `desktop.ini`, hidden/system files (`file_ops.is_hidden()` — dotfiles, `FILE_ATTRIBUTE_HIDDEN`, `FILE_ATTRIBUTE_SYSTEM`), or symlinks that escape the allowed `root`.
   - **Zero permanent deletions:** no `unlink`, `rmdir`, `shutil.rmtree`, or Recycle Bin calls. Items Coco flags as junk, empty, or duplicate are moved into `To Delete/`.

3. **Full path, collision, and self-move safety**
   - Reuses/shares `PathGuard` containment checks (`resolve_dir`, `ensure_contained`) so absolute paths, `..` traversal, and escaping symlinks are rejected per item without aborting valid moves.
   - Rejects moving the target/root folder itself, moving a folder into itself or one of its own subfolders, moving an item already in its target folder, and duplicate source entries in the same `moves` list.
   - Uses `_collision_free_dest()` so destination collisions are renamed (`stem (N).ext`) rather than overwritten.
   - Catches per-item `OSError`/`PermissionError`/`ToolError` cleanly, logs them in `skipped`, and continues executing remaining valid moves.

4. **Single atomic undo batch**
   - All succeeded moves from a single `move_items` call are appended to `files_undo.json` via `UndoLog.append_batch()` as **one batch** (unique ID, e.g. `move-<token>`, plus timestamp).
   - If zero items move, no empty batch is appended to `files_undo.json`.
   - Calling `undo_last_organize()` once cleanly reverts the entire `move_items` batch (without overwriting conflicts).

5. **`scan_folder(depth=2)` shows enough entries to plan in 1 call**
   - Raise/tune `scan_folder`'s `max_items` default and cap (currently `max_items: int = 200`, cap `500`) so a Desktop with ~56 folders plus files inside them can be inspected in a single `scan_folder(folder="Desktop", depth=2)` call without truncating mid-list (e.g. higher default/cap or smart per-folder child preview cap — architect to pick the cleanest balance for context size vs completeness).
   - Existing `scan_folder` read-only guarantees and `depth` cap (`min(depth, 3)`) remain intact.

6. **Clear LLM-driven workflow in `src/loop/mcp_servers.json`**
   - Expose `"move_items"` in `servers.files.tools` with explicit description and `arg_descriptions`.
   - Update `tool_groups.files.description` and tool descriptions (`scan_folder`, `move_items`, `auto_organize`) so on requests like `"organize my desktop"`, Coco reliably follows:
     1. **Step 1:** Call `scan_folder(folder="Desktop", depth=2)` to inspect actual folders and files.
     2. **Step 2:** Design **at most 10 clean topic folders** based on actual contents (including `To Delete/` for junk/empties/duplicates).
     3. **Step 3:** Call `move_items(moves=[...], folder="Desktop")` to create those folders and move items immediately in one batch.
     4. **Step 4:** Report the final folders created, what went to `To Delete/`, and remind the user that `undo_last_organize()` reverts the entire batch.
   - Re-label `auto_organize` clearly as a **simple extension-only fallback** (NOT the default for `"organize my desktop"`).
   - Keep `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize`, `find_duplicates`, and `disk_usage_breakdown` intact and documented accurately.

7. **Automated unit tests cover all new behavior**
   - Tests (using injected `FileOps`, temp roots, and temp `state_dir`) verify:
     - `move_items` creates destination folders and moves both files and folders immediately in one call (no `plan_id`).
     - Moving `.lnk`/`.url` shortcuts works when explicitly requested (if enabled by design), while `desktop.ini`, dotfiles, hidden/system files, and escaping symlinks are always refused/skipped.
     - Rejects absolute paths, `..` traversal, self-moves, moving a folder into its own subfolder, and duplicate sources without aborting valid moves in the same batch.
     - Collision-safe renaming (`stem (N).ext`) never overwrites existing items.
     - Single undo batch recorded in `files_undo.json`, and `undo_last_organize()` restores the entire batch cleanly; zero-move calls append no batch.
     - `scan_folder(depth=2)` returns full listing for a simulated 56-folder Desktop with children without truncating mid-list.
     - `src/loop/mcp_servers.json` is valid JSON, exposes `move_items`, documents the 4-step workflow (≤ 10 folders), and marks `auto_organize` as an extension-only fallback.
     - Existing tests for `auto_organize`, `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize`, `find_duplicates`, and `disk_usage_breakdown` continue to pass.

---

## Dependencies & Risks

- **Dependencies:** Existing `PathGuard`, `FileOps`, `UndoLog`, `_collision_free_dest`, and `preview_move_items` validation logic in `src/loop/servers/files_server.py`.
- **Context size vs truncation:** Raising `scan_folder` `max_items` too high without care could bloat prompt context on very large folders (e.g. a huge `Downloads/`). Architect should consider a sensible default/cap (or optional per-folder preview limit at `depth >= 2`) so a ~56-folder Desktop fits in one call without blowing out context.
- **Folder count enforcement:** The "≤ 10 top-level folders" goal is primarily guided via Coco's planning instructions in `mcp_servers.json`; decide whether `move_items` should remain flexible (e.g. for follow-up moves into existing folders) or warn/reject when creating too many distinct top-level destinations in one call.
- **Shortcuts handling:** `preview_move_items` currently doesn't block shortcuts, whereas `auto_organize` skips them. Clearly document and test whether `move_items` allows explicitly requested `.lnk`/`.url` moves (never blocking `desktop.ini`, hidden/system, or escaping symlinks).
- **Model routing:** Descriptions in `mcp_servers.json` must unambiguously steer Coco to `scan_folder(depth=2)` → `move_items` rather than `auto_organize` or `preview_move_items`.

---

## Out of Scope

- No permanent deletion of any file or folder (no `unlink`, `rmdir`, `shutil.rmtree`).
- No Recycle Bin writes, reads, or emptying.
- No modifications to `coco.vrm`, animations, or avatar assets.
- No git commit or push as part of this ticket.

---

## Handoff to Architect

Please design the minimal, clean implementation plan for `src/loop/servers/files_server.py` and `src/loop/mcp_servers.json`:
1. Shared helper extraction between `preview_move_items` and the new direct `move_items(moves, folder="Desktop", ...)` tool (avoiding duplicated validation logic).
2. Exact signature for `move_items` (including whether to add optional `create_folders` and explicit shortcut behavior), plus whether to warn on >10 distinct destination folders.
3. Exact `scan_folder` `max_items` default/cap (and any `depth >= 2` formatting tweak) so a ~56-folder Desktop fits cleanly in 1 call.
4. Exact updated descriptions for `tool_groups.files`, `scan_folder`, `move_items`, and `auto_organize` in `src/loop/mcp_servers.json`.
5. Test plan covering all acceptance criteria using injectable `FileOps` and temporary directories.
