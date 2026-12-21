"""Stage 4 roaming mascot brain (docs/coco-movement-plan.md, docs/coco-look.md).

Pure Python decision loop with zero GUI dependency so it's fully testable without Windows.
Win32 helpers (cursor position, idle seconds, SetWindowPos) are isolated at the bottom
and return harmless defaults off Windows.
"""
from __future__ import annotations

import os
import random
import sys
from dataclasses import dataclass

AWAY_SECONDS = 5 * 60.0       # User idle >= 5 min: she gets comfortable
try:
    BORED_SECONDS = max(1.0, float(os.environ.get("COCO_ROAM_S", "90.0")))
except ValueError:
    BORED_SECONDS = 90.0      # Mascot standing still >= 90 s: bored or takes a short walk
BORED_HOLD_S = 8.0            # How long a bored state stays active instead of flashing one frame
# Composed Walk stride: 0.61 m/step * 1.67 steps/s = 1.02 m/s.
# At timeScale=0.65 (~0.66 m/s) in a 260x580 mascot (~323 px/m), ~214 px/s matches feet to desktop motion.
WALK_TIME_SCALE = 0.65
WALK_SPEED_PX_S = 214.0
MARGIN_PX = 24                # Stay this far from work-area edges
MASCOT_WIDTH = 340
MASCOT_HEIGHT = 480


@dataclass
class Observation:
    screen_w: int = 1920
    screen_h: int = 1080
    taskbar_y: int = 1032
    work_left: int = 0
    work_top: int = 0
    mouse_x: int = 960
    mouse_y: int = 540
    idle_s: float = 0.0
    dragging: bool = False
    fullscreen: bool = False
    window_x: int | None = None   # Actual window X during/after a drag
    now: float = 0.0


@dataclass
class Decision:
    state: str          # "idle", "walk", "bored", "away", "dragged", "hidden"
    x: int
    y: int
    facing: str         # "front", "left", "right"
    gaze: tuple[float, float]   # Normalized head/eye target relative to mascot (-1..1, -1..1)
    visible: bool


class MascotBrain:
    """Drives Coco's desktop mascot position, state, facing, and eye tracking."""

    def __init__(
        self,
        start_x: int = 1480,
        start_y: int = 552,
        width: int = MASCOT_WIDTH,
        height: int = MASCOT_HEIGHT,
        rng: random.Random | None = None,
    ):
        self.x = float(start_x)
        self.y = float(start_y)
        self.width = width
        self.height = height
        self.rng = rng or random.Random()
        self.state = "idle"
        self.facing = "front"
        self.target_x: float | None = None
        self.next_roam_at = 0.0
        self.bored_until = 0.0
        self._was_dragging = False
        self._was_away = False

    def _bounds_x(self, obs: Observation) -> tuple[float, float]:
        lo = float(obs.work_left + MARGIN_PX)
        hi = max(lo, float(obs.work_left + obs.screen_w - self.width - MARGIN_PX))
        return lo, hi

    def _clamp_x(self, x: float, obs: Observation) -> float:
        lo, hi = self._bounds_x(obs)
        return max(lo, min(hi, x))

    def _gaze_toward(self, obs: Observation) -> tuple[float, float]:
        cx = self.x + self.width * 0.5
        cy = self.y + self.height * 0.25   # Approximate head height
        dx = (obs.mouse_x - cx) / max(1.0, obs.screen_w * 0.35)
        dy = -(obs.mouse_y - cy) / max(1.0, obs.screen_h * 0.35)
        return (round(max(-1.0, min(1.0, dx)), 3), round(max(-1.0, min(1.0, dy)), 3))

    def step(self, obs: Observation, dt: float) -> Decision:
        dt = max(0.0, min(float(dt), 0.25))
        floor_y = float(max(obs.work_top, obs.taskbar_y - self.height))

        # Hide cleanly when a fullscreen game or video is in front
        if obs.fullscreen:
            self.state = "hidden"
            return Decision("hidden", int(round(self.x)), int(round(floor_y)), "front", (0.0, 0.0), False)

        # Dragged: goes limp, stops any walk, tracks real drop X
        if obs.dragging:
            self._was_dragging = True
            self.state = "dragged"
            self.target_x = None
            self.bored_until = 0.0
            if obs.window_x is not None:
                self.x = float(obs.window_x)
            self.next_roam_at = obs.now + self.rng.uniform(25.0, 45.0)
            return Decision("dragged", int(round(self.x)), int(round(self.y)), "front", (0.0, 0.0), True)

        if self._was_dragging:
            self._was_dragging = False
            if obs.window_x is not None:
                self.x = float(obs.window_x)
            self.x = self._clamp_x(self.x, obs)
            self.y = floor_y
            self.state = "idle"
            self.facing = "front"
            self.next_roam_at = obs.now + self.rng.uniform(35.0, 65.0)

        self.y = floor_y
        self.x = self._clamp_x(self.x, obs)
        if self.target_x is not None:
            self.target_x = self._clamp_x(self.target_x, obs)

        # User away for a long while: she settles in and stops roaming
        if obs.idle_s >= AWAY_SECONDS:
            self._was_away = True
            self.state = "away"
            self.target_x = None
            self.bored_until = 0.0
            self.facing = "front"
            return Decision("away", int(round(self.x)), int(round(self.y)), "front", (0.0, -0.05), True)

        if self._was_away:
            self._was_away = False
            self.next_roam_at = obs.now + self.rng.uniform(35.0, 65.0)

        # Schedule first roam once
        if self.next_roam_at <= 0.0:
            self.next_roam_at = obs.now + BORED_SECONDS

        # Active walk toward target_x
        if self.target_x is not None:
            diff = self.target_x - self.x
            step_dist = WALK_SPEED_PX_S * dt
            if abs(diff) <= step_dist + 1.0:
                self.x = self._clamp_x(self.target_x, obs)
                self.target_x = None
                self.state = "idle"
                self.facing = "front"
                self.next_roam_at = obs.now + self.rng.uniform(45.0, 90.0)
            else:
                direction = 1.0 if diff > 0 else -1.0
                self.x = self._clamp_x(self.x + direction * step_dist, obs)
                self.state = "walk"
                self.facing = "right" if direction > 0 else "left"
                return Decision("walk", int(round(self.x)), int(round(self.y)), self.facing, self._gaze_toward(obs), True)

        # Hold bored state for BORED_HOLD_S instead of dropping back to idle on the next frame
        if obs.now < self.bored_until:
            self.state = "bored"
            self.facing = "front"
        elif obs.now >= self.next_roam_at:
            lo, hi = self._bounds_x(obs)
            dest = self.rng.uniform(lo, hi)
            if abs(dest - self.x) < 120.0:
                self.state = "bored"
                self.bored_until = obs.now + BORED_HOLD_S
                self.next_roam_at = obs.now + self.rng.uniform(25.0, 45.0)
            else:
                self.target_x = dest
                self.state = "walk"
                self.facing = "right" if dest > self.x else "left"
        else:
            self.state = "idle"
            self.facing = "front"

        return Decision(self.state, int(round(self.x)), int(round(self.y)), self.facing, self._gaze_toward(obs), True)


# ---------- Windows helpers (module-level ctypes structs, safe no-ops off Windows) ----------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("rcMonitor", _RECT),
            ("rcWork", _RECT),
            ("dwFlags", ctypes.c_uint32),
        ]

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint32)]

    # Private WinDLL handles so argtypes/restype never mutate the shared ctypes.windll cache used by pywebview.
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetTickCount.restype = ctypes.c_uint32
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, ctypes.c_uint32]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _user32.GetMonitorInfoW.restype = wintypes.BOOL
    _user32.SystemParametersInfoW.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    _user32.SystemParametersInfoW.restype = wintypes.BOOL
else:
    _user32 = None
    _kernel32 = None


def get_work_area(hwnd: int | None = None) -> tuple[int, int, int, int]:
    """Return (work_left, work_top, work_width, work_height) for hwnd's monitor, or primary screen."""
    if not _user32:
        return (0, 0, 1920, 1032)
    try:
        if hwnd:
            MONITOR_DEFAULTTONEAREST = 2
            hmon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    r = mi.rcWork
                    return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
        SPI_GETWORKAREA = 0x0030
        r = _RECT()
        if _user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return (int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top))
    except Exception:
        pass
    return (0, 0, 1920, 1032)


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of hwnd in physical screen pixels, or None."""
    if not _user32 or not hwnd:
        return None
    try:
        r = _RECT()
        if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return None


def is_foreground_fullscreen(exclude_hwnd: int = 0) -> bool:
    """Return True if a non-desktop foreground window covers its entire monitor."""
    if not _user32:
        return False
    try:
        fg = _user32.GetForegroundWindow()
        if not fg or (exclude_hwnd and int(fg) == exclude_hwnd):
            return False
        cls_buf = ctypes.create_unicode_buffer(64)
        if _user32.GetClassNameW(fg, cls_buf, 64):
            if cls_buf.value in {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}:
                return False
        r = _RECT()
        if not _user32.GetWindowRect(fg, ctypes.byref(r)):
            return False
        MONITOR_DEFAULTTONEAREST = 2
        hmon = _user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        return (
            r.left <= m.left and r.top <= m.top
            and r.right >= m.right and r.bottom >= m.bottom
        )
    except Exception:
        return False


def get_cursor_pos() -> tuple[int, int]:
    if not _user32:
        return (0, 0)
    try:
        pt = _POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))
    except Exception:
        return (0, 0)


def get_idle_seconds() -> float:
    if not _user32 or not _kernel32:
        return 0.0
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        millis = (_kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF
        return max(0.0, millis / 1000.0)
    except Exception:
        return 0.0


def move_window(hwnd: int, x: int, y: int) -> bool:
    """Move a top-level window without resizing or activating it (SetWindowPos)."""
    if not _user32:
        return False
    try:
        SWP_NOSIZE = 0x0001
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        return bool(_user32.SetWindowPos(
            hwnd, None, int(x), int(y), 0, 0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
        ))
    except Exception:
        return False
