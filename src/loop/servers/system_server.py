"""
Coco's System Control MCP server (system_server.py): system status, safe window management,
allowlisted app/folder/URL launching, and media playback controls.

    python servers/system_server.py
    python servers/system_server.py --apps-json path/to/apps.json

Safety guarantees:
  - Uses private ctypes.WinDLL(..., use_last_error=True) handles with explicit argtypes/restype.
  - Exposes zero arbitrary command-line execution, process termination, or registry mutation tools.
  - Window listing uses list_app_windows to avoid colliding with screen_server.py's list_windows.
  - Launches only allowlisted app keys as argv lists, folders strictly inside user profile,
    and validated http/https URLs.

Tools:
  system_status      battery, CPU, RAM, disk free space, and network state
  list_app_windows   open non-shell app windows in z-order
  manage_window      focus, minimize, maximize, restore, snap_left, snap_right, snap_full
  open_app           launch an allowlisted application by key
  open_folder        open a folder strictly inside the user profile in Explorer
  open_url           open a validated http:// or https:// URL in the default browser
  media_control      play_pause, next, prev, mute, volume_up, volume_down
"""

import argparse
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

## Coco's console title pattern (matches screen_server.py)
OWN_TITLE = re.compile(r"^(?:administrator:\s*)?coco(?:\s+-\s+.*)?$", re.IGNORECASE)
## Desktop, taskbar and other shell windows that aren't user apps
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow"}

## Win32 constants
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
DWMWA_CLOAKED = 14
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
KEYEVENTF_KEYUP = 0x0002

## Virtual key codes for media/volume control
MEDIA_KEYS: dict[str, int] = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "prev": 0xB1,
    "mute": 0xAD,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
}

## Default allowlisted applications (keys -> argv list)
DEFAULT_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "settings": ["explorer.exe", "ms-settings:"],
    "task_manager": ["taskmgr.exe"],
}

WindowAction = Literal["focus", "minimize", "maximize", "restore", "snap_left", "snap_right", "snap_full"]
MediaAction = Literal["play_pause", "next", "prev", "mute", "volume_up", "volume_down"]


@dataclass
class AppWindow:
    handle: int
    title: str
    app: str
    rect: tuple[int, int, int, int]
    minimized: bool
    own: bool = False


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _Win32API:
    """Private WinDLL handle container with explicit argtypes/restype declarations."""

    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        self._enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        u32 = self.user32
        u32.EnumWindows.argtypes = [self._enum_proc_type, wintypes.LPARAM]
        u32.EnumWindows.restype = wintypes.BOOL
        u32.IsWindowVisible.argtypes = [wintypes.HWND]
        u32.IsWindowVisible.restype = wintypes.BOOL
        u32.IsIconic.argtypes = [wintypes.HWND]
        u32.IsIconic.restype = wintypes.BOOL
        u32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        u32.GetWindowTextLengthW.restype = ctypes.c_int
        u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u32.GetClassNameW.restype = ctypes.c_int
        u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        u32.GetWindowRect.restype = wintypes.BOOL
        u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u32.GetWindowThreadProcessId.restype = wintypes.DWORD
        u32.SetForegroundWindow.argtypes = [wintypes.HWND]
        u32.SetForegroundWindow.restype = wintypes.BOOL
        u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u32.ShowWindow.restype = wintypes.BOOL
        u32.MoveWindow.argtypes = [
            wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL,
        ]
        u32.MoveWindow.restype = wintypes.BOOL
        u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u32.MonitorFromWindow.restype = wintypes.HANDLE
        u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
        u32.GetMonitorInfoW.restype = wintypes.BOOL
        u32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.DWORD, ctypes.c_size_t]
        u32.keybd_event.restype = None

        k32 = self.kernel32
        k32.GetConsoleWindow.argtypes = []
        k32.GetConsoleWindow.restype = wintypes.HWND
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.GetSystemPowerStatus.argtypes = [ctypes.POINTER(_SYSTEM_POWER_STATUS)]
        k32.GetSystemPowerStatus.restype = wintypes.BOOL
        k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
        k32.GlobalMemoryStatusEx.restype = wintypes.BOOL
        k32.GetSystemTimes.argtypes = [
            ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME),
        ]
        k32.GetSystemTimes.restype = wintypes.BOOL

        self.dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ]
        self.dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def _dpi_aware() -> None:
    ## Private shcore handle so per-monitor DPI awareness never leaks shared ctypes state
    if sys.platform != "win32":
        return
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass


def compute_snap_rect(
    work_area: tuple[int, int, int, int],
    mode: Literal["snap_left", "snap_right", "snap_full"],
) -> tuple[int, int, int, int]:
    """Compute target (left, top, right, bottom) snap rectangle inside monitor rcWork."""
    left, top, right, bottom = work_area
    w = right - left
    mid = left + w // 2
    if mode == "snap_left":
        return (left, top, mid, bottom)
    if mode == "snap_right":
        return (mid, top, right, bottom)
    if mode == "snap_full":
        return (left, top, right, bottom)
    raise ToolError(f"Unknown snap mode: {mode}")


def validate_url(url: str) -> str:
    """Allow only http:// and https:// URLs with a non-empty host."""
    raw = (url or "").strip()
    if not raw:
        raise ToolError("URL is required.")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ToolError(f"Only http:// and https:// URLs are allowed (got scheme '{parsed.scheme or 'none'}').")
    if not parsed.netloc:
        raise ToolError(f"URL is missing a host: '{raw}'.")
    return raw


def validate_profile_folder(raw_path: str, profile_dir: Path) -> Path:
    """Verify raw_path resolves strictly inside profile_dir and exists as a directory."""
    raw = (raw_path or "").strip()
    if not raw:
        raise ToolError("Folder path is required.")
    try:
        base = profile_dir.resolve()
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = base / candidate
        target = candidate.resolve()
    except OSError as e:
        raise ToolError(f"Invalid folder path '{raw}': {e.strerror or e}") from None

    if not (target == base or target.is_relative_to(base)):
        raise ToolError(f"Access denied: '{raw}' is outside user profile ({base}).")
    if not target.exists():
        raise ToolError(f"Folder does not exist: {target}")
    if not target.is_dir():
        raise ToolError(f"Path is not a folder: {target}")
    return target


def _human_gb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 ** 3):.1f} GB"


def _check_network() -> str:
    try:
        hostname = socket.gethostname()
        addrs = socket.gethostbyname_ex(hostname)[2]
        non_loopback = [a for a in addrs if not a.startswith("127.")]
        if non_loopback:
            return f"Connected ({', '.join(non_loopback[:2])})"
        return "Local/loopback only"
    except OSError:
        return "Unknown"


class SystemBackend:
    """Injectable OS adapter for system status, window control, media keys, and folder opening."""

    def system_status(self) -> dict:
        raise NotImplementedError

    def list_windows(self) -> list[AppWindow]:
        raise NotImplementedError

    def focus_window(self, handle: int) -> None:
        raise NotImplementedError

    def set_window_state(self, handle: int, state: Literal["minimize", "maximize", "restore"]) -> None:
        raise NotImplementedError

    def move_window(self, handle: int, rect: tuple[int, int, int, int]) -> None:
        raise NotImplementedError

    def monitor_work_area(self, handle: int) -> tuple[int, int, int, int]:
        raise NotImplementedError

    def send_media_key(self, action: str) -> None:
        raise NotImplementedError

    def open_folder(self, path: Path) -> None:
        raise NotImplementedError


class Win32SystemBackend(SystemBackend):
    """Default Windows implementation using private WinDLL handles and optional psutil metrics."""

    def __init__(self, profile_dir: Path):
        self.profile_dir = profile_dir
        self._api: _Win32API | None = None

    def _require_api(self) -> _Win32API:
        if sys.platform != "win32":
            raise ToolError("This tool is only supported on Windows.")
        if self._api is None:
            self._api = _Win32API()
        return self._api

    @staticmethod
    def _filetime_to_int(ft: _FILETIME) -> int:
        return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

    def _cpu_percent_win32(self, api: _Win32API) -> float | None:
        idle1, kernel1, user1 = _FILETIME(), _FILETIME(), _FILETIME()
        idle2, kernel2, user2 = _FILETIME(), _FILETIME(), _FILETIME()
        if not api.kernel32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kernel1), ctypes.byref(user1)):
            return None
        time.sleep(0.1)
        if not api.kernel32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kernel2), ctypes.byref(user2)):
            return None
        idle_d = self._filetime_to_int(idle2) - self._filetime_to_int(idle1)
        total_d = (
            (self._filetime_to_int(kernel2) - self._filetime_to_int(kernel1))
            + (self._filetime_to_int(user2) - self._filetime_to_int(user1))
        )
        if total_d <= 0:
            return None
        return round(max(0.0, min(100.0, (1.0 - idle_d / total_d) * 100.0)), 1)

    def system_status(self) -> dict:
        status: dict = {}
        try:
            import psutil  ## Optional dependency for richer metrics
        except ImportError:
            psutil = None

        if psutil is not None:
            try:
                batt = psutil.sensors_battery()
                if batt is None:
                    status["battery"] = "Unavailable (desktop or AC power)"
                else:
                    plugged = "charging / AC" if batt.power_plugged else "discharging"
                    status["battery"] = f"{batt.percent:.0f}% ({plugged})"
            except (AttributeError, OSError):
                status["battery"] = "Unavailable"
            try:
                status["cpu_percent"] = float(psutil.cpu_percent(interval=0.1))
            except OSError:
                status["cpu_percent"] = None
            try:
                vm = psutil.virtual_memory()
                status["ram_used_bytes"] = int(vm.used)
                status["ram_total_bytes"] = int(vm.total)
                status["ram_percent"] = float(vm.percent)
            except OSError:
                pass
        elif sys.platform == "win32":
            api = self._require_api()
            sps = _SYSTEM_POWER_STATUS()
            if api.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                if sps.BatteryFlag & 128 or sps.BatteryLifePercent == 255:
                    status["battery"] = "Unavailable (desktop or AC power)"
                else:
                    ac = "charging / AC" if sps.ACLineStatus == 1 else "discharging"
                    status["battery"] = f"{sps.BatteryLifePercent}% ({ac})"
            else:
                status["battery"] = "Unavailable"
            status["cpu_percent"] = self._cpu_percent_win32(api)
            mem = _MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if api.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                status["ram_total_bytes"] = int(mem.ullTotalPhys)
                status["ram_used_bytes"] = int(mem.ullTotalPhys - mem.ullAvailPhys)
                status["ram_percent"] = float(mem.dwMemoryLoad)
        else:
            raise ToolError("This tool is only supported on Windows.")

        try:
            usage = shutil.disk_usage(self.profile_dir)
            status["disk_free_bytes"] = int(usage.free)
            status["disk_total_bytes"] = int(usage.total)
            status["disk_target"] = str(self.profile_dir.drive or self.profile_dir)
        except OSError:
            pass

        status["network"] = _check_network()
        return status

    def _window_info(self, api: _Win32API, hwnd: int, console_hwnd: int) -> AppWindow | None:
        if not api.user32.IsWindowVisible(hwnd):
            return None
        cls_buf = ctypes.create_unicode_buffer(256)
        api.user32.GetClassNameW(hwnd, cls_buf, len(cls_buf))
        if cls_buf.value in SHELL_CLASSES:
            return None
        cloaked = wintypes.DWORD(0)
        hr = api.dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked),
        )
        if hr == 0 and cloaked.value:
            return None

        length = api.user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        title_buf = ctypes.create_unicode_buffer(length + 1)
        api.user32.GetWindowTextW(hwnd, title_buf, len(title_buf))
        title = title_buf.value.strip()
        if not title:
            return None

        rect = _RECT()
        api.user32.GetWindowRect(hwnd, ctypes.byref(rect))
        bounds = (rect.left, rect.top, rect.right, rect.bottom)
        minimized = bool(api.user32.IsIconic(hwnd))

        app_name = ""
        pid = wintypes.DWORD(0)
        api.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            proc = api.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if proc:
                try:
                    exe_buf = ctypes.create_unicode_buffer(1024)
                    size = wintypes.DWORD(len(exe_buf))
                    if api.kernel32.QueryFullProcessImageNameW(proc, 0, exe_buf, ctypes.byref(size)):
                        app_name = Path(exe_buf.value).name
                finally:
                    api.kernel32.CloseHandle(proc)

        is_own = (hwnd == console_hwnd) or bool(OWN_TITLE.match(title))
        return AppWindow(handle=int(hwnd), title=title, app=app_name, rect=bounds, minimized=minimized, own=is_own)

    def list_windows(self) -> list[AppWindow]:
        api = self._require_api()
        console_hwnd = api.kernel32.GetConsoleWindow() or 0
        found: list[AppWindow] = []

        @api._enum_proc_type
        def callback(hwnd: int, _lparam: int) -> bool:
            info = self._window_info(api, hwnd, console_hwnd)
            if info is not None:
                found.append(info)
            return True

        api.user32.EnumWindows(callback, 0)
        return found

    def focus_window(self, handle: int) -> None:
        api = self._require_api()
        if api.user32.IsIconic(handle):
            api.user32.ShowWindow(handle, SW_RESTORE)
        if not api.user32.SetForegroundWindow(handle):
            raise ToolError("Windows refused to bring the window to the foreground.")

    def set_window_state(self, handle: int, state: Literal["minimize", "maximize", "restore"]) -> None:
        api = self._require_api()
        cmd = {"minimize": SW_MINIMIZE, "maximize": SW_MAXIMIZE, "restore": SW_RESTORE}[state]
        api.user32.ShowWindow(handle, cmd)

    def move_window(self, handle: int, rect: tuple[int, int, int, int]) -> None:
        api = self._require_api()
        left, top, right, bottom = rect
        ok = api.user32.MoveWindow(handle, left, top, right - left, bottom - top, True)
        if not ok:
            raise ToolError("MoveWindow failed for the target window.")

    def monitor_work_area(self, handle: int) -> tuple[int, int, int, int]:
        api = self._require_api()
        monitor = api.user32.MonitorFromWindow(handle, MONITOR_DEFAULTTONEAREST)
        if not monitor:
            raise ToolError("Could not determine monitor for the target window.")
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not api.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise ToolError("GetMonitorInfoW failed for the target monitor.")
        rc = info.rcWork
        return (rc.left, rc.top, rc.right, rc.bottom)

    def send_media_key(self, action: str) -> None:
        api = self._require_api()
        vk = MEDIA_KEYS[action]
        api.user32.keybd_event(vk, 0, 0, 0)
        api.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    def open_folder(self, path: Path) -> None:
        if sys.platform != "win32":
            raise ToolError("This tool is only supported on Windows.")
        try:
            os.startfile(str(path))
        except OSError as e:
            raise ToolError(f"Could not open folder '{path}': {e.strerror or e}") from None


def _match_window(windows: list[AppWindow], target: str) -> AppWindow:
    query = (target or "").strip().lower()
    if not query:
        raise ToolError("Window target is required (app name or part of title).")

    exact = [w for w in windows if w.title.lower() == query or w.app.lower() == query]
    if len(exact) == 1:
        return exact[0]

    matches = [w for w in windows if query in w.title.lower() or query in w.app.lower()]
    if not matches:
        raise ToolError(f"No open window matches '{target}'.")
    if len(matches) > 1:
        preview = "; ".join(f"{w.app or 'App'}: '{w.title}'" for w in matches[:5])
        raise ToolError(f"Ambiguous window target '{target}' matched {len(matches)} windows: {preview}")
    return matches[0]


def _load_apps_json(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SystemExit(f"Failed to load --apps-json ({path}): {e}")
    if not isinstance(data, dict):
        raise SystemExit("--apps-json must contain a JSON object mapping app names to argv lists.")
    apps: dict[str, list[str]] = {}
    for k, v in data.items():
        if not isinstance(k, str) or not k.strip():
            raise SystemExit("--apps-json keys must be non-empty strings.")
        if not isinstance(v, list) or not v or not all(isinstance(arg, str) and arg for arg in v):
            raise SystemExit(f"--apps-json entry '{k}' must be a non-empty list of non-empty strings.")
        apps[k.strip().lower()] = list(v)
    return apps


def build_server(
    backend: SystemBackend | None = None,
    allowed_apps: dict[str, list[str]] | None = None,
    profile_dir: Path | None = None,
    open_url_fn: Callable[[str], bool] = webbrowser.open,
    launch_fn: Callable[[list[str]], object] | None = None,
) -> MCPServer:
    """Create the coco-system MCP server with injectable backend, allowlist, and launchers."""
    user_profile = (profile_dir if profile_dir is not None else Path(os.environ.get("USERPROFILE") or str(Path.home()))).resolve()
    os_backend = backend if backend is not None else Win32SystemBackend(user_profile)
    apps = {k.strip().lower(): list(v) for k, v in (allowed_apps if allowed_apps is not None else DEFAULT_APPS).items()}
    launcher = launch_fn if launch_fn is not None else (lambda argv: subprocess.Popen(argv, shell=False))

    ## log_level WARNING: the SDK logs tool call payloads at INFO
    server = MCPServer("coco-system", version="1.0.0", log_level="WARNING")

    @server.tool(
        description="Report system status: battery percentage/charging state, CPU load, RAM usage, "
                    "disk free space, and network state."
    )
    def system_status() -> str:
        info = os_backend.system_status()
        lines = [f"Battery: {info.get('battery', 'Unavailable')}"]
        cpu = info.get("cpu_percent")
        lines.append(f"CPU: {cpu:.1f}%" if isinstance(cpu, (int, float)) else "CPU: Unavailable")
        if "ram_used_bytes" in info and "ram_total_bytes" in info:
            pct = info.get("ram_percent")
            pct_str = f" ({pct:.0f}%)" if isinstance(pct, (int, float)) else ""
            lines.append(f"RAM: {_human_gb(info['ram_used_bytes'])} / {_human_gb(info['ram_total_bytes'])}{pct_str}")
        else:
            lines.append("RAM: Unavailable")
        if "disk_free_bytes" in info and "disk_total_bytes" in info:
            drive = info.get("disk_target", "")
            prefix = f" ({drive})" if drive else ""
            lines.append(f"Disk free{prefix}: {_human_gb(info['disk_free_bytes'])} / {_human_gb(info['disk_total_bytes'])}")
        else:
            lines.append("Disk free: Unavailable")
        lines.append(f"Network: {info.get('network', 'Unknown')}")
        return "\n".join(lines)

    @server.tool(
        description="List open non-shell application windows front-to-back with app name, title, and state."
    )
    def list_app_windows() -> str:
        windows = os_backend.list_windows()
        if not windows:
            return "No open application windows found."
        lines: list[str] = []
        for idx, w in enumerate(windows, 1):
            flags: list[str] = []
            if w.minimized:
                flags.append("minimized")
            if w.own:
                flags.append("Coco's own window")
            suffix = f" ({', '.join(flags)})" if flags else ""
            lines.append(f"{idx}. {w.app or 'App'}: '{w.title}'{suffix}")
        return "\n".join(lines)

    @server.tool(
        description="Control an open application window: focus, minimize, maximize, restore, snap_left, snap_right, or snap_full."
    )
    def manage_window(target: str, action: WindowAction) -> str:
        valid_actions = {"focus", "minimize", "maximize", "restore", "snap_left", "snap_right", "snap_full"}
        if action not in valid_actions:
            raise ToolError(f"Unknown window action '{action}'. Allowed: {', '.join(sorted(valid_actions))}.")
        win = _match_window(os_backend.list_windows(), target)
        label = f"{win.app or 'App'}: '{win.title}'"

        if action == "focus":
            os_backend.focus_window(win.handle)
        elif action == "minimize":
            os_backend.set_window_state(win.handle, "minimize")
        elif action == "maximize":
            os_backend.set_window_state(win.handle, "maximize")
        elif action == "restore":
            os_backend.set_window_state(win.handle, "restore")
        else:
            work_area = os_backend.monitor_work_area(win.handle)
            snap_rect = compute_snap_rect(work_area, action)
            os_backend.set_window_state(win.handle, "restore")
            os_backend.move_window(win.handle, snap_rect)
        return f"Applied '{action}' to {label}."

    @server.tool(
        description="Launch an allowlisted desktop application by name (e.g. notepad, calculator, paint, explorer, settings, task_manager)."
    )
    def open_app(name: str) -> str:
        key = (name or "").strip().lower()
        if not key:
            raise ToolError("App name is required.")
        if key not in apps:
            raise ToolError(f"App '{name}' is not allowlisted. Allowed apps: {', '.join(sorted(apps))}.")
        argv = list(apps[key])
        try:
            launcher(argv)
        except FileNotFoundError:
            raise ToolError(f"Executable not found for app '{key}': {argv[0]}") from None
        except OSError as e:
            raise ToolError(f"Could not launch app '{key}': {e.strerror or e}") from None
        return f"Launched '{key}'."

    @server.tool(
        description="Open a folder strictly inside the user's profile directory in File Explorer."
    )
    def open_folder(path: str) -> str:
        target = validate_profile_folder(path, user_profile)
        os_backend.open_folder(target)
        return f"Opened folder: {target}"

    @server.tool(
        description="Open a validated http:// or https:// URL in the default web browser."
    )
    def open_url(url: str) -> str:
        valid = validate_url(url)
        try:
            ok = open_url_fn(valid)
        except Exception as e:
            raise ToolError(f"Could not open URL '{valid}': {e}") from None
        if ok is False:
            raise ToolError(f"Browser refused to open URL '{valid}'.")
        return f"Opened URL: {valid}"

    @server.tool(
        description="Send a media or volume control key: play_pause, next, prev, mute, volume_up, or volume_down."
    )
    def media_control(action: MediaAction) -> str:
        if action not in MEDIA_KEYS:
            raise ToolError(f"Unknown media action '{action}'. Allowed: {', '.join(sorted(MEDIA_KEYS))}.")
        os_backend.send_media_key(action)
        return f"Sent media control action: {action}."

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--apps-json", type=Path, default=None, help="Optional JSON file overriding allowlisted apps")
    parser.add_argument("--profile-dir", type=Path, default=None, help="Optional user profile directory override")
    args = parser.parse_args()
    _dpi_aware()
    allowed = _load_apps_json(args.apps_json) if args.apps_json else None
    build_server(allowed_apps=allowed, profile_dir=args.profile_dir).run("stdio")


if __name__ == "__main__":
    main()
