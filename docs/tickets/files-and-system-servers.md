# Ticket: Desktop/File Organizer & System Control MCP Servers

- **Slug:** `files-and-system-servers`
- **Status:** Draft — Ready for Architecture
- **Target Location:** `src/loop/servers/files_server.py`, `src/loop/servers/system_server.py`, `src/loop/mcp_servers.json`

## Ticket Title & Goal

Add two new local Windows-first Coco MCP servers — **`files_server.py`** (Desktop & File Organizer) and **`system_server.py`** (App Launcher, Window Manager & System Controls) — following the existing `src/loop/servers/` conventions so Coco can safely help users inspect/organize cluttered user folders (with dry-run confirmation and full undo) and perform common desktop/system actions without arbitrary shell execution or destructive operations.

## User Story

> **As a** Coco user on Windows,  
> **I want** to ask Coco to preview and safely organize my `Desktop`, `Downloads`, `Documents`, or `Pictures` folders (with one-step undo, duplicate detection, and disk-space breakdown), **and** to check system status, manage open windows, launch approved apps/folders/URLs, and control media playback/volume,  
> **So that** I can declutter files and control my desktop conversationally while keeping full safety guarantees against unintended deletion, path escapes, or arbitrary shell execution.

## Grounding in Repository Conventions

Based on inspection of `src/loop/servers/` (`personal_server.py`, `jobs_server.py`, `screen_server.py`) and `src/loop/mcp_servers.json`:

- **MCP SDK:** `from mcp.server.mcpserver import MCPServer` and `from mcp.server.mcpserver.exceptions import ToolError`.
- **Server factory & CLI pattern:** Expose `build_server(...) -> MCPServer` with `log_level="WARNING"` and `version="1.0.0"`, separated from `main()` using `argparse` and `.run("stdio")`.
- **Error handling:** Raise `ToolError` for all user/OS/validation failures so the host receives `is_error=True`, never a plain string masquerading as success.
- **Testability:** Inject OS/IO boundaries (following `jobs_server.py`'s `open_url=webbrowser.open` and `screen_server.py`'s `Desktop` class) so unit tests run safely without touching real user files or windows.
- **Registration & lazy loading:** Register both servers in `src/loop/mcp_servers.json` under `servers` (with `"enabled": false` by default, `"command": "{python}"`, and an explicit `"tools"` allowlist) and appropriate `tool_groups` with keywords.
- **App state path:** Follow the `gmail_server.py` convention of storing persistent local state (the undo log) under `%APPDATA%\coco\` (configurable via CLI arg), outside the repo.
- **Win32 isolation:** Unlike `screen_server.py`'s shared `ctypes.windll.user32`, `system_server.py` must use private `ctypes.WinDLL("user32", use_last_error=True)` handles (and private handles for any other DLLs) so `argtypes`/`restype` declarations never leak globally.

---

## Acceptance Criteria

### Part 1: `src/loop/servers/files_server.py` — Desktop & File Organizer

1. **Allowlisted Roots & Path Containment**
   - Default allowed roots resolve to the current user's `Desktop`, `Downloads`, `Documents`, and `Pictures` folders, configurable via CLI arguments (e.g., repeatable `--root` or named flags).
   - Every path accepted by any tool is canonicalized (`resolve()`) and verified to remain strictly inside an allowed root; path traversal (`..`), symlinks/junctions escaping the root, system directories (`Windows`, `Program Files`, `AppData`, etc.), and unknown roots raise `ToolError`.
   - Hidden dotfiles / hidden files (starting with `.` or carrying Windows hidden/system attributes) are skipped by default.

2. **Scan & Dry-Run Organize Preview (`scan_folder` / `preview_organize`)**
   - Provides read-only inspection (`scan_folder`) and a dry-run organization plan (`preview_organize`) grouping top-level (or explicitly requested) files into categories:
     - `Screenshots`
     - `Documents/PDFs`
     - `Installers`
     - `Archives`
     - `Images`
     - `Media`
     - `Code`
     - `Other`
   - Shortcuts (`.lnk`, `.url`, `.desktop`, etc.) are **left untouched by default** (explicitly reported as skipped/kept in place).
   - `preview_organize` generates and stores an immutable plan with a unique `plan_id`/token and returns a clear summary of planned `(src -> dst)` moves, counts per category, and any skipped files. No filesystem writes/moves happen during preview.

3. **Explicit Confirmation & Move Execution**
   - Applying an organization plan requires passing the exact `plan_id`/token returned by `preview_organize`. Missing, unknown, expired, or already-applied tokens raise `ToolError`.
   - Before executing each move, verify the source still exists and the destination does not silently overwrite an existing file (either resolve collisions deterministically with a suffix or skip safely and report it).
   - Never permanently delete any file (`unlink`, `rmtree`, or recycle-bin bypass are forbidden).

4. **JSON Undo Log & `undo_last_organize`**
   - Every executed batch appends or saves its full `(src -> dst)` mapping, timestamp, `plan_id`, and root folder to a JSON undo log in `%APPDATA%\coco\` (or a directory configured via CLI arg, e.g. `--state-dir`).
   - `undo_last_organize` reverses the most recent un-undone batch cleanly: moves each file from `dst` back to `src`, skips any item whose `dst` is missing or whose `src` already exists (reporting conflicts safely without overwriting), and marks the batch as undone (or updates the log) so repeated undo calls handle history cleanly.

5. **Safe Duplicate Finder (Read-Only)**
   - Detects duplicate files within an allowed folder using file-size pre-grouping followed by SHA-256 hashing.
   - Returns a read-only report showing duplicate groups, file counts, paths (relative to the allowed root), and reclaimable byte total. Performs zero moves or deletions.

6. **Disk-Space Breakdown (Read-Only)**
   - Reports total size and file count per subfolder and/or category within an allowed folder (plus free disk space on the volume), read-only and bounded in output length so results fit cleanly in Coco's context.

### Part 2: `src/loop/servers/system_server.py` — App Launcher, Window Manager & System Controls

7. **System Status (No Hard New Dependency)**
   - Reports battery status/percentage/charging state (gracefully reporting desktop/AC or unavailable when no battery exists), CPU load, RAM usage/total, free disk space (for user profile / system drive), and basic network/Wi-Fi state.
   - Implemented using pure stdlib + Win32 `ctypes` (private `WinDLL` handles) with optional `psutil` fallback when installed, requiring no new mandatory pip dependencies.

8. **Window Management via Private Win32 Handles**
   - Uses private `ctypes.WinDLL("user32", use_last_error=True)` handles (and private `shcore`/DPI-awareness handling if needed) with explicit `argtypes`/`restype` declarations.
   - Filters out desktop/shell windows (consistent with `screen_server.py`'s `SHELL_CLASSES`) and supports identifying Coco's own console window (`OWN_TITLE`).
   - Supports listing open windows, focusing a target window, minimizing, maximizing, and snapping left / right / full on the window's monitor work area.
   - Ambiguous or missing window targets return a clear message or `ToolError` without crashing or affecting unrelated windows.

9. **Safe App, Folder & URL Launcher**
   - Opens only:
     - Allowlisted applications (configured/approved map — never arbitrary executable paths from the model),
     - Folders strictly inside the user profile (opened via Explorer),
     - Validated `http://` or `https://` URLs (rejecting `file://`, `javascript:`, `cmd://`, etc.).
   - Never executes arbitrary shell commands, never invokes `cmd.exe /c` or `powershell -c`, and never passes `shell=True`.

10. **Media & Audio Controls**
    - Supports `play_pause`, `next`, `prev`, `mute`, `volume_up`, and `volume_down` using virtual media keys (`keybd_event` / `SendInput`) through a private `ctypes.WinDLL("user32", use_last_error=True)` handle.
    - Rejects unknown actions with `ToolError`.

11. **Safety & Approval Boundaries**
    - Exposes zero arbitrary shell-execution tools, zero process-termination/kill tools, and zero registry/system-config mutation tools.
    - All destructive/privileged/external actions stay out of scope.

### Part 3: Integration, Configuration & Verification

12. **MCP Registration (`src/loop/mcp_servers.json`)**
    - Both servers are registered under `servers` in `src/loop/mcp_servers.json` with `"enabled": false` by default, descriptive text, `"command": "{python}"`, explicit `"args"`, and an explicit `"tools"` allowlist (avoiding unintended tool-name collisions with existing `screen` server's `list_windows` tool).
    - Corresponding `tool_groups` entries are defined with targeted keywords for lazy loading.

13. **Error Handling & Testability**
    - Both servers raise `ToolError` for invalid inputs, disallowed paths/apps/URLs, missing tokens, OS failures, and platform mismatches (clear error on non-Windows hosts for Win32-only tools).
    - Both servers provide `build_server(...)` factory functions with injectable filesystem/OS adapters so unit tests cover core logic (containment, categorization, token confirmation, conflict-safe undo, SHA-256 duplicates, URL/app allowlisting, window snapping math, media key dispatch) without side effects on the real desktop.

---

## Dependencies / Risks

- **Tool name collision with `screen_server.py`:** `screen` already registers a tool named `list_windows` in `mcp_servers.json`. The new `system` server must use a distinct tool name (e.g., `list_apps_windows` or `system_list_windows`, or alias via `mcp_servers.json` `name`) so both servers can be enabled together without colliding.
- **Symlinks & Windows junctions / OneDrive paths:** Windows `Desktop`/`Documents`/`Pictures` are frequently redirected under `OneDrive` (this repo itself is under `OneDrive\Documents`). Default root discovery should handle Windows Known Folders (or fallback to `%USERPROFILE%` + `OneDrive` redirection) accurately, and containment checks must account for resolved targets.
- **Shared Win32 `ctypes` state:** Reusing `ctypes.windll.user32` risks `argtypes`/`restype` conflicts with `screen_server.py` or future modules. Private `ctypes.WinDLL("user32", use_last_error=True)` handles mitigate this.
- **DPI scaling & multi-monitor snapping:** Window snap coordinates must use monitor work area (`rcWork` from `GetMonitorInfoW`, excluding taskbar) and per-monitor DPI awareness so snapped windows do not clip off-screen or cover the taskbar.
- **File locks & partial batch failures:** During `preview_organize` execution, files may be locked by other apps (e.g., browsers downloading, open PDFs). Moves must handle `OSError`/`PermissionError` per file, still record every succeeded `(src -> dst)` mapping into the undo log, and report skipped failures cleanly.
- **Optional `psutil` & non-Windows test runs:** System status must degrade gracefully if `psutil` is not installed; Win32-dependent calls must be abstracted so automated tests pass on headless or mocked environments.
- **Privacy & logging:** File listings and window titles can contain sensitive names; `mcp_servers.json` should consider `"log_payloads": false` (matching `screen` and `gmail`) and `"untrusted_content": true` where filenames/window titles originate externally.

---

## Out of Scope

- Permanent file deletion, emptying the Recycle Bin, or automated duplicate deletion.
- Recursive arbitrary filesystem access outside allowlisted roots, or editing file contents.
- Arbitrary shell/PowerShell/CMD execution or launching unallowlisted executables/scripts.
- Killing, suspending, or modifying system processes/services, or changing Windows Registry/startup items.
- Mouse clicking, keyboard text typing into arbitrary apps, or automated UI control beyond window state/snapping and media keys.
- Live file watching / background auto-organization daemons.
- Cross-platform (macOS/Linux) implementations of Win32 window management or media keys (beyond graceful `ToolError` handling).

---

## Handoff to `architect`

Please review this ticket and design the technical architecture before `backend` begins implementation:

1. **Module structure & shared helpers:** Define the clean layout for `files_server.py` and `system_server.py` (including injectable `FileSystem`/adapter and `SystemBackend`/Win32 adapter interfaces for unit testing, and whether any tiny shared helper is needed).
2. **Exact tool schemas & names:** Finalize MCP tool names, parameter signatures, defaults, and return formats for both servers — specifically resolving the `list_windows` name collision with `screen_server.py`.
3. **Allowlist & OneDrive resolution:** Specify how default roots (`Desktop`/`Downloads`/`Documents`/`Pictures`) resolve on Windows with OneDrive redirection, how CLI args override them, and how `system_server.py` configures its allowlisted apps.
4. **Plan token & undo log schema:** Specify the storage format, lifecycle/expiration (in-memory vs. persisted), atomic write strategy, and conflict-handling rules for `preview_organize` plans and `%APPDATA%\coco\` undo logs.
5. **Win32 API signatures & fallbacks:** Specify the private `ctypes.WinDLL` function prototypes (`user32`, `kernel32`, `shcore`, `iphlpapi`/network fallback as needed) for system status, window enumeration/snapping (using monitor work area), and media keys.
6. **`mcp_servers.json` integration:** Define the exact `servers` and `tool_groups` entries (keywords, `enabled: false`, `log_payloads`, `untrusted_content`).
7. **Test plan outline:** Identify unit test files under `tests/` and mocking boundaries so `qa` and `backend` align on coverage.
