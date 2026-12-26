# Ticket: One-Step Automatic Folder Organizing (`auto_organize`)

## Ticket Title & Goal

**Title:** Add one-step `auto_organize` tool with safe `To Delete/` staging and clear Qwen4 tool routing

**Goal:** Let the user say "organize my desktop" (or another allowlisted folder) and have Coco organize it in a single, safe, deterministic tool call—moving obvious junk, empty folders, and duplicate loose files into `<folder>/To Delete/` for manual review rather than deleting anything, while recording every move in `files_undo.json` for one-call rollback.

---

## User Story

As a Coco user with a cluttered Desktop (or Downloads/Documents/Pictures folder), I want to ask Coco to organize the folder and have it happen automatically in one step—with anything flagged for removal staged in a `To Delete/` folder for me to review and delete myself—so I don't have to step through a preview → confirm → apply loop or worry about losing files.

---

## Repo Context (Grounded Facts)

- `src/loop/servers/files_server.py` (1159 lines) implements the `coco-files` MCP server with:
  - Allowlisted roots via `resolve_default_roots()` (OneDrive-aware Windows Known Folders: `Desktop`, `Downloads`, `Documents`, `Pictures`) and `PathGuard` (`resolve_dir`, `ensure_contained`, system-path blocking).
  - `FileOps` injectable adapter for unit tests.
  - `categorize_file()` checking `SCREENSHOT_KEYWORDS` / `SCREENSHOT_EXTENSIONS` before `CATEGORY_EXTENSIONS` (`Documents/PDFs`, `Installers`, `Archives`, `Images`, `Media`, `Code`, fallback `Other`).
  - `_collision_free_dest()` (`stem (N).ext`), `_sha256_file()`, and `UndoLog` persisting atomic batches to `%APPDATA%\coco\files_undo.json` (max `MAX_UNDO_BATCHES = 50`).
  - Existing tools: `scan_folder`, `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize`, `find_duplicates`, `disk_usage_breakdown`.
- `src/loop/mcp_servers.json` registers the `files` tool group (keywords include `"organize"`, `"desktop"`, `"downloads"`, `"documents"`, `"pictures"`, `"declutter"`, `"undo organize"`) and currently exposes all 7 tools with empty `{}` overrides (relying on FastMCP docstrings/descriptions).
- `logs/2026-12-25.jsonl` shows real multi-step friction during desktop cleanup (preview → apply loops and a stray `list_notes` call when trying to continue moving files).

---

## Acceptance Criteria

1. **One-step `auto_organize` tool added to `src/loop/servers/files_server.py`**
   - Signature supports `folder: str = "Desktop"` (plus optional safe toggles if the architect chooses, e.g. `include_duplicates: bool = True`, `include_hidden: bool = False`, with sensible automatic defaults so calling `auto_organize(folder="Desktop")` works with zero extra parameters).
   - Executes inside the existing `PathGuard` allowlist and containment checks (`resolve_dir`, `ensure_contained`).
   - Returns a concise human-readable summary listing: total moved, counts per destination folder (including `To Delete/` and `To Delete/Duplicates/` if used), skipped shortcuts/hidden/folders, any collisions renamed, any per-item errors, and the undo command (`undo_last_organize()`).
   - No forced `preview_organize` → `plan_id` → `apply_organize` round-trip.

2. **Zero permanent deletes; dedicated `<folder>/To Delete/` staging**
   - `auto_organize` never calls `unlink`, `rmdir`, `shutil.rmtree`, or any deletion API.
   - Items staged into `<folder>/To Delete/` (using `_collision_free_dest` to avoid overwriting):
     - **Empty top-level folders:** directories containing zero entries (or no visible entries—architect to specify exact empty check and ensure hidden/system files aren't silently orphaned if checking visibility) excluding `To Delete` itself and managed category folders (`Screenshots`, `Documents`, `Documents/PDFs`, `Installers`, `Archives`, `Images`, `Media`, `Code`, `Other`, `Games`).
     - **Obvious temp/partial/junk loose top-level files:** case-insensitive extensions/patterns such as `.tmp`, `.bak`, `.old`, `.crdownload`, `.part`, `.dmp`, and filenames starting with `~` (e.g., Office lock/temp files like `~$report.docx`).
     - **Exact-duplicate loose top-level files (optional default-on):** size-bucketed SHA-256 check across eligible loose top-level files (non-shortcut, non-hidden, non-junk). For each duplicate group, keep one canonical copy (oldest mtime or shortest filename—deterministic tie-breaker) and move extra copies into `<folder>/To Delete/Duplicates/`. The kept copy is still organized into its normal category folder.

3. **Safe categorization & preservation rules**
   - Remaining visible, loose, non-shortcut top-level files are moved into clean category subfolders: `Screenshots`, `Documents`, `Installers`, `Archives`, `Images`, `Media`, `Code`, `Other`.
   - Note: `CATEGORY_EXTENSIONS` currently uses `"Documents/PDFs"`; architect should decide whether to unify on `"Documents"` (and update affected tests/docs) or keep compatibility while meeting this list.
   - Shortcuts (`.lnk`, `.url`, `.desktop`), dotfiles, `desktop.ini`, Windows hidden/system files, and symlinks escaping `root` are always skipped and untouched (unless `include_hidden` explicitly alters hidden handling; shortcuts and escaping symlinks are always skipped).
   - Existing non-empty user project folders are left in place untouched. Optional `Games/` grouping for obvious game/ROM folders must stay strictly conservative (only clearly matched patterns, never misfiling normal folders).

4. **Atomic undo compatibility**
   - Every succeeded move performed by `auto_organize` (category moves, `To Delete/`, `To Delete/Duplicates/`, and empty folders) is recorded as a single batch in `UndoLog` (`files_undo.json`) with a unique batch/plan ID (e.g. `auto-<token>`) and timestamp.
   - Calling `undo_last_organize()` once reverses the entire `auto_organize` batch without overwriting existing conflicts.
   - If zero items are moved, no empty batch is appended to `files_undo.json`.

5. **Existing tools remain intact**
   - `scan_folder`, `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize`, `find_duplicates`, and `disk_usage_breakdown` continue to work as before for read-only inspection and custom/manual workflows.

6. **Clear tool routing in `src/loop/mcp_servers.json`**
   - Add `"auto_organize"` to `servers.files.tools` in `src/loop/mcp_servers.json` with an explicit description stating to use it for automatic, one-step organizing requests (e.g. "organize my desktop", "clean up Downloads", "declutter Pictures") where temp/empty/duplicate items go to `To Delete/` and everything is undoable.
   - Clarify `preview_organize`'s description in `src/loop/mcp_servers.json` so it is clearly reserved for when the user explicitly asks for a *preview / dry-run* before moving files.
   - Ensure `tool_groups.files.description` reflects one-step automatic organizing plus preview/undo.

7. **Automated tests cover all new behavior**
   - Unit tests (using injected `FileOps`, temp roots, and temp `state_dir`) verify:
     - Loose files sorted into the expected category folders in one call with no `plan_id`.
     - Junk/temp files (`.tmp`, `.bak`, `.old`, `.crdownload`, `.part`, `.dmp`, `~*`) moved to `To Delete/`.
     - Empty folders moved to `To Delete/`, while `To Delete` itself, managed category folders, and non-empty user folders are untouched.
     - Exact-duplicate loose top-level files keep one deterministic copy (organized) and move extras to `To Delete/Duplicates/`.
     - Shortcuts (`.lnk`, `.url`, `.desktop`), hidden/system files, and `desktop.ini` remain untouched.
     - Collisions never overwrite (renamed with `stem (N).ext`).
     - Zero deletions occur (all items still exist under `target`).
     - `undo_last_organize()` restores the entire batch cleanly in one call.
     - Re-running `auto_organize` on an already-organized folder is a safe no-op (does not re-move `To Delete/` or empty category folders, appends no empty undo batch).
     - Existing `preview_organize`, `preview_move_items`, `apply_organize`, `undo_last_organize` tests continue to pass.

---

## Dependencies & Risks

- **Dependencies:** Existing `PathGuard`, `FileOps`, `UndoLog`, `_collision_free_dest`, and `_sha256_file` in `src/loop/servers/files_server.py`.
- **Category naming:** Existing code uses `"Documents/PDFs"` while the desired layout uses `"Documents"`. Changing this affects `categorize_file()` and any existing tests asserting `"Documents/PDFs"`.
- **Idempotency & safety of empty-folder detection:** A folder containing only hidden/system files (e.g., `desktop.ini` or `.git`) should NOT be misclassified as empty and swept into `To Delete/`.
- **Active temp/office lock files:** Moving a currently-open `~$*.docx` or active `.crdownload` could fail with `PermissionError`/`OSError` on Windows; `auto_organize` must catch per-file errors, skip safely, and report them without aborting the batch.
- **Duplicate detection performance:** Restricting auto-duplicate hashing to loose top-level files (size-bucketed first) keeps latency low on OneDrive/Desktop folders; large files can still be slow if OneDrive placeholders are cloud-only (worth keeping error handling resilient).
- **Model tool selection:** Qwen4 needs distinct, unambiguous descriptions on `auto_organize` vs `preview_organize` in `src/loop/mcp_servers.json` so "organize my desktop" triggers `auto_organize` in 1 call.

---

## Out of Scope

- No permanent file or folder deletion (no `unlink`, `rmdir`, `rmtree`, or Recycle Bin writes).
- No touching, reading, or emptying the Windows Recycle Bin.
- No recursive flattening or reorganizing inside existing non-empty user project folders.
- No modifications to `coco.vrm`, animations, or avatar assets.
- No git commit or push as part of this ticket.

---

## Handoff to Architect

Please design the minimal, clean implementation plan for `src/loop/servers/files_server.py` and `src/loop/mcp_servers.json`:
1. Exact `auto_organize` signature, helper decomposition (temp/junk matcher, empty-dir safety check, duplicate canonical-copy tie-breaker, optional conservative `Games/` rule if included), and undo batch format.
2. Decision on `"Documents"` vs `"Documents/PDFs"` in `CATEGORY_EXTENSIONS` (and impact on existing tests).
3. Exact `mcp_servers.json` descriptions for `auto_organize`, `preview_organize`, and `tool_groups.files`.
4. Test plan covering all acceptance criteria above using injectable `FileOps` and temporary directories.
