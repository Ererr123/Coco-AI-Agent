"""Coco as a desktop app: her window with no console, her own taskbar icon, pinnable (phase 10).

    python src\\loop\\desktop_app.py --install            Start Menu shortcut ("Coco"); add --desktop for one there too
    python src\\loop\\desktop_app.py --uninstall          removes them
    pythonw src\\loop\\desktop_app.py [--text]            what the shortcut runs

It does what coco.bat does before Coco starts, without a console: web search (if Docker is up), llama-server
(started hidden if it isn't running, stopped when she quits), then her window, which shows the progress. The
server settings (model, port, flags) are read from coco.bat, so the two ways of starting her can't drift apart.
Run coco.bat once first: it installs the packages and voice models this doesn't.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

LOOP = Path(__file__).resolve().parent
REPO = LOOP.parent.parent
BAT = REPO / "coco.bat"
ICON = LOOP / "ui" / "coco.ico"
APP_ID = "Coco.DesktopApp"           ## Taskbar identity: the window and the shortcut share it, so a pin relaunches her
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
SETTING = re.compile(r'^\s*set\s+"([A-Za-z_][A-Za-z0-9_]*)=(.*)"\s*$', re.IGNORECASE)


## ---------- settings and llama-server (as coco.bat) ----------
def bat_settings(text: str) -> dict:
    """The set "NAME=value" lines of coco.bat, %NAME% expanded from earlier ones (else the environment, as cmd does). rem lines and sets inside an
    if (...) on one line don't match, so commented-out alternatives and conditional values are left out."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = SETTING.match(line)
        if m:
            out[m[1].upper()] = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%",
                                       lambda v: out.get(v[1].upper(), os.environ.get(v[1], v[0])), m[2])
    return out


def healthy(port: str | int, timeout: float = 2) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def find_server(repo: Path = REPO) -> Path | None:
    found = sorted(repo.glob("llama-*/llama-server.exe"))
    return found[-1] if found else None


def port_owner(port: str | int) -> str | None:
    """The name of the program listening on the port, if any."""
    ps = (f"$c = Get-NetTCPConnection -LocalPort {int(port)} -State Listen -ErrorAction SilentlyContinue | "
          "Select-Object -First 1; if ($c) { (Get-Process -Id $c.OwningProcess).ProcessName }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                             timeout=20, creationflags=NO_WINDOW, check=False).stdout.strip()
    except Exception:
        return None
    return out or None


class Server:
    """llama-server for her model: reused if it's already up, else started hidden and stopped when she quits."""

    def __init__(self, settings: dict, repo: Path = REPO):
        self.settings, self.repo = settings, repo
        self.port = settings.get("PORT", "8642")
        self.proc: subprocess.Popen | None = None

    def ensure(self, say) -> None:
        if healthy(self.port):
            return
        wait_s = int(self.settings.get("MAX_WAIT_SECONDS", "600"))
        owner = port_owner(self.port)
        if owner and owner.lower() == "llama-server":
            say("her model is already loading")   ## Someone else's server: waited for, never stopped here
        elif owner:
            raise RuntimeError(f"Port {self.port} is used by another program ({owner}). Close it, or change PORT "
                               "in coco.bat and BASE_URL in src/loop/agent.py.")
        else:
            exe = find_server(self.repo)
            if not exe:
                raise RuntimeError("Couldn't find llama-server.exe. Put the llama.cpp release folder "
                                   "(llama-...-bin-win-...) next to coco.bat.")
            if self.settings.get("SLOTS"):   ## --slot-save-path: llama-server doesn't create it
                Path(self.settings["SLOTS"]).mkdir(parents=True, exist_ok=True)
            env = dict(os.environ)
            for key in ("GGML_OP_OFFLOAD_MIN_BATCH",):
                if key in self.settings:
                    env[key] = self.settings[key]
            self.proc = subprocess.Popen(f'"{exe}" {self.settings.get("LLAMA_ARGS", "")}', cwd=self.repo, env=env,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        start = time.monotonic()
        while not healthy(self.port):
            if self.proc and self.proc.poll() is not None:
                raise RuntimeError("llama-server stopped while loading her model. See logs/llama-server.log.")
            waited = int(time.monotonic() - start)
            if waited > wait_s:
                raise RuntimeError(f"Her model wasn't ready after {wait_s} s. See logs/llama-server.log.")
            say(f"loading her model ({waited} s; a first run downloads it)")
            time.sleep(2)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def start_web_search() -> None:
    """The coco-searxng container, if Docker is running (best effort, as in coco.bat)."""
    try:
        subprocess.run(["docker", "start", "coco-searxng"], capture_output=True, timeout=30, creationflags=NO_WINDOW,
                       check=False)
    except Exception:
        pass


## ---------- taskbar identity, shortcuts, one copy ----------
def relaunch_command() -> str:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else sys.executable}" "{Path(__file__).resolve()}"'


def set_process_identity() -> None:
    """Before any window: the taskbar groups her windows as "Coco", not as Python."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def set_window_identity(hwnd: int) -> None:
    """What a taskbar pin made from her running window relaunches: this app, with her icon and name."""
    try:
        from win32com.propsys import propsys, pscon
        import pythoncom
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        for key, value in ((pscon.PKEY_AppUserModel_ID, APP_ID),
                           (pscon.PKEY_AppUserModel_RelaunchCommand, relaunch_command()),
                           (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, "Coco"),
                           (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{ICON},0")):
            store.SetValue(key, propsys.PROPVARIANTType(value, pythoncom.VT_LPWSTR))
        store.Commit()
    except Exception:
        pass   ## Without pywin32 she still runs; a pin then may not relaunch her


def make_shortcut(path: Path) -> Path:
    """A .lnk that starts her with no console, with her icon and taskbar identity."""
    import pythoncom
    from win32com.propsys import propsys, pscon
    from win32com.shell import shell
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    link.SetPath(str(pythonw if pythonw.exists() else sys.executable))
    link.SetArguments(f'"{Path(__file__).resolve()}"')
    link.SetWorkingDirectory(str(REPO))
    link.SetIconLocation(str(ICON), 0)
    link.SetDescription("Coco, your assistant")
    store = link.QueryInterface(propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
    store.Commit()
    path.parent.mkdir(parents=True, exist_ok=True)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
    return path


def shortcut_paths(desktop: bool) -> list[Path]:
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Coco.lnk"
    return [start_menu] + ([Path(os.path.expanduser("~")) / "Desktop" / "Coco.lnk"] if desktop else [])


def already_running() -> bool:
    """One Coco at a time. A second start brings the first one's window forward instead."""
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
    if ctypes.get_last_error() != 183:   ## ERROR_ALREADY_EXISTS
        return False
    hwnd = ctypes.windll.user32.FindWindowW(None, "Coco")
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 9)        ## SW_RESTORE
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    return True


## ---------- run ----------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Coco as a desktop app")
    ap.add_argument("--install", action="store_true", help="add a Start Menu shortcut you can pin")
    ap.add_argument("--desktop", action="store_true", help="with --install: a desktop shortcut too")
    ap.add_argument("--uninstall", action="store_true", help="remove the shortcuts")
    ap.add_argument("--text", action="store_true", help="typing only (no mic, no voice)")
    args, rest = ap.parse_known_args(argv)
    if args.install:
        for p in shortcut_paths(args.desktop):
            print(f"Made {make_shortcut(p)}")
        print("Open Start, find Coco, right-click > Pin to taskbar (or start her and pin her taskbar icon).")
        return 0
    if args.uninstall:
        for p in shortcut_paths(desktop=True):
            if p.exists():
                p.unlink()
                print(f"Removed {p}")
        return 0

    os.chdir(REPO)   ## notes/, memory.md and logs/ are the repo's, as with coco.bat
    if sys.stdout is None:   ## pythonw: no console, so what she'd print goes to a log
        (REPO / "logs").mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(REPO / "logs" / "coco-app.log", "a", encoding="utf-8", buffering=1)
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("COCO_EXAMPLES", "all")   ## As coco.bat sets it
    if already_running():
        return 0
    set_process_identity()

    sys.path.insert(0, str(LOOP))
    import agent
    import window
    settings = bat_settings(BAT.read_text(encoding="utf-8")) if BAT.exists() else {}
    server = Server(settings)

    def prepare(say) -> None:
        say("starting web search")
        start_web_search()
        server.ensure(say)

    app_args = agent.parse_args(["--window"] + ([] if args.text else ["--voice"]) + rest)
    try:
        return window.main(app_args, prepare=prepare, identify=set_window_identity, icon=str(ICON))
    finally:
        server.stop()


if __name__ == "__main__":
    sys.exit(main())
