# Design: Smart Organize v2 — Shortcut Inspection, Safe Renaming & Routing Guidance

**Ticket:** [smart-organize-v2.md](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/docs/tickets/smart-organize-v2.md)  
**Target files:** [files_server.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/servers/files_server.py), [mcp_servers.json](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/mcp_servers.json)  
**Test suite:** [test_files_server.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/tests/test_files_server.py)

---

## Design Summary

Smart Organize v2 upgrades Coco's MCP file organizer with three minimal, zero-shell enhancements:

1. **Read-only shortcut target inspection in `scan_folder`:**
   - Replace `"Shortcut (kept)"` with `"Shortcut"`, `"Shortcut -> <target>"`, or `"Shortcut [BROKEN] -> <target>"` (preserving the `Shortcuts: <N>` header count).
   - Pure-Python `.url` INI reader (`URL=...`) and pure-Python MS-SHLLINK `.lnk` binary `LinkInfo` reader with bounded reads and strict `[BROKEN]` rules.
2. **Optional `new_name` rename support in `_validate_move_specs` (shared by `move_items` and `preview_move_items`):**
   - Allows move+rename and in-place rename (including case-only renames on case-insensitive NTFS).
   - Strict single-basename validation with Windows reserved names, control chars, trailing space/dot, `IGNORED_FILENAMES`, and hidden-dotfile checks.
   - Collision-safe destinations and exact `(src, actual_dst)` undo logging so `undo_last_organize()` restores original name and location.
3. **Clearer routing guidance in `src/loop/mcp_servers.json`:**
   - Explicitly instructs Coco that shortcuts can be grouped into `Games/` or `Apps/`, `[BROKEN]` shortcuts can be staged in `To Delete/`, `new_name` cleans up cryptic folders/files, top-level folders stay `<= 10`, and `remember` persists layout preferences across runs.

No permanent deletions, no shell/PowerShell/cmd/COM calls, no `auto_organize` categorization changes, and no frontend or `coco.vrm` changes.

---

## 1. Shortcut Inspection (Pure-Python, Zero Shell)

### Constants
```python
SHORTCUT_MAX_BYTES = 65536       ## 64 KiB read cap for .url and .lnk files
SHORTCUT_TARGET_MAX_CHARS = 260  ## Display truncation cap for extracted targets
LNK_HEADER_SIZE = 0x4C           ## 76 bytes
LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")
LNK_FLAG_HAS_ID_LIST = 0x01
LNK_FLAG_HAS_LINK_INFO = 0x02
LNK_INFO_FLAG_VOLUME_ID_AND_LOCAL_BASE = 0x01
LNK_INFO_FLAG_COMMON_NETWORK_RELATIVE = 0x02
```

### `.url` Parser: `_parse_url_shortcut(path: Path, fs: FileOps) -> str | None`
- Open read-only via `fs.open_rb(path)` and read at most `SHORTCUT_MAX_BYTES`.
- Decode UTF-8 with `latin-1` fallback (`errors="replace"`).
- Track INI section headers (`[SectionName]`, case-insensitive). Only accept `URL=...` inside `[InternetShortcut]`.
- Strip leading/trailing whitespace and strip ASCII control chars (`< 0x20`, `0x7f`).
- Return `None` if missing, empty, or on any `OSError`.
- **Never** tag `.url` shortcuts as `[BROKEN]` (handles `http://`, `https://`, `steam://`, `epic://`, custom URI schemes, etc.).

### `.lnk` Binary `LinkInfo` Reader: `_parse_lnk_target(path: Path, fs: FileOps) -> str | None`
Uses only Python stdlib `struct` — zero `subprocess`, zero PowerShell, zero `ctypes` COM, zero `os.startfile`.

1. Open via `fs.open_rb(path)` and read at most `SHORTCUT_MAX_BYTES`.
2. Header checks:
   - `len(data) >= LNK_HEADER_SIZE`
   - `struct.unpack_from("<I", data, 0)[0] == LNK_HEADER_SIZE`
   - `data[4:20] == LNK_CLSID`
   - `flags = struct.unpack_from("<I", data, 20)[0]`
3. Advance past optional `LinkTargetIDList`:
   - `pos = LNK_HEADER_SIZE`
   - If `flags & LNK_FLAG_HAS_ID_LIST`:
     - Require `pos + 2 <= len(data)`
     - `id_list_size = struct.unpack_from("<H", data, pos)[0]`
     - `pos += 2 + id_list_size`
     - Require `pos <= len(data)`
4. Parse optional `LinkInfo`:
   - Require `flags & LNK_FLAG_HAS_LINK_INFO` and `pos + 28 <= len(data)`
   - `info_size = struct.unpack_from("<I", data, pos)[0]`
   - `info_header_size = struct.unpack_from("<I", data, pos + 4)[0]`
   - `info_flags = struct.unpack_from("<I", data, pos + 8)[0]`
   - Require `info_size >= 28` and `pos + info_size <= len(data)`
   - `info = data[pos : pos + info_size]`
5. Bounded C-string helpers:
   - `_read_cstr_ansi(buf: bytes, offset: int) -> str | None`: reject `offset <= 0` or `offset >= len(buf)`; find `b"\x00"` terminator inside `buf`; if absent return `None`; decode `mbcs` on Windows (`cp1252` elsewhere) with `errors="replace"`.
   - `_read_cstr_utf16(buf: bytes, offset: int) -> str | None`: reject `offset <= 0` or `offset + 2 > len(buf)`; scan 2-byte aligned pairs for `b"\x00\x00"`; if absent return `None`; decode `utf-16-le` with `errors="replace"`.
6. Extract local path (`info_flags & LNK_INFO_FLAG_VOLUME_ID_AND_LOCAL_BASE`):
   - Prefer Unicode offsets when `info_header_size >= 0x24` and `len(info) >= 36`:
     - `local_base = _read_cstr_utf16(info, struct.unpack_from("<I", info, 28)[0])`
     - `common_suffix = _read_cstr_utf16(info, struct.unpack_from("<I", info, 32)[0])`
   - Otherwise fall back to ANSI offsets:
     - `local_base = _read_cstr_ansi(info, struct.unpack_from("<I", info, 16)[0])`
     - `common_suffix = _read_cstr_ansi(info, struct.unpack_from("<I", info, 24)[0])`
   - If `local_base` is non-empty and `common_suffix` is non-empty and not already suffixed, join cleanly with `\` (avoiding double backslashes).
   - Strip ASCII control chars and return if non-empty.
7. Optional network path (`info_flags & LNK_INFO_FLAG_COMMON_NETWORK_RELATIVE`):
   - If local base is absent, return `None` (or extract UNC `\\server\share\suffix` strictly bounded within `info`, without flagging unreachable shares as `[BROKEN]`).
8. Graceful fallback: catch `(OSError, struct.error, ValueError)` and return `None` -> `"Shortcut"`.

### Strict `[BROKEN]` Existence Policy: `_shortcut_tag(path: Path, fs: FileOps) -> str`
- `.desktop` -> `"Shortcut"` (never parsed or executed).
- `.url` -> `f"Shortcut -> {_truncate(url)}"` if found, else `"Shortcut"`.
- `.lnk` ->
  - If target is `None` or empty -> `"Shortcut"`.
  - Check eligibility for `[BROKEN]` via `_is_checkable_target(target: str) -> str | None`:
    - Return `None` (indeterminate — **never** `[BROKEN]`) if target:
      - contains `%` (unexpanded environment variable like `%SystemRoot%`, `%LOCALAPPDATA%`),
      - matches a URI scheme (`^[a-zA-Z][a-zA-Z0-9+.-]*://` or `^ms-[a-z0-9-]+:`),
      - starts with `::` or `{` (shell CLSID / namespace GUID),
      - is not an unambiguous Windows drive path (`^[A-Za-z]:\\`) or UNC path (`^\\\\[^\\]+\\[^\\]+`).
    - Return `"drive"` for `^[A-Za-z]:\\` or `"unc"` for `^\\\\[^\\]+\\[^\\]+`.
  - Existence check uses `fs.stat(Path(target))` (not `exists()`, which suppresses `OSError` in Python 3.12+ and can falsely report `False` for permission/network/OneDrive errors):
    - For `"drive"`: first check that the drive root (`target[:3]`, e.g. `C:\`) is accessible via `fs.stat(Path(drive_root))`. If the drive root raises any `OSError` (unmounted/offline drive), treat as indeterminate -> `f"Shortcut -> {display}"`.
    - For `"unc"`: check the share root (`\\server\share`) first. If the share root raises any `OSError` (offline/VPN/auth/network failure), treat as indeterminate -> `f"Shortcut -> {display}"`.
    - Then call `fs.stat(Path(target))`:
      - Success -> `f"Shortcut -> {display}"`
      - `FileNotFoundError` -> `f"Shortcut [BROKEN] -> {display}"`
      - Any other `OSError` (e.g., `PermissionError`, OneDrive cloud-only stub error, network timeout) -> `f"Shortcut -> {display}"`

### `scan_folder` Integration
In `scan_folder` (`_walk`), replace:
```python
tag = "Shortcut (kept)"
```
with:
```python
tag = _shortcut_tag(entry, file_ops)
```
Preserve `skipped_shortcuts += 1` and the `Shortcuts: {skipped_shortcuts}` header count. No new `FileOps` methods are required because `open_rb` and `stat` already exist.

---

## 2. Safe `new_name` Validation & Rename Support

### Constants
```python
WINDOWS_INVALID_NAME_CHARS = frozenset('/\\:*?"<>|')
WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
```

### Helper: `_validate_new_name(name: str) -> str | None`
Returns `None` if valid, or a short rejection reason string if invalid:
1. Empty / whitespace-only (`not name.strip()`) -> `"cannot be empty or whitespace-only"`.
2. Control chars or NUL (`any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name)`) -> `"cannot contain control characters or NUL"`.
3. Invalid basename chars (`any(ch in WINDOWS_INVALID_NAME_CHARS for ch in name)`) -> `"must be a single filename without / \\ : * ? \" < > |"`.
4. Relative traversal segments (`name in (".", "..")`) -> `"cannot be '.' or '..'"`.
5. Leading dot (`name.startswith(".")`) -> `"cannot start with '.' (hidden file)"` (preserves existing hidden-file policy so renamed items don't silently disappear from future scans).
6. Trailing space or dot (`name[-1] in (" ", ".")`) -> `"cannot end with a space or dot"`.
7. System metadata filename (`name.lower() in IGNORED_FILENAMES`) -> `"cannot rename to system metadata file (desktop.ini)"`.
8. Windows reserved device names (`name.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES`) -> `"cannot use Windows reserved device name"`.
9. Final guard: `Path(name).name != name` -> `"must be a single basename"`.

### `_validate_move_specs` Rules
- Read optional `raw_new_name = spec.get("new_name")`:
  - If `raw_new_name is None` or `raw_new_name == ""`: `new_name = None` (behaves as no rename).
  - Else if not `isinstance(raw_new_name, str)`: skip entry with `"invalid 'new_name' (expected string)"`.
  - Else validate `raw_new_name` **without** stripping spaces first (so trailing spaces are caught and rejected):
    - If `_validate_new_name(raw_new_name)` returns `err`: skip entry with `f"invalid 'new_name': {err}"`.
    - Otherwise `new_name = raw_new_name`.
- Determine target basename & in-place behavior:
  - `target_name = new_name if new_name is not None else src_resolved.name`
  - `is_same_parent = (src_resolved.parent == dest_resolved)`
  - `is_rename = (new_name is not None and new_name != src_resolved.name)`
  - If `is_same_parent and not is_rename`: keep existing skip (`f"already in '{raw_dest}'"`).
  - If `is_same_parent and is_rename`: **allow** the in-place rename.
- Case-only rename handling (case-insensitive NTFS):
  - `is_case_only = (is_same_parent and target_name.lower() == src_resolved.name.lower() and target_name != src_resolved.name)`
  - If `is_case_only`:
    - Check `candidate = dest_resolved / target_name`.
    - If `candidate` is not already in `reserved`: reserve `candidate` and use it directly without calling `_collision_free_dest` (avoids self-collision on NTFS).
    - If `candidate` is already in `reserved`: fall back to `_collision_free_dest`.
  - Otherwise: `dst, _ = _collision_free_dest(dest_resolved / target_name, reserved, file_ops)`.
- Add `dest_label` (relative path of `dest_resolved` to `target`) as before.

### Safe Case-Only Move Helper: `_move_path_safe(src: Path, dst: Path, file_ops: FileOps) -> None`
On Windows NTFS, `shutil.move("Desktop/foo", "Desktop/Foo")` on a **directory** sees `os.path.isdir(dst) == True` and attempts to move `foo` inside `Foo/foo`!  
Add a small shared helper used by `move_items`, `apply_organize`, and `undo_last_organize`:
```python
def _is_case_only_rename(src: Path, dst: Path) -> bool:
    return (
        src.parent == dst.parent
        and src.name.lower() == dst.name.lower()
        and src.name != dst.name
    )

def _move_path_safe(src: Path, dst: Path, file_ops: FileOps) -> None:
    if _is_case_only_rename(src, dst):
        tmp = src.parent / f".coco_rename_{secrets.token_hex(6)}"
        while file_ops.exists(tmp):
            tmp = src.parent / f".coco_rename_{secrets.token_hex(6)}"
        file_ops.move(src, tmp)
        try:
            file_ops.move(tmp, dst)
        except Exception:
            ## Roll back to original name if the second step fails
            try:
                file_ops.move(tmp, src)
            except OSError:
                pass
            raise
    else:
        file_ops.move(src, dst)
```

### `move_items` & `undo_last_organize` Integration
- In `move_items`:
  - For planned case-only renames, skip calling `_collision_free_dest` against `src` on disk (only check `reserved`).
  - Move via `_move_path_safe(src, actual_dst, file_ops)`.
  - Record `(src, actual_dst)` in `files_undo.json`, where `src` is the **original name and location** and `actual_dst` is the **new name and location** (including any collision suffix).
  - Keep existing summary line format (`Moved: ... | Renamed on collision: ... | Skipped/Errors: ...`) so existing assertions stay intact.
- In `undo_last_organize`:
  - Check `is_case_only = _is_case_only_rename(dst, src)`.
  - Only skip as conflict when `not is_case_only and file_ops.exists(src)`.
  - Restore via `_move_path_safe(dst, src, file_ops)` so both move+rename, in-place rename, and case-only rename reverse cleanly.
- In `preview_move_items`:
  - No writes; output `  {rel_src}{suffix} -> {rel_dst}` automatically reflects `new_name` (and collision suffix).
  - Update docstring/description to mention optional `'new_name'`.

---

## 3. Exact `src/loop/mcp_servers.json` Routing Descriptions

Update **only** `tool_groups.files.description` and `servers.files.tools` (`scan_folder`, `move_items`, `preview_move_items`). Leave all other servers untouched and keep valid JSON.

- **`tool_groups.files.description`:**
  `"smartly organize Desktop, Downloads, Documents, and Pictures folders: scan_folder(depth=2) -> design <= 10 topic folders -> move_items in one undoable batch (shortcuts into Games/Apps, [BROKEN] shortcuts and junk/empties/duplicates into 'To Delete/', optional new_name for cryptic items), remember layout preference, plus undo, duplicate finding, and disk usage"`
- **`servers.files.tools.scan_folder.description`:**
  `"Step 1 for organizing a folder (e.g. 'organize my desktop', 'clean up Downloads'). Call scan_folder(folder='Desktop', depth=2) FIRST to inspect all real folders, files, and shortcut targets (including [BROKEN] local .lnk shortcuts) before planning topic folders. Read-only."`
- **`servers.files.tools.move_items.description`:**
  `"PRIMARY tool for smart organizing (Steps 2-4). After scan_folder(folder=..., depth=2), design AT MOST 10 clean topic folders tailored to the actual contents (group live .lnk/.url shortcuts into 'Games' or 'Apps', stage [BROKEN] shortcuts, junk, empties, or duplicates into 'To Delete'), then call move_items ONCE to move both files and folders immediately in a single undoable batch. Use the optional 'new_name' field to rename cryptic items like 'New folder (5)' or keyboard-mash folders (works when moving or in place). No preview or plan_id needed. desktop.ini, hidden/system files, and escaping symlinks are always refused. Afterwards, call remember to save the chosen top-level folder layout preference so future runs stay consistent, summarize folders created and what went to 'To Delete', and remind the user undo_last_organize() reverts the entire batch."`
- **`servers.files.tools.move_items.arg_descriptions.moves`:**
  `"List of {'item': '<relative file or folder>', 'dest_folder': '<target topic folder>', 'new_name': '<optional clean basename>'} objects. Keep distinct top-level dest_folder names <= 10."`
- **`servers.files.tools.preview_move_items.description`:**
  `"Dry-run preview ONLY for custom moves (supports optional 'new_name' for renaming): use when the user explicitly asks to review a move plan before executing. For normal 'organize my desktop' requests, call move_items directly after scan_folder(depth=2)."`

---

## 4. Backend Tasks

| File | Minimal Changes |
|---|---|
| [files_server.py](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/servers/files_server.py) | 1. Add `import re` and `import struct`.<br>2. Add shortcut constants, `_parse_url_shortcut`, `_read_cstr_ansi`, `_read_cstr_utf16`, `_parse_lnk_target`, `_is_checkable_target`, `_shortcut_tag`.<br>3. Add `WINDOWS_INVALID_NAME_CHARS`, `WINDOWS_RESERVED_NAMES`, `_validate_new_name`, `_is_case_only_rename`, `_move_path_safe`.<br>4. Extend `_validate_move_specs` to accept & validate optional `new_name`, allow in-place rename when `new_name != src_resolved.name`, and avoid self-collision on case-only renames.<br>5. Update `move_items` (skip self-collision for case-only rename, call `_move_path_safe`, update tool description & type hint `list[dict[str, str]]`).<br>6. Update `scan_folder` to call `_shortcut_tag(entry, file_ops)`.<br>7. Update `preview_move_items` description for `new_name`.<br>8. Update `undo_last_organize` to allow case-only undo via `_is_case_only_rename` and `_move_path_safe`. |
| [mcp_servers.json](file:///c:/Users/djpal/OneDrive/Documents/GitHub/AI%20Agent%20Learning/src/loop/mcp_servers.json) | Update `tool_groups.files.description` and `servers.files.tools` (`scan_folder`, `move_items`, `preview_move_items`) with the exact routing copy above. Touch no other server entries. |

---

## 5. Frontend Tasks

None — N/A.

---

## 6. Verification Plan

Run existing and new tests via:
```powershell
python -m unittest src.loop.tests.test_files_server -v
```

New unit test coverage to add in `src/loop/tests/test_files_server.py` (strictly in `TemporaryDirectory`, zero real user folders):
1. **`.url` inspection:** valid `[InternetShortcut]` `URL=https://...`, `URL=steam://rungameid/123` (never `[BROKEN]`), missing `URL=`, unreadable file -> `"Shortcut"`.
2. **`.lnk` inspection (synthetic MS-SHLLINK bytes):**
   - ANSI `LinkInfo` local target exists -> `"Shortcut -> <path>"`.
   - Unicode `LinkInfo` local target exists -> `"Shortcut -> <path>"`.
   - Local target missing (`FileNotFoundError`) on accessible drive -> `"Shortcut [BROKEN] -> <path>"`.
   - `PermissionError`/non-ENOENT `OSError` on target -> NOT `[BROKEN]`.
   - Env-var (`%LOCALAPPDATA%\...`), URI scheme, CLSID/GUID targets -> NOT `[BROKEN]`.
   - Truncated/malformed/oversized binary -> graceful fallback `"Shortcut"`.
   - Non-shell guarantee: assert `subprocess` is never imported or called.
   - `.desktop` continues to be labeled `"Shortcut"`.
3. **`new_name` happy paths:**
   - Move + rename (`{"item": "New folder (5)", "dest_folder": "Games", "new_name": "Pokemon ROMs"}`).
   - In-place rename (`dest_folder` == parent, `new_name` differs).
   - Case-only in-place rename for both file and folder.
   - Collision suffix applied when renamed target already exists.
   - `preview_move_items` displays renamed destination and performs zero writes.
   - Omitted / `""` / `None` `new_name` behaves identically to existing logic (including same-folder skip).
4. **`new_name` validation rejections (batch continues, skips invalid entry with clear reason):**
   - `/`, `\`, `:`, `*`, `?`, `"`, `<`, `>`, `|`, `..`, `.`, `\x00`, ASCII control char (`\x07`, `\n`).
   - Whitespace-only (`"   "`), trailing space (`"foo "`), trailing dot (`"foo."`).
   - Leading dot (`".hidden"`).
   - `desktop.ini` (case-insensitive).
   - Windows reserved names (`CON`, `nul.txt`, `COM1`, `LPT9.log`).
5. **Undo:**
   - `undo_last_organize()` restores original name + original folder after move+rename, in-place rename, collision-suffixed rename, and case-only rename.
6. **`mcp_servers.json`:**
   - Valid JSON, unrelated servers intact, routing copy references `Games`, `Apps`, `[BROKEN]`, `To Delete`, `new_name`, `<= 10`, and `remember`.

---

## 7. Edge Cases & Risks

- **Python 3.12+ `Path.exists()` swallows `OSError`:** Mitigated by using `fs.stat()` and only treating `FileNotFoundError` (after confirming drive/share root accessibility) as `[BROKEN]`.
- **OneDrive cloud-only stubs / unmounted drives / offline UNC shares:** Non-`FileNotFoundError` errors or inaccessible drive/share roots fall back to `"Shortcut -> <target>"` without false `[BROKEN]`.
- **Case-only directory rename with `shutil.move`:** Handled via `_move_path_safe()` two-step temp sibling rename with rollback on error, in both forward move and undo.
- **Malicious or malformed `.lnk` / `.url` files:** Bounded at 64 KiB read, strict offset/length bounds checks before every `struct.unpack_from`, zero shell/PowerShell/COM execution.
- **Prompt injection via shortcut target strings:** Stripped of ASCII control characters, truncated to `SHORTCUT_TARGET_MAX_CHARS`, and `files` server already carries `"untrusted_content": true` in `mcp_servers.json`.
- **Batch partial failure:** Invalid `new_name` entries are skipped with clear reasons; valid entries in the same batch still succeed and log accurately.
