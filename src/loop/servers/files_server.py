"""
Coco's Desktop & File Organizer MCP server (files_server.py): safe inspection, dry-run
organization with explicit confirmation tokens, atomic undo logging, read-only duplicate
detection, and disk-usage breakdowns inside allowlisted user folders.

    python servers/files_server.py
    python servers/files_server.py --root C:\\Users\\alice\\Desktop --state-dir C:\\path\\to\\state

Safety guarantees:
  - Only allowlisted roots (Desktop, Downloads, Documents, Pictures by default, resolved
    OneDrive-aware via Windows Known Folders) can be inspected or organized.
  - Every path is canonicalized with Path.resolve() and checked with is_relative_to().
  - Shortcuts (.lnk, .url, .desktop), dotfiles, desktop.ini, and Windows hidden/system
    files are skipped by default.
  - No files are ever permanently deleted.
  - Every organize batch requires an unexpired, single-use plan_id from preview_organize.
  - Every succeeded move is recorded atomically in files_undo.json under %APPDATA%\\coco.

Tools:
  move_items             direct one-step custom move of files/folders into topic folders (undoable)
  auto_organize          secondary extension-only sorter with 'To Delete/' staging and undo batch
  scan_folder            read-only summary of entries in an allowed folder (supports depth 1..3)
  preview_organize       dry-run extension-based plan returning a plan_id (no writes)
  preview_move_items     dry-run custom move plan for files/folders into topic folders (no writes)
  apply_organize         execute a previewed plan_id and append succeeded moves to undo log
  undo_last_organize     reverse the most recent un-undone batch without overwriting conflicts
  find_duplicates        read-only size-bucketed SHA-256 duplicate report
  disk_usage_breakdown   read-only byte/file breakdown by subfolder and category plus free space
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import struct
import sys
import time
import uuid
from collections import defaultdict
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

## Windows Known Folder GUIDs for Desktop, Downloads, Documents, Pictures
KNOWN_FOLDER_IDS: dict[str, str] = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
}

## Folders commonly redirected under OneDrive on Windows
ONEDRIVE_FOLDERS: dict[str, str] = {
    "desktop": "Desktop",
    "documents": "Documents",
    "pictures": "Pictures",
}

DEFAULT_FOLDER_NAMES: dict[str, str] = {
    "desktop": "Desktop",
    "downloads": "Downloads",
    "documents": "Documents",
    "pictures": "Pictures",
}

## Windows file attribute flags
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4

## Skip rules
SHORTCUT_EXTENSIONS = {".lnk", ".url", ".desktop"}
IGNORED_FILENAMES = {"desktop.ini"}

## Shortcut inspection bounds & MS-SHLLINK constants
SHORTCUT_MAX_BYTES = 65536       ## 64 KiB read cap for .url and .lnk files
SHORTCUT_TARGET_MAX_CHARS = 260  ## Display truncation cap for extracted targets
LNK_HEADER_SIZE = 0x4C           ## 76 bytes
LNK_CLSID = bytes.fromhex("0114020000000000c000000000000046")
LNK_FLAG_HAS_ID_LIST = 0x01
LNK_FLAG_HAS_LINK_INFO = 0x02
LNK_INFO_FLAG_VOLUME_ID_AND_LOCAL_BASE = 0x01
LNK_INFO_FLAG_COMMON_NETWORK_RELATIVE = 0x02

_URI_SCHEME_RE = re.compile(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://|ms-[a-z0-9-]+:)", re.IGNORECASE)
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:\\")
_WIN_UNC_RE = re.compile(r"^\\\\[^\\]+\\[^\\]+")

## Safe Windows filename validation rules for new_name
WINDOWS_INVALID_NAME_CHARS = frozenset('/\\:*?"<>|')
WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

## System directories that must never be exposed or traversed into
BLOCKED_SYSTEM_NAMES = {"windows", "program files", "program files (x86)", "programdata"}

## Categorization rules (Screenshots checked before Images)
SCREENSHOT_KEYWORDS = ("screenshot", "screen shot", "screen_shot", "snip", "capture")
SCREENSHOT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

CATEGORY_EXTENSIONS: dict[str, set[str]] = {
    "Documents/PDFs": {
        ".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt",
        ".csv", ".xls", ".xlsx", ".ppt", ".pptx",
    },
    "Installers": {".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg", ".deb", ".rpm"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"},
    "Images": {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
        ".svg", ".ico", ".heic", ".tif", ".tiff",
    },
    "Media": {
        ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg",
        ".mp4", ".mkv", ".mov", ".avi", ".webm",
    },
    "Code": {
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".cpp", ".h", ".cs",
        ".go", ".rs", ".json", ".yaml", ".yml", ".toml", ".xml", ".html", ".css",
        ".sql", ".sh", ".ps1",
    },
}

## Plan & undo limits
PLAN_TTL_SECONDS = 900.0   ## 15 minutes
MAX_PLANS = 32
MAX_UNDO_BATCHES = 50
MAX_PREVIEW_LINES = 80
HASH_CHUNK_BYTES = 65536   ## 64 KiB
UNDO_FILENAME = "files_undo.json"
UNDO_TEMP_FILENAME = ".files_undo.json.tmp"

## Scan limits
DEFAULT_SCAN_MAX_ITEMS = 400
MAX_SCAN_ITEMS_CAP = 1000
SCAN_CHILDREN_PREVIEW_CAP = 4   ## per-folder child limit when depth > 1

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


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, guid_str: str) -> "_GUID":
        u = uuid.UUID(guid_str)
        data4 = (ctypes.c_ubyte * 8)(*u.bytes_le[8:])
        return cls(
            u.time_low,
            u.time_mid,
            u.time_hi_version,
            data4,
        )


def _known_folder_path(guid_str: str) -> Path | None:
    ## Resolve a Windows Known Folder using private WinDLL handles (never shared DLL globals)
    if sys.platform != "win32":
        return None
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        guid = _GUID.from_uuid(guid_str)
        ptr = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(ptr))
        if hr != 0 or not ptr.value:
            return None
        try:
            raw = ctypes.wstring_at(ptr.value)
        finally:
            ole32.CoTaskMemFree(ptr)
        return Path(raw) if raw else None
    except (OSError, AttributeError, ValueError):
        return None


def resolve_default_roots(
    explicit_roots: list[Path] | None = None,
    env: dict[str, str] | None = None,
    known_folder_fn: Callable[[str], Path | None] = _known_folder_path,
) -> dict[str, Path]:
    """Resolve allowed roots with CLI overrides taking full priority over defaults."""
    environ = env if env is not None else dict(os.environ)

    if explicit_roots:
        resolved: dict[str, Path] = {}
        for raw in explicit_roots:
            canon = Path(raw).resolve()
            if not canon.is_dir():
                raise ToolError(f"Configured root folder does not exist: {raw}")
            alias = canon.name.lower() or str(canon).lower()
            if alias in resolved:
                alias = str(canon).lower()
            resolved[alias] = canon
        return resolved

    user_profile = Path(environ.get("USERPROFILE") or str(Path.home()))
    onedrive_bases = [
        Path(environ[k])
        for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
        if environ.get(k)
    ]

    roots: dict[str, Path] = {}
    for alias, guid_str in KNOWN_FOLDER_IDS.items():
        candidate: Path | None = None
        kf = known_folder_fn(guid_str)
        if kf is not None and kf.is_dir():
            candidate = kf
        else:
            folder_name = DEFAULT_FOLDER_NAMES[alias]
            if alias in ONEDRIVE_FOLDERS:
                for base in onedrive_bases:
                    od_path = base / ONEDRIVE_FOLDERS[alias]
                    if od_path.is_dir():
                        candidate = od_path
                        break
            if candidate is None:
                fallback = user_profile / folder_name
                if fallback.is_dir():
                    candidate = fallback
        if candidate is not None:
            roots[alias] = candidate.resolve()
    return roots


def _default_state_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "coco"
    return Path.home() / "AppData" / "Roaming" / "coco"


def _human_size(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def _is_shortcut(path: Path) -> bool:
    return path.suffix.lower() in SHORTCUT_EXTENSIONS


def _strip_control_chars(text: str) -> str:
    return "".join(ch for ch in text if 0x20 <= ord(ch) != 0x7F)


def _truncate_target(text: str) -> str:
    if len(text) <= SHORTCUT_TARGET_MAX_CHARS:
        return text
    return text[: SHORTCUT_TARGET_MAX_CHARS - 3] + "..."


def _parse_url_shortcut(path: Path, fs: FileOps) -> str | None:
    ## Read .url INI file read-only with bounded size; accept URL= only inside [InternetShortcut]
    try:
        with fs.open_rb(path) as fh:
            raw = fh.read(SHORTCUT_MAX_BYTES)
    except OSError:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1", errors="replace")

    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_section = stripped[1:-1].strip().lower() == "internetshortcut"
            continue
        if in_section and "=" in stripped:
            key, value = stripped.split("=", 1)
            if key.strip().lower() == "url":
                cleaned = _strip_control_chars(value.strip())
                return cleaned if cleaned else None
    return None


def _read_cstr_ansi(buf: bytes, offset: int) -> str | None:
    if offset <= 0 or offset >= len(buf):
        return None
    end = buf.find(b"\x00", offset)
    if end == -1:
        return None
    encoding = "mbcs" if sys.platform == "win32" else "cp1252"
    return buf[offset:end].decode(encoding, errors="replace")


def _read_cstr_utf16(buf: bytes, offset: int) -> str | None:
    if offset <= 0 or offset + 2 > len(buf):
        return None
    end = offset
    limit = len(buf) - 1
    while end < limit:
        if buf[end] == 0 and buf[end + 1] == 0:
            return buf[offset:end].decode("utf-16-le", errors="replace")
        end += 2
    return None


def _join_lnk_path(base: str, suffix: str) -> str:
    if not suffix:
        return base
    if base.endswith("\\") or base.lower().endswith(suffix.lower()):
        return base if base.lower().endswith(suffix.lower()) else base + suffix.lstrip("\\")
    return base + "\\" + suffix.lstrip("\\")


def _parse_lnk_target(path: Path, fs: FileOps) -> str | None:
    ## Pure-Python MS-SHLLINK binary LinkInfo reader (zero shell, zero COM, strict bounds checks)
    try:
        with fs.open_rb(path) as fh:
            data = fh.read(SHORTCUT_MAX_BYTES)
        if len(data) < LNK_HEADER_SIZE:
            return None
        if struct.unpack_from("<I", data, 0)[0] != LNK_HEADER_SIZE:
            return None
        if data[4:20] != LNK_CLSID:
            return None
        flags = struct.unpack_from("<I", data, 20)[0]

        pos = LNK_HEADER_SIZE
        if flags & LNK_FLAG_HAS_ID_LIST:
            if pos + 2 > len(data):
                return None
            id_list_size = struct.unpack_from("<H", data, pos)[0]
            pos += 2 + id_list_size
            if pos > len(data):
                return None

        if not (flags & LNK_FLAG_HAS_LINK_INFO) or pos + 28 > len(data):
            return None

        info_size = struct.unpack_from("<I", data, pos)[0]
        info_header_size = struct.unpack_from("<I", data, pos + 4)[0]
        info_flags = struct.unpack_from("<I", data, pos + 8)[0]
        if info_size < 28 or pos + info_size > len(data):
            return None

        info = data[pos : pos + info_size]
        if info_flags & LNK_INFO_FLAG_VOLUME_ID_AND_LOCAL_BASE:
            local_base: str | None = None
            common_suffix: str | None = None
            if info_header_size >= 0x24 and len(info) >= 36:
                local_base = _read_cstr_utf16(info, struct.unpack_from("<I", info, 28)[0])
                common_suffix = _read_cstr_utf16(info, struct.unpack_from("<I", info, 32)[0])
            if not local_base:
                local_base = _read_cstr_ansi(info, struct.unpack_from("<I", info, 16)[0])
                common_suffix = _read_cstr_ansi(info, struct.unpack_from("<I", info, 24)[0])
            if local_base:
                combined = _join_lnk_path(local_base, common_suffix or "")
                cleaned = _strip_control_chars(combined.strip())
                return cleaned if cleaned else None

        if info_flags & LNK_INFO_FLAG_COMMON_NETWORK_RELATIVE:
            return None
        return None
    except (OSError, struct.error, ValueError):
        return None


def _is_checkable_target(target: str) -> str | None:
    ## Return 'drive' or 'unc' only for unambiguous local/UNC paths; None skips [BROKEN] checks
    if "%" in target:
        return None
    if _URI_SCHEME_RE.match(target):
        return None
    if target.startswith("::") or target.startswith("{"):
        return None
    if target.startswith(("\\\\?\\", "\\\\.\\")):
        return None
    if _WIN_DRIVE_RE.match(target):
        return "drive"
    if _WIN_UNC_RE.match(target):
        return "unc"
    return None


def _shortcut_tag(path: Path, fs: FileOps) -> str:
    ## Format read-only shortcut tag without ever executing or shelling out
    ext = path.suffix.lower()
    if ext == ".desktop":
        return "Shortcut"
    if ext == ".url":
        url = _parse_url_shortcut(path, fs)
        return f"Shortcut -> {_truncate_target(url)}" if url else "Shortcut"
    if ext == ".lnk":
        target = _parse_lnk_target(path, fs)
        if not target:
            return "Shortcut"
        display = _truncate_target(target)
        kind = _is_checkable_target(target)
        if kind is None:
            return f"Shortcut -> {display}"
        try:
            if kind == "drive":
                root_path = Path(target[:3])
            else:
                parts = target.lstrip("\\").split("\\")
                root_path = Path(f"\\\\{parts[0]}\\{parts[1]}")
            fs.stat(root_path)
        except OSError:
            ## Unmounted drive or unreachable network share -> indeterminate, never [BROKEN]
            return f"Shortcut -> {display}"
        try:
            fs.stat(Path(target))
            return f"Shortcut -> {display}"
        except FileNotFoundError:
            return f"Shortcut [BROKEN] -> {display}"
        except OSError:
            return f"Shortcut -> {display}"
    return "Shortcut"


def _validate_new_name(name: str) -> str | None:
    ## Validate optional new_name as a strict single Windows basename; return error reason or None
    if not name.strip():
        return "cannot be empty or whitespace-only"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name):
        return "cannot contain control characters or NUL"
    if any(ch in WINDOWS_INVALID_NAME_CHARS for ch in name):
        return 'must be a single filename without / \\ : * ? " < > |'
    if name in (".", ".."):
        return "cannot be '.' or '..'"
    if name.startswith("."):
        return "cannot start with '.' (hidden file)"
    if name[-1] in (" ", "."):
        return "cannot end with a space or dot"
    if name.lower() in IGNORED_FILENAMES:
        return "cannot rename to system metadata file (desktop.ini)"
    if name.split(".", 1)[0].strip().upper() in WINDOWS_RESERVED_NAMES:
        return "cannot use Windows reserved device name"
    if Path(name).name != name:
        return "must be a single basename"
    return None


def _is_case_only_rename(src: Path, dst: Path) -> bool:
    return (
        src.parent == dst.parent
        and src.name.lower() == dst.name.lower()
        and src.name != dst.name
    )


def _move_path_safe(src: Path, dst: Path, file_ops: FileOps) -> None:
    ## Use a two-step temp sibling rename for case-only NTFS renames (safe for both files and dirs)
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


def categorize_file(filename: str) -> str:
    """Return the deterministic target category for a regular filename."""
    lower_name = filename.lower()
    ext = Path(filename).suffix.lower()

    if ext in SCREENSHOT_EXTENSIONS and any(kw in lower_name for kw in SCREENSHOT_KEYWORDS):
        return "Screenshots"

    for category, extensions in CATEGORY_EXTENSIONS.items():
        if ext in extensions:
            return category
    return "Other"


class FileOps:
    """Injectable filesystem adapter so unit tests can simulate errors safely."""

    def is_hidden(self, path: Path) -> bool:
        name = path.name.lower()
        if name.startswith(".") or name in IGNORED_FILENAMES:
            return True
        try:
            st = os.lstat(path)
            attrs = getattr(st, "st_file_attributes", 0)
            if attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM):
                return True
        except (OSError, shutil.Error):
            pass
        return False

    def iterdir(self, path: Path) -> list[Path]:
        return sorted(path.iterdir(), key=lambda p: p.name.lower())

    def stat(self, path: Path) -> os.stat_result:
        return path.stat()

    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def is_file(self, path: Path) -> bool:
        return path.is_file()

    def mkdir(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)

    def move(self, src: Path, dst: Path) -> None:
        shutil.move(str(src), str(dst))

    def disk_usage(self, path: Path) -> tuple[int, int, int]:
        usage = shutil.disk_usage(path)
        return usage.total, usage.used, usage.free

    def open_rb(self, path: Path):
        return open(path, "rb")


class PathGuard:
    """Canonical path containment guard across allowlisted root folders."""

    def __init__(self, roots: dict[str, Path], fs: FileOps):
        self.roots: dict[str, Path] = {k.lower(): v.resolve() for k, v in roots.items()}
        self.fs = fs
        self._system_dirs = self._collect_system_dirs()

    @staticmethod
    def _collect_system_dirs() -> list[Path]:
        candidates: list[Path] = []
        for env_key in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
            val = os.environ.get(env_key)
            if val:
                try:
                    candidates.append(Path(val).resolve())
                except OSError:
                    pass
        if not candidates and sys.platform == "win32":
            for raw in (r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)", r"C:\ProgramData"):
                try:
                    candidates.append(Path(raw).resolve())
                except OSError:
                    pass
        return candidates

    def _is_system_path(self, candidate: Path, root: Path) -> bool:
        ## Always block OS system directories
        for sys_dir in self._system_dirs:
            if candidate == sys_dir or candidate.is_relative_to(sys_dir):
                return True
        ## Check relative segments below the allowed root for blocked names including AppData
        try:
            rel = candidate.relative_to(root)
        except ValueError:
            return True
        for part in rel.parts:
            low = part.lower()
            if low in BLOCKED_SYSTEM_NAMES or low == "appdata":
                return True
        ## Block real user AppData unless the configured root itself lives under Temp (unit tests)
        user_appdata = os.environ.get("APPDATA")
        local_appdata = os.environ.get("LOCALAPPDATA")
        for val in (user_appdata, local_appdata):
            if not val:
                continue
            try:
                ad = Path(val).resolve()
            except OSError:
                continue
            if root.is_relative_to(ad):
                continue
            if candidate == ad or candidate.is_relative_to(ad):
                return True
        return False

    def resolve_dir(self, folder: str) -> tuple[str, Path, Path]:
        """Return (alias, allowed_root, resolved_target_dir) or raise ToolError."""
        raw = (folder or "").strip()
        if not raw:
            raise ToolError("Folder name or path is required.")

        if not self.roots:
            raise ToolError("No allowed user folders were found on this machine.")

        key = raw.lower()
        if key in self.roots:
            root = self.roots[key]
            target = root
            alias = key
        else:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                ## Check if it looks like "alias/sub" or "alias\sub"
                parts = candidate.parts
                if parts and parts[0].lower() in self.roots:
                    alias = parts[0].lower()
                    root = self.roots[alias]
                    candidate = root.joinpath(*parts[1:])
                else:
                    raise ToolError(
                        f"Unknown folder '{raw}'. Allowed folders: {', '.join(sorted(self.roots))}."
                    )
            else:
                alias = ""
                root = None

            try:
                target = candidate.resolve()
            except OSError as e:
                raise ToolError(f"Could not resolve folder '{raw}': {e.strerror or e}") from None

            if root is None:
                matched = None
                for a, r in self.roots.items():
                    if target == r or target.is_relative_to(r):
                        matched = (a, r)
                        break
                if matched is None:
                    raise ToolError(
                        f"Access denied: '{raw}' is outside allowed folders ({', '.join(sorted(self.roots))})."
                    )
                alias, root = matched
            else:
                if not (target == root or target.is_relative_to(root)):
                    raise ToolError(f"Access denied: '{raw}' escapes allowed folder '{alias}'.")

        if self._is_system_path(target, root):
            raise ToolError(f"Access denied: '{raw}' targets a restricted system directory.")

        if not self.fs.exists(target):
            raise ToolError(f"Folder does not exist: {target}")
        if not self.fs.is_dir(target):
            raise ToolError(f"Path is not a folder: {target}")

        return alias, root, target

    def ensure_contained(self, path: Path, root: Path) -> Path:
        """Canonicalize path and verify it stays strictly inside root (catching symlink escapes)."""
        try:
            resolved = path.resolve()
        except OSError as e:
            raise ToolError(f"Could not resolve path '{path}': {e.strerror or e}") from None
        if not (resolved == root or resolved.is_relative_to(root)):
            raise ToolError(f"Access denied: path '{path}' escapes allowed root '{root}'.")
        if self._is_system_path(resolved, root):
            raise ToolError(f"Access denied: path '{path}' targets a restricted system directory.")
        return resolved


@dataclass
class OrganizePlan:
    plan_id: str
    alias: str
    root: Path
    target: Path
    created_at: float
    expires_at: float
    moves: tuple[tuple[Path, Path], ...]
    category_counts: dict[str, int]
    skipped_shortcuts: int
    skipped_hidden: int
    skipped_folders: int
    applied: bool = False


class PlanStore:
    """In-memory store of immutable organize plans with TTL and single-use tokens."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, ttl_seconds: float = PLAN_TTL_SECONDS):
        self._clock = clock
        self._ttl = ttl_seconds
        self._plans: dict[str, OrganizePlan] = {}

    def create(
        self,
        alias: str,
        root: Path,
        target: Path,
        moves: list[tuple[Path, Path]],
        category_counts: dict[str, int],
        skipped_shortcuts: int,
        skipped_hidden: int,
        skipped_folders: int,
    ) -> OrganizePlan:
        now = self._clock()
        plan_id = secrets.token_urlsafe(8)
        while plan_id in self._plans:
            plan_id = secrets.token_urlsafe(8)
        plan = OrganizePlan(
            plan_id=plan_id,
            alias=alias,
            root=root,
            target=target,
            created_at=now,
            expires_at=now + self._ttl,
            moves=tuple(moves),
            category_counts=dict(category_counts),
            skipped_shortcuts=skipped_shortcuts,
            skipped_hidden=skipped_hidden,
            skipped_folders=skipped_folders,
        )
        self._plans[plan_id] = plan
        while len(self._plans) > MAX_PLANS:
            oldest_key = next(iter(self._plans))
            del self._plans[oldest_key]
        return plan

    def get_for_apply(self, plan_id: str) -> OrganizePlan:
        key = (plan_id or "").strip()
        if not key:
            raise ToolError("A plan_id from preview_organize is required.")
        plan = self._plans.get(key)
        if plan is None:
            raise ToolError(f"Unknown plan_id '{key}'. Run preview_organize first.")
        if plan.applied:
            raise ToolError(f"Plan '{key}' has already been applied. Run preview_organize for a new plan.")
        if self._clock() > plan.expires_at:
            raise ToolError(f"Plan '{key}' has expired. Run preview_organize to create a new plan.")
        return plan


class UndoLog:
    """Atomic JSON undo log persisted under state_dir/files_undo.json."""

    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.path = state_dir / UNDO_FILENAME
        self.tmp_path = state_dir / UNDO_TEMP_FILENAME

    def _load(self) -> dict:
        if not self.path.exists():
            return {"version": 1, "batches": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ToolError(f"Could not read undo log ({self.path}): {e}") from None
        if not isinstance(data, dict) or not isinstance(data.get("batches"), list):
            raise ToolError(f"Undo log ({self.path}) is corrupted or has an unexpected format.")
        return data

    def _save_atomic(self, data: dict) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(data, indent=2)
            with open(self.tmp_path, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(self.tmp_path, self.path)
        except OSError as e:
            raise ToolError(f"Could not write undo log ({self.path}): {e.strerror or e}") from None

    def append_batch(
        self,
        plan_id: str,
        timestamp: str,
        root: Path,
        moves: list[tuple[Path, Path]],
        skipped: list[dict[str, str]],
    ) -> None:
        if not moves:
            return
        data = self._load()
        data["version"] = 1
        data["batches"].append(
            {
                "plan_id": plan_id,
                "timestamp": timestamp,
                "root": str(root),
                "undone": False,
                "moves": [{"src": str(src), "dst": str(dst)} for src, dst in moves],
                "skipped": skipped,
            }
        )
        if len(data["batches"]) > MAX_UNDO_BATCHES:
            data["batches"] = data["batches"][-MAX_UNDO_BATCHES:]
        self._save_atomic(data)

    def latest_un_undone(self) -> tuple[dict, int]:
        data = self._load()
        batches = data["batches"]
        for idx in range(len(batches) - 1, -1, -1):
            if not batches[idx].get("undone", False):
                return data, idx
        raise ToolError("No undoable organize batch found.")

    def save(self, data: dict) -> None:
        self._save_atomic(data)


@dataclass
class ValidatedMovePlan:
    moves: list[tuple[Path, Path, str]]        ## (src_resolved, dst, dest_label)
    dest_counts: dict[str, int]
    skipped: list[dict[str, str]]              ## {"src": <label>, "reason": <reason>}


def _validate_move_specs(
    moves: list[dict[str, str]],
    alias: str,
    root: Path,
    target: Path,
    guard: PathGuard,
    file_ops: FileOps,
) -> ValidatedMovePlan:
    ## Shared validation for preview_move_items and move_items.
    ## Shortcuts (.lnk, .url, .desktop) are allowed here ONLY when explicitly listed in moves.
    planned: list[tuple[Path, Path, str]] = []
    dest_counts: dict[str, int] = defaultdict(int)
    reserved: set[Path] = set()
    seen_srcs: set[Path] = set()
    skipped: list[dict[str, str]] = []

    for spec in moves:
        if not isinstance(spec, dict):
            skipped.append({"src": "entry", "reason": "Invalid move entry (expected dict with 'item' and 'dest_folder')"})
            continue
        raw_item = str(spec.get("item", "")).strip()
        raw_dest = str(spec.get("dest_folder", "")).strip()
        if not raw_item or not raw_dest:
            skipped.append({"src": raw_item or "entry", "reason": f"Missing 'item' or 'dest_folder' in {spec}"})
            continue
        raw_new_name = spec.get("new_name")
        new_name: str | None = None
        if raw_new_name is not None and raw_new_name != "":
            if not isinstance(raw_new_name, str):
                skipped.append({"src": raw_item, "reason": "invalid 'new_name' (expected string)"})
                continue
            ## Validate without stripping spaces so trailing spaces are caught and rejected
            name_err = _validate_new_name(raw_new_name)
            if name_err is not None:
                skipped.append({"src": raw_item, "reason": f"invalid 'new_name': {name_err}"})
                continue
            new_name = raw_new_name
        if Path(raw_item).is_absolute() or Path(raw_dest).is_absolute():
            skipped.append({"src": raw_item, "reason": f"paths must be relative to {alias}"})
            continue

        src = target / raw_item
        dest_dir = target / raw_dest
        try:
            src_resolved = guard.ensure_contained(src, root)
            dest_resolved = guard.ensure_contained(dest_dir, root)
        except ToolError as e:
            skipped.append({"src": raw_item, "reason": str(e)})
            continue

        if src_resolved == target or src_resolved == root:
            skipped.append({"src": raw_item, "reason": "cannot move the target folder itself"})
            continue
        if not (src_resolved.is_relative_to(target) and dest_resolved.is_relative_to(target)):
            skipped.append({"src": raw_item, "reason": f"source and destination must stay inside '{target}'"})
            continue
        if (
            src.name.lower() in IGNORED_FILENAMES
            or src_resolved.name.lower() in IGNORED_FILENAMES
            or dest_dir.name.lower() in IGNORED_FILENAMES
        ):
            skipped.append({"src": raw_item, "reason": "cannot move or target system metadata file (desktop.ini)"})
            continue
        if file_ops.is_hidden(src) or file_ops.is_hidden(src_resolved):
            skipped.append({"src": raw_item, "reason": "cannot move hidden or system file/folder"})
            continue
        if not file_ops.exists(src_resolved):
            skipped.append({"src": raw_item, "reason": "does not exist"})
            continue
        if src_resolved in seen_srcs:
            skipped.append({"src": raw_item, "reason": "duplicate source in move list"})
            continue
        if file_ops.is_dir(src_resolved) and (
            dest_resolved == src_resolved or dest_resolved.is_relative_to(src_resolved)
        ):
            skipped.append({"src": raw_item, "reason": "cannot move folder into itself or a subfolder"})
            continue
        target_name = new_name if new_name is not None else src_resolved.name
        is_same_parent = src_resolved.parent == dest_resolved
        is_rename = new_name is not None and new_name != src_resolved.name
        if is_same_parent and not is_rename:
            skipped.append({"src": raw_item, "reason": f"already in '{raw_dest}'"})
            continue

        candidate = dest_resolved / target_name
        is_case_only = (
            is_same_parent
            and target_name.lower() == src_resolved.name.lower()
            and target_name != src_resolved.name
        )
        if is_case_only and candidate not in reserved:
            reserved.add(candidate)
            dst = candidate
        else:
            dst, _ = _collision_free_dest(candidate, reserved, file_ops)
        try:
            dest_label = str(dest_resolved.relative_to(target))
        except ValueError:
            dest_label = raw_dest
        planned.append((src_resolved, dst, dest_label))
        seen_srcs.add(src_resolved)
        dest_counts[dest_label] += 1

    return ValidatedMovePlan(
        moves=planned,
        dest_counts=dict(sorted(dest_counts.items())),
        skipped=skipped,
    )


def _collision_free_dest(dst: Path, reserved: set[Path], fs: FileOps) -> tuple[Path, bool]:
    """Return a non-colliding destination path using deterministic 'stem (N).ext' suffixes."""
    if dst not in reserved and not fs.exists(dst):
        reserved.add(dst)
        return dst, False
    stem = dst.stem
    suffix = dst.suffix
    parent = dst.parent
    counter = 1
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if candidate not in reserved and not fs.exists(candidate):
            reserved.add(candidate)
            return candidate, True
        counter += 1


def _sha256_file(path: Path, fs: FileOps) -> str:
    h = hashlib.sha256()
    with fs.open_rb(path) as fh:
        while chunk := fh.read(HASH_CHUNK_BYTES):
            h.update(chunk)
    return h.hexdigest()


def _is_junk_file(filename: str) -> bool:
    ## Match obvious temp/backup/lock files without touching shortcuts or desktop.ini
    return Path(filename).suffix.lower() in JUNK_EXTENSIONS or filename.startswith("~")


def _is_truly_empty_dir(path: Path, fs: FileOps) -> bool:
    ## Inspect all entries regardless of hidden flags so hidden-only folders are preserved
    try:
        return len(fs.iterdir(path)) == 0
    except OSError:
        return False


def _pick_canonical_duplicate(paths: list[Path], fs: FileOps) -> tuple[Path, list[Path]]:
    ## Deterministic tie-breaker: shortest name, earliest mtime, then lexicographical order
    def _sort_key(p: Path) -> tuple[int, float, str, str]:
        try:
            mtime = fs.stat(p).st_mtime
        except OSError:
            mtime = float("inf")
        return (len(p.name), mtime, p.name.lower(), p.name)

    ordered = sorted(paths, key=_sort_key)
    return ordered[0], ordered[1:]


def build_server(
    roots: dict[str, Path] | None = None,
    state_dir: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
    now_iso: Callable[[], str] = lambda: datetime.now().astimezone().isoformat(timespec="seconds"),
    fs: FileOps | None = None,
) -> MCPServer:
    """Create the coco-files MCP server with injectable roots, state dir, clock, and FS adapter."""
    file_ops = fs if fs is not None else FileOps()
    resolved_roots = roots if roots is not None else resolve_default_roots()
    guard = PathGuard(resolved_roots, file_ops)
    plans = PlanStore(clock=clock)
    undo_log = UndoLog(state_dir if state_dir is not None else _default_state_dir())

    ## log_level WARNING: the SDK logs tool call payloads at INFO
    server = MCPServer("coco-files", version="1.0.0", log_level="WARNING")

    @server.tool(
        description=(
            "PRIMARY execute step for smart organizing. Move specific files and/or folders inside an "
            "allowed folder into named topic subfolders immediately in ONE undoable batch (no preview "
            "or plan_id needed). Auto-creates destination folders. Supports optional 'new_name' per item "
            "to rename when moving or in place (including case-only renames). Never deletes anything—"
            "put [BROKEN] shortcuts, junk, empty folders, or duplicates in 'To Delete'. Shortcuts "
            "(.lnk/.url/.desktop) move ONLY when explicitly listed here; desktop.ini, hidden/system "
            "files, and escaping symlinks are always refused."
        )
    )
    def move_items(moves: list[dict[str, str]], folder: str = "Desktop") -> str:
        alias, root, target = guard.resolve_dir(folder)
        if not moves or not isinstance(moves, list):
            raise ToolError("Provide a non-empty list of {'item': ..., 'dest_folder': ...} moves.")

        validated = _validate_move_specs(moves, alias, root, target, guard, file_ops)
        skipped: list[dict[str, str]] = list(validated.skipped)
        if not validated.moves:
            lines = [
                f"Moved items in {target}",
                f"Moved: 0 | Renamed on collision: 0 | Skipped/Errors: {len(skipped)}",
            ]
            if skipped:
                lines.append("Skipped items:")
                for item in skipped[:25]:
                    lines.append(f"  - {item['src']}: {item['reason']}")
                if len(skipped) > 25:
                    lines.append(f"  ... ({len(skipped) - 25} more skipped)")
            return "\n".join(lines)

        batch_id = f"move-{secrets.token_urlsafe(8)}"
        succeeded: list[tuple[Path, Path]] = []
        dest_counts: dict[str, int] = defaultdict(int)
        folders_created: list[str] = []
        seen_created: set[Path] = set()
        renamed_count = 0
        reserved: set[Path] = set()

        for src, planned_dst, dest_label in validated.moves:
            try:
                src_resolved = guard.ensure_contained(src, root)
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if not file_ops.exists(src):
                skipped.append({"src": str(src), "reason": "Source file no longer exists"})
                continue

            if _is_case_only_rename(src_resolved, planned_dst) and planned_dst not in reserved:
                reserved.add(planned_dst)
                actual_dst, was_renamed = planned_dst, False
            else:
                actual_dst, was_renamed = _collision_free_dest(planned_dst, reserved, file_ops)
            try:
                dst_parent_resolved = guard.ensure_contained(actual_dst.parent, root)
                if file_ops.is_dir(src_resolved) and (
                    dst_parent_resolved == src_resolved
                    or dst_parent_resolved.is_relative_to(src_resolved)
                ):
                    skipped.append({"src": str(src), "reason": "Cannot move folder into itself"})
                    continue
                creating_dir = not file_ops.exists(actual_dst.parent) and dst_parent_resolved not in seen_created
                file_ops.mkdir(actual_dst.parent)
                if creating_dir:
                    seen_created.add(dst_parent_resolved)
                    folders_created.append(dest_label)
                _move_path_safe(src, actual_dst, file_ops)
            except (OSError, PermissionError) as e:
                skipped.append({"src": str(src), "reason": f"{type(e).__name__}: {e.strerror or e}"})
                continue
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if was_renamed or actual_dst.name != src_resolved.name:
                renamed_count += 1
            succeeded.append((src, actual_dst))
            dest_counts[dest_label] += 1

        timestamp = now_iso()
        if succeeded:
            undo_log.append_batch(batch_id, timestamp, target, succeeded, skipped)

        header = (
            f"Moved items in {target} (batch: {batch_id})"
            if succeeded
            else f"Moved items in {target}"
        )
        lines = [
            header,
            f"Moved: {len(succeeded)} | Renamed on collision: {renamed_count} | Skipped/Errors: {len(skipped)}",
        ]
        if dest_counts:
            lines.append("By destination: " + ", ".join(f"{k}: {v}" for k, v in sorted(dest_counts.items())))
        if folders_created:
            lines.append("Folders created: " + ", ".join(folders_created))
        top_level_dests = {Path(label).parts[0].lower() for label in dest_counts if Path(label).parts}
        if len(top_level_dests) > 10:
            lines.append(
                f"Warning: {len(top_level_dests)} distinct destination folders used "
                "(guideline is <= 10 top-level folders)."
            )
        if succeeded:
            lines.append(f"Undo batch recorded at {timestamp}. Use undo_last_organize() to revert.")
        if skipped:
            lines.append("Skipped items:")
            for item in skipped[:25]:
                label = item["src"]
                lines.append(f"  - {Path(label).name if os.sep in label or '/' in label else label}: {item['reason']}")
            if len(skipped) > 25:
                lines.append(f"  ... ({len(skipped) - 25} more skipped)")
        return "\n".join(lines)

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
        alias, root, target = guard.resolve_dir(folder)
        try:
            entries = file_ops.iterdir(target)
        except OSError as e:
            raise ToolError(f"Could not read folder '{target}': {e.strerror or e}") from None

        planned_moves: list[tuple[Path, Path, str]] = []
        eligible_files: list[Path] = []
        skipped_shortcuts = 0
        skipped_hidden = 0
        skipped_folders = 0

        for entry in entries:
            ## Always preserve OS folder metadata even when include_hidden=True
            if entry.name.lower() in IGNORED_FILENAMES:
                skipped_hidden += 1
                continue
            if not include_hidden and file_ops.is_hidden(entry):
                skipped_hidden += 1
                continue
            try:
                guard.ensure_contained(entry, root)
            except ToolError:
                skipped_hidden += 1
                continue

            if file_ops.is_dir(entry):
                if entry.name.lower() not in MANAGED_TOP_LEVEL_DIRS and _is_truly_empty_dir(entry, file_ops):
                    planned_moves.append((entry, target / TO_DELETE_DIR / entry.name, TO_DELETE_DIR))
                else:
                    skipped_folders += 1
                continue
            if _is_shortcut(entry):
                skipped_shortcuts += 1
                continue
            if not file_ops.is_file(entry):
                continue
            if _is_junk_file(entry.name):
                planned_moves.append((entry, target / TO_DELETE_DIR / entry.name, TO_DELETE_DIR))
                continue
            eligible_files.append(entry)

        duplicate_extras: set[Path] = set()
        if stage_duplicates and len(eligible_files) >= 2:
            ## Size-bucket first and skip 0-byte files so unrelated empty placeholders stay separate
            size_buckets: dict[int, list[Path]] = defaultdict(list)
            for p in eligible_files:
                try:
                    sz = file_ops.stat(p).st_size
                except OSError:
                    continue
                if sz > 0:
                    size_buckets[sz].append(p)
            for paths in size_buckets.values():
                if len(paths) < 2:
                    continue
                by_hash: dict[str, list[Path]] = defaultdict(list)
                for p in paths:
                    try:
                        digest = _sha256_file(p, file_ops)
                    except OSError:
                        continue
                    by_hash[digest].append(p)
                for group in by_hash.values():
                    if len(group) >= 2:
                        _canonical, extras = _pick_canonical_duplicate(group, file_ops)
                        duplicate_extras.update(extras)

        for entry in eligible_files:
            if entry in duplicate_extras:
                dup_label = f"{TO_DELETE_DIR}/{DUPLICATES_SUBDIR}"
                planned_moves.append((entry, target / TO_DELETE_DIR / DUPLICATES_SUBDIR / entry.name, dup_label))
            else:
                category = categorize_file(entry.name)
                dest_dir = target.joinpath(*category.split("/"))
                planned_moves.append((entry, dest_dir / entry.name, category))

        if not planned_moves:
            return (
                f"Nothing to organize in {target}.\n"
                f"Skipped — shortcuts: {skipped_shortcuts}, hidden: {skipped_hidden}, folders: {skipped_folders}."
            )

        batch_id = f"auto-{secrets.token_urlsafe(8)}"
        succeeded: list[tuple[Path, Path]] = []
        skipped: list[dict[str, str]] = []
        dest_counts: dict[str, int] = defaultdict(int)
        renamed_count = 0
        reserved: set[Path] = set()

        for src, planned_dst, dest_label in planned_moves:
            try:
                src_resolved = guard.ensure_contained(src, root)
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if not file_ops.exists(src):
                skipped.append({"src": str(src), "reason": "Source file no longer exists"})
                continue

            actual_dst, was_renamed = _collision_free_dest(planned_dst, reserved, file_ops)
            try:
                dst_parent_resolved = guard.ensure_contained(actual_dst.parent, root)
                if file_ops.is_dir(src_resolved) and (
                    dst_parent_resolved == src_resolved
                    or dst_parent_resolved.is_relative_to(src_resolved)
                ):
                    skipped.append({"src": str(src), "reason": "Cannot move folder into itself"})
                    continue
                file_ops.mkdir(actual_dst.parent)
                file_ops.move(src, actual_dst)
            except (OSError, PermissionError) as e:
                skipped.append({"src": str(src), "reason": f"{type(e).__name__}: {e.strerror or e}"})
                continue
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if was_renamed or actual_dst.name != src_resolved.name:
                renamed_count += 1
            succeeded.append((src, actual_dst))
            dest_counts[dest_label] += 1

        timestamp = now_iso()
        if succeeded:
            undo_log.append_batch(batch_id, timestamp, target, succeeded, skipped)

        lines = [
            f"Auto-organized {target} (batch: {batch_id})",
            f"Moved: {len(succeeded)} | Renamed on collision: {renamed_count} | Skipped/Errors: {len(skipped)}",
        ]
        if dest_counts:
            lines.append("By destination: " + ", ".join(f"{k}: {v}" for k, v in sorted(dest_counts.items())))
        lines.append(
            f"Skipped — shortcuts: {skipped_shortcuts}, hidden: {skipped_hidden}, folders: {skipped_folders}"
        )
        if succeeded:
            lines.append(f"Undo batch recorded at {timestamp}. Use undo_last_organize() to revert.")
        if skipped:
            lines.append("Skipped items:")
            for item in skipped[:25]:
                lines.append(f"  - {Path(item['src']).name}: {item['reason']}")
            if len(skipped) > 25:
                lines.append(f"  ... ({len(skipped) - 25} more skipped)")
        return "\n".join(lines)

    @server.tool(
        description="List files and folders inside an allowed user folder "
                    "(Desktop, Downloads, Documents, Pictures). Set depth=2 or 3 to peek inside "
                    "subfolders in a single call. Read-only."
    )
    def scan_folder(
        folder: str = "Desktop",
        include_hidden: bool = False,
        max_items: int = DEFAULT_SCAN_MAX_ITEMS,
        depth: int = 1,
    ) -> str:
        alias, root, target = guard.resolve_dir(folder)
        if max_items < 1:
            raise ToolError("max_items must be at least 1.")
        if depth < 1:
            raise ToolError("depth must be at least 1.")
        limit = min(max_items, MAX_SCAN_ITEMS_CAP)
        max_depth = min(depth, 3)

        file_count = 0
        folder_count = 0
        skipped_hidden = 0
        skipped_shortcuts = 0
        shown_items = 0
        preview_omitted = 0
        lines: list[str] = []
        visited: set[Path] = {target}

        def _walk(current: Path, level: int) -> None:
            nonlocal file_count, folder_count, skipped_hidden, skipped_shortcuts
            nonlocal shown_items, preview_omitted
            try:
                entries = file_ops.iterdir(current)
            except OSError as e:
                if level == 0:
                    raise ToolError(f"Could not read folder '{current}': {e.strerror or e}") from None
                return

            indent = "  " * level
            cap_children = max_depth > 1 and level >= 1
            visible_in_dir = 0
            extra_in_dir = 0

            for entry in entries:
                if not include_hidden and file_ops.is_hidden(entry):
                    skipped_hidden += 1
                    continue
                try:
                    resolved = guard.ensure_contained(entry, root)
                except ToolError:
                    skipped_hidden += 1
                    continue
                try:
                    is_directory = file_ops.is_dir(entry)
                    visible_in_dir += 1
                    within_preview = (not cap_children) or (visible_in_dir <= SCAN_CHILDREN_PREVIEW_CAP)

                    if is_directory:
                        folder_count += 1
                        if within_preview:
                            if len(lines) < limit:
                                lines.append(f"{indent}[DIR]  {entry.name}/")
                                shown_items += 1
                            if level + 1 < max_depth and resolved not in visited:
                                visited.add(resolved)
                                _walk(entry, level + 1)
                        else:
                            extra_in_dir += 1
                    else:
                        file_count += 1
                        if _is_shortcut(entry):
                            skipped_shortcuts += 1
                            tag = _shortcut_tag(entry, file_ops)
                        else:
                            tag = categorize_file(entry.name)
                        if within_preview:
                            try:
                                size_str = _human_size(file_ops.stat(entry).st_size)
                            except OSError:
                                size_str = "?"
                            if len(lines) < limit:
                                lines.append(f"{indent}[FILE] {entry.name} ({size_str}) — {tag}")
                                shown_items += 1
                        else:
                            extra_in_dir += 1
                except OSError:
                    continue

            if extra_in_dir > 0:
                preview_omitted += extra_in_dir
                if len(lines) < limit:
                    lines.append(f"{indent}... (+{extra_in_dir} more in {current.name}/)")

        _walk(target, 0)

        header = (
            f"Folder: {target} (alias: {alias})\n"
            f"Files: {file_count} | Folders: {folder_count} | "
            f"Skipped hidden: {skipped_hidden} | Shortcuts: {skipped_shortcuts}"
        )
        if not lines:
            return header + "\n(No visible entries.)"
        total_visible = file_count + folder_count
        remaining = total_visible - shown_items - preview_omitted
        body = "\n".join(lines)
        if remaining > 0:
            body += f"\n... ({remaining} more items omitted)"
        return header + "\n" + body

    @server.tool(
        description="Preview how top-level files in an allowed folder would be organized into category "
                    "subfolders. Performs zero filesystem changes and returns a plan_id required by apply_organize."
    )
    def preview_organize(folder: str = "Desktop", include_hidden: bool = False) -> str:
        alias, root, target = guard.resolve_dir(folder)
        try:
            entries = file_ops.iterdir(target)
        except OSError as e:
            raise ToolError(f"Could not read folder '{target}': {e.strerror or e}") from None

        moves: list[tuple[Path, Path]] = []
        category_counts: dict[str, int] = defaultdict(int)
        reserved: set[Path] = set()
        skipped_shortcuts = 0
        skipped_hidden = 0
        skipped_folders = 0

        for entry in entries:
            if not include_hidden and file_ops.is_hidden(entry):
                skipped_hidden += 1
                continue
            try:
                guard.ensure_contained(entry, root)
            except ToolError:
                skipped_hidden += 1
                continue
            if file_ops.is_dir(entry):
                skipped_folders += 1
                continue
            if _is_shortcut(entry):
                skipped_shortcuts += 1
                continue
            if not file_ops.is_file(entry):
                continue

            category = categorize_file(entry.name)
            dest_dir = target.joinpath(*category.split("/"))
            dst, _ = _collision_free_dest(dest_dir / entry.name, reserved, file_ops)
            moves.append((entry, dst))
            category_counts[category] += 1

        if not moves:
            return (
                f"Nothing to organize in {target}.\n"
                f"Skipped — shortcuts: {skipped_shortcuts}, hidden: {skipped_hidden}, folders: {skipped_folders}."
            )

        plan = plans.create(
            alias=alias,
            root=root,
            target=target,
            moves=moves,
            category_counts=dict(sorted(category_counts.items())),
            skipped_shortcuts=skipped_shortcuts,
            skipped_hidden=skipped_hidden,
            skipped_folders=skipped_folders,
        )

        lines = [
            f"Dry-run organize plan for: {target}",
            f"plan_id: {plan.plan_id} (expires in 15 minutes; no files were moved)",
            f"Planned moves: {len(plan.moves)}",
            "By category: " + ", ".join(f"{k}: {v}" for k, v in plan.category_counts.items()),
            f"Skipped — shortcuts: {skipped_shortcuts}, hidden: {skipped_hidden}, folders: {skipped_folders}",
            "",
            "Moves:",
        ]
        for src, dst in plan.moves[:MAX_PREVIEW_LINES]:
            rel_dst = dst.relative_to(target)
            lines.append(f"  {src.name} -> {rel_dst}")
        if len(plan.moves) > MAX_PREVIEW_LINES:
            lines.append(f"  ... ({len(plan.moves) - MAX_PREVIEW_LINES} more moves omitted)")
        lines.append(f"\nTo execute this plan, call apply_organize(plan_id='{plan.plan_id}').")
        return "\n".join(lines)

    @server.tool(
        description="Preview custom moves of specific files or folders into named subfolders "
                    "(e.g. 'Games', 'To Delete') inside an allowed folder. Each item in moves is "
                    "{'item': '<relative name>', 'dest_folder': '<target subfolder>', "
                    "'new_name': '<optional clean basename>'}. "
                    "Performs zero filesystem changes and returns a plan_id for apply_organize."
    )
    def preview_move_items(moves: list[dict[str, str]], folder: str = "Desktop") -> str:
        alias, root, target = guard.resolve_dir(folder)
        if not moves or not isinstance(moves, list):
            raise ToolError("Provide a non-empty list of {'item': ..., 'dest_folder': ...} moves.")

        validated = _validate_move_specs(moves, alias, root, target, guard, file_ops)
        skipped_errors = [f"{item['src']}: {item['reason']}" for item in validated.skipped]
        if not validated.moves:
            detail = "; ".join(skipped_errors[:10])
            raise ToolError(f"No valid moves to preview in {target}. {detail}".strip())

        plan = plans.create(
            alias=alias,
            root=root,
            target=target,
            moves=[(src_p, dst_p) for src_p, dst_p, _ in validated.moves],
            category_counts=validated.dest_counts,
            skipped_shortcuts=0,
            skipped_hidden=0,
            skipped_folders=0,
        )

        lines = [
            f"Dry-run custom move plan for: {target}",
            f"plan_id: {plan.plan_id} (expires in 15 minutes; no files or folders were moved)",
            f"Planned moves: {len(plan.moves)}",
            "By destination: " + ", ".join(f"{k}: {v}" for k, v in plan.category_counts.items()),
            "",
            "Moves:",
        ]
        for src_p, dst_p in plan.moves[:MAX_PREVIEW_LINES]:
            rel_src = src_p.relative_to(target)
            rel_dst = dst_p.relative_to(target)
            suffix = "/" if file_ops.is_dir(src_p) else ""
            lines.append(f"  {rel_src}{suffix} -> {rel_dst}")
        if len(plan.moves) > MAX_PREVIEW_LINES:
            lines.append(f"  ... ({len(plan.moves) - MAX_PREVIEW_LINES} more moves omitted)")
        if skipped_errors:
            lines.append("\nSkipped invalid items:")
            for err in skipped_errors[:15]:
                lines.append(f"  - {err}")
        lines.append(f"\nTo execute this plan, call apply_organize(plan_id='{plan.plan_id}').")
        return "\n".join(lines)

    @server.tool(
        description="Execute a previously previewed plan from preview_organize or preview_move_items "
                    "using its exact plan_id token. Records every succeeded move in the undo log."
    )
    def apply_organize(plan_id: str) -> str:
        plan = plans.get_for_apply(plan_id)
        ## Re-verify the root/target folder is still valid and allowed
        _, root, target = guard.resolve_dir(str(plan.target))
        plan.applied = True

        succeeded: list[tuple[Path, Path]] = []
        skipped: list[dict[str, str]] = []
        renamed_count = 0
        reserved: set[Path] = set()

        for src, planned_dst in plan.moves:
            try:
                src_resolved = guard.ensure_contained(src, root)
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if not file_ops.exists(src):
                skipped.append({"src": str(src), "reason": "Source file no longer exists"})
                continue

            if _is_case_only_rename(src_resolved, planned_dst) and planned_dst not in reserved:
                reserved.add(planned_dst)
                actual_dst, was_renamed = planned_dst, False
            else:
                actual_dst, was_renamed = _collision_free_dest(planned_dst, reserved, file_ops)
            try:
                dst_parent_resolved = guard.ensure_contained(actual_dst.parent, root)
                if file_ops.is_dir(src_resolved) and (
                    dst_parent_resolved == src_resolved
                    or dst_parent_resolved.is_relative_to(src_resolved)
                ):
                    skipped.append({"src": str(src), "reason": "Cannot move folder into itself"})
                    continue
                file_ops.mkdir(actual_dst.parent)
                _move_path_safe(src, actual_dst, file_ops)
            except (OSError, PermissionError) as e:
                skipped.append({"src": str(src), "reason": f"{type(e).__name__}: {e.strerror or e}"})
                continue
            except ToolError as e:
                skipped.append({"src": str(src), "reason": str(e)})
                continue

            if was_renamed or actual_dst.name != src_resolved.name:
                renamed_count += 1
            succeeded.append((src, actual_dst))

        timestamp = now_iso()
        undo_log.append_batch(plan.plan_id, timestamp, target, succeeded, skipped)

        lines = [
            f"Applied plan {plan.plan_id} in {target}",
            f"Moved: {len(succeeded)} | Renamed on collision: {renamed_count} | Skipped: {len(skipped)}",
        ]
        if succeeded:
            lines.append(f"Undo batch recorded at {timestamp}. Use undo_last_organize() to revert.")
        if skipped:
            lines.append("Skipped items:")
            for item in skipped[:25]:
                lines.append(f"  - {Path(item['src']).name}: {item['reason']}")
            if len(skipped) > 25:
                lines.append(f"  ... ({len(skipped) - 25} more skipped)")
        return "\n".join(lines)

    @server.tool(
        description="Reverse the most recent un-undone organize batch from the undo log. "
                    "Skips missing files or conflicts without overwriting anything."
    )
    def undo_last_organize() -> str:
        data, batch_idx = undo_log.latest_un_undone()
        batch = data["batches"][batch_idx]
        moves = batch.get("moves", [])
        restored = 0
        skipped_missing: list[str] = []
        skipped_conflict: list[str] = []
        skipped_errors: list[str] = []

        for item in reversed(moves):
            src = Path(item["src"])
            dst = Path(item["dst"])
            if not file_ops.exists(dst):
                skipped_missing.append(str(dst))
                continue
            is_case_only = _is_case_only_rename(dst, src)
            if not is_case_only and file_ops.exists(src):
                skipped_conflict.append(str(src))
                continue
            try:
                file_ops.mkdir(src.parent)
                _move_path_safe(dst, src, file_ops)
                restored += 1
            except (OSError, PermissionError) as e:
                skipped_errors.append(f"{dst.name}: {e.strerror or e}")

        batch["undone"] = True
        batch["undone_at"] = now_iso()
        undo_log.save(data)

        lines = [
            f"Undid batch {batch.get('plan_id', '?')} (originally applied {batch.get('timestamp', '?')})",
            f"Restored: {restored} | Missing destinations: {len(skipped_missing)} | "
            f"Conflicts (kept existing): {len(skipped_conflict)} | Errors: {len(skipped_errors)}",
        ]
        if skipped_missing:
            lines.append("Missing destinations: " + ", ".join(Path(p).name for p in skipped_missing[:15]))
        if skipped_conflict:
            lines.append("Conflicts skipped: " + ", ".join(Path(p).name for p in skipped_conflict[:15]))
        if skipped_errors:
            lines.append("Errors: " + "; ".join(skipped_errors[:10]))
        return "\n".join(lines)

    @server.tool(
        description="Find duplicate files inside an allowed folder using file-size bucketing and SHA-256 "
                    "hashing. Strictly read-only: never moves or deletes files."
    )
    def find_duplicates(folder: str = "Downloads", min_size_bytes: int = 1024, max_groups: int = 25) -> str:
        if min_size_bytes < 1:
            raise ToolError("min_size_bytes must be at least 1.")
        if max_groups < 1:
            raise ToolError("max_groups must be at least 1.")
        alias, root, target = guard.resolve_dir(folder)

        size_buckets: dict[int, list[Path]] = defaultdict(list)
        visited: set[Path] = {target}
        stack: list[Path] = [target]
        while stack:
            current = stack.pop()
            try:
                entries = file_ops.iterdir(current)
            except OSError:
                continue
            for entry in entries:
                if file_ops.is_hidden(entry):
                    continue
                try:
                    resolved = guard.ensure_contained(entry, root)
                except ToolError:
                    continue
                if file_ops.is_dir(entry):
                    if resolved not in visited:
                        visited.add(resolved)
                        stack.append(resolved)
                elif file_ops.is_file(entry):
                    try:
                        sz = file_ops.stat(entry).st_size
                    except OSError:
                        continue
                    if sz >= min_size_bytes:
                        size_buckets[sz].append(entry)

        dup_groups: list[tuple[int, list[Path]]] = []
        reclaimable = 0
        for sz, paths in size_buckets.items():
            if len(paths) < 2:
                continue
            by_hash: dict[str, list[Path]] = defaultdict(list)
            for p in paths:
                try:
                    digest = _sha256_file(p, file_ops)
                except OSError:
                    continue
                by_hash[digest].append(p)
            for group in by_hash.values():
                if len(group) >= 2:
                    dup_groups.append((sz, sorted(group, key=lambda x: str(x).lower())))
                    reclaimable += sz * (len(group) - 1)

        dup_groups.sort(key=lambda item: item[0] * (len(item[1]) - 1), reverse=True)
        if not dup_groups:
            return f"No duplicate files found in {target} (min size: {_human_size(min_size_bytes)})."

        lines = [
            f"Duplicate scan (read-only) for: {target}",
            f"Groups found: {len(dup_groups)} | Potential reclaimable space: {_human_size(reclaimable)}",
            "",
        ]
        for idx, (sz, group) in enumerate(dup_groups[:max_groups], 1):
            lines.append(f"{idx}. {len(group)} copies x {_human_size(sz)}:")
            for p in group:
                try:
                    rel = p.resolve().relative_to(target)
                except ValueError:
                    rel = p
                lines.append(f"   - {rel}")
        if len(dup_groups) > max_groups:
            lines.append(f"... ({len(dup_groups) - max_groups} more duplicate groups omitted)")
        return "\n".join(lines)

    @server.tool(
        description="Report total size and file count by subfolder and category inside an allowed folder, "
                    "plus volume free space. Strictly read-only."
    )
    def disk_usage_breakdown(folder: str = "Downloads", max_entries: int = 25) -> str:
        if max_entries < 1:
            raise ToolError("max_entries must be at least 1.")
        alias, root, target = guard.resolve_dir(folder)

        cat_bytes: dict[str, int] = defaultdict(int)
        cat_counts: dict[str, int] = defaultdict(int)
        sub_bytes: dict[str, int] = defaultdict(int)
        sub_counts: dict[str, int] = defaultdict(int)
        total_bytes = 0
        total_files = 0

        visited: set[Path] = {target}
        stack: list[Path] = [target]
        while stack:
            current = stack.pop()
            try:
                entries = file_ops.iterdir(current)
            except OSError:
                continue
            for entry in entries:
                if file_ops.is_hidden(entry):
                    continue
                try:
                    resolved = guard.ensure_contained(entry, root)
                except ToolError:
                    continue
                if file_ops.is_dir(entry):
                    if resolved not in visited:
                        visited.add(resolved)
                        stack.append(resolved)
                    continue
                if not file_ops.is_file(entry):
                    continue
                try:
                    sz = file_ops.stat(entry).st_size
                except OSError:
                    continue
                total_bytes += sz
                total_files += 1
                cat = categorize_file(entry.name)
                cat_bytes[cat] += sz
                cat_counts[cat] += 1
                try:
                    rel = resolved.relative_to(target)
                    bucket = rel.parts[0] + "/" if len(rel.parts) > 1 else "(top-level)"
                except ValueError:
                    bucket = "(linked)"
                sub_bytes[bucket] += sz
                sub_counts[bucket] += 1

        try:
            vol_total, _vol_used, vol_free = file_ops.disk_usage(target)
            vol_line = f"Volume free: {_human_size(vol_free)} / {_human_size(vol_total)}"
        except OSError:
            vol_line = "Volume free: unavailable"

        lines = [
            f"Disk usage breakdown (read-only) for: {target}",
            f"Total scanned: {_human_size(total_bytes)} across {total_files} files | {vol_line}",
            "",
            "By subfolder:",
        ]
        sorted_subs = sorted(sub_bytes.items(), key=lambda item: item[1], reverse=True)
        for name, b in sorted_subs[:max_entries]:
            lines.append(f"  {name}: {_human_size(b)} ({sub_counts[name]} files)")
        if len(sorted_subs) > max_entries:
            lines.append(f"  ... ({len(sorted_subs) - max_entries} more subfolders omitted)")

        lines.append("")
        lines.append("By category:")
        for cat, b in sorted(cat_bytes.items(), key=lambda item: item[1], reverse=True):
            lines.append(f"  {cat}: {_human_size(b)} ({cat_counts[cat]} files)")
        return "\n".join(lines)

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--root", action="append", type=Path, help="Allowed folder root (repeatable)")
    parser.add_argument("--state-dir", type=Path, default=None, help="Directory for files_undo.json")
    args = parser.parse_args()
    roots = resolve_default_roots(explicit_roots=args.root)
    build_server(roots=roots, state_dir=args.state_dir).run("stdio")


if __name__ == "__main__":
    main()
