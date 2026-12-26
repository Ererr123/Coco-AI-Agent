# Smart Organize v2 — Shortcut Inspection, Safe Renaming & Routing Guidance

## Goal
Upgrade Coco's LLM-driven desktop organizer (`src/loop/servers/files_server.py` and `src/loop/mcp_servers.json`) with LlamaFS / AI File Sorter patterns so Coco can inspect shortcut targets (including flagging broken `.lnk` shortcuts), rename cryptic files/folders safely with full undo support, and follow clearer routing guidance to keep top-level layouts clean and consistent across runs.

## User Story
As a user asking Coco to organize my Desktop or Downloads, I want her to:
1. Know what my `.url` and `.lnk` shortcuts point to (and spot broken local `.lnk` shortcuts) so she can group live shortcuts into `Games/` or `Apps/` and stage dead ones in `To Delete/`.
2. Rename messy items like `New folder (5)` or keyboard-mash folders (either while moving or in place) without risking overwrites or losing the ability to undo back to the exact original name and path.
3. Follow a consistent, `<= 10` top-level folder layout remembered via `remember`.

## Acceptance Criteria

### 1. Shortcut Labeling & Target Inspection in `scan_folder`
1. Replace the misleading `"Shortcut (kept)"` tag in `scan_folder` (`files_server.py`) with `"Shortcut"` plus target info when available (preserving the `Shortcuts: <N>` header count).
2. For `.url` files, safely parse the `URL=...` value from the INI content (read-only, bounded size, never execute or open). Format as `"Shortcut -> <url>"` when found, or `"Shortcut"` if missing/unreadable.
3. For `.lnk` files, safely read the target path on Windows using a pure-Python LNK reader or safe non-shell API (zero shell/PowerShell/cmd execution, zero shell injection). On non-Windows or when unreadable (e.g., OneDrive cloud-only placeholder, permission error, malformed binary), gracefully fall back to `"Shortcut"` without failing the scan.
4. For `.lnk` files with a resolved local target path (non-empty), check whether the target exists on disk:
   - Exists: `"Shortcut -> <target>"`
   - Does not exist: `"Shortcut [BROKEN] -> <target>"`
   - Remote/non-local or indeterminate targets (e.g., shell/GUID/network targets) must not be falsely tagged `[BROKEN]`.
5. `.desktop` files continue to be labeled `"Shortcut"` (no execution).

### 2. Optional `new_name` Rename Field in `move_items` & `preview_move_items`
6. `_validate_move_specs` (shared by `move_items` and `preview_move_items`) accepts an optional `"new_name"` string field on each move dict, e.g.:
   `{"item": "New folder (5)", "dest_folder": "Games", "new_name": "Pokemon ROMs"}`.
7. In-place renames (where `dest_resolved == src_resolved.parent`) are **allowed** when `new_name` is provided and differs from `src_resolved.name` (instead of being skipped as `"already in '<dest_folder>'"`). Moves with no `new_name` keep existing same-folder skip behavior.
8. `new_name` validation rejects invalid names (skipping the entry with a clear reason, never raising on a single bad entry in a batch):
   - Single basename only: reject `/`, `\`, `:`, `..`, NUL (`\x00`), and ASCII control characters (`< 0x20`, `0x7f`).
   - Reject trailing dots or spaces (Windows path hazard).
   - Reject empty/whitespace-only values when the key is present with a non-empty intent? (Empty/omitted `new_name` behaves as no rename.)
   - Reject names matching `IGNORED_FILENAMES` (case-insensitive, e.g., `desktop.ini`).
   - Reject names starting with `.` only if disallowed by hidden-file policy? *(Architect to confirm; at minimum preserve existing `IGNORED_FILENAMES` and hidden-file checks.)*
9. Destination uses `_collision_free_dest(dest_resolved / target_name, reserved, file_ops)` so renaming never overwrites an existing file or folder.
10. `preview_move_items` displays the renamed destination path accurately and makes zero filesystem changes.
11. `move_items` records the exact `(src, actual_dst)` pair in `files_undo.json`, where `src` holds the **original name and location** and `actual_dst` holds the **new name and location** (including any collision suffix), so `undo_last_organize()` restores both the original name and original folder without overwriting conflicts.

### 3. Updated `src/loop/mcp_servers.json` Routing Descriptions
12. Update `files` tool descriptions (`scan_folder`, `move_items`, and `preview_move_items` where relevant) so they:
    - Explicitly state that shortcuts (`.lnk`/`.url`) **CAN** be grouped into `Games/` or `Apps/`, and `[BROKEN]` shortcuts can be staged into `To Delete/`.
    - Instruct Coco to use the optional `new_name` field to clean up cryptic names like `New folder (N)` or keyboard-mash folders (and document `new_name` in `move_items`'s `moves` arg description).
    - Remind Coco to stick to `<= 10` top-level folders and call `remember` to save her chosen layout so future organize runs stay consistent.
13. `mcp_servers.json` remains valid JSON and does not alter unrelated server configs.

### 4. Verification
14. Existing `files_server` tests continue to pass, and new unit tests cover:
    - `.url` parsing (valid `URL=`, missing `URL=`, unreadable file).
    - `.lnk` inspection (valid target exists, missing local target tagged `[BROKEN]`, malformed/unreadable fallback, non-shell guarantee).
    - `new_name` happy paths (move+rename, in-place rename, collision suffix, `preview_move_items` zero writes).
    - `new_name` validation rejections (`/`, `\`, `:`, `..`, NUL, control chars, trailing dot/space, `desktop.ini`).
    - `undo_last_organize()` restoring original name and location after both move+rename and in-place rename.
    - `mcp_servers.json` schema/JSON validity and updated routing copy.

## Dependencies & Risks
- **Dependencies:** `src/loop/servers/files_server.py`, `src/loop/mcp_servers.json`, existing `files_server` unit test suite.
- **Risks:**
  - *Windows `.lnk` binary edge cases:* MS-SHLLINK format has optional LinkInfo/Unicode/environment-block variants and OneDrive stubs; mitigate with defensive bounds checking and graceful fallback to `"Shortcut"`.
  - *False `[BROKEN]` flags:* Shortcuts pointing to shell GUIDs, network paths, unmounted drives, or env-var-expanded targets could look missing if checked naively; only flag `[BROKEN]` when a concrete local filesystem target path is resolved and `exists()` returns `False`.
  - *Shell injection / execution:* Never pass `.lnk`/`.url` paths or contents to `subprocess`, PowerShell, or `os.startfile`.
  - *Case-only in-place rename on Windows:* `src_resolved.name.lower() == target_name.lower()` on case-insensitive NTFS may collide with itself in `_collision_free_dest` unless handled explicitly.

## Out of Scope
- No permanent file or folder deletion (all unwanted/broken items stay staged in `To Delete/`).
- No Recycle Bin integration.
- No UI / frontend changes.
- No changes to `coco.vrm` or animations.
- No `git commit` or `git push`.
- No changes to `auto_organize` extension categorization rules.

## Handoff to Architect
Please design the minimal, clean changes for `files_server.py` and `mcp_servers.json`:
1. Confirm the `.lnk` target-reading approach (pure-Python MS-SHLLINK parser vs. safe Win32 COM/non-shell API) and exact `[BROKEN]` criteria so remote/env/OneDrive shortcuts aren't misclassified.
2. Confirm `new_name` validation helper placement and edge cases (case-only rename on Windows, `dest_counts` / `renamed_count` reporting in `move_items`, and `preview_move_items` formatting).
3. Hand off concrete file-level implementation steps to `backend` (and `qa` for tests covering the acceptance criteria above).
