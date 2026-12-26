# Design: One-Step Automatic Folder Organizing (`auto_organize`)

## Design Summary

Add a single, deterministic `auto_organize` tool to `src/loop/servers/files_server.py` so requests like `"organize my desktop"` execute end-to-end in **one tool call** with zero permanent deletions and full single-call undo via `undo_last_organize()`.

Key architectural choices:
- **Zero deletions:** Obvious temp/junk loose files, truly empty top-level folders, and exact-duplicate extra copies are staged into `<target>/To Delete/` (and `<target>/To Delete/Duplicates/` for duplicates) using `_collision_free_dest`.
- **Keep `"Documents/PDFs"` unchanged:** Existing `CATEGORY_EXTENSIONS` and 8 unit tests in `src/loop/tests/test_files_server.py` explicitly assert `"Documents/PDFs"`. Preserving `"Documents/PDFs"` avoids breaking existing tools, tests, and user expectations while keeping categorization consistent across `scan_folder`, `preview_organize`, `disk_usage_breakdown`, and `auto_organize`.
- **Direct reuse of safety primitives:** Reuse `PathGuard` (`resolve_dir`, `ensure_contained`), `FileOps`, `UndoLog`, `_collision_free_dest`, `_sha256_file`, `_is_shortcut`, and `categorize_file`. Do **not** route through `PlanStore`—`auto_organize` creates a unique `plan_id` (`f"auto-{secrets.token_urlsafe(8)}"`) directly for the undo batch record.
- **Unambiguous tool routing:** Add clear, contrasting tool descriptions in `src/loop/mcp_servers.json` so Qwen4 routes `"organize my desktop"` to `auto_organize` in 1 call and reserves `preview_organize` for explicit dry-run / preview requests.
- **Existing tools untouched:** `scan_folder`, `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize`, `find_duplicates`, and `disk_usage_breakdown` remain intact.

---

## Architecture / Data Flow

```mermaid
flowchart TD
    A["auto_organize(folder='Desktop', include_hidden=False, stage_duplicates=True)"] --> B["guard.resolve_dir(folder)"]
    B --> C["file_ops.iterdir(target) (top-level only)"]
    C --> D{"Entry type & filters"}
    D -- "hidden (when !include_hidden) / escaping symlink" --> S1["Skip (hidden)"]
    D -- "directory" --> E{"Managed dir or To Delete?"}
    E -- "yes" --> S2["Skip (managed folder)"]
    E -- "no" --> F{"_is_truly_empty_dir(entry, file_ops)"}
    F -- "empty (0 entries total)" --> T1["Stage -> To Delete/<name>"]
    F -- "non-empty (incl. hidden-only)" --> S3["Skip (user folder)"]
    D -- "shortcut (.lnk, .url, .desktop)" --> S4["Skip (shortcut)"]
    D -- "non-regular file" --> S5["Skip"]
    D -- "regular file" --> G{"_is_junk_file(entry.name)"}
    G -- "yes" --> T2["Stage -> To Delete/<name>"]
    G -- "no" --> H["Eligible regular file"]
    H --> I{"stage_duplicates?"}
    I -- "yes" --> J["Size-bucketed SHA-256 (_sha256_file)"]
    J -- "extra copies" --> T3["Stage -> To Delete/Duplicates/<name>"]
    J -- "canonical kept copy" --> K["Categorize via categorize_file()"]
    I -- "no" --> K
    K --> L["Stage -> <target>/<category>/<name>"]
    T1 & T2 & T3 & L --> M["Execute moves with _collision_free_dest + guard.ensure_contained + per-item OSError/ToolError catch"]
    M --> N{"len(succeeded) > 0?"}
    N -- "yes" --> O["undo_log.append_batch(auto-<token>, timestamp, target, succeeded, skipped)"]
    N -- "no" --> P["No undo batch appended"]
    O & P --> Q["Return concise summary string"]
```

---

## Exact Contract

### Tool Signature

```python
@server.tool(
    description=(
        "Automatically organize an allowed user folder (Desktop, Downloads, Documents, Pictures) "
        "in one step. Moves loose files into category subfolders, stages temp/junk files and empty "
        "top-level folders in 'To Delete/', and stages exact-duplicate loose files in "
        "'To Delete/Duplicates/'. Never deletes anything. Shortcuts, hidden/system files, and "
        "non-empty folders are left untouched. Records all moves in a single undo batch for "
        "undo_last_organize()."
    )
)
def auto_organize(
    folder: str = "Desktop",
    include_hidden: bool = False,
    stage_duplicates: bool = True,
) -> str:
```

### Parameters
| Parameter | Type | Default | Behavior |
|---|---|---|---|
| `folder` | `str` | `"Desktop"` | Allowlisted alias (`Desktop`, `Downloads`, `Documents`, `Pictures`), alias subpath, or absolute path contained inside an allowed root. Validated via `guard.resolve_dir(folder)`. |
| `include_hidden` | `bool` | `False` | When `False`, dotfiles, `desktop.ini`, and Windows `HIDDEN`/`SYSTEM` entries are skipped untouched. When `True`, hidden loose files are eligible (though escaping symlinks and shortcuts remain skipped; `desktop.ini` is still skipped for OS safety). |
| `stage_duplicates` | `bool` | `True` | When `True`, runs size-bucketed SHA-256 duplicate detection across eligible non-junk, non-shortcut loose top-level files; keeps one canonical copy (organized normally) and moves extras to `To Delete/Duplicates/`. |

### Return Value (Human-Readable Summary)
- **No-op case** (0 planned moves):
  ```text
  Nothing to organize in <target>.
  Skipped — shortcuts: <N>, hidden: <N>, folders: <N>.
  ```
- **Executed case** (at least 1 planned move):
  ```text
  Auto-organized <target> (batch: auto-<token>)
  Moved: <M> | Renamed on collision: <R> | Skipped/Errors: <E>
  By destination: Archives: 2, Documents/PDFs: 3, Screenshots: 1, To Delete: 2, To Delete/Duplicates: 1
  Skipped — shortcuts: <S>, hidden: <H>, folders: <F>
  Undo batch recorded at <timestamp>. Use undo_last_organize() to revert.
  ```
  - If `skipped` (per-item move errors) is non-empty, append up to 25 lines: `  - <name>: <reason>` (with `... (N more skipped)` if truncated).
  - If `succeeded` is empty (all planned moves failed), omit the `"Undo batch recorded..."` line and append nothing to `files_undo.json`.

### Undo Batch Format
Uses `UndoLog.append_batch(batch_id, timestamp, target, succeeded, skipped)` directly:
- `batch_id`: `f"auto-{secrets.token_urlsafe(8)}"`
- `timestamp`: `now_iso()`
- `root`: `str(target)`
- `moves`: `[{"src": str(src), "dst": str(dst)} for src, dst in succeeded]`
- `skipped`: `[{"src": str(src), "reason": str(reason)} ...]`
- `undone`: `False`

Because `auto_organize` moves **both** category files, junk files, empty folders, and duplicate extras in a single `succeeded` list, one call to `undo_last_organize()` reverses every move in LIFO order without overwriting conflicts.

---

## Exact Helper Reuse & New Minimal Helpers

### Reused Unchanged
| Symbol | Location | Role in `auto_organize` |
|---|---|---|
| `PathGuard.resolve_dir` | `files_server.py` | Resolve `folder` against allowlist and block restricted system directories. |
| `PathGuard.ensure_contained` | `files_server.py` | Verify every entry and move destination stays inside `root` (blocks symlink escapes). |
| `FileOps` | `files_server.py` | All FS operations (`iterdir`, `is_hidden`, `is_dir`, `is_file`, `stat`, `exists`, `mkdir`, `move`, `open_rb`) remain injectable for unit tests. |
| `UndoLog` | `files_server.py` | Atomic write of single batch to `files_undo.json` (skipped when `succeeded` is empty). |
| `_collision_free_dest` | `files_server.py` | Guarantees zero overwrites with deterministic `stem (N).ext` naming across both planning and execution. |
| `_sha256_file` | `files_server.py` | Chunked 64 KiB SHA-256 hashing inside size buckets for `stage_duplicates=True`. |
| `_is_shortcut` | `files_server.py` | Ensures `.lnk`, `.url`, `.desktop` files are always skipped. |
| `categorize_file` | `files_server.py` | Categorizes kept loose files into `Screenshots`, `Documents/PDFs`, `Installers`, `Archives`, `Images`, `Media`, `Code`, `Other`. |
| `PlanStore` | `files_server.py` | **Not used** by `auto_organize` (remains strictly for `preview_organize` / `preview_move_items` -> `apply_organize`). |

### New Module-Level Constants & Helpers in `src/loop/servers/files_server.py`

```python
## Staging rules for auto_organize
TO_DELETE_DIR = "To Delete"
DUPLICATES_SUBDIR = "Duplicates"
JUNK_EXTENSIONS = {".tmp", ".bak", ".old", ".crdownload", ".part", ".dmp"}
MANAGED_TOP_LEVEL_DIRS = {
    "screenshots",
    "documents",
    "installers",
    "archives",
    "images",
    "media",
    "code",
    "other",
    "games",
    "to delete",
}
```

1. `_is_junk_file(filename: str) -> bool`
   - Returns `True` if `Path(filename).suffix.lower() in JUNK_EXTENSIONS` **or** `filename.startswith("~")` (catches Office lock/temp files like `~$report.docx` and `~WRL0001.tmp`).
   - Note: Only checked on loose top-level regular files, never shortcuts or `desktop.ini`.

2. `_is_truly_empty_dir(path: Path, fs: FileOps) -> bool`
   - Calls `fs.iterdir(path)` and returns `len(entries) == 0`.
   - Returns `False` on `OSError` (unreadable/locked directory is conservatively left untouched).
   - Because it checks **all** entries regardless of hidden flags, a directory containing only `desktop.ini`, `.git`, or hidden metadata is **not** treated as empty and will never be swept into `To Delete/`.

3. `_pick_canonical_duplicate(paths: list[Path], fs: FileOps) -> tuple[Path, list[Path]]`
   - Deterministic tie-breaker for each exact-duplicate SHA-256 group:
     1. **Shortest filename** (`len(p.name)`) — prefers `report.pdf` over `report (1).pdf` or `report - Copy.pdf`.
     2. **Earliest mtime** (`st.st_mtime`; fallback `float("inf")` if `stat` raises `OSError`) — keeps the original file when lengths tie.
     3. **Lexicographically smallest** (`p.name.lower()`, then `p.name`) — total deterministic ordering.
   - Returns `(canonical_path, extra_copies)`.
   - `canonical_path` proceeds to normal `categorize_file()` organization; each item in `extra_copies` is staged to `target / "To Delete" / "Duplicates" / extra.name`.

### Decision on `"Documents/PDFs"` vs `"Documents"`
**Decision: Keep `"Documents/PDFs"` unchanged.**
- 8 existing unit tests in `src/loop/tests/test_files_server.py` explicitly assert `"Documents/PDFs"` (lines 130, 135, 154, 196, 244, 253, 274, 279, 295, 327, 336, 403).
- Keeping it preserves 100% compatibility with `scan_folder`, `preview_organize`, `disk_usage_breakdown`, and existing tests with zero churn.
- Note that `MANAGED_TOP_LEVEL_DIRS` includes `"documents"`, so the top-level `Documents/` folder is never treated as an empty folder to move into `To Delete/`.

---

## Staging Rules for `To Delete/`

1. **Empty top-level folders -> `<target>/To Delete/<folder_name>`**
   - Eligible only if `entry.name.lower() not in MANAGED_TOP_LEVEL_DIRS` and `_is_truly_empty_dir(entry, file_ops)` is `True`.
   - `To Delete` itself and managed category folders (`Screenshots`, `Documents`, `Installers`, `Archives`, `Images`, `Media`, `Code`, `Other`, `Games`) are always excluded.
   - Non-empty user folders (including folders with only hidden/system files) are skipped untouched.
2. **Obvious junk/temp loose top-level files -> `<target>/To Delete/<file_name>`**
   - Case-insensitive extension in `{".tmp", ".bak", ".old", ".crdownload", ".part", ".dmp"}` OR filename starting with `"~"`.
   - Moved via `_collision_free_dest` so existing items in `To Delete/` are never overwritten.
3. **Exact-duplicate loose top-level files -> `<target>/To Delete/Duplicates/<file_name>`**
   - Only when `stage_duplicates=True`.
   - Scanned strictly among eligible loose top-level files (non-hidden, non-shortcut, non-junk, non-escaping regular files).
   - Size-bucketed first (only files with duplicate sizes are SHA-256 hashed; 0-byte files are **excluded** from auto-duplicate staging to avoid treating unrelated empty placeholder files as duplicates).
   - Hash errors (`OSError` / cloud-only OneDrive placeholder read failures) skip that file from duplicate grouping and let it proceed to normal categorization without failing the batch.
   - Canonical copy is chosen by `(len(name), mtime, name.lower(), name)` and organized into its normal category folder.
   - Extra copies are staged into `To Delete/Duplicates/` using `_collision_free_dest`.
4. **No `Games/` auto-guessing:** Existing non-empty user folders are left in place untouched to avoid misfiling normal folders. Users who want custom folder moves can still use `preview_move_items` -> `apply_organize`.

---

## Routing Descriptions for `src/loop/mcp_servers.json`

Update these 3 spots in `src/loop/mcp_servers.json` (keeping `enabled: false`, `log_payloads: false`, `untrusted_content: true`, and lazy `tool_groups.files` intact):

1. **`tool_groups.files.description`**:
   ```json
   "description": "automatically organize Desktop, Downloads, Documents, and Pictures folders in one step (staging temp/empty/duplicate items in 'To Delete/' with full undo), or inspect, preview, find duplicates, and check disk usage"
   ```
2. **`servers.files.tools.auto_organize`**:
   ```json
   "auto_organize": {
     "description": "DEFAULT tool for organizing a folder (e.g. 'organize my desktop', 'clean up Downloads', 'declutter Pictures'). Runs in ONE step with no preview or plan_id needed: sorts loose files into category subfolders, stages temp/junk files and empty folders in 'To Delete/', and stages exact-duplicate loose files in 'To Delete/Duplicates/'. Never deletes anything and records one undo batch for undo_last_organize().",
     "arg_descriptions": {
       "folder": "Allowed folder name or path, e.g. 'Desktop', 'Downloads', 'Documents', or 'Pictures'. Defaults to 'Desktop'.",
       "include_hidden": "Leave false unless the user explicitly asks to include hidden files.",
       "stage_duplicates": "Defaults to true: move extra exact-duplicate loose files to 'To Delete/Duplicates/' while keeping one copy organized."
     }
   }
   ```
3. **`servers.files.tools.preview_organize`**:
   ```json
   "preview_organize": {
     "description": "Dry-run preview ONLY: use when the user explicitly asks to preview, see a plan, or dry-run before moving files. Does NOT move anything. For normal requests like 'organize my desktop', call auto_organize instead."
   }
   ```

All other tool entries under `servers.files.tools` remain `{}` unchanged. No duplicate exposed tool names are introduced across `mcp_servers.json`.

---

## Backend Tasks

Exact files & minimal changes:

1. **`src/loop/servers/files_server.py`**
   - Add constants: `TO_DELETE_DIR`, `DUPLICATES_SUBDIR`, `JUNK_EXTENSIONS`, `MANAGED_TOP_LEVEL_DIRS`.
   - Add helpers: `_is_junk_file`, `_is_truly_empty_dir`, `_pick_canonical_duplicate`.
   - Add `@server.tool(...) def auto_organize(folder: str = "Desktop", include_hidden: bool = False, stage_duplicates: bool = True) -> str:` inside `build_server(...)` reusing `guard`, `file_ops`, `undo_log`, `_collision_free_dest`, `_sha256_file`, `_is_shortcut`, `categorize_file`.
   - Update module docstring tools list to include `auto_organize`.
   - Do **not** change `CATEGORY_EXTENSIONS["Documents/PDFs"]`, `PlanStore`, `UndoLog`, or any existing tool behavior.

2. **`src/loop/mcp_servers.json`**
   - Update `tool_groups.files.description`, add `servers.files.tools.auto_organize`, and clarify `servers.files.tools.preview_organize` as specified above.

3. **`src/loop/tests/test_files_server.py`**
   - Add unit tests covering all new `auto_organize` behaviors (see Verification Plan below). Do not alter existing `"Documents/PDFs"` assertions.

---

## Frontend Tasks

None — N/A (backend MCP server + config only).

---

## Verification Plan

Exact commands for QA:

```powershell
python -m unittest src.loop.tests.test_files_server -v
python -m unittest src.loop.tests.test_mcp_host -v
```

New test cases required in `src/loop/tests/test_files_server.py`:
1. `test_auto_organize_sorts_loose_files_and_skips_shortcuts_hidden_and_user_folders`:
   - One call `auto_organize(folder="Desktop")` with no `plan_id` moves screenshots -> `Screenshots/`, PDFs/txt -> `Documents/PDFs/`, images -> `Images/`, zip -> `Archives/`, exe -> `Installers/`, etc.
   - Shortcuts (`.lnk`, `.url`, `.desktop`), dotfiles, `desktop.ini`, and non-empty user folders remain untouched.
2. `test_auto_organize_stages_junk_files_to_delete`:
   - `.tmp`, `.bak`, `.old`, `.crdownload`, `.part`, `.dmp`, `~$report.docx` moved to `To Delete/`.
   - Zero files deleted.
3. `test_auto_organize_stages_truly_empty_dirs_and_preserves_hidden_only_and_managed_dirs`:
   - Truly empty folder moved to `To Delete/`.
   - Folder containing only `desktop.ini` or `.gitkeep` is **not** moved.
   - Empty `Screenshots/`, `Documents/`, `To Delete/` are **not** moved.
4. `test_auto_organize_stages_duplicates_deterministically`:
   - Exact duplicate loose files: canonical copy chosen by shortest name -> earliest mtime -> lexicographically smallest, organized into its category folder; extras moved to `To Delete/Duplicates/`.
   - 0-byte files are not treated as duplicates.
   - `stage_duplicates=False` organizes all copies normally without moving to `To Delete/Duplicates/`.
5. `test_auto_organize_handles_collisions_and_partial_move_errors`:
   - Preexisting destination file is never overwritten (`stem (1).ext`).
   - `_FailingMoveFS` raising `PermissionError` on one locked file (e.g. `~$locked.docx`) skips it safely, reports the error, moves the rest, and records only succeeded moves in `files_undo.json`.
6. `test_auto_organize_undo_restores_entire_batch`:
   - Single `undo_last_organize()` restores category moves, junk files, empty folders, and duplicate extras.
7. `test_auto_organize_idempotent_noop_no_empty_undo_batch`:
   - Re-running `auto_organize` on an already-organized folder moves 0 items, does not re-move `To Delete/` or empty category folders, and appends no extra batch to `files_undo.json`.
8. `test_mcp_servers_json_files_entry_and_no_duplicate_tools` (already exists):
   - Automatically verifies `auto_organize` is in `mcp_servers.json`, matches registered server tools, and introduces zero duplicate tool names.

---

## Edge Cases & Risks

- **Active Office lock files / downloads (`~$*.docx`, `.crdownload`):** May raise `PermissionError` or `OSError` during `move()`. Mitigated by per-item `try/except (OSError, PermissionError)`—batch continues and reports skipped errors.
- **Hidden-only directories (e.g. `.git` or `desktop.ini` inside a folder):** Mitigated by `_is_truly_empty_dir` inspecting all entries via `file_ops.iterdir(path)` regardless of `include_hidden`.
- **Idempotency on re-run:** Because `To Delete` and all managed category folder names are in `MANAGED_TOP_LEVEL_DIRS`, empty `To Delete/` or empty `Screenshots/` folders are never moved into `To Delete/To Delete/`.
- **0-byte files:** Excluded from duplicate staging (`sz > 0`) so unrelated empty files (e.g., `notes.txt` and `todo.txt`) are never grouped as duplicates.
- **OneDrive cloud-only placeholders during SHA-256 hashing:** `_sha256_file` errors are caught per file; the file is skipped from duplicate staging and still categorized normally.
- **Symlink escape:** Every top-level entry and every move source/destination parent is verified via `guard.ensure_contained(..., root)`.
- **All moves fail:** When `succeeded` is empty, `undo_log.append_batch` is skipped so no empty batch pollutes `files_undo.json`.
- **`desktop.ini` with `include_hidden=True`:** Explicitly skip `entry.name.lower() in IGNORED_FILENAMES` even when `include_hidden=True` so OS folder icons/metadata aren't relocated.
