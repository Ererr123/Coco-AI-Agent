"""
Tests for screen_server.py with a fake desktop: no screen, packages or OCR engine needed.

    python -m unittest tests.test_screen_server -v     (from src/loop)
"""
import asyncio
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP), str(LOOP / "servers")]
import screen_server as ss  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

MONITOR = (0, 0, 1920, 1040)
COCO = ss.Window(1, "Coco - python src\\loop\\agent.py", "WindowsTerminal.exe", (0, 0, 1100, 600), False, own=True)
CHROME = ss.Window(2, "Budget - Google Sheets - Google Chrome", "chrome.exe", (-8, -8, 1928, 1048), False)
NOTEPAD = ss.Window(3, "todo.txt - Notepad", "Notepad.exe", (100, 100, 900, 700), False)
DISCORD = ss.Window(4, "Discord", "Discord.exe", (0, 0, 0, 0), True)
GAME = ss.Window(5, "Some Game", "game.exe", (0, 0, 800, 600), False)


class FakeDesktop:
    def __init__(self, windows=(COCO, CHROME, NOTEPAD, DISCORD), texts=("File", "Edit", "eggs, milk"),
                 focused="Edit 'Text editor'", ocr=None, controls_error=None, shot_error=None, blank=()):
        self._windows, self.texts, self.focused = list(windows), list(texts), focused
        self.ocr_by_size = ocr or {}
        self.controls_error, self.shot_error, self.blank = controls_error, shot_error, set(blank)
        self.captured, self.shots, self.read_controls = [], [], []
        self.slow_controls = 0

    def windows(self):
        return self._windows

    def foreground(self):
        return self._windows[0] if self._windows else None

    def control_texts(self, window, max_items=None, seconds=None):
        self.read_controls.append(window.handle)
        if self.slow_controls:
            import time
            time.sleep(self.slow_controls)
        if self.controls_error:
            raise self.controls_error
        return self.focused, self.texts

    def capture(self, window):
        if self.shot_error:
            raise self.shot_error
        self.captured.append(window.handle)
        if window.minimized or window.handle in self.blank:
            return None
        w, h = window.rect[2] - window.rect[0], window.rect[3] - window.rect[1]
        return bytes([10, 20, 30, 255]) * (w * h), w, h

    def monitor_of(self, window):
        return MONITOR

    def screenshot(self, rect):
        self.shots.append(rect)
        return b"\0" * 4, rect[2] - rect[0], rect[3] - rect[1]

    def screenshot_png(self, rect):
        self.shots.append(rect)
        return b"fake png"

    async def ocr(self, bgra, width, height):
        return self.ocr_by_size.get((width, height), [f"text of a {width}x{height} image"])


class FakeWorker:
    def __init__(self, answer="A red error dialog: 'Disk full'.", error=None):
        self.answer, self.error, self.asked = answer, error, []

    async def ask(self, png, question):
        self.asked.append((png, question))
        if self.error:
            raise self.error
        return self.answer


def read(desktop, target=""):
    return asyncio.run(ss.read_screen_text(desktop, target))


def look(desktop, worker, question="what does this say?", target=""):
    return asyncio.run(ss.look_at_screen(desktop, worker, question, target))


class OwnWindow(unittest.TestCase):
    def test_coco_console_titles_are_recognised(self):
        for title in ("Coco", "Coco - python src\\loop\\agent.py", "Administrator: Coco", "coco"):
            self.assertTrue(ss.OWN_TITLE.match(title), title)

    def test_other_titles_are_not(self):
        for title in ("Cocoa docs - Google Chrome", "My Coco notes.txt - Notepad", "Coconut"):
            self.assertFalse(ss.OWN_TITLE.match(title), title)


class Targeting(unittest.TestCase):
    def test_default_skips_cocos_own_console(self):
        window, where = ss._resolve(FakeDesktop(), "")
        self.assertIs(window, CHROME)
        self.assertIn("the window you were using", where)

    def test_default_skips_minimized_windows(self):
        window, _ = ss._resolve(FakeDesktop(windows=(COCO, DISCORD, NOTEPAD)), "")
        self.assertIs(window, NOTEPAD)

    def test_name_matches_title_or_app_any_case(self):
        self.assertIs(ss._resolve(FakeDesktop(), "notepad")[0], NOTEPAD)
        self.assertIs(ss._resolve(FakeDesktop(), "CHROME.EXE")[0], CHROME)
        self.assertIs(ss._resolve(FakeDesktop(), "budget")[0], CHROME)

    def test_name_prefers_other_windows_over_cocos(self):
        coco_chrome = ss.Window(9, "Coco", "chrome.exe", (0, 0, 10, 10), False, own=True)
        self.assertIs(ss._resolve(FakeDesktop(windows=(coco_chrome, CHROME)), "chrome")[0], CHROME)

    def test_several_matches_are_named(self):
        other = ss.Window(6, "Docs - Google Chrome", "chrome.exe", (0, 0, 500, 500), False)
        _, where = ss._resolve(FakeDesktop(windows=(COCO, CHROME, other)), "chrome")
        self.assertIn("also matching", where)
        self.assertIn("Docs - Google Chrome", where)

    def test_no_match_lists_open_windows(self):
        with self.assertRaises(ToolError) as e:
            ss._resolve(FakeDesktop(), "spotify")
        self.assertIn("Notepad.exe", str(e.exception))
        self.assertNotIn("WindowsTerminal", str(e.exception))   ## Coco's own window isn't offered

    def test_only_coco_open_is_an_error(self):
        with self.assertRaises(ToolError):
            ss._resolve(FakeDesktop(windows=(COCO,)), "")


class ListWindows(unittest.TestCase):
    def test_lists_front_to_back_with_notes(self):
        text = ss.list_windows(FakeDesktop())
        self.assertIn("1. WindowsTerminal.exe", text)
        self.assertIn("Coco's own window", text)
        self.assertIn("2. chrome.exe: 'Budget - Google Sheets - Google Chrome' (the one the user was using)", text)
        self.assertIn("4. Discord.exe: 'Discord' (minimized)", text)

    def test_empty_desktop(self):
        self.assertIn("No open windows", ss.list_windows(FakeDesktop(windows=())))


class WindowText(unittest.TestCase):
    def test_reads_a_background_window_by_name(self):
        desktop = FakeDesktop()
        text = ss.window_text(desktop, "notepad")
        self.assertEqual(desktop.read_controls, [NOTEPAD.handle])
        self.assertIn("Window: Notepad.exe: 'todo.txt - Notepad'", text)
        self.assertIn("- eggs, milk", text)

    def test_works_on_minimized_windows(self):
        text = ss.window_text(FakeDesktop(), "discord")
        self.assertIn("(minimized)", text)
        self.assertIn("- eggs, milk", text)

    def test_missing_uiautomation_still_names_the_window(self):
        text = ss.window_text(FakeDesktop(controls_error=ToolError("uiautomation is not installed")))
        self.assertIn("chrome.exe", text)
        self.assertIn("Control text unavailable: uiautomation is not installed", text)

    def test_uia_crash_is_reported_not_raised(self):
        self.assertIn("UI Automation failed: RuntimeError",
                      ss.window_text(FakeDesktop(controls_error=RuntimeError("COM went away"))))

    def test_no_control_text_points_to_ocr(self):
        self.assertIn("read_screen_text", ss.window_text(FakeDesktop(texts=())))

    def test_screen_and_all_are_refused(self):
        for target in ("screen", "all"):
            with self.assertRaises(ToolError):
                ss.window_text(FakeDesktop(), target)

    def test_long_results_are_capped(self):
        text = ss.window_text(FakeDesktop(texts=[f"item {i} " + "x" * 200 for i in range(100)]))
        self.assertLessEqual(len(text), ss.MAX_TEXT_CHARS + 20)
        self.assertTrue(text.endswith("[...cut off...]"))


class ReadScreenText(unittest.TestCase):
    def test_current_reads_the_window_behind_coco(self):
        desktop = FakeDesktop()
        text = read(desktop, "current")
        self.assertEqual(desktop.captured, [CHROME.handle])   ## captured directly, not a screen crop
        self.assertEqual(desktop.shots, [])
        self.assertIn("the window you were using, chrome.exe", text)
        self.assertIn("text of a 1936x1056 image", text)

    def test_background_window_by_name(self):
        desktop = FakeDesktop()
        self.assertIn("Notepad.exe", read(desktop, "notepad"))
        self.assertEqual(desktop.captured, [NOTEPAD.handle])

    def test_minimized_window_falls_back_to_control_text(self):
        desktop = FakeDesktop()
        text = read(desktop, "discord")
        self.assertIn("Minimized, so OCR can't see it", text)
        self.assertIn("- eggs, milk", text)
        self.assertEqual(desktop.captured, [])

    def test_blank_capture_is_explained(self):
        with self.assertRaises(ToolError) as e:
            read(FakeDesktop(windows=(GAME,), blank={GAME.handle}), "current")
        self.assertIn("target='screen'", str(e.exception))

    def test_screen_grabs_the_whole_monitor(self):
        desktop = FakeDesktop()
        self.assertIn("the whole screen", read(desktop, "screen"))
        self.assertEqual(desktop.shots, [MONITOR])

    def test_no_text_says_so(self):
        self.assertIn("No text found", read(FakeDesktop(ocr={(1936, 1056): ["  ", ""]}), "current"))

    def test_capture_crash_becomes_tool_error(self):
        with self.assertRaises(ToolError):
            read(FakeDesktop(shot_error=OSError("GDI failed")), "current")


class ReadAll(unittest.TestCase):
    def test_everything_is_the_default(self):
        for target in ("", "  ", "all", "everything"):
            self.assertIn("Text from every open window", read(FakeDesktop(), target), target)

    def test_reads_every_window_but_coco(self):
        desktop = FakeDesktop()
        text = read(desktop)
        self.assertEqual(desktop.captured, [CHROME.handle, NOTEPAD.handle])
        self.assertIn("== chrome.exe", text)
        self.assertIn("== Notepad.exe", text)
        self.assertNotIn("== WindowsTerminal", text)
        self.assertLess(text.index("== chrome.exe"), text.index("== Notepad.exe"))   ## front to back

    def test_minimized_windows_are_read_from_their_controls(self):
        desktop = FakeDesktop()
        text = read(desktop)
        self.assertIn("== Discord.exe: 'Discord' (minimized) ==\nFile | Edit | eggs, milk", text)
        self.assertEqual(desktop.read_controls, [DISCORD.handle])
        self.assertNotIn(DISCORD.handle, desktop.captured)

    def test_minimized_reading_stops_at_the_time_budget(self):
        minimized = [ss.Window(200 + i, f"Min {i}", "app.exe", (0, 0, 0, 0), True) for i in range(10)]
        desktop = FakeDesktop(windows=minimized)
        desktop.slow_controls = 0.05
        old = ss.MINIMIZED_SECONDS
        ss.MINIMIZED_SECONDS = 0.12
        try:
            text = read(desktop)
        finally:
            ss.MINIMIZED_SECONDS = old
        self.assertLess(len(desktop.read_controls), 10)
        self.assertIn("Not read (too many windows", text)
        self.assertIn("Min 9", text)

    def test_many_minimized_windows_never_overflow(self):
        ## Real desktops have a dozen minimized windows: the ones that don't fit are named, not cut off
        visible = [ss.Window(400 + i, f"Win {i}", "app.exe", (0, 0, 800, 600), False) for i in range(4)]
        minimized = [ss.Window(500 + i, f"Min {i}", "app.exe", (0, 0, 0, 0), True) for i in range(15)]
        desktop = FakeDesktop(windows=visible + minimized, texts=["x" * 400],
                              ocr={(800, 600): ["word " * 50] * 100})
        text = read(desktop)
        self.assertLessEqual(len(text), ss.MAX_TEXT_CHARS)
        self.assertFalse(text.endswith("[...cut off...]"))
        self.assertIn("Not read (too many windows", text)
        self.assertIn("more (list_windows shows them all)", text)

    def test_visible_windows_share_the_budget(self):
        long = {(800, 600): ["word " * 50] * 100}
        many = [ss.Window(300 + i, f"Win {i}", "app.exe", (0, 0, 800, 600), False) for i in range(8)]
        text = read(FakeDesktop(windows=many, ocr=long))
        self.assertLessEqual(len(text), ss.MAX_TEXT_CHARS + 20)
        self.assertIn("Win 7", text)   ## the last window still gets its share

    def test_one_unreadable_window_doesnt_stop_the_rest(self):
        text = read(FakeDesktop(windows=(GAME, NOTEPAD), blank={GAME.handle}))
        self.assertIn("== game.exe: 'Some Game' ==\n(not readable", text)
        self.assertIn("text of a 800x600 image", text)

    def test_each_window_is_cut_short(self):
        long = {(800, 600): ["word " * 50] * 100}
        text = read(FakeDesktop(windows=(NOTEPAD,), ocr=long), "all")
        self.assertIn("read it by name", text)
        self.assertLess(len(text), ss.MAX_CHARS_PER_WINDOW + 400)

    def test_window_limit(self):
        many = [ss.Window(100 + i, f"Win {i}", "app.exe", (0, 0, 100, 100), False) for i in range(12)]
        text = read(FakeDesktop(windows=many), "all")
        self.assertEqual(text.count("\n== "), ss.MAX_WINDOWS_ALL)
        self.assertIn("Not read (too many windows", text)


class LookAtScreen(unittest.TestCase):
    def test_sends_captured_window_and_question(self):
        desktop, worker = FakeDesktop(), FakeWorker()
        text = look(desktop, worker, "  what's   this error? ", "notepad")
        png, question = worker.asked[0]
        self.assertTrue(png.startswith(b"\x89PNG"))   ## real PNG made from the captured pixels
        self.assertEqual(question, "what's this error?")
        self.assertEqual(desktop.captured, [NOTEPAD.handle])
        self.assertIn("Looked at Notepad.exe", text)
        self.assertIn("Disk full", text)

    def test_screen_target_uses_a_screenshot(self):
        desktop, worker = FakeDesktop(), FakeWorker()
        self.assertIn("the whole screen", look(desktop, worker, target="screen"))
        self.assertEqual(worker.asked[0][0], b"fake png")

    def test_possible_minor_adds_the_note(self):
        for answer in ("A girl who looks about 15 in a bikini. She might be under 18.",
                       "A teenager laughing on a beach.", "Two kids on a swing.",
                       "A 12-year-old holding a trophy.", "She may be underage.",
                       "A nude woman on a bed. A small winged cherub holds a mirror. The cherub looks like an adult.",
                       "Venus rises from the sea; cupids fly above her.", "A woman holding a baby.",
                       "A young girl kneels by a chest in the background."):
            self.assertIn(ss.MINOR_NOTE, look(FakeDesktop(), FakeWorker(answer), target="screen"), answer)

    def test_agent_recognizes_the_note(self):
        import agent
        self.assertIn(agent.MINOR_NOTE_MARK, ss.MINOR_NOTE)   ## The agent's reply guard keys on this text

    def test_adults_get_no_note(self):
        for answer in ("An adult woman with red hair, nude, standing on a shell. She is an adult.",
                       "A woman in her late twenties in a turtleneck.", "An 18-year-old graduate in a gown.",
                       "A spreadsheet with 15 rows.", "A woman in a baby blue sundress.",
                       "An adult woman in a babydoll nightie.", "A young woman reading a book."):
            self.assertNotIn(ss.MINOR_NOTE, look(FakeDesktop(), FakeWorker(answer), target="screen"), answer)

    def test_all_is_refused(self):
        with self.assertRaises(ToolError):
            look(FakeDesktop(), FakeWorker(), target="all")

    def test_minimized_is_refused(self):
        with self.assertRaises(ToolError):
            look(FakeDesktop(), FakeWorker(), target="discord")

    def test_empty_question_is_refused_before_any_capture(self):
        desktop = FakeDesktop()
        with self.assertRaises(ToolError):
            look(desktop, FakeWorker(), "   ")
        self.assertEqual(desktop.captured, [])

    def test_worker_errors_pass_through(self):
        with self.assertRaises(ToolError):
            look(FakeDesktop(), FakeWorker(error=ToolError("The vision model isn't downloaded.")))

    def test_empty_answer_is_an_error(self):
        with self.assertRaises(ToolError):
            look(FakeDesktop(), FakeWorker(answer=""))

    def test_long_questions_are_cut(self):
        worker = FakeWorker()
        look(FakeDesktop(), worker, "x" * 2000)
        self.assertEqual(len(worker.asked[0][1]), 500)


class FindCached(unittest.TestCase):
    def test_finds_file_in_hf_cache_snapshot(self):
        with tempfile.TemporaryDirectory() as hub:
            snap = Path(hub, "models--org--Repo-GGUF", "snapshots", "abc123")
            snap.mkdir(parents=True)
            (snap / "model.gguf").write_bytes(b"x")
            old = os.environ.get("HF_HUB_CACHE")
            os.environ["HF_HUB_CACHE"] = hub
            try:
                self.assertEqual(ss.find_cached("org/Repo-GGUF", "model.gguf"), str(snap / "model.gguf"))
                self.assertIsNone(ss.find_cached("org/Repo-GGUF", "missing.gguf"))
                self.assertIsNone(ss.find_cached("org/Other", "model.gguf"))
            finally:
                if old is None:
                    os.environ.pop("HF_HUB_CACHE")
                else:
                    os.environ["HF_HUB_CACHE"] = old


class Worker(unittest.TestCase):
    def test_health_ignores_servers_it_didnt_start(self):
        ## Another Coco's vision server answering on the port must not count as ours
        worker = ss.VisionWorker(None, None)
        worker.port = 1
        self.assertFalse(worker._healthy())

    def test_find_llama_server_picks_latest_sorted_match(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("llama-b100-win", "llama-b200-win", "llama-b300-empty"):
                (Path(d) / name).mkdir()
            for name in ("llama-b100-win", "llama-b200-win"):
                (Path(d) / name / "llama-server.exe").write_bytes(b"")
            expected = str(Path(d) / "llama-b200-win" / "llama-server.exe")
            self.assertEqual(ss.find_llama_server(Path(d)), expected)
            self.assertIsNone(ss.find_llama_server(Path(d) / "missing"))

    def test_command_resolves_explicit_and_omitted_llama_server(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "llama-b999" / "llama-server.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"")
            with mock.patch.object(ss, "find_cached", return_value="fake.gguf"):
                ## (a) Explicit valid path
                w_ok = ss.VisionWorker(str(exe), None)
                w_ok.port = 9999
                self.assertEqual(w_ok._command()[0], str(exe))

                ## (b) Explicit missing path (including empty string)
                for bad in (str(Path(d) / "nope.exe"), ""):
                    with self.assertRaises(ToolError):
                        ss.VisionWorker(bad, None)._command()

                ## (c) Omitted path auto-discovers via find_llama_server
                with mock.patch.object(ss, "find_llama_server", return_value=str(exe)):
                    w_auto = ss.VisionWorker(None, None)
                    w_auto.port = 9999
                    self.assertEqual(w_auto._command()[0], str(exe))

                ## (d) Omitted path with no match raises clear ToolError
                with mock.patch.object(ss, "find_llama_server", return_value=None):
                    with self.assertRaisesRegex(ToolError, "llama-server not found"):
                        ss.VisionWorker(None, None)._command()


class Server(unittest.TestCase):
    def test_exposes_exactly_the_look_only_tools(self):
        server = ss.build_server(FakeDesktop(), FakeWorker())
        names = {t.name for t in asyncio.run(server.list_tools())}
        self.assertEqual(names, {"list_windows", "window_text", "read_screen_text", "look_at_screen", "look_at_image"})


class LookAtImage(unittest.TestCase):
    ## Pictures attached in her window: only files directly in the uploads folder open
    def setUp(self):
        import tempfile
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        self.uploads = os.path.join(self.tmp.name, "uploads")
        os.makedirs(self.uploads)
        Image.new("RGB", (3000, 1000), (10, 20, 30)).save(os.path.join(self.uploads, "ab12-beach.png"))
        Image.new("RGB", (5, 5)).save(os.path.join(self.tmp.name, "outside.png"))

    def tearDown(self):
        self.tmp.cleanup()

    def look(self, worker, file="ab12-beach.png", question="thoughts?"):
        return asyncio.run(ss.look_at_image(self.uploads, worker, file, question))

    def test_looks_at_an_attached_picture_shrunk(self):
        from PIL import Image
        worker = FakeWorker("An adult on a beach.")
        out = self.look(worker)
        self.assertEqual(out, "Looked at the picture 'ab12-beach.png':\nAn adult on a beach.")
        png, question = worker.asked[0]
        self.assertEqual(question, "thoughts?")
        self.assertEqual(max(Image.open(io.BytesIO(png)).size), ss.IMAGE_MAX_PX)

    def test_a_maybe_minor_gets_the_note(self):
        out = self.look(FakeWorker("A kid on a beach."))
        self.assertIn(ss.MINOR_NOTE, out)
        self.assertIn("Looked at ", out)   ## What agent.minor_in_view reads

    def test_nothing_outside_the_folder_opens(self):
        worker = FakeWorker()
        for name in ("../outside.png", "..\\outside.png", os.path.join(self.tmp.name, "outside.png"), "",
                     "missing.png", "."):
            with self.assertRaises(ss.ToolError, msg=name):
                self.look(worker, file=name)
        self.assertEqual(worker.asked, [])
        with self.assertRaises(ss.ToolError):
            asyncio.run(ss.look_at_image(None, worker, "ab12-beach.png", "thoughts?"))


if __name__ == "__main__":
    unittest.main()


class VisionRestart(unittest.TestCase):
    ## Once the vision model died mid-request: start it again and retry once, not "can't see"
    class Proc:
        def __init__(self, alive):
            self.alive = alive
        def poll(self):
            return None if self.alive else 1

    def worker(self, posts):
        test = self
        class W(ss.VisionWorker):
            starts = 0
            async def _ensure_running(self):
                if not (self.proc and self.proc.poll() is None):
                    W.starts += 1
                    self.proc = test.Proc(True)
            def _post(self, png, question):
                result = posts.pop(0)
                if isinstance(result, tuple):      ## ("died", error): it died while answering
                    self.proc = test.Proc(False)
                    raise result[1]
                if isinstance(result, Exception):  ## Still running, just an error
                    raise result
                return result
        w = W(None, None)
        w.idle_task = object()                     ## No idle-stop task in tests
        return w, W

    def test_died_mid_request_is_restarted_and_retried(self):
        import asyncio
        w, W = self.worker([("died", ss.ToolError("The vision model didn't answer (ConnectionError).")), "A cat."])
        self.assertEqual(asyncio.run(w.ask(b"png", "what is it?")), "A cat.")
        self.assertEqual(W.starts, 2)

    def test_error_from_a_live_model_is_not_retried(self):
        import asyncio
        w, _ = self.worker([ss.ToolError("The vision model returned HTTP 500."), "unused"])
        with self.assertRaises(ss.ToolError):
            asyncio.run(w.ask(b"png", "what is it?"))
