"""Stage 6 window-edge perch helpers (docs/coco-movement-plan.md).

Pure-Python surface selection for sitting on window title bars and the taskbar edge,
with optional Win32 enumeration isolated on a private WinDLL handle so pywebview's
shared ctypes.windll cache is never mutated.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowEdge:
    hwnd: int
    title: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left


def find_sit_surfaces(
    windows: list[WindowEdge],
    *,
    work_left: int = 0,
    work_top: int = 0,
    work_w: int = 1920,
    work_h: int = 1032,
    mascot_w: int = 260,
    mascot_h: int = 580,
    seat_offset_px: int = 0,
    exclude_hwnd: int = 0,
    min_width: int = 200,
) -> list[WindowEdge]:
    """Return usable title-bar ledges inside the work area matching pick_perch_spot headroom."""
    work_right = work_left + work_w
    work_bottom = work_top + work_h
    min_headroom = max(0, mascot_h - seat_offset_px)
    usable: list[WindowEdge] = []
    for w in windows:
        if exclude_hwnd and w.hwnd == exclude_hwnd:
            continue
        if w.width < max(min_width, int(mascot_w * 0.75)):
            continue
        overlap_left = max(w.left, work_left)
        overlap_right = min(w.right, work_right)
        if overlap_right - overlap_left < max(1, int(mascot_w * 0.5)):
            continue
        ## Her whole body must fit above the ledge, and a bar hugging the taskbar isn't worth a perch
        if w.top < work_top + min_headroom or w.top >= work_bottom - 40:
            continue
        usable.append(w)
    return usable


def pick_perch_spot(
    surface: WindowEdge,
    *,
    work_left: int = 0,
    work_top: int = 0,
    work_w: int = 1920,
    mascot_w: int = 260,
    mascot_h: int = 580,
    seat_offset_px: int = 0,
    margin_px: int = 24,
) -> tuple[int, int]:
    """Return (x, y) placing Coco seated on surface, clamped to the window/work-area overlap."""
    lo = max(work_left + margin_px, surface.left)
    hi = min(work_left + work_w - mascot_w - margin_px, surface.right - mascot_w)
    if hi < lo:   ## Window narrower than her (or off-screen): fall back to the whole work area
        lo = work_left + margin_px
        hi = max(lo, work_left + work_w - mascot_w - margin_px)
    ## Right of centre, clear of the menus and tabs at a title bar's left
    prefer_x = surface.left + int(surface.width * 0.65) - mascot_w // 2
    x = max(lo, min(hi, prefer_x))
    y = max(work_top, surface.top - mascot_h + seat_offset_px)   ## seat_offset_px: hips sit this far below the window top
    return (int(x), int(y))


def taskbar_ledge(
    *,
    work_left: int = 0,
    work_top: int = 0,
    work_w: int = 1920,
    work_h: int = 1032,
) -> WindowEdge:
    """Represent the taskbar edge itself as a fallback perch surface."""
    return WindowEdge(
        hwnd=0,
        title="Taskbar",
        left=work_left,
        top=work_top + work_h,
        right=work_left + work_w,
        bottom=work_top + work_h + 48,
    )


## ---------- Win32 helpers: harmless defaults off Windows ----------

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
else:
    _user32 = None
    _dwmapi = None


def enumerate_windows_win32(exclude_hwnd: int = 0) -> list[WindowEdge]:
    """Enumerate visible, uncloaked, titled, non-tool top-level windows in Z-order."""
    if not _user32:
        return []
    out: list[WindowEdge] = []
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    DWMWA_CLOAKED = 14
    SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd"}

    def _cb(hwnd, _lparam):
        try:
            h = int(hwnd)
            if exclude_hwnd and h == exclude_hwnd:
                return True
            if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
                return True
            if _user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                return True
            cls_buf = ctypes.create_unicode_buffer(64)
            if _user32.GetClassNameW(hwnd, cls_buf, 64) and cls_buf.value in SKIP_CLASSES:
                return True
            ## Cloaked: "visible" but not drawn (other virtual desktops, suspended UWP apps)
            cloaked = ctypes.c_int(0)
            if _dwmapi and _dwmapi.DwmGetWindowAttribute(
                hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            ) == 0 and cloaked.value:
                return True
            length = _user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            _user32.GetWindowTextW(hwnd, buf, length + 1)
            r = _RECT()
            if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
                return True
            out.append(WindowEdge(h, buf.value, int(r.left), int(r.top), int(r.right), int(r.bottom)))
        except Exception:
            pass
        return True   ## Always keep enumerating; an exception must not escape the ctypes callback

    try:
        _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        return []
    return out
