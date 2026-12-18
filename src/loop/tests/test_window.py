"""Coco's window logic (window.Core), without a window: input in, events out, approvals only by click."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import window  # noqa: E402
import job_finder as jf  # noqa: E402
from tests.test_job_apply_server import Base as JobBase  # noqa: E402


def fake_turn(reply="Hi, Palmtree.", pieces=("Hi, ", "Palmtree.")):
    def run(text, history, on_text=None, input_mode="text"):
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        for p in pieces:
            on_text(p)
        return reply
    return run


class AvatarTest(unittest.TestCase):
    def test_mouth_opens_with_loudness_and_breaths_stay_shut(self):
        self.assertEqual(window.mouth_open(0.0), 0.0)
        self.assertEqual(window.mouth_open(0.008), 0.0)
        self.assertGreater(window.mouth_open(0.08), window.mouth_open(0.04))
        self.assertEqual(window.mouth_open(0.9), 1.0)

    def test_model_url_only_when_the_file_is_there(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(window, "AVATARS", Path(tmp)):
            with mock.patch.dict("os.environ", {"COCO_AVATAR": ""}):
                self.assertIsNone(window.avatar_url())
                (Path(tmp) / "coco.vrm").write_bytes(b"glTF")
                self.assertEqual(window.avatar_url(), "avatar/coco.vrm")
            with mock.patch.dict("os.environ", {"COCO_AVATAR": "..\\..\\sample.vrm"}):
                (Path(tmp) / "sample.vrm").write_bytes(b"glTF")
                self.assertEqual(window.avatar_url(), "avatar/sample.vrm")   ## A name, never a path

    def test_mascot_shape_is_harmless_without_a_windows_form_or_a_shape(self):
        class NotAForm:
            native = None
        self.assertFalse(window.mascot_backdrop(NotAForm()))      ## No form (or not Windows): she keeps her box
        self.assertFalse(window.set_shape(NotAForm(), [[0, 0, 10, 10]]))
        self.assertFalse(window.set_shape(NotAForm(), []))           ## No shape: never cut her window to nothing
        self.assertFalse(window.set_shape(NotAForm(), [["x", 0]]))   ## Malformed from the page: ignored


class CoreTest(unittest.TestCase):
    def make(self, run_turn=None):
        self.events = []
        return window.Core(self.events.append, run_turn=run_turn or fake_turn())

    def types(self):
        return [e["type"] for e in self.events]

    def test_a_typed_turn_streams_then_ends(self):
        core = self.make()
        self.assertTrue(core.handle("text", "hello"))
        texts = "".join(e["text"] for e in self.events if e["type"] == "text")
        self.assertEqual(texts, "Hi, Palmtree.")
        end = [e for e in self.events if e["type"] == "reply_end"][0]
        self.assertEqual((end["text"], end["streamed"]), ("Hi, Palmtree.", True))
        self.assertEqual(len(core.history), 2)
        ## Typed messages are drawn by the page itself; a spoken one is sent so it shows
        self.assertNotIn("user", self.types())
        core.handle("voice", "hello again")
        self.assertIn({"type": "user", "text": "hello again", "mode": "voice"}, self.events)

    def test_attached_files_go_with_the_message(self):
        import attachments
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        got = []
        def run(text, history, on_text=None, input_mode="text", attached=""):
            got.append((text, attached))
            return "ok"
        self.events = []
        core = window.Core(self.events.append, run_turn=run, tray=attachments.Tray(Path(tmp.name)))
        import base64
        chip = core.tray.add_data("list.md", base64.b64encode(b"- eggs").decode())
        core.submit("what's on it?", [chip["id"]])
        core.submit("", [chip["id"]])            ## Files alone
        core.submit("thanks", [])
        for _ in range(3):
            core.handle(*core.inputs.get_nowait())
        self.assertEqual(got[0][0], "what's on it?")
        self.assertIn('--- File "list.md" ---\n- eggs', got[0][1])
        self.assertEqual(got[1][0], window.NO_TEXT)
        self.assertEqual(got[2], ("thanks", ""))
        self.assertIn("what's on it? (+1 attached)", [e.get("detail") for e in self.events if e["type"] == "activity"])

    def test_a_failed_turn_is_undone_and_shown(self):
        def boom(text, history, on_text=None, input_mode="text"):
            history.append({"role": "user", "content": text})
            raise RuntimeError("server down")
        core = self.make(boom)
        core.history = [{"role": "system", "content": "s"}]
        core.handle("text", "hello")
        self.assertEqual(core.history, [{"role": "system", "content": "s"}])
        end = [e for e in self.events if e["type"] == "reply_end"][0]
        self.assertIn("server down", end["error"])

    def test_a_stopped_turn_is_undone_and_marked_stopped(self):
        import agent
        core = self.make()
        def stopped(text, history, on_text=None, input_mode="text"):
            history.append({"role": "user", "content": text})
            on_text("Let me")
            core.stop_reply.set()   ## You pressed stop
            agent.check_stop()
        core.run_turn = stopped
        with mock.patch.object(agent, "stop_requested", core.stop_reply.is_set):
            core.history = [{"role": "system", "content": "s"}]
            core.handle("text", "hello")
            self.assertEqual(core.history, [{"role": "system", "content": "s"}])
            end = [e for e in self.events if e["type"] == "reply_end"][-1]
            self.assertEqual((end.get("stopped"), end.get("error")), (True, None))
            ## The next turn starts fresh: an old stop doesn't end it
            core.run_turn = fake_turn()
            core.handle("text", "again")
            self.assertEqual([e for e in self.events if e["type"] == "reply_end"][-1]["text"], "Hi, Palmtree.")

    def test_clear_quit_and_empty(self):
        core = self.make()
        core.history = [{"role": "system", "content": "s"}]
        self.assertTrue(core.handle("text", "Clear."))
        self.assertEqual(core.history, [])
        self.assertIn("cleared", self.types())
        self.assertTrue(core.handle("text", ""))
        self.assertNotIn("reply_start", self.types())
        self.assertFalse(core.handle("text", "quit"))
        self.assertFalse(core.handle("eof", ""))

    def test_agent_events_become_state_and_tool_chips(self):
        core = self.make()
        core.on_agent_event("tool", name="read_file")
        core.on_agent_event("tool_done", name="read_file", ok=True, ms=12)
        self.assertIn({"type": "state", "state": "tool", "detail": "read file"}, self.events)
        self.assertIn({"type": "tool_done", "name": "read_file", "ok": True, "ms": 12}, self.events)


class ApprovalTest(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.core = window.Core(self.events.append, run_turn=fake_turn())
        self.result = {}

    def ask(self):
        t = threading.Thread(target=lambda: self.result.update(yes=self.core.approve("edit a.py", "Replace:\nx\n\nWith:\ny")))
        t.start()
        for _ in range(100):
            shown = [e for e in self.events if e["type"] == "approval"]
            if shown:
                return t, shown[0]["id"]
            time.sleep(0.01)
        self.fail("no approval shown")

    def test_a_click_answers_it(self):
        t, approval_id = self.ask()
        self.assertTrue(self.core.answer(approval_id, True))
        t.join(2)
        self.assertTrue(self.result["yes"])
        self.assertIn({"type": "approval_done", "id": approval_id, "yes": True}, self.events)
        self.assertFalse(self.core.answer(approval_id, True))   ## Already answered

    def test_saying_yes_doesnt_approve(self):
        t, approval_id = self.ask()
        ## A spoken "yes" is only ever a new message: it can't reach the waiting change
        self.core.inputs.put(("voice", "yes"))
        time.sleep(0.3)
        self.assertTrue(t.is_alive())
        self.assertFalse(self.core.answer("not-the-id", True))
        self.assertTrue(t.is_alive())
        self.core.answer(approval_id, False)
        t.join(2)
        self.assertFalse(self.result["yes"])

    def test_the_stop_button_says_no_to_a_waiting_change(self):
        events = []
        core = window.Core(events.append, run_turn=fake_turn())
        threading.Timer(0.3, core.stop_reply.set).start()
        self.assertFalse(core.approve("edit x.py", "Replace:\na\n\nWith:\nb"))
        self.assertIn({"type": "approval_done", "id": events[0]["id"], "yes": False}, events)

    def test_closing_the_window_says_no(self):
        t, _ = self.ask()
        self.core.stopping.set()
        t.join(2)
        self.assertFalse(self.result["yes"])


class MemoryTest(unittest.TestCase):
    def test_sections_and_forget(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "memory.md"
            import memory_store
            memory_store.load(path)
            memory_store.remember(path, "The user's name is Palmtree", "Facts")
            memory_store.remember(path, "Likes short answers", "Preferences")
            core = window.Core(lambda e: None, run_turn=fake_turn())
            with mock.patch.object(core.agent, "MEMORY_FILE", path):
                m = core.memory()
                by = {s["name"]: s["items"] for s in m["sections"]}
                self.assertEqual(by["Facts"], ["The user's name is Palmtree"])
                self.assertEqual(by["Preferences"], ["Likes short answers"])
                after = core.forget("Likes short answers")
                self.assertEqual({s["name"]: s["items"] for s in after["sections"]}["Preferences"], [])


class JobsTest(JobBase):
    def test_lists_open_and_skip(self):
        core = window.Core(lambda e: None, run_turn=fake_turn(), data_dir=self.data)
        d = core.jobs()
        self.assertEqual([j["id"] for j in d["fill"]], ["g2", "g1", "l1"])   ## Best fit first, fillable only
        self.assertEqual([j["id"] for j in d["yourself"]], ["w1"])
        self.assertEqual(d["status"]["ready"], 3)
        with mock.patch("webbrowser.open") as opened:
            self.assertTrue(core.open_job("g2")["ok"])
            opened.assert_called_once_with("https://job-boards.greenhouse.io/acme/jobs/5310840008")
        self.assertFalse(core.open_job("nope")["ok"])
        after = core.skip_job("g1")
        self.assertTrue(after["ok"])
        self.assertNotIn("g1", [j["id"] for j in core.jobs()["fill"]])
        self.assertEqual(next(r for r in jf.read_queue(self.data / "jobs.csv") if r["id"] == "g1")["status"], "skipped")

    def test_start_applying_mark_applied_and_the_needs_you_alert(self):
        events = []
        core = window.Core(events.append, run_turn=fake_turn(), data_dir=self.data)
        with mock.patch("webbrowser.open") as opened:
            self.assertTrue(core.start_applying()["ok"])
            opened.assert_called_once_with("https://job-boards.greenhouse.io/acme/jobs/5310840008#coco-auto")
        self.assertTrue(core.mark_applied("w1")["ok"])                     ## Workday, applied on their site
        self.assertEqual([(r["company"], r["stage"]) for r in core.jobs()["applied"]], [("Big Co", "applied")])
        ## The job server's alert reaches the chat, naming the job and what she needs
        row = next(r for r in jf.read_queue(self.data / "jobs.csv") if r["id"] == "g1")
        core.needs_you(row, [{"label": "Will you take a drug test?*", "statement": False}], "questions only you can answer")
        notice = next(e for e in events if e["type"] == "notice")
        self.assertIn("Will you take a drug test?", notice["text"])
        self.assertIn("Jobs", notice["text"])

    def test_the_daily_search_runs_both_steps_and_says_whats_new(self):
        events, ran = [], []

        def fake_run(cmd, **kw):
            ran.append(Path(cmd[1]).name)
            if cmd[1].endswith("job_fit.py"):   ## The rating made one more job ready
                rows = jf.read_queue(self.data / "jobs.csv")
                next(r for r in rows if r["id"] == "w1")["status"] = "skipped"
                rows[0]["status"], rows[0]["id"] = "ready", "fresh"
                jf.write_queue(self.data / "jobs.csv", rows)
            return mock.Mock(returncode=0, stdout="", stderr="")
        core = window.Core(events.append, run_turn=fake_turn(), data_dir=self.data)
        before = {r["id"]: r["status"] for r in jf.read_queue(self.data / "jobs.csv")}
        rows = jf.read_queue(self.data / "jobs.csv")
        rows[0]["status"] = "new"
        jf.write_queue(self.data / "jobs.csv", rows)
        with mock.patch.object(window.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(window.threading, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)):
            self.assertTrue(core.find_jobs()["ok"])
        self.assertEqual(ran, ["job_finder.py", "job_fit.py"])
        self.assertTrue((self.data / "last_find.txt").exists())
        notice = next(e for e in events if e["type"] == "notice")
        self.assertIn("Found **1** new job(s)", notice["text"])
        self.assertTrue(before)
        self.assertFalse(core._find_busy.locked())

    def test_no_job_data_is_said_plainly(self):
        with tempfile.TemporaryDirectory() as d:
            core = window.Core(lambda e: None, run_turn=fake_turn(), data_dir=Path(d) / "missing")
            self.assertIn("error", core.jobs())

    def test_stop_read_aloud_and_back_to_a_panel(self):
        from types import SimpleNamespace
        app = window.App(SimpleNamespace(speak=False, voice=False, tts=None, mic=None, speaker=None))
        api = window.Api(app)
        self.assertFalse(api.read_aloud("Hi."))   ## No voice: nothing to read with
        voice = mock.Mock()
        app.core.voice = voice
        self.assertFalse(api.read_aloud("  "))
        self.assertTrue(api.read_aloud("Two **emails**."))
        voice.read_aloud.assert_called_once_with("Two **emails**.")
        self.assertTrue(api.stop_reply())
        self.assertTrue(app.core.stop_reply.is_set())
        voice.stop_speaking.assert_called()
        calls = []
        app.to_window = lambda: calls.append("window")
        app._js = lambda w, call: calls.append(call)
        app.main = object()
        api.to_window("jobs")
        api.to_window("<script>")   ## Only a known panel reaches the page
        api.to_window()
        self.assertEqual(calls, ["window", 'coco.show("jobs")', "window", "window"])

    def test_quit_wakes_voice_input_waiter(self):
        from types import SimpleNamespace
        app = window.App(SimpleNamespace(speak=False, voice=False, tts=None, mic=None, speaker=None))
        app.quit()
        self.assertTrue(app.core.stopping.is_set())
        self.assertEqual(app.core.inputs.get_nowait(), ("eof", ""))


if __name__ == "__main__":
    unittest.main()
