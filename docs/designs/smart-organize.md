# Design: LLM-Driven Desktop Organizing (`move_items` & Smart Workflow)

## 1. Design Summary

Replace extension-only sorting as the default organizing workflow with a direct, LLM-driven **scan → plan (≤ 10 folders) → `move_items` → report + undo reminder** loop:

1. **New direct tool** `move_items(moves: list[dict[str, str]], folder: str = "Desktop") -> str` in `src/loop/servers/files_server.py` that creates destination subfolders and executes validated file/folder moves immediately in a single atomic undo batch (`move-<token>`) without requiring a `plan_id` round-trip.
2. **Shared validation helper** `_validate_move_specs(...)` extracted from `preview_move_items` so `preview_move_items` and `move_items` share 100% of containment, relative-path, hidden/`desktop.ini`, self-move, duplicate-source, already-in-dest, and collision-free renaming logic.
3. **Explicit shortcut policy:** `.lnk`, `.url`, and `.desktop` shortcuts may be moved **only** when explicitly listed in `moves` (never auto-swept by `auto_organize` or `preview_organize`). `desktop.ini`, dotfiles, Windows hidden/system files, and escaping symlinks are always refused.
4. **Balanced `scan_folder(depth=2)` tuning:** raise `max_items` default/cap (`200 → 400`, cap `500 → 1000`) and cap child previews per subfolder when `depth > 1` (`SCAN_CHILDREN_PREVIEW_CAP = 4`) so a ~56-folder Desktop fits in a single call without one large subfolder exhausting the listing budget or bloating prompt tokens.
5. **Clear routing in `src/loop/mcp_servers.json`:** expose `move_items`, update `tool_groups.files`, `scan_folder`, and `move_items` descriptions to steer Qwen4 through the 4-step workflow (≤ 10 topic folders, including `To Delete/`), and demote `auto_organize` to a secondary extension-only fallback.

Zero permanent deletions (`unlink`, `rmdir`, `shutil.rmtree`, or Recycle Bin writes). Zero changes to `coco.vrm` or frontend files.

---

## 2. Exact Contract: `move_items`

```python
@server.tool(
    description=(
        "PRIMARY execute step for smart organizing. Move specific files and/or folders inside an "
        "allowed folder into named topic subfolders immediately in ONE undoable batch (no preview "
        "or plan_id needed). Auto-creates destination folders. Never deletes anything—put junk, "
        "empty folders, or duplicates in 'To Delete'. Shortcuts (.lnk/.url/.desktop) move ONLY "
        "when explicitly listed here; desktop.ini, hidden/system files, and escaping symlinks are "
        "always refused."
    )
)
def move_items(moves: list[dict[str, str]], folder: str = "Desktop") -> str:
```

### Inputs
- `moves: list[dict[str, str]]` — non-empty list of objects, each with:
  - `"item"`: relative path to an existing file or folder inside `folder` (e.g. `"report.pdf"`, `"Old Project"`).
  - `"dest_folder"`: relative destination folder name/path inside `folder` (e.g. `"Work"`, `"To Delete"`, `"To Delete/Duplicates"`).
- `folder: str = "Desktop"` — allowlisted folder alias or path resolved via `guard.resolve_dir(folder)`.

### Validation & Execution Behavior
1. Validate `folder` via `guard.resolve_dir(folder)`.
2. Reject empty / non-list `moves` with `ToolError("Provide a non-empty list of {'item': ..., 'dest_folder': ...} moves.")`.
3. Run `_validate_move_specs(moves, alias, root, target, guard, file_ops)` (shared with `preview_move_items`). Invalid entries are collected into `skipped` without aborting valid moves.
4. If zero valid moves remain after validation:
   - Do **not** append any batch to `files_undo.json`.
   - Return a concise summary reporting `Moved: 0`, skipped count, and up to 25 skip reasons (note: returning a summary instead of raising ensures partial/all-skipped calls behave cleanly like `auto_organize`).
5. Execute each validated `(src, planned_dst, dest_label)` move in order:
   - Re-verify `guard.ensure_contained(src, root)` and `file_ops.exists(src)`.
   - Re-run `_collision_free_dest(planned_dst, reserved, file_ops)` to protect against race collisions.
   - Re-verify `dst_parent_resolved = guard.ensure_contained(actual_dst.parent, root)` and guard against moving a folder into itself or its own subfolder.
   - Call `file_ops.mkdir(actual_dst.parent)` and `file_ops.move(src, actual_dst)`.
   - Catch per-item `(OSError, PermissionError)` and `ToolError`, append `{"src": str(src), "reason": ...}` to `skipped`, and continue processing remaining valid moves.
6. Generate `batch_id = f"move-{secrets.token_urlsafe(8)}"` and `timestamp = now_iso()`.
7. If `succeeded` is non-empty, call `undo_log.append_batch(batch_id, timestamp, target, succeeded, skipped)` as **one atomic batch**. If `succeeded` is empty, append nothing.

### Output Format
```text
Moved items in <target> (batch: move-<token>)
Moved: <N> | Renamed on collision: <R> | Skipped/Errors: <S>
By destination: <dest_a>: <c1>, <dest_b>: <c2>
Folders created: <list of newly created destination folders>  (if any)
Warning: <K> distinct destination folders used (guideline is <= 10 top-level folders).  (only if > 10 distinct top-level destinations)
Undo batch recorded at <timestamp>. Use undo_last_organize() to revert.
Skipped items:
  - <item>: <reason>
... (M more skipped)
```

### Design Decisions
- **No `create_folders` parameter:** Omitted to keep the signature minimal and exact (`moves`, `folder="Desktop"`). Every needed destination folder is auto-created from `moves`.
- **Soft warning on >10 top-level folders (never reject):** Hard-rejecting >10 destinations could break legitimate follow-up moves into already-organized folders. Planning ≤ 10 top-level folders is enforced in `mcp_servers.json` instructions, and `move_items` emits a non-blocking warning line if a single call targets >10 distinct top-level destination names.

---

## 3. Shared Validation Helper (`_validate_move_specs`)

Extract a single module-level helper in `src/loop/servers/files_server.py` used by **both** `preview_move_items` and `move_items`:

```python
@dataclass
class ValidatedMovePlan:
    moves: list[tuple[Path, Path, str]]        # (src_resolved, dst, dest_label)
    dest_counts: dict[str, int]
    skipped: list[dict[str, str]]              # {"src": <label>, "reason": <reason>}


def _validate_move_specs(
    moves: list[dict[str, str]],
    alias: str,
    root: Path,
    target: Path,
    guard: PathGuard,
    file_ops: FileOps,
) -> ValidatedMovePlan:
```

### Checks Performed (100% shared)
1. **Entry shape:** must be a `dict` with non-empty stripped `"item"` and `"dest_folder"`.
2. **Relative-path check:** reject if `Path(raw_item).is_absolute()` or `Path(raw_dest).is_absolute()`.
3. **PathGuard containment:** resolve `src = target / raw_item` and `dest_dir = target / raw_dest` via `guard.ensure_contained(..., root)` (blocks `..` traversal, escaping symlinks, and restricted system paths).
4. **Target/root self-move guard:** reject if `src_resolved == target or src_resolved == root`.
5. **Subtree containment:** reject unless `src_resolved.is_relative_to(target) and dest_resolved.is_relative_to(target)`.
6. **Always-ignored / hidden / system guard (new shared check):**
   - Reject if `src.name.lower() in IGNORED_FILENAMES` or `src_resolved.name.lower() in IGNORED_FILENAMES` (`desktop.ini`).
   - Reject if `file_ops.is_hidden(src)` or `file_ops.is_hidden(src_resolved)` (dotfiles, `FILE_ATTRIBUTE_HIDDEN`, `FILE_ATTRIBUTE_SYSTEM`).
   - Reject if `dest_dir.name.lower() in IGNORED_FILENAMES`.
7. **Existence check:** reject if `not file_ops.exists(src_resolved)`.
8. **Duplicate-source check:** reject if `src_resolved in seen_srcs`.
9. **Folder-into-self / own-subfolder check:** if `file_ops.is_dir(src_resolved)` and `(dest_resolved == src_resolved or dest_resolved.is_relative_to(src_resolved))`, reject.
10. **Already-in-destination check:** reject if `src_resolved.parent == dest_resolved`.
11. **Collision-safe destination:** compute `dst, _ = _collision_free_dest(dest_resolved / src_resolved.name, reserved, file_ops)` so collisions rename to `stem (N).ext` and never overwrite.

### Shortcut Policy (Explicit)
- `_validate_move_specs` does **not** reject `.lnk`, `.url`, or `.desktop` files.
- Therefore, `move_items` (and `preview_move_items`) allow moving shortcuts **only** when the caller explicitly names them in `moves`.
- `auto_organize` and `preview_organize` continue to skip all shortcuts automatically (`_is_shortcut(entry)`).
- `desktop.ini`, dotfiles, Windows hidden/system files, and escaping symlinks are **always** refused in every tool.

### Caller Integration
- **`preview_move_items`:** calls `_validate_move_specs(...)`. If `not validated.moves`, raises `ToolError("No valid moves to preview ...")` (preserving existing behavior). Otherwise creates an `OrganizePlan` with `[(src, dst) for src, dst, _ in validated.moves]` and formats dry-run output plus skipped reasons.
- **`move_items`:** calls `_validate_move_specs(...)`, executes valid moves immediately, records one atomic undo batch (`move-<token>`) if `succeeded` is non-empty, and returns summary output.

---

## 4. `scan_folder(depth=2)` `max_items` Tuning

Current behavior in `src/loop/servers/files_server.py`:
- Default: `max_items: int = 200`
- Hard cap: `limit = min(max_items, 500)`
- Depth cap: `max_depth = min(depth, 3)`
- Recursive walk adds every child before returning, so a single large subfolder can consume the entire 200-item budget and truncate remaining top-level Desktop folders mid-list.

### Proposed Tuning
Add constants near the top of `files_server.py`:
```python
DEFAULT_SCAN_MAX_ITEMS = 400
MAX_SCAN_ITEMS_CAP = 1000
SCAN_CHILDREN_PREVIEW_CAP = 4   # per-folder child limit when depth > 1
```

Changes in `scan_folder`:
- Signature default: `max_items: int = DEFAULT_SCAN_MAX_ITEMS` (400).
- Hard cap: `limit = min(max_items, MAX_SCAN_ITEMS_CAP)` (1000).
- When `max_depth > 1` and `level >= 1`:
  - Show at most `SCAN_CHILDREN_PREVIEW_CAP` visible children per subfolder.
  - If a subfolder has more than `SCAN_CHILDREN_PREVIEW_CAP` visible children, emit one compact summary line (e.g. `  ... (+18 more in Photos/)`) while still accurately counting files/folders/shortcuts/hidden in the header or noting omission clearly.
  - **At `level == 0` (top level):** never apply the per-folder cap; every top-level file and folder is shown up to `limit`.
- At `depth == 1`: behavior is unchanged (flat listing up to `limit`).

### Budget Check (~56-folder Desktop)
- 56 top-level folders + ~20 loose files = 76 lines.
- With `depth=2` and up to 4 previewed children per folder (+1 summary line if truncated): `56 * 5 = 280` lines.
- Total: ~356 lines — fits cleanly inside the default `max_items = 400` in **one** `scan_folder(folder="Desktop", depth=2)` call with zero mid-list truncation of top-level folders.

---

## 5. Exact `src/loop/mcp_servers.json` Routing Updates

### `tool_groups.files.description`
```json
"description": "smartly organize Desktop, Downloads, Documents, and Pictures folders: scan_folder(depth=2) -> design <= 10 topic folders -> move_items in one undoable batch (with 'To Delete/' for junk/empties/duplicates), plus undo, duplicate finding, and disk usage"
```

### `servers.files.tools`
```json
"tools": {
  "scan_folder": {
    "description": "Step 1 for organizing a folder (e.g. 'organize my desktop', 'clean up Downloads'). Call scan_folder(folder='Desktop', depth=2) FIRST to inspect all real folders and files before planning topic folders. Read-only.",
    "arg_descriptions": {
      "folder": "Allowed folder name or path, e.g. 'Desktop', 'Downloads', 'Documents', or 'Pictures'. Defaults to 'Desktop'.",
      "include_hidden": "Leave false unless the user explicitly asks to include hidden files.",
      "max_items": "Maximum lines to return (default 400, cap 1000). Default fits a ~56-folder Desktop at depth=2.",
      "depth": "1 for top-level only; use 2 when planning folder organization so you can peek inside subfolders."
    }
  },
  "move_items": {
    "description": "PRIMARY tool for smart organizing (Steps 2-4). After scan_folder(folder=..., depth=2), design AT MOST 10 clean topic folders tailored to the actual contents (including 'To Delete' for junk, empties, or duplicates), then call move_items ONCE to create those folders and move both files and folders immediately in a single undoable batch. No preview or plan_id needed. Shortcuts (.lnk/.url/.desktop) move ONLY if explicitly listed; desktop.ini, hidden/system files, and escaping symlinks are always refused. Afterwards, summarize folders created, what went to 'To Delete', and remind the user undo_last_organize() reverts the entire batch.",
    "arg_descriptions": {
      "moves": "List of {'item': '<relative file or folder>', 'dest_folder': '<target topic folder>'} objects. Keep distinct top-level dest_folder names <= 10.",
      "folder": "Allowed folder name or path, e.g. 'Desktop', 'Downloads', 'Documents', or 'Pictures'. Defaults to 'Desktop'."
    }
  },
  "auto_organize": {
    "description": "Secondary fallback ONLY: simple deterministic extension-based sorter for loose files (leaves non-empty folders untouched). Do NOT use as the default for 'organize my desktop' — instead follow scan_folder(depth=2) -> design <= 10 topic folders -> move_items. Only call auto_organize when the user specifically asks for quick extension-only sorting.",
    "arg_descriptions": {
      "folder": "Allowed folder name or path, e.g. 'Desktop', 'Downloads', 'Documents', or 'Pictures'. Defaults to 'Desktop'.",
      "include_hidden": "Leave false unless the user explicitly asks to include hidden files.",
      "stage_duplicates": "Defaults to true: move extra exact-duplicate loose files to 'To Delete/Duplicates/' while keeping one copy organized."
    }
  },
  "preview_organize": {
    "description": "Dry-run extension-based preview ONLY: use when the user explicitly asks to preview or dry-run automatic extension sorting before moving files. Does NOT move anything."
  },
  "preview_move_items": {
    "description": "Dry-run preview ONLY for custom moves: use when the user explicitly asks to review a move plan before executing. For normal 'organize my desktop' requests, call move_items directly after scan_folder(depth=2)."
  },
  "apply_organize": {},
  "undo_last_organize": {},
  "find_duplicates": {},
  "disk_usage_breakdown": {}
}
```

> **Note:** Existing test `test_mcp_servers_json_files_entry_and_no_duplicate_tools` asserts that `set(entry["tools"].keys()) == set(server._tool_manager._tools.keys())`. Adding `move_items` to `files_server.py` and `mcp_servers.json` must happen in lockstep.

---

## 6. Backend Tasks

Only two implementation files + one test file need edits:

1. **`src/loop/servers/files_server.py`**
   - Update module docstring tools list to include `move_items`.
   - Add `DEFAULT_SCAN_MAX_ITEMS = 400`, `MAX_SCAN_ITEMS_CAP = 1000`, `SCAN_CHILDREN_PREVIEW_CAP = 4`.
   - Add `ValidatedMovePlan` dataclass and `_validate_move_specs(...)` shared helper (including `desktop.ini` and `file_ops.is_hidden()` checks; explicitly allowing `.lnk`/`.url`/`.desktop`).
   - Refactor `preview_move_items` to delegate validation to `_validate_move_specs(...)`.
   - Add `move_items(moves: list[dict[str, str]], folder: str = "Desktop") -> str` tool using `_validate_move_specs(...)`, `_collision_free_dest(...)`, `file_ops.mkdir/move`, `undo_log.append_batch(...)` with `move-<token>` ID, zero-move no-batch guard, and optional >10-folder soft warning.
   - Update `scan_folder` default/cap and add per-folder child preview cap when `depth > 1`.
2. **`src/loop/mcp_servers.json`**
   - Update `tool_groups.files.description`.
   - Add `move_items` entry under `servers.files.tools`.
   - Update descriptions for `scan_folder`, `auto_organize`, `preview_organize`, and `preview_move_items`.
3. **`src/loop/tests/test_files_server.py`**
   - Add unit tests listed in Section 8 below.

---

## 7. Frontend Tasks

None — N/A.

---

## 8. Verification Plan

### Exact Command for QA
```powershell
python -m unittest src.loop.tests.test_files_server -v
```

### New Unit Tests to Add in `src/loop/tests/test_files_server.py`
1. `test_move_items_creates_folders_and_moves_files_and_folders_immediately` — verifies one-step move of loose files + folders into newly created topic folders with no `plan_id`.
2. `test_move_items_allows_explicit_shortcuts_but_blocks_hidden_desktop_ini_and_symlinks` — `.lnk`/`.url`/`.desktop` move when listed in `moves`; `desktop.ini`, dotfiles, `is_hidden()` files, and escaping symlinks are skipped/refused.
3. `test_move_items_rejects_traversal_abs_self_subfolder_and_duplicates_without_aborting_valid` — mixes invalid specs (abs path, `..`, target itself, folder into own subfolder, duplicate source) with valid moves; verifies valid moves succeed and invalid entries appear in `Skipped items:`.
4. `test_move_items_collision_safe_rename_never_overwrites` — existing destination preserved; incoming renamed `name (1).ext`.
5. `test_move_items_single_undo_batch_and_revert` — all moves share one `move-<token>` batch in `files_undo.json`, and `undo_last_organize()` restores them cleanly.
6. `test_move_items_zero_valid_or_all_failed_appends_no_undo_batch` — uses `_FailingMoveFS` / all-invalid specs and asserts no empty batch is written.
7. `test_move_items_warns_when_more_than_ten_top_level_destinations` — moves into 11 distinct folders succeed with a non-blocking warning line.
8. `test_preview_move_items_shares_hidden_and_desktop_ini_validation` — confirms `preview_move_items` also rejects `desktop.ini` and hidden files via `_validate_move_specs`.
9. `test_scan_folder_depth2_56_folders_with_large_child_dir_no_top_level_truncation` — simulates 56 folders (including one folder with 50 files) and verifies all 56 top-level folders appear in one default `scan_folder(folder="Desktop", depth=2)` call with per-folder `... (+N more ...)` summary.
10. `test_mcp_servers_json_smart_organize_routing` — verifies `move_items` is exposed, `scan_folder` + `move_items` describe the 4-step `<= 10` folder workflow, and `auto_organize` is labeled as a secondary extension-only fallback.

---

## 9. Edge Cases & Risks

| Edge Case / Risk | Mitigation |
| --- | --- |
| Moving a folder into itself or a nested child (`{"item": "Projects", "dest_folder": "Projects/Sub"}`) | Checked in both `_validate_move_specs` and again right before `file_ops.move` using `is_relative_to`. |
| Duplicate entries referring to same path via different casing/slashes (Windows) | `seen_srcs` tracks canonicalized `src_resolved` (`Path.resolve()`), catching duplicates reliably. |
| Symlink named innocently pointing to `desktop.ini`, hidden target, or outside `root` | Both `guard.ensure_contained` and `is_hidden`/`IGNORED_FILENAMES` checks run on both `src` and `src_resolved`. |
| One huge Desktop folder (e.g. 500 photos) truncating `scan_folder(depth=2)` | `SCAN_CHILDREN_PREVIEW_CAP = 4` limits children per subfolder when `depth > 1`, keeping all ~56 top-level folders visible. |
| Model still picking `auto_organize` instead of `move_items` | `tool_groups.files`, `scan_folder`, `move_items`, and `auto_organize` descriptions all point consistently to `scan_folder(depth=2)` → `move_items`, with explicit "Do NOT use as the default" on `auto_organize`. |
| Destination folder already exists or file name collides | `mkdir(parents=True, exist_ok=True)` is idempotent; `_collision_free_dest` renames to `stem (N).ext`. |
| Partial `OSError` / `PermissionError` mid-batch | Caught per item; succeeded moves are still recorded atomically in `files_undo.json`, skipped items are listed in output. |
| Over-creating >10 folders in one call | Prompt guides ≤ 10 top-level folders; `move_items` emits a soft warning rather than failing legitimate follow-up moves. |
