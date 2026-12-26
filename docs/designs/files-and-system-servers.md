# Design: Desktop/File Organizer & System Control MCP Servers

- **Ticket:** [`docs/tickets/files-and-system-servers.md`](../tickets/files-and-system-servers.md)
- **Slug:** `files-and-system-servers`
- **Status:** Ready for Backend Implementation
- **Files to Create/Modify:** `src/loop/servers/files_server.py`, `src/loop/servers/system_server.py`, `src/loop/mcp_servers.json`

---

## Design Summary

Add two standalone, local Windows-first MCP servers — `files_server.py` (Desktop/File Organizer) and `system_server.py` (App Launcher, Window Manager & System Controls) — built strictly on the existing `src/loop/servers/` pattern (`MCPServer(..., version="1.0.0", log_level="WARNING")`, `build_server(...)` factory, `ToolError` for all failures, `argparse` + `.run("stdio")`). `files_server.py` enforces canonicalized root containment across OneDrive-aware Windows Known Folders (`Desktop`, `Downloads`, `Documents`, `Pictures`), skips shortcuts and hidden/system files by default, requires an explicit TTL-bounded `plan_id` token from `preview_organize` before moving any file, never deletes files, and records every succeeded move in an atomic JSON undo log under `%APPDATA%\coco\`. `system_server.py` isolates all Win32 calls behind private `ctypes.WinDLL(..., use_last_error=True)` handles, exposes window management under `list_app_windows` (avoiding collision with `screen_server.py`'s `list_windows`), restricts launches to an allowlisted app map, user-profile folders, and `http://`/`https://` URLs, and exposes zero shell-execution, process-kill, or registry-mutation tools. Both servers are registered disabled (`"enabled": false`) in `src/loop/mcp_servers.json` with lazy `tool_groups`, `"log_payloads": false`, and `"untrusted_content": true`.

---

## Architecture / Data Flow

### Module Layout & Dependency Direction

Both servers are self-contained Python modules in `src/loop/servers/` with no mandatory new pip dependencies (stdlib + Win32 `ctypes`; optional `psutil` fallback for richer CPU/RAM/network metrics).

```text
mcp_host.py (src/loop/mcp_servers.json)
  ├── stdio ──▶ src/loop/servers/files_server.py ("coco-files")
  │               ├── resolve_default_roots()   [SHGetKnownFolderPath -> OneDrive/USERPROFILE fallback]
  │               ├── FileOps / PathGuard       [injectable FS adapter + realpath containment]
  │               ├── PlanStore                 [in-memory immutable organize plans with TTL]
  │               └── UndoLog                   [atomic JSON log in %APPDATA%\coco\files_undo.json]
  └── stdio ──▶ src/loop/servers/system_server.py ("coco-system")
                  ├── Win32API                  [private WinDLL handles: user32, kernel32, shcore, shell32]
                  ├── SystemBackend             [injectable OS adapter for status, windows, launch, media]
                  └── DEFAULT_APPS / --apps-json[allowlisted app launch map]
```

### `files_server.py` Data Flow

```text
User request
  ├─ scan_folder(folder)             ──▶ PathGuard.resolve_dir() ──▶ read-only listing
  ├─ find_duplicates(folder)         ──▶ size-bucket ──▶ SHA-256 chunks (64 KiB) ──▶ read-only report
  ├─ disk_usage_breakdown(folder)    ──▶ single-pass walk + shutil.disk_usage() ──▶ bounded report
  ├─ preview_organize(folder)        ──▶ categorize top-level files (skip hidden/shortcuts)
  │                                  ──▶ store OrganizePlan(plan_id, created_at, expires_at, moves)
  │                                  ──▶ return summary (no filesystem writes)
  ├─ apply_organize(plan_id)         ──▶ validate token (exists, not expired, not applied)
  │                                  ──▶ per-file rename/move (suffix on collision, catch OSError)
  │                                  ──▶ atomically append succeeded moves to UndoLog
  └─ undo_last_organize()            ──▶ pop latest un-undone batch from UndoLog
                                     ──▶ move dst -> src (skip missing dst or existing src conflict)
                                     ──▶ mark batch undone=true + atomically rewrite UndoLog
```

### `system_server.py` Data Flow

```text
User request
  ├─ system_status()                 ──▶ Win32 / psutil (optional) / shutil.disk_usage / socket
  ├─ list_app_windows()              ──▶ Win32 EnumWindows + DWMWA_CLOAKED + SHELL_CLASSES + OWN_TITLE
  ├─ manage_window(target, action)   ──▶ resolve target ──▶ focus | minimize | maximize | snap_left | snap_right | snap_full
  │                                  ──▶ GetMonitorInfoW(rcWork) for DPI-aware taskbar-safe snapping
  ├─ open_app(name)                  ──▶ lookup in allowlisted apps dict ──▶ subprocess.Popen(list, shell=False)
  ├─ open_folder(path)               ──▶ verify strictly inside user profile ──▶ os.startfile / explorer.exe
  ├─ open_url(url)                   ──▶ urllib.parse scheme whitelist (http/https only) ──▶ webbrowser.open
  └─ media_control(action)           ──▶ virtual key map ──▶ private user32 keybd_event / SendInput
```

### OneDrive-Aware Known Folder Resolution

Windows frequently redirects `Desktop`, `Documents`, and `Pictures` under `OneDrive` (e.g., `%USERPROFILE%\OneDrive\Documents`). `resolve_default_roots()` resolves the four folders in priority order:

1. **CLI override:** If repeatable `--root <path>` is passed, use *only* those explicit paths (each canonicalized with `Path.resolve()` and verified to exist as a directory).
2. **Windows Known Folders (`SHGetKnownFolderPath` via private `shell32` + `ole32.CoTaskMemFree`):**
   - `FOLDERID_Desktop` = `{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}`
   - `FOLDERID_Downloads` = `{374DE290-123F-4565-9164-39C4925E467B}`
   - `FOLDERID_Documents` = `{FDD39AD0-238F-46AF-ADB4-6C85480369C7}`
   - `FOLDERID_Pictures` = `{33E28130-4E1E-4676-835A-98395C3BC3BB}`
3. **Environment fallback (if `shell32` fails or on non-Windows tests):** Check `%OneDrive%\<Folder>` / `%OneDriveConsumer%\<Folder>` / `%OneDriveCommercial%\<Folder>` (for `Desktop`, `Documents`, `Pictures`) before falling back to `%USERPROFILE%\<Folder>`. Keep only directories that exist.

All resolved roots are stored as `dict[str, Path]` mapping lowercase alias (`"desktop"`, `"downloads"`, `"documents"`, `"pictures"`, or custom folder basename) to canonical `Path`. On `apply_organize` and `scan_folder`, user-supplied `folder` accepts either an alias (e.g., `"Desktop"`) or a path strictly contained inside one of the allowed roots.

### Injectable IO / OS Adapters (Testability)

Follow `jobs_server.py` (`open_url=webbrowser.open`) and `screen_server.py` (`class Desktop`) so unit tests run instantaneously with zero real filesystem or desktop side effects:

- **`files_server.py`:**
  ```python
  def build_server(
      roots: dict[str, Path] | None = None,
      state_dir: Path | None = None,
      clock: Callable[[], float] = time.monotonic,
      now_iso: Callable[[], str] = lambda: datetime.now().astimezone().isoformat(timespec="seconds"),
      fs: FileOps | None = None,
  ) -> MCPServer
  ```
  `FileOps` wraps filesystem primitives (`is_hidden(entry)`, `iterdir(path)`, `stat(path)`, `mkdir(path)`, `move(src, dst)`, `disk_usage(path)`, `open_rb(path)`). Default implementation uses real `os`/`shutil`/`pathlib`; unit tests can either use `tempfile.TemporaryDirectory` with default `FileOps` or inject a fake `FileOps` to deterministically simulate `PermissionError` / locked files / mid-batch failures.

- **`system_server.py`:**
  ```python
  def build_server(
      backend: SystemBackend | None = None,
      allowed_apps: dict[str, list[str]] | None = None,
      profile_dir: Path | None = None,
      open_url_fn: Callable[[str], bool] = webbrowser.open,
      launch_fn: Callable[[list[str]], object] | None = None,
  ) -> MCPServer
  ```
  `SystemBackend` exposes:
  - `system_status() -> dict`
  - `list_windows() -> list[AppWindow]`
  - `focus_window(handle: int) -> None`
  - `set_window_state(handle: int, state: Literal["minimize", "maximize", "restore"]) -> None`
  - `move_window(handle: int, rect: tuple[int, int, int, int]) -> None`
  - `monitor_work_area(handle: int) -> tuple[int, int, int, int]` (`rcWork`: left, top, right, bottom)
  - `send_media_key(action: str) -> None`
  - `open_folder(path: Path) -> None`

  On non-Windows hosts, calling the default `Win32SystemBackend` methods raises `ToolError("This tool is only supported on Windows.")` cleanly instead of crashing at import time.

### Private Win32 DLL Isolation (`system_server.py`)

Unlike `screen_server.py`, `system_server.py` must **never** touch `ctypes.windll.*`. It instantiates private handles inside a lazy loader class on Windows:

- `user32 = ctypes.WinDLL("user32", use_last_error=True)`
  - `EnumWindows`, `IsWindowVisible`, `IsIconic`, `GetWindowTextLengthW`, `GetWindowTextW`, `GetClassNameW`, `GetWindowLongW`, `GetWindowRect`, `GetWindowThreadProcessId`, `SetForegroundWindow`, `ShowWindow`, `MoveWindow`, `MonitorFromWindow`, `GetMonitorInfoW`, `keybd_event` (or `SendInput` with explicit `INPUT` struct)
- `kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)`
  - `GetConsoleWindow`, `OpenProcess`, `QueryFullProcessImageNameW`, `CloseHandle`, `GetSystemPowerStatus`, `GlobalMemoryStatusEx`, `GetSystemTimes`
- `dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)`
  - `DwmGetWindowAttribute` (`DWMWA_CLOAKED = 14`)
- `shcore = ctypes.WinDLL("shcore", use_last_error=True)`
  - `SetProcessDpiAwareness(2)` (called in `main()`, wrapped in `(AttributeError, OSError)`)
- `shell32 = ctypes.WinDLL("shell32", use_last_error=True)` (in `files_server.py` for Known Folders)
  - `SHGetKnownFolderPath` + private `ole32 = ctypes.WinDLL("ole32")` `CoTaskMemFree`

Every Win32 function used gets explicit `argtypes` and `restype` on the private handle.

---

## Contracts

### Tool Names (No Collisions)

Existing `screen` server owns `list_windows`. `system_server.py` uses **`list_app_windows`** so both servers can be enabled simultaneously without collision.

#### `files_server.py` Tools (`coco-files`)

| Tool | Args & Defaults | Return Shape (text) | `ToolError` Conditions |
|---|---|---|---|
| `scan_folder` | `folder: str = "Desktop"`, `include_hidden: bool = False`, `max_items: int = 200` | Summary header (root path, file count, folder count, skipped hidden/shortcut counts) + bounded list of top-level entries with size and inferred category | Unknown root alias; path outside allowed roots / traversal / symlink escape; folder missing or not a dir; `OSError` |
| `preview_organize` | `folder: str = "Desktop"`, `include_hidden: bool = False` | Dry-run plan containing `plan_id`, expiration TTL (15 min), per-category counts, `(src -> dst)` move list (capped for context), skipped shortcuts/hidden/folders | Same path errors as `scan_folder`; folder is empty or invalid |
| `apply_organize` | `plan_id: str` | Summary of executed moves, skipped collisions/locks, renamed-on-collision items, and undo batch id | Empty/unknown `plan_id`; expired plan; already-applied plan; root no longer valid |
| `undo_last_organize` | *(none)* | Summary of restored files (`dst -> src`), skipped missing destinations, skipped conflicts (where `src` already exists), and batch timestamp | No undo batches available; corrupt undo log (`OSError`/`JSONDecodeError`) |
| `find_duplicates` | `folder: str = "Downloads"`, `min_size_bytes: int = 1024`, `max_groups: int = 25` | Read-only report: total duplicate groups, reclaimable bytes, and grouped relative paths with byte sizes | Path errors; invalid `min_size_bytes < 1`; unreadable root |
| `disk_usage_breakdown` | `folder: str = "Downloads"`, `max_entries: int = 25` | Read-only breakdown by subfolder and by file category (bytes + file count), plus volume free/total space | Path errors; `OSError` |

**Categorization Map (deterministic, case-insensitive suffix matching):**

- `Screenshots`: filename matches `screenshot`, `screen shot`, `screen_shot`, `snip`, `capture` **and** image extension (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`). Checked **before** `Images`.
- `Documents/PDFs`: `.pdf`, `.doc`, `.docx`, `.txt`, `.md`, `.rtf`, `.odt`, `.csv`, `.xls`, `.xlsx`, `.ppt`, `.pptx`
- `Installers`: `.exe`, `.msi`, `.msix`, `.appx`, `.dmg`, `.pkg`, `.deb`, `.rpm`
- `Archives`: `.zip`, `.rar`, `.7z`, `.tar`, `.gz`, `.bz2`, `.xz`, `.iso`
- `Images`: `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.bmp`, `.svg`, `.ico`, `.heic`, `.tif`, `.tiff`
- `Media`: `.mp3`, `.wav`, `.flac`, `.m4a`, `.aac`, `.ogg`, `.mp4`, `.mkv`, `.mov`, `.avi`, `.webm`
- `Code`: `.py`, `.js`, `.ts`, `.tsx`, `.jsx`, `.java`, `.c`, `.cpp`, `.h`, `.cs`, `.go`, `.rs`, `.json`, `.yaml`, `.yml`, `.toml`, `.xml`, `.html`, `.css`, `.sql`, `.sh`, `.ps1`
- `Other`: any other regular file extension (or no extension).
- **Always skipped by default:** shortcuts (`.lnk`, `.url`, `.desktop`), hidden dotfiles (name starts with `.`), files with Windows `FILE_ATTRIBUTE_HIDDEN` (`0x2`) or `FILE_ATTRIBUTE_SYSTEM` (`0x4`), subdirectories, and `desktop.ini`.

#### `system_server.py` Tools (`coco-system`)

| Tool | Args & Defaults | Return Shape (text) | `ToolError` Conditions |
|---|---|---|---|
| `system_status` | *(none)* | Multi-line summary: Battery (%/charging/AC/unavailable), CPU %, RAM used/total, Disk free/total (profile drive), Network/Wi-Fi state | Non-Windows when Win32 required and no fallback; unexpected OS error |
| `list_app_windows` | *(none)* | Numbered list of open non-shell app windows front-to-back with app name, title, state (`minimized`, `Coco's own window`) | Non-Windows |
| `manage_window` | `target: str`, `action: Literal["focus", "minimize", "maximize", "snap_left", "snap_right", "snap_full"]` | Confirmation naming matched window (`app: 'title'`) and action applied | Empty `target`; unknown `action`; no matching window; ambiguous target (>1 match when not exact); Win32 failure; non-Windows |
| `open_app` | `name: str` | Confirmation that allowlisted app `<name>` was launched | Empty or non-allowlisted `name`; executable not found on disk; launch `OSError` |
| `open_folder` | `path: str` | Confirmation that folder inside user profile was opened in Explorer | Empty path; path outside user profile / traversal / symlink escape; folder does not exist |
| `open_url` | `url: str` | Confirmation that validated `http(s)` URL was opened in browser | Missing/disallowed scheme (`file://`, `javascript:`, `cmd://`, etc.); missing netloc; `open_url_fn` failure |
| `media_control` | `action: Literal["play_pause", "next", "prev", "mute", "volume_up", "volume_down"]` | Confirmation that media action was dispatched | Unknown `action`; non-Windows |

**Window Snap Geometry (`rcWork`):**
Given monitor work area `(left, top, right, bottom)` with `w = right - left`, `h = bottom - top`, `mid = left + w // 2`:
- `snap_left`: `(left, top, mid, bottom)` → `MoveWindow(hwnd, left, top, w // 2, h, True)`
- `snap_right`: `(mid, top, right, bottom)` → `MoveWindow(hwnd, mid, top, right - mid, h, True)`
- `snap_full`: `(left, top, right, bottom)` → `MoveWindow(hwnd, left, top, w, h, True)`
Before calling `MoveWindow`, restore minimized/maximized windows via `ShowWindow(hwnd, SW_RESTORE)` (`9`).

**Default Allowlisted Apps (`system_server.py`):**
Case-insensitive keys mapped to argv lists (never `shell=True`):
- `"notepad": ["notepad.exe"]`
- `"calculator": ["calc.exe"]`
- `"paint": ["mspaint.exe"]`
- `"explorer": ["explorer.exe"]`
- `"settings": ["explorer.exe", "ms-settings:"]`
- `"task_manager": ["taskmgr.exe"]`
Users may extend/override via `--apps-json <path>` (validates JSON is `dict[str, list[str]]` with non-empty string args).

**Media Virtual Key Codes:**
- `play_pause`: `VK_MEDIA_PLAY_PAUSE = 0xB3`
- `next`: `VK_MEDIA_NEXT_TRACK = 0xB0`
- `prev`: `VK_MEDIA_PREV_TRACK = 0xB1`
- `mute`: `VK_VOLUME_MUTE = 0xAD`
- `volume_up`: `VK_VOLUME_UP = 0xAF`
- `volume_down`: `VK_VOLUME_DOWN = 0xAE`

### Plan Token, TTL & Undo Log JSON Format

- **Plan Token (`PlanStore`, in-memory):**
  - `plan_id`: `secrets.token_urlsafe(8)` (short, URL-safe, unguessable).
  - `TTL`: `900` seconds (15 minutes) checked via injectable `clock()` (`time.monotonic`).
  - `applied`: boolean flag; once `apply_organize(plan_id)` runs, it is marked `applied = True` so replay raises `ToolError`.
  - Max retained plans: 32 (evict oldest when exceeded).
  - Calling `preview_organize` performs **zero** filesystem writes.

- **Undo Log (`%APPDATA%\coco\files_undo.json`, override with `--state-dir`):**
  - Atomic write: write JSON to sibling `.files_undo.json.tmp` with `encoding="utf-8"`, flush, then `os.replace(tmp, path)`.
  - Schema:
    ```json
    {
      "version": 1,
      "batches": [
        {
          "plan_id": "aB3x9K2mQ1w",
          "timestamp": "2026-12-25T07:00:00-05:00",
          "root": "C:\\Users\\alice\\Desktop",
          "undone": false,
          "moves": [
            {
              "src": "C:\\Users\\alice\\Desktop\\report.pdf",
              "dst": "C:\\Users\\alice\\Desktop\\Documents\\PDFs\\report.pdf"
            }
          ],
          "skipped": [
            {
              "src": "C:\\Users\\alice\\Desktop\\locked.pdf",
              "reason": "PermissionError: file in use"
            }
          ]
        }
      ]
    }
    ```
  - Only batches with `len(moves) >= 1` are appended to `batches` (so a batch where every file failed to move does not mask the previous undoable batch).
  - `undo_last_organize` picks the **last** batch where `undone == False`, iterates `reversed(batch["moves"])`:
    - If `dst` does not exist → skip & report missing.
    - If `src` already exists → skip & report conflict (never overwrite).
    - Otherwise move `dst -> src`.
    - Sets `batch["undone"] = True` and `batch["undone_at"] = now_iso()`, then atomically writes the file.
  - Retain at most the last 50 batches.

---

## Backend Tasks

Implement in the following three files only (matching repo conventions):

1. **Create `src/loop/servers/files_server.py`**
   - Implement `resolve_default_roots()`, `PathGuard` (canonical containment, symlink/junction escape rejection, system-dir blocklist), `FileOps` (injectable FS adapter), `categorize_file()`, `PlanStore` (TTL + single-use token), `UndoLog` (atomic JSON persistence under `%APPDATA%\coco\`).
   - Implement `build_server(roots=None, state_dir=None, clock=..., now_iso=..., fs=None) -> MCPServer` with the 6 tools: `scan_folder`, `preview_organize`, `apply_organize`, `undo_last_organize`, `find_duplicates`, `disk_usage_breakdown`.
   - Implement `main()` with `argparse` flags: `--root` (repeatable), `--state-dir` (defaults to `%APPDATA%\coco`).
   - Zero calls to `unlink`, `rmtree`, `os.remove`, or `shutil.rmtree` anywhere in the module.

2. **Create `src/loop/servers/system_server.py`**
   - Implement private `ctypes.WinDLL` wrapper (`use_last_error=True`) with explicit `argtypes`/`restype` on `user32`, `kernel32`, `dwmapi`, `shcore`.
   - Implement `AppWindow` dataclass, `SHELL_CLASSES` + `OWN_TITLE` (matching `screen_server.py`), `compute_snap_rect()`, `validate_url()`, `validate_profile_folder()`, `DEFAULT_APPS`, `SystemBackend` interface, and `Win32SystemBackend` (with optional `psutil` enhancement for `system_status` and graceful non-Windows `ToolError`).
   - Implement `build_server(backend=None, allowed_apps=None, profile_dir=None, open_url_fn=webbrowser.open, launch_fn=None) -> MCPServer` with the 7 tools: `system_status`, `list_app_windows`, `manage_window`, `open_app`, `open_folder`, `open_url`, `media_control`.
   - Implement `main()` with `argparse` flags: `--apps-json` (optional allowlist override), `--profile-dir` (optional user profile override); call private `_dpi_aware()` on Windows.
   - Zero `shell=True`, zero `cmd.exe`/`powershell`, zero process-kill or registry-write calls.

3. **Update `src/loop/mcp_servers.json`**
   - Add two entries under `servers` (both `"enabled": false`, `"command": "{python}"`, `"log_payloads": false`, `"untrusted_content": true`, explicit `"tools"` allowlist):
     - `"files"`: runs `{here}/servers/files_server.py`; tools: `scan_folder`, `preview_organize`, `apply_organize`, `undo_last_organize`, `find_duplicates`, `disk_usage_breakdown`.
     - `"system"`: runs `{here}/servers/system_server.py`; tools: `system_status`, `list_app_windows`, `manage_window`, `open_app`, `open_folder`, `open_url`, `media_control`.
   - Add two lazy entries under `tool_groups` (without `"always": true`):
     - `"files"`: `"servers": ["files"]`, keywords: `["organize", "downloads", "desktop", "documents", "pictures", "duplicate", "duplicates", "disk space", "folder", "folders", "declutter", "undo organize"]`.
     - `"system"`: `"servers": ["system"]`, keywords: `["battery", "cpu", "ram", "volume", "mute", "pause", "skip", "next track", "previous track", "snap", "minimize", "maximize", "launch", "open app", "system status"]`.

---

## Verification Plan

Commands to run from repo root (`c:\Users\djpal\OneDrive\Documents\GitHub\AI Agent Learning`):

```powershell
# 1. Syntax check new modules
python -m py_compile src/loop/servers/files_server.py src/loop/servers/system_server.py

# 2. Validate mcp_servers.json parses cleanly and has no duplicate tool names
python -c "import json; d=json.load(open('src/loop/mcp_servers.json', encoding='utf-8')); names=[t.get('name', k) for s in d['servers'].values() for k, t in s.get('tools', {}).items()]; assert len(names)==len(set(names)), f'dupes: {[n for n in names if names.count(n)>1]}'; print('OK', len(names), 'tools')"

# 3. Run unit tests (after qa adds tests/test_files_server.py and tests/test_system_server.py)
python -m unittest tests.test_files_server tests.test_system_server -v
```

### Test Scenarios for `qa`

- **`tests/test_files_server.py`** (using `tempfile.TemporaryDirectory` + injectable `clock`/`fs`):
  1. Path containment rejects `..` traversal, unknown root alias, system dirs, and symlinks pointing outside the allowed root.
  2. OneDrive-aware `resolve_default_roots()` falls back cleanly from Known Folders / `OneDrive` env vars to `%USERPROFILE%`.
  3. Categorization assigns `Screenshots` before `Images`, skips `.lnk`/`.url`/`.desktop`, dotfiles, and hidden/system entries.
  4. `preview_organize` performs zero moves and returns a unique `plan_id`.
  5. `apply_organize` rejects missing, unknown, expired (via injected `clock`), and already-applied `plan_id`s with `ToolError`.
  6. Move collision appends deterministic suffix (`name (1).ext`) without overwriting.
  7. Partial move failure (fake `fs.move` raising `PermissionError` on one file) still records succeeded moves in undo log and reports the skipped file.
  8. `undo_last_organize` restores moved files, skips missing `dst` and conflicting existing `src` without overwriting, marks batch undone, and raises `ToolError` when no un-undone batch remains.
  9. `find_duplicates` uses size pre-bucketing + SHA-256, reports relative paths & reclaimable bytes, and modifies nothing.
  10. `disk_usage_breakdown` returns bounded subfolder/category totals and volume free space.

- **`tests/test_system_server.py`** (using fake `SystemBackend`, `open_url_fn`, `launch_fn`):
  1. `system_status` formats battery present vs. desktop/AC unavailable cleanly.
  2. `list_app_windows` returns formatted z-order list and tool name is `list_app_windows` (not `list_windows`).
  3. `manage_window` handles `focus`, `minimize`, `maximize`, `snap_left`, `snap_right`, `snap_full` using `rcWork` math (including negative/secondary monitor offsets); rejects missing or ambiguous targets with `ToolError`.
  4. `open_app` allows configured app keys via argv list (`shell=False`) and rejects unknown app names or raw `.exe` paths with `ToolError`.
  5. `open_folder` allows folders strictly inside `profile_dir` and rejects traversal/outside paths with `ToolError`.
  6. `open_url` allows `http://` and `https://` URLs and rejects `file://`, `javascript:`, `cmd://`, `data:`, and schemeless strings with `ToolError`.
  7. `media_control` dispatches all 6 valid actions and rejects unknown actions with `ToolError`.
  8. Static guard: `system_server.py` does not reference `ctypes.windll`, `shell=True`, `cmd.exe`, or `powershell`.

---

## Edge Cases & Risks

| Risk / Edge Case | Mitigation |
|---|---|
| **Path traversal & symlink/junction escape** | Canonicalize both root and candidate via `Path.resolve()`; verify containment with `candidate.is_relative_to(root)` (never prefix string matching). Reject `Windows`, `Program Files`, `Program Files (x86)`, `ProgramData`, `AppData`. |
| **OneDrive-redirected Desktop/Documents/Pictures** | Resolve via `SHGetKnownFolderPath` first, then `OneDrive`/`OneDriveConsumer`/`OneDriveCommercial` env vars, then `%USERPROFILE%`. Store canonical resolved paths so containment checks match the real target. |
| **Partial move failure & locked files** | Catch `OSError`/`PermissionError` per file during `apply_organize`; continue remaining moves; persist every succeeded `(src -> dst)` mapping to the undo log atomically so nothing is stranded un-undoable. |
| **Name collisions on move and undo** | On forward move, never overwrite: generate `stem (1).ext`, `stem (2).ext`, etc. On undo, if `src` already exists, skip and report the conflict instead of overwriting. |
| **Shared Win32 `ctypes` state** | Use private `ctypes.WinDLL("...", use_last_error=True)` handles inside `system_server.py` and `files_server.py` — never mutate `ctypes.windll.*` globally. |
| **Tool name collision with `screen_server.py`** | Register `list_app_windows` (not `list_windows`) in `system_server.py` and `src/loop/mcp_servers.json`. Verify uniqueness programmatically in the verification command above. |
| **URL scheme injection & arbitrary shell execution** | Parse URLs with `urllib.parse.urlsplit`; accept only `scheme in {"http", "https"}` with non-empty `netloc`. Launch apps strictly from the allowlist dict as argv lists with `shell=False`. |
| **Privacy & prompt injection via filenames/titles** | Both servers set `"log_payloads": false` and `"untrusted_content": true` in `src/loop/mcp_servers.json`, and `MCPServer(..., log_level="WARNING")` prevents SDK INFO logging of tool call payloads. |
