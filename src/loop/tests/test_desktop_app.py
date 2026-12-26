"""Coco as a desktop app (desktop_app.py): coco.bat's settings, starting llama-server, the pinnable shortcut."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import desktop_app as da  # noqa: E402

BAT = r'''@echo off
rem set "MODEL=unsloth/old-model"
set "MODEL=mradermacher/new-model"
set "PORT=8642"
set "CONTEXT=16384"
set "GGML_OP_OFFLOAD_MIN_BATCH=512"
set "LLAMA_ARGS=-hf %MODEL% --jinja -c %CONTEXT% --port %PORT% -np 1 --log-file logs\llama-server.log"
if not defined COCO_ARGS (set "COCO_ARGS=--voice" & goto :voice_check)
    set "INDENTED=read"
'''


class SettingsTest(unittest.TestCase):
    def test_reads_coco_bat_like_cmd_does(self):
        s = da.bat_settings(BAT)
        self.assertEqual(s["MODEL"], "mradermacher/new-model")   ## The rem'd alternative is ignored
        self.assertEqual(s["LLAMA_ARGS"], r"-hf mradermacher/new-model --jinja -c 16384 --port 8642 -np 1 "
                                          r"--log-file logs\llama-server.log")
        self.assertNotIn("COCO_ARGS", s)   ## Inside an if: not a setting
        self.assertEqual(s["INDENTED"], "read")   ## An indented plain set is still a setting, as in cmd

    def test_the_real_coco_bat_has_what_the_app_needs(self):
        s = da.bat_settings(da.BAT.read_text(encoding="utf-8"))
        for key in ("MODEL", "PORT", "LLAMA_ARGS", "MAX_WAIT_SECONDS"):
            self.assertIn(key, s)
        self.assertNotIn("%", s["LLAMA_ARGS"])

    def test_finds_the_newest_llama_folder(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("llama-b100-bin-win", "llama-b200-bin-win", "llama-b300-empty"):
                (Path(d) / name).mkdir()
            for name in ("llama-b100-bin-win", "llama-b200-bin-win"):
                (Path(d) / name / "llama-server.exe").write_bytes(b"")
            self.assertEqual(da.find_server(Path(d)).parent.name, "llama-b200-bin-win")
            self.assertIsNone(da.find_server(Path(d) / "nothing"))


class ServerTest(unittest.TestCase):
    def test_a_running_server_is_used_and_never_stopped(self):
        server = da.Server({"PORT": "8642"})
        with mock.patch.object(da, "healthy", return_value=True), mock.patch("subprocess.Popen") as popen:
            server.ensure(lambda d: None)
            popen.assert_not_called()
        server.stop()   ## Nothing started here: nothing to stop

    def test_a_port_taken_by_another_program_is_said_plainly(self):
        server = da.Server({"PORT": "8642"})
        with mock.patch.object(da, "healthy", return_value=False), \
             mock.patch.object(da, "port_owner", return_value="httpd"), mock.patch("subprocess.Popen") as popen:
            with self.assertRaisesRegex(RuntimeError, "httpd"):
                server.ensure(lambda d: None)
            popen.assert_not_called()

    def test_starts_hidden_and_waits_until_healthy(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "llama-b1").mkdir()
            (Path(d) / "llama-b1" / "llama-server.exe").write_bytes(b"")
            server = da.Server({"PORT": "8642", "LLAMA_ARGS": "-np 1", "GGML_OP_OFFLOAD_MIN_BATCH": "512"}, repo=Path(d))
            said = []
            with mock.patch.object(da, "healthy", side_effect=[False, False, True]), \
                 mock.patch.object(da, "port_owner", return_value=None), \
                 mock.patch("subprocess.Popen") as popen, mock.patch("time.sleep"):
                popen.return_value.poll.return_value = None
                server.ensure(said.append)
            cmd = popen.call_args[0][0]
            self.assertTrue(cmd.endswith('llama-server.exe" -np 1'))
            self.assertEqual(popen.call_args.kwargs["creationflags"], da.NO_WINDOW)   ## No console window
            self.assertEqual(popen.call_args.kwargs["env"]["GGML_OP_OFFLOAD_MIN_BATCH"], "512")
            self.assertTrue(any("loading her model" in s for s in said))

    def test_a_server_that_dies_while_loading_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "llama-b1").mkdir()
            (Path(d) / "llama-b1" / "llama-server.exe").write_bytes(b"")
            server = da.Server({"PORT": "8642"}, repo=Path(d))
            with mock.patch.object(da, "healthy", return_value=False), \
                 mock.patch.object(da, "port_owner", return_value=None), \
                 mock.patch("subprocess.Popen") as popen, mock.patch("time.sleep"):
                popen.return_value.poll.return_value = 1
                with self.assertRaisesRegex(RuntimeError, "stopped while loading"):
                    server.ensure(lambda d: None)


@unittest.skipUnless(sys.platform == "win32", "Windows shortcuts")
class ShortcutTest(unittest.TestCase):
    def test_the_shortcut_has_her_identity_icon_and_no_console(self):
        try:
            import pythoncom
            from win32com.propsys import propsys, pscon
            from win32com.shell import shell
        except ImportError:
            self.skipTest("pywin32 not installed")
        with tempfile.TemporaryDirectory() as d:
            path = da.make_shortcut(Path(d) / "Coco.lnk")
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
            self.assertTrue(link.GetPath(0)[0].lower().endswith("pythonw.exe"))
            self.assertIn("desktop_app.py", link.GetArguments())
            self.assertTrue(link.GetIconLocation()[0].endswith("coco.ico"))
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            self.assertEqual(store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue(), da.APP_ID)


class AlreadyRunningTest(unittest.TestCase):
    def _mock_ctypes(self, last_error, hwnd=1234):
        k32 = mock.Mock()
        u32 = mock.Mock()
        u32.FindWindowW.return_value = hwnd
        windll = mock.Mock(user32=u32)
        return k32, u32, windll, last_error

    def test_returns_true_and_focuses_window_on_error_already_exists(self):
        import ctypes
        k32, u32, windll, err = self._mock_ctypes(183, hwnd=42)
        with mock.patch.object(ctypes, "WinDLL", return_value=k32, create=True) as win_dll, \
             mock.patch.object(ctypes, "get_last_error", return_value=err, create=True), \
             mock.patch.object(ctypes, "windll", windll, create=True):
            self.assertTrue(da.already_running())
        win_dll.assert_called_once_with("kernel32", use_last_error=True)
        k32.CreateMutexW.assert_called_once_with(None, False, f"Local\\{da.APP_ID}")
        u32.FindWindowW.assert_called_once_with(None, "Coco")
        u32.ShowWindow.assert_called_once_with(42, 9)
        u32.SetForegroundWindow.assert_called_once_with(42)

    def test_returns_false_when_not_already_running(self):
        import ctypes
        k32, u32, windll, err = self._mock_ctypes(0)
        with mock.patch.object(ctypes, "WinDLL", return_value=k32, create=True) as win_dll, \
             mock.patch.object(ctypes, "get_last_error", return_value=err, create=True), \
             mock.patch.object(ctypes, "windll", windll, create=True):
            self.assertFalse(da.already_running())
        win_dll.assert_called_once_with("kernel32", use_last_error=True)
        u32.FindWindowW.assert_not_called()


if __name__ == "__main__":
    unittest.main()
