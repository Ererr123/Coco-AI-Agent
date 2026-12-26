"""
Unit tests for src/loop/servers/system_server.py and its mcp_servers.json entry.

Uses fake SystemBackend, open_url_fn, and launch_fn — never opens real apps, URLs,
folders, or manipulates real windows.

    python -m unittest src.loop.tests.test_system_server -v
"""

import ctypes
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
SERVERS = LOOP / "servers"
MCP_CONFIG = LOOP / "mcp_servers.json"

for p in (str(LOOP), str(SERVERS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import system_server  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from system_server import (  # noqa: E402
    KEYEVENTF_KEYUP,
    MEDIA_KEYS,
    AppWindow,
    SystemBackend,
    Win32SystemBackend,
    build_server,
    compute_snap_rect,
    validate_url,
)


def _call_tool(server, tool_name: str, **kwargs) -> str:
    tool = server._tool_manager._tools[tool_name]
    return tool.fn(**kwargs)


class _FakeSystemBackend(SystemBackend):
    def __init__(self, windows: list[AppWindow] | None = None, work_area=(0, 0, 1920, 1032)):
        self.windows = list(windows or [])
        self.work_area = work_area
        self.status_payload = {
            "battery": "82% (charging / AC)",
            "cpu_percent": 14.5,
            "ram_used_bytes": 8 * 1024**3,
            "ram_total_bytes": 16 * 1024**3,
            "ram_percent": 50.0,
            "disk_free_bytes": 120 * 1024**3,
            "disk_total_bytes": 512 * 1024**3,
            "disk_target": "C:",
            "network": "Connected (192.168.1.10)",
        }
        self.calls: list[tuple] = []

    def system_status(self) -> dict:
        self.calls.append(("system_status",))
        return dict(self.status_payload)

    def list_windows(self) -> list[AppWindow]:
        self.calls.append(("list_windows",))
        return list(self.windows)

    def focus_window(self, handle: int) -> None:
        self.calls.append(("focus_window", handle))

    def set_window_state(self, handle: int, state: str) -> None:
        self.calls.append(("set_window_state", handle, state))

    def move_window(self, handle: int, rect: tuple[int, int, int, int]) -> None:
        self.calls.append(("move_window", handle, rect))

    def monitor_work_area(self, handle: int) -> tuple[int, int, int, int]:
        self.calls.append(("monitor_work_area", handle))
        return self.work_area

    def send_media_key(self, action: str) -> None:
        self.calls.append(("send_media_key", action))

    def open_folder(self, path: Path) -> None:
        self.calls.append(("open_folder", path))


class SystemServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.profile = Path(self.tmp.name).resolve() / "user"
        self.outside = Path(self.tmp.name).resolve() / "outside"
        self.docs = self.profile / "Documents"
        self.docs.mkdir(parents=True, exist_ok=True)
        self.outside.mkdir(parents=True, exist_ok=True)

        self.windows = [
            AppWindow(handle=101, title="Inbox - Mail", app="chrome.exe", rect=(0, 0, 1200, 800), minimized=False),
            AppWindow(handle=202, title="notes.txt - Notepad", app="notepad.exe", rect=(10, 10, 600, 400), minimized=True),
            AppWindow(handle=303, title="Coco - Assistant", app="python.exe", rect=(50, 50, 700, 500), minimized=False, own=True),
        ]
        self.backend = _FakeSystemBackend(windows=self.windows, work_area=(0, 0, 1920, 1032))
        self.opened_urls: list[str] = []
        self.launched_argv: list[list[str]] = []
        self.server = build_server(
            backend=self.backend,
            profile_dir=self.profile,
            open_url_fn=lambda url: (self.opened_urls.append(url), True)[1],
            launch_fn=lambda argv: self.launched_argv.append(argv),
        )

    def tearDown(self):
        self.tmp.cleanup()

    # ── 1. system_status ────────────────────────────────────────────────────

    def test_system_status_structured_fields_and_desktop_unavailable(self):
        out = _call_tool(self.server, "system_status")
        self.assertIn("Battery: 82% (charging / AC)", out)
        self.assertIn("CPU: 14.5%", out)
        self.assertIn("RAM: 8.0 GB / 16.0 GB (50%)", out)
        self.assertIn("Disk free (C:): 120.0 GB / 512.0 GB", out)
        self.assertIn("Network: Connected (192.168.1.10)", out)

        # Desktop/AC fallback when battery/CPU/RAM unavailable
        self.backend.status_payload = {
            "battery": "Unavailable (desktop or AC power)",
            "cpu_percent": None,
            "network": "Local/loopback only",
        }
        out2 = _call_tool(self.server, "system_status")
        self.assertIn("Battery: Unavailable (desktop or AC power)", out2)
        self.assertIn("CPU: Unavailable", out2)
        self.assertIn("RAM: Unavailable", out2)
        self.assertIn("Disk free: Unavailable", out2)
        self.assertIn("Network: Local/loopback only", out2)

    def test_win32_system_status_fallback_without_psutil(self):
        if sys.platform != "win32":
            self.skipTest("Win32 fallback test only runs on Windows")
        backend = Win32SystemBackend(self.profile)
        with mock.patch.dict(sys.modules, {"psutil": None}):
            with mock.patch.object(backend, "_cpu_percent_win32", return_value=12.3):
                status = backend.system_status()
        self.assertIn("battery", status)
        self.assertEqual(status["cpu_percent"], 12.3)
        self.assertIn("disk_free_bytes", status)
        self.assertIn("disk_total_bytes", status)
        self.assertIn("network", status)

    # ── 2. list_app_windows & shell/own filtering ───────────────────────────

    def test_list_app_windows_formatted_output(self):
        out = _call_tool(self.server, "list_app_windows")
        self.assertIn("1. chrome.exe: 'Inbox - Mail'", out)
        self.assertIn("2. notepad.exe: 'notes.txt - Notepad' (minimized)", out)
        self.assertIn("3. python.exe: 'Coco - Assistant' (Coco's own window)", out)
        self.assertIn("list_app_windows", self.server._tool_manager._tools)
        self.assertNotIn("list_windows", self.server._tool_manager._tools)

    def test_win32_window_info_filters_shell_classes_and_marks_own_title(self):
        backend = Win32SystemBackend(self.profile)
        fake_api = mock.MagicMock()
        fake_api.user32.IsWindowVisible.return_value = True
        fake_api.user32.IsIconic.return_value = False
        fake_api.dwmapi.DwmGetWindowAttribute.return_value = 0

        # Shell class window (Progman) must be filtered out
        def get_class_shell(_hwnd, buf, _size):
            buf.value = "Progman"
            return len("Progman")

        fake_api.user32.GetClassNameW.side_effect = get_class_shell
        self.assertIsNone(backend._window_info(fake_api, 1, 999))

        # Regular window matching OWN_TITLE must be tagged own=True
        def get_class_app(_hwnd, buf, _size):
            buf.value = "ConsoleWindowClass"
            return len("ConsoleWindowClass")

        def get_title(_hwnd, buf, _size):
            buf.value = "Coco - Chat"
            return len("Coco - Chat")

        fake_api.user32.GetClassNameW.side_effect = get_class_app
        fake_api.user32.GetWindowTextLengthW.return_value = len("Coco - Chat")
        fake_api.user32.GetWindowTextW.side_effect = get_title
        fake_api.user32.GetWindowThreadProcessId.return_value = 0

        info = backend._window_info(fake_api, 42, 999)
        self.assertIsNotNone(info)
        self.assertTrue(info.own)
        self.assertEqual(info.title, "Coco - Chat")

    # ── 3. manage_window & compute_snap_rect ────────────────────────────────

    def test_compute_snap_rect_math_on_rc_work_including_secondary_monitor(self):
        primary = (0, 0, 1920, 1032)  # excludes 48px taskbar
        self.assertEqual(compute_snap_rect(primary, "snap_left"), (0, 0, 960, 1032))
        self.assertEqual(compute_snap_rect(primary, "snap_right"), (960, 0, 1920, 1032))
        self.assertEqual(compute_snap_rect(primary, "snap_full"), (0, 0, 1920, 1032))

        # Negative offset left secondary monitor
        secondary = (-1920, 0, 0, 1040)
        self.assertEqual(compute_snap_rect(secondary, "snap_left"), (-1920, 0, -960, 1040))
        self.assertEqual(compute_snap_rect(secondary, "snap_right"), (-960, 0, 0, 1040))
        self.assertEqual(compute_snap_rect(secondary, "snap_full"), (-1920, 0, 0, 1040))

    def test_manage_window_actions(self):
        _call_tool(self.server, "manage_window", target="chrome", action="focus")
        self.assertIn(("focus_window", 101), self.backend.calls)

        _call_tool(self.server, "manage_window", target="chrome", action="minimize")
        self.assertIn(("set_window_state", 101, "minimize"), self.backend.calls)

        _call_tool(self.server, "manage_window", target="chrome", action="maximize")
        self.assertIn(("set_window_state", 101, "maximize"), self.backend.calls)

        self.backend.calls.clear()
        _call_tool(self.server, "manage_window", target="notepad", action="snap_left")
        self.assertEqual(
            self.backend.calls,
            [
                ("list_windows",),
                ("monitor_work_area", 202),
                ("set_window_state", 202, "restore"),
                ("move_window", 202, (0, 0, 960, 1032)),
            ],
        )

        self.backend.calls.clear()
        _call_tool(self.server, "manage_window", target="notepad", action="snap_right")
        self.assertIn(("move_window", 202, (960, 0, 1920, 1032)), self.backend.calls)

        self.backend.calls.clear()
        _call_tool(self.server, "manage_window", target="notepad", action="snap_full")
        self.assertIn(("move_window", 202, (0, 0, 1920, 1032)), self.backend.calls)

    def test_manage_window_restore_action(self):
        out = _call_tool(self.server, "manage_window", target="notepad", action="restore")
        self.assertIn("restore", out.lower())
        self.assertIn(("set_window_state", 202, "restore"), self.backend.calls)

    def test_manage_window_rejects_missing_ambiguous_and_unknown_action(self):
        with self.assertRaises(ToolError):
            _call_tool(self.server, "manage_window", target="nonexistent", action="focus")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "manage_window", target="chrome", action="explode")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "manage_window", target="", action="focus")

        # Ambiguous target matching multiple windows
        self.backend.windows.append(
            AppWindow(handle=404, title="Docs - Chrome", app="chrome.exe", rect=(0, 0, 800, 600), minimized=False)
        )
        with self.assertRaises(ToolError) as ctx:
            _call_tool(self.server, "manage_window", target="chrom", action="focus")
        self.assertIn("ambiguous", str(ctx.exception).lower())

    # ── 4. open_app ─────────────────────────────────────────────────────────

    def test_open_app_allowlist_and_rejections(self):
        out = _call_tool(self.server, "open_app", name="Notepad")
        self.assertIn("Launched 'notepad'", out)
        self.assertEqual(self.launched_argv, [["notepad.exe"]])

        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_app", name="powershell")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_app", name=r"C:\Windows\System32\cmd.exe")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_app", name="")

    # ── 5. open_folder ──────────────────────────────────────────────────────

    def test_open_folder_enforces_profile_containment(self):
        out = _call_tool(self.server, "open_folder", path=str(self.docs))
        self.assertIn(str(self.docs), out)
        self.assertIn(("open_folder", self.docs), self.backend.calls)

        # Relative folder inside profile allowed
        self.backend.calls.clear()
        _call_tool(self.server, "open_folder", path="Documents")
        self.assertIn(("open_folder", self.docs), self.backend.calls)

        # Traversal and outside paths rejected
        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_folder", path="Documents/../../outside")
        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_folder", path=str(self.outside))
        with self.assertRaises(ToolError):
            _call_tool(self.server, "open_folder", path="")

    # ── 6. open_url ─────────────────────────────────────────────────────────

    def test_open_url_allows_http_https_and_rejects_dangerous_schemes(self):
        self.assertEqual(validate_url("https://example.com/path"), "https://example.com/path")
        self.assertEqual(validate_url("http://localhost:8080"), "http://localhost:8080")

        out = _call_tool(self.server, "open_url", url="https://example.com")
        self.assertIn("https://example.com", out)
        self.assertEqual(self.opened_urls, ["https://example.com"])

        for bad in (
            "file:///C:/Windows/System32/calc.exe",
            "javascript:alert(1)",
            "cmd://calc",
            "data:text/html,<h1>hi</h1>",
            "example.com",
            "https://",
            "",
        ):
            with self.subTest(bad_url=bad):
                with self.assertRaises(ToolError):
                    _call_tool(self.server, "open_url", url=bad)

    # ── 7. media_control ────────────────────────────────────────────────────

    def test_media_control_valid_actions_and_vk_dispatch(self):
        expected_vks = {
            "play_pause": 0xB3,
            "next": 0xB0,
            "prev": 0xB1,
            "mute": 0xAD,
            "volume_up": 0xAF,
            "volume_down": 0xAE,
        }
        self.assertEqual(MEDIA_KEYS, expected_vks)

        for action, vk in expected_vks.items():
            with self.subTest(action=action):
                out = _call_tool(self.server, "media_control", action=action)
                self.assertIn(action, out)
                self.assertIn(("send_media_key", action), self.backend.calls)

                # Verify Win32SystemBackend dispatches exact key-down + key-up VK codes
                backend = Win32SystemBackend(self.profile)
                fake_api = mock.MagicMock()
                with mock.patch.object(backend, "_require_api", return_value=fake_api):
                    backend.send_media_key(action)
                self.assertEqual(
                    fake_api.user32.keybd_event.call_args_list,
                    [
                        mock.call(vk, 0, 0, 0),
                        mock.call(vk, 0, KEYEVENTF_KEYUP, 0),
                    ],
                )

        with self.assertRaises(ToolError):
            _call_tool(self.server, "media_control", action="invalid_action")

    # ── 8. Static safety guard ──────────────────────────────────────────────

    def test_static_safety_no_windll_or_shell_true(self):
        src = (SERVERS / "system_server.py").read_text(encoding="utf-8")
        # Private WinDLL handles must be used instead of global ctypes.windll
        self.assertNotIn("ctypes.windll", src)
        self.assertNotIn("shell=True", src)
        self.assertNotIn("cmd.exe", src.lower())
        self.assertNotIn("powershell", src.lower())

    # ── 9. mcp_servers.json configuration check ─────────────────────────────

    def test_mcp_servers_json_system_entry_and_no_collision_with_screen(self):
        config = json.loads(MCP_CONFIG.read_text(encoding="utf-8"))
        self.assertIn("system", config["servers"])
        entry = config["servers"]["system"]
        self.assertIs(entry.get("enabled"), False)
        self.assertIs(entry.get("log_payloads"), False)
        self.assertIs(entry.get("untrusted_content"), True)

        # Tool group should be lazy (no always: true)
        self.assertIn("system", config["tool_groups"])
        self.assertNotIn("always", config["tool_groups"]["system"])
        self.assertEqual(config["tool_groups"]["system"]["servers"], ["system"])

        # Confirm no collision between screen.list_windows and system.list_app_windows
        screen_tools = set(config["servers"]["screen"]["tools"].keys())
        system_tools = set(entry["tools"].keys())
        self.assertIn("list_windows", screen_tools)
        self.assertIn("list_app_windows", system_tools)
        self.assertNotIn("list_windows", system_tools)
        self.assertEqual(screen_tools & system_tools, set())

        # Allowlist matches registered tools on system_server
        server_tools = set(self.server._tool_manager._tools.keys())
        self.assertEqual(system_tools, server_tools)


if __name__ == "__main__":
    unittest.main()
