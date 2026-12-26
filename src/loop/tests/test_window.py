"""Coco's window logic (window.Core), without a window: input in, events out, approvals only by click."""
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from itertools import pairwise
from pathlib import Path
from unittest import mock

LOOP = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(LOOP)]
import window  # noqa: E402
import attachments  # noqa: E402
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

    def test_her_clips_are_listed_from_the_anims_folder(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(window, "AVATARS", Path(tmp)):
            self.assertEqual(window.animation_urls(), [])                  ## No folder: no clips, no error
            anims = Path(tmp) / "anims"
            anims.mkdir()
            for name in ("Breathing Idle.fbx", "talk - Explaining.FBX", "notes.txt", "wave.vrma"):
                (anims / name).write_bytes(b"x")
            (anims / "sub.fbx").mkdir()                                     ## A folder, not a clip
            self.assertEqual(window.animation_urls(), ["avatar/anims/Breathing%20Idle.fbx",
                                                       "avatar/anims/talk%20-%20Explaining.FBX",
                                                       "avatar/anims/wave.vrma"])

    def test_mascot_shape_is_harmless_without_a_windows_form_or_a_shape(self):
        import mascot_brain as mb
        class NotAForm:
            native = None
        self.assertFalse(window.mascot_backdrop(NotAForm()))      ## No form (or not Windows): she keeps her box
        self.assertFalse(mb.set_window_region(0, [0, 0, 10, 10]))   ## No window
        self.assertFalse(mb.set_window_region(0))
        for bad in ("", "x,0,1,1", "0,0,10", "0,0,0,10", None, [[0, 0, 10, 10]]):   ## Malformed from the page
            self.assertIsNone(window.scale_shape(bad, 320, 580, 320, 580), bad)
        for view in ((0, 580), (320, -1), (None, 580), ("x", 580)):
            self.assertIsNone(window.scale_shape("0,0,10,10", *view, 320, 580), view)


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


class FakeVoice:
    """A voice whose audio stays queued until finish(), as a real one outlasts generation."""
    def __init__(self):
        self.speaker = mock.Mock(idle=threading.Event())
        self.speaker.idle.set()
        self.listener = self.inputs = None
        self.said = []

    def on_text(self, piece):
        self.said.append(piece)
        self.speaker.idle.clear()

    def end_reply(self, response, streamed=True):
        pass

    def stop_speaking(self):
        self.speaker.idle.set()


def states(events):
    return [(e["state"], e["detail"]) for e in events if e["type"] == "state"]


class SpeakingTest(unittest.TestCase):
    def setUp(self):
        self.events, self.voice = [], FakeVoice()
        self.core = window.Core(self.events.append, run_turn=fake_turn(), voice=self.voice)

    def watch(self, polls=4):
        """Run the app's speaking watcher for a few polls on this thread."""
        count = [0]
        def sleep(_):
            count[0] += 1
            if count[0] >= polls:
                self.core.stopping.set()
        app = mock.Mock(core=self.core)
        with mock.patch.object(window, "time", mock.Mock(sleep=sleep)):
            window.App._speaking_watch(app)
        self.core.stopping.clear()

    def test_c5_she_is_still_speaking_after_generation_ends_then_goes_idle(self):
        self.core.handle("text", "hello")
        self.assertEqual(states(self.events)[-1], ("speaking", ""))
        self.voice.speaker.idle.set()
        self.core.state("speaking")   ## The race: a late "speaking" after she went quiet
        self.watch()
        self.assertEqual(self.core.last_state, ("idle", ""))

    def test_c5_stop_and_mute_mid_reply_dont_leave_her_speaking(self):
        import agent
        def stopped(text, history, on_text=None, input_mode="text"):
            on_text("Let me.")
            self.core.stop_reply.set()
            raise agent.Stopped
        self.core.run_turn = stopped
        self.core.handle("text", "hello")
        self.assertEqual(self.core.last_state, ("idle", ""))

        def muted(text, history, on_text=None, input_mode="text"):
            on_text("One. ")
            self.core.muted = True
            self.voice.stop_speaking()   ## As Api.set_muted does
            self.core.idle_state()       ## ...and the watcher notices
            on_text("Two.")
            return "All set."
        self.core.run_turn = muted
        self.events.clear()
        self.core.handle("text", "again")
        self.assertEqual(states(self.events)[-2:], [("speaking", "text"), ("idle", "")])
        self.assertEqual([e["emotion"] for e in self.events if e["type"] == "react"], ["relieved"])

    def test_c16_a_reply_without_voice_talks_once_and_reacts_once(self):
        events = []
        core = window.Core(events.append, run_turn=fake_turn("Phew, all set.", ("Phew, ", "all ", "set.")))
        core.handle("text", "hello")
        self.assertEqual(states(events), [("thinking", ""), ("speaking", "text"), ("idle", "")])
        self.assertEqual([e for e in events if e["type"] == "react"], [{"type": "react", "emotion": "relieved"}])

    def test_the_watcher_leaves_a_turn_that_is_thinking_or_using_a_tool_alone(self):
        for mid_turn in (("thinking", ""), ("tool", "web search"), ("speaking", "text")):
            with self.subTest(mid_turn):
                self.voice.speaker.idle.clear()
                self.core.stopping.clear()
                polls = []
                def sleep(_, mid_turn=mid_turn, polls=polls):
                    polls.append(1)
                    if len(polls) == 1:   ## The turn moves on as her sentence ends
                        self.core.state(*mid_turn)
                        self.voice.speaker.idle.set()
                    elif len(polls) == 4:
                        self.core.stopping.set()
                with mock.patch.object(window, "time", mock.Mock(sleep=sleep)):
                    window.App._speaking_watch(mock.Mock(core=self.core))
                self.assertEqual(self.core.last_state, mid_turn)

    def test_c15_talk_now_and_the_wake_word_both_say_listen(self):
        self.voice.listener = mock.Mock(listening=True, conversation=False)
        api = window.Api(mock.Mock(core=self.core))
        api.talk_now()
        self.assertEqual([e for e in self.events if e["type"] == "listen"], [{"type": "listen"}])
        from speech import session
        woken = session.VoiceSession.__new__(session.VoiceSession)
        woken.speaker, woken.listener = self.voice.speaker, mock.Mock(conversation=False)
        woken._chunker_lock, woken.told_conversation = threading.Lock(), False
        woken.on_status, woken.on_awake = (lambda text: None), self.core.addressed
        woken._woken()
        self.assertEqual(len([e for e in self.events if e["type"] == "listen"]), 2)


class Page:
    """Stands in for a pywebview window."""
    def __init__(self, world, name):
        self.world, self.name = world, name

    def show(self):
        self.world.outside("show")
        self.world.log.append((self.name, "show()"))
        self.world.calls.append((self.name, "show()"))

    def hide(self):
        self.world.outside("hide")
        self.world.log.append((self.name, "hide()"))
        self.world.calls.append((self.name, "hide()"))

    def restore(self):
        pass


REAL_TRAY = attachments.Tray   ## With fresh=True, as the app makes it, it empties your attachments folder


class World:
    """A faked desktop around App._mascot_tick: no window, no OS polling, a clock moved by hand. calls is what reached
    the pages; log is that and everything done to her window, in order."""
    def __init__(self, test, work=(0, 0, 1920, 1032), seed=1, scale=1.0):
        import mascot_brain as mb
        import window_edges as we
        self.test, self.work, self.now = test, work, 1000.0
        self.size = (round(320 * scale), round(580 * scale))   ## Her window as GetWindowRect reports it
        self.areas = []   ## Several monitors: her work area is the one under her centre. Empty: work
        self.pos = (work[0] + 900, max(work[1], work[1] + work[3] - self.size[1]))
        self.mouse, self.idle, self.fullscreen, self.fg = (work[0] + 10, work[1] + 10), 0.0, False, (0, 0, 0)
        self.windows, self.calls, self.moves, self.log, self.movers = [], [], [], [], []
        self.auto_shape, self.region_ok, self.visible, self.region = True, True, False, None
        self.button = lambda: False
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        def move(hwnd, x, y):
            self.outside("move_window")
            self.pos = (x, y)
            self.moves.append((x, y))
            self.movers.append(threading.current_thread())
            self.log.append(("move", (x, y)))
            return True
        def region(hwnd, boxes=()):
            self.outside("set_window_region")
            if not hwnd or not self.region_ok:
                return False
            self.region = list(boxes)
            self.log.append(("region", list(boxes)))
            return True
        def show(hwnd, visible):
            self.outside("show_window")
            if not hwnd:
                return False
            self.visible = visible
            self.log.append(("visible", visible))
            return True
        def windows(exclude_hwnd=0):
            self.outside("enumerate")
            return list(self.windows)
        def rect(hwnd):
            if hwnd == 1:
                return (*self.pos, self.pos[0] + self.size[0], self.pos[1] + self.size[1])
            return next(((w.left, w.top, w.right, w.bottom) for w in self.windows if w.hwnd == hwnd), None)
        def work_area(hwnd=None):
            cx, cy = self.pos[0] + self.size[0] // 2, self.pos[1] + self.size[1] // 2
            return next((a for a in self.areas
                         if hwnd and a[0] <= cx < a[0] + a[2] and a[1] <= cy < a[1] + a[3]), self.work)
        patches = [mock.patch.object(attachments, "Tray", lambda **kw: REAL_TRAY(Path(tmp.name))),
                   mock.patch.multiple(mb, get_window_rect=rect, move_window=move, set_window_region=region,
                                       show_window=show, primary_button_down=lambda: self.button(),
                                       get_cursor_pos=lambda: self.mouse, get_idle_seconds=lambda: self.idle,
                                       is_foreground_fullscreen=lambda h: self.fullscreen,
                                       foreground_window=lambda: self.fg, get_work_area=work_area),
                   mock.patch.object(we, "enumerate_windows_win32", windows)]
        for p in patches:
            p.start()
            test.addCleanup(p.stop)
        app = self.app = window.App(mock.Mock(speak=False, voice=False, tts=None, mic=None, speaker=None))
        app.brain = mb.MascotBrain(width=320, height=580, rng=random.Random(seed))
        app.clock = lambda: self.now
        app._mascot_hwnd = lambda: 1 if app.mascot_mode else 0
        app._mascot_handle = 1
        app._js = self.js
        app.mascot, app.main = Page(self, "mascot"), Page(self, "main")
        app.mascot_mode = True

    def outside(self, what):
        self.test.assertFalse(self.app._body_lock.locked(), f"_body_lock held across {what}")

    def js(self, w, call):
        if w is None:   ## As App._js
            return
        self.outside(call)
        self.test.assertFalse(self.app._view_lock.locked(), f"_view_lock held across {call}")
        self.calls.append((w.name, call))
        self.log.append((w.name, call))
        if self.auto_shape and call.startswith("coco.pause(false, "):   ## The page draws and sends her outline
            self.app.apply_shape(int(call[len("coco.pause(false, "):-1]), 1, 320, 580, "0,0,320,580")

    def tick(self, seconds=0.0, dt=0.032):
        for _ in range(max(1, int(round(seconds / dt)))):
            self.now += dt
            self.app._mascot_tick(self.now)

    def said(self, prefix=""):
        return [c for name, c in self.calls if name == "mascot" and c.startswith(prefix)]

    def watch(self, seconds, dt=0.1):
        """tick(), with the shape watcher's check beside each pass."""
        for _ in range(max(1, int(round(seconds / dt)))):
            self.tick(dt=dt)
            self.app._check_shape(self.now)

    @property
    def state(self):
        return self.app.brain.state


def ledge(hwnd, left, top, right, bottom):
    import window_edges as we
    return we.WindowEdge(hwnd, "Notes", left, top, right, bottom)


class Hand:
    """You on the grip: drag_mascot on its own thread, parked at each button check until the test lets it take one
    more turn, so nothing depends on real time."""
    def __init__(self, test, world):
        self.test, self.world, self.down, self.result = test, world, True, None
        self.asked, self.go = threading.Semaphore(0), threading.Semaphore(0)
        patch = mock.patch.object(window, "DRAG_TICK_S", 0)
        patch.start()
        test.addCleanup(patch.stop)
        world.button = self.button
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        self.parked()
        test.addCleanup(self.release)

    def run(self):
        self.result = self.world.app.drag_mascot()

    def button(self):
        self.asked.release()
        return self.go.acquire(timeout=5) and self.down

    def parked(self):
        self.test.assertTrue(self.asked.acquire(timeout=5), "the drag thread is stuck or gone")

    def step(self):
        self.go.release()
        self.parked()

    def move(self, dx, dy):
        self.world.mouse = (self.world.mouse[0] + dx, self.world.mouse[1] + dy)
        self.step()

    def release(self):
        if self.thread.is_alive():
            self.down = False
            self.go.release()
            self.thread.join(5)
        self.test.assertFalse(self.thread.is_alive())
        return self.result


class MascotDragTest(unittest.TestCase):
    """docs/tickets/mascot-overhaul.md; the numbers in the names are its acceptance criteria."""

    def test_c1_the_brain_never_moves_her_while_the_button_is_down_even_held_still(self):
        w = World(self)
        w.tick(1)
        start, moves = w.pos, len(w.moves)
        hand = Hand(self, w)
        w.tick(1)   ## Pressed, not moved yet: she holds still
        self.assertEqual((w.app._drag, len(w.moves)), ("press", moves))
        hand.move(100, -300)
        held = (start[0] + 100, start[1] - 300)
        self.assertEqual((w.pos, len(w.moves)), (held, moves + 1))
        for i in range(63):   ## 2 s with the mouse held still in mid-air
            w.tick()
            if i % 8 == 0:
                hand.step()
            self.assertEqual((w.state, w.pos, len(w.moves)), ("dragged", held, moves + 1), i)
        self.assertEqual(set(w.movers[moves:]), {hand.thread})
        self.assertTrue(hand.release())
        self.assertEqual(w.app._drag, "drop")

    def test_c1_pressing_the_grip_mid_walk_freezes_her(self):
        w = World(self)
        w.tick(1)
        w.app.handle_body_command("walk left")
        w.tick(0.5)
        self.assertEqual(w.state, "walk")
        hand = Hand(self, w)
        pos, moves = w.pos, len(w.moves)
        w.tick(2)
        self.assertEqual((w.pos, len(w.moves)), (pos, moves))
        hand.release()
        w.tick()   ## The brain stood still too: she carries on a step at a time, no jump to catch up
        self.assertLessEqual(abs(w.pos[0] - pos[0]), 214 * 0.032 + 2)

    def test_c2_she_lands_once_on_the_floor_of_the_monitor_you_drop_her_on(self):
        w = World(self)
        w.areas = [(0, 0, 1920, 1032), (1920, -200, 2560, 1392)]
        w.tick(1)
        hand = Hand(self, w)
        hand.move(1600, -400)
        w.tick(0.2)
        drop_x, drop_y, moves = w.pos[0], w.pos[1], len(w.moves)
        hand.release()
        w.tick(1.2)
        self.assertEqual((w.moves[moves:], w.state), ([(drop_x, drop_y)], "idle"))

    def test_c2_a_whole_drag_while_the_tick_is_busy_keeps_the_drop_x(self):
        w = World(self)
        w.tick(1)
        hand = Hand(self, w)
        hand.move(-250, -200)
        drop_x, drop_y = w.pos[0], w.pos[1]
        hand.release()
        moves = len(w.moves)
        ## A second press before the tick saw the drop is the same drag: the drop isn't lost
        again = Hand(self, w)
        self.assertTrue(again.release())
        self.assertEqual(w.app._drag, "drop")
        w.tick(1)
        self.assertEqual(w.moves[moves:], [(drop_x, drop_y)])

    def test_c2_a_press_without_a_move_moves_nothing_standing_or_perched(self):
        for perched in (False, True):
            with self.subTest(perched=perched):
                w = World(self)
                if perched:
                    w.windows = [ledge(7, 300, 700, 1500, 1000)]
                    w.tick()
                    w.app.perch_on_window()
                w.tick(5)
                before, moves = (w.state, w.pos), len(w.moves)
                hand = Hand(self, w)
                hand.move(window.DRAG_SLOP_PX, -window.DRAG_SLOP_PX)   ## A shaky click
                w.tick(0.5)
                self.assertFalse(hand.release())
                w.tick(1)
                self.assertEqual(((w.state, w.pos), len(w.moves), w.app._drag), (before, moves, ""))

    def test_c14_going_back_or_fullscreen_ends_a_drag_with_no_late_move(self):
        for how in ("to_window", "fullscreen"):
            with self.subTest(how):
                w = World(self)
                w.tick(1)
                hand = Hand(self, w)
                hand.move(100, -100)
                if how == "to_window":
                    w.app.to_window()
                else:
                    w.fullscreen = True
                    w.tick(1)
                self.assertFalse(w.visible)
                moves = len(w.moves)
                w.mouse = (w.mouse[0] + 100, w.mouse[1])
                hand.go.release()
                hand.thread.join(5)   ## Ends by itself, the button still down
                self.assertFalse(hand.thread.is_alive())
                self.assertEqual(len(w.moves), moves)

    def test_a_press_that_lands_while_the_brain_decides_stops_that_move(self):
        w = World(self)
        w.tick(1)
        w.app.handle_body_command("walk left")
        w.tick(0.5)
        real, hands = w.app.brain.step, []
        def step(obs, dt):
            dec = real(obs, dt)
            if not hands:
                hands.append(Hand(self, w))   ## After this pass read _drag, before it moves her
            return dec
        moves, x = len(w.moves), w.pos[0]
        with mock.patch.object(w.app.brain, "step", step):
            w.tick()
        self.assertNotEqual(int(round(w.app.brain.x)), x)   ## The brain did want to move her
        self.assertEqual((w.app._drag, len(w.moves)), ("press", moves))
        hands[0].release()

    def test_a_drop_nobody_saw_is_forgotten_when_she_is_back(self):
        w = World(self)
        w.tick(1)
        hand = Hand(self, w)
        hand.move(-200, -200)
        hand.release()
        w.app.to_window()
        w.tick()
        w.app.to_mascot()
        w.tick()
        self.assertEqual((w.state, w.app._drag), ("idle", ""))
        w.tick(5)
        self.assertEqual(w.said("coco.fidget"), [])   ## What follows a real drop

    def test_c2_the_last_move_before_release_is_read_on_the_next_pass(self):
        import mascot_brain as mb
        w = World(self)
        w.tick(1)
        hand = Hand(self, w)
        hand.move(-100, -100)
        w.tick()
        real, done = mb.get_window_rect, []
        def rect(hwnd):
            out = real(hwnd)
            if not done and threading.current_thread() is threading.main_thread():
                done.append(1)
                hand.move(-150, 0)   ## After the pass read where she is: the last move, then the release
                hand.release()
            return out
        with mock.patch.object(mb, "get_window_rect", rect):
            w.tick()
        drop_x, drop_y = w.pos[0], w.pos[1]
        w.tick(1)
        self.assertEqual(w.pos, (drop_x, drop_y))

    def test_drag_is_refused_when_she_cant_be_seen_or_is_already_held(self):
        w = World(self)
        self.assertFalse(w.app.drag_mascot())   ## Not shown yet
        w.tick(1)
        w.button = lambda: self.fail("a second drag started")
        for held in ("press", "move"):
            w.app._drag = held
            self.assertFalse(w.app.drag_mascot())
            self.assertEqual(w.app._drag, held)

    def test_quitting_or_a_failing_poll_ends_the_drag(self):
        w = World(self)
        w.tick(1)
        def boom():
            raise OSError("gone")
        w.button = boom
        with self.assertRaises(OSError):
            w.app.drag_mascot()
        self.assertEqual(w.app._drag, "")   ## Or the brain would be blocked for good
        w.button = lambda: True
        w.app.core.stopping.set()
        self.assertFalse(window.Api(w.app).mascot_drag())


class ShapeTest(unittest.TestCase):
    def test_c7_only_a_newer_shape_of_this_showing_is_applied(self):
        w = World(self)
        w.auto_shape = False
        api = window.Api(w.app)
        w.tick(1)
        old = w.app._show_id
        send = lambda show, seq, width=10: api.mascot_shape(show, seq, 320, 580, f"0,0,{width},10")
        self.assertTrue(send(old, 5))
        for show, seq in ((old, 4), (old, 5), (old - 1, 6), (old + 1, 6)):
            self.assertFalse(send(show, seq, 99), (show, seq))
        self.assertEqual(w.region, [0, 0, 10, 10])
        w.app.to_window()
        self.assertFalse(send(old, 6))
        w.app.to_mascot()
        w.tick(1)
        self.assertFalse(send(old, 7))
        self.assertEqual((w.region, w.app._revealed), ([], False))
        self.assertTrue(send(w.app._show_id, 1))   ## A new showing starts its numbers again

    def test_c7_a_failed_apply_changes_nothing_so_the_retry_goes_through(self):
        w = World(self)
        w.auto_shape = False
        w.tick(1)
        show, outline = w.app._show_id, (320, 580, "0,0,10,10")
        w.region_ok = False
        self.assertFalse(w.app.apply_shape(show, 1, *outline))
        self.assertEqual((w.app._revealed, w.app._shape_seq), (False, -1))
        w.region_ok = True
        self.assertFalse(w.app.apply_shape(show, 2, 320, 580, "nonsense"))
        w.app._mascot_handle = 2   ## No rectangle for it
        self.assertFalse(w.app.apply_shape(show, 3, *outline))
        w.app._mascot_handle = 1
        self.assertTrue(w.app.apply_shape(show, 1, *outline))
        self.assertTrue(w.app._revealed)

    def test_c19_the_region_is_in_window_pixels_with_shared_edges(self):
        for scale in (1.0, 1.25, 1.5, 1.75, 2.0):
            with self.subTest(scale=scale):
                win = (round(320 * scale), round(580 * scale))
                self.assertEqual(window.scale_shape("0,0,320,580", 320, 580, *win), [0, 0, *win])
                ## Neighbouring 2 px boxes across the page, as the outline sends them
                rows = window.scale_shape(",".join(f"{x},0,2,2,{x},2,2,2" for x in range(0, 320, 2)), 320, 580, *win)
                top = [rows[i:i + 4] for i in range(0, len(rows), 8)]
                self.assertTrue(all(a[2] == b[0] for a, b in pairwise(top)), "a gap or an overlap")
                self.assertEqual((top[0][0], top[-1][2]), (0, win[0]))
                self.assertEqual(rows[3], rows[5])   ## And between rows
        w = World(self, (0, 0, 3840, 2088), scale=1.5)
        w.tick(1)
        self.assertEqual(w.region, [0, 0, 480, 870])

    def test_scale_shape_limits_and_skips_empty_boxes(self):
        import mascot_brain as mb
        full = ",".join(["0,0,1,1"] * mb.MAX_SHAPE_RECTS)
        self.assertEqual(len(window.scale_shape(full, 320, 580, 320, 580)), 4 * mb.MAX_SHAPE_RECTS)
        self.assertIsNone(window.scale_shape(full + ",0,0,1,1", 320, 580, 320, 580))
        self.assertEqual(window.scale_shape("0,0,0,5,1,2,3,4,5,5,5,0", 320, 580, 320, 580), [1, 2, 4, 6])


class ShowHideTest(unittest.TestCase):
    def check_never_shown_bare(self, w):
        """Every show is preceded by an empty region with no outline applied since, and Page.show is never used."""
        region = None
        for entry in w.log:
            if entry[0] == "region":
                region = entry[1]
            elif entry == ("visible", True):
                self.assertEqual(region, [], w.log)
        self.assertNotIn(("mascot", "show()"), w.log)

    def test_c11_c12_every_showing_is_empty_region_move_show_pose_unpause(self):
        w = World(self)
        for round_ in ("first", "minimized again", "after fullscreen", "after fullscreen, seated"):
            with self.subTest(round_):
                if round_ == "minimized again":
                    w.app.handle_body_command("sit down")
                    w.tick(1)
                    w.app.to_window()
                    w.tick()
                    w.app.to_mascot()
                elif round_.startswith("after fullscreen"):
                    if round_.endswith("seated"):
                        w.idle = 400.0
                        w.tick(1)
                    w.fullscreen = True
                    w.tick(1)
                    w.idle, w.fullscreen = 0.0, False
                w.log.clear()
                w.auto_shape = False
                w.tick(0.5)
                self.assertFalse(w.app._revealed)
                order = [e for e in w.log if e[0] != "main"]
                unpause = ("mascot", f"coco.pause(false, {w.app._show_id})")
                self.assertEqual(order[0], ("region", []))
                self.assertEqual((order[1][0], order[2]), ("move", ("visible", True)))
                self.assertLess(order.index(("visible", True)), order.index(unpause))
                self.assertEqual([e for e in order[order.index(unpause):] if e[0] == "region"], [])
                self.assertTrue(all(order.index(e) < order.index(unpause) for e in order
                                    if e[0] == "mascot" and e[1].startswith(("coco.sit", "coco.stand", "coco.walk"))))
                self.assertTrue(w.app.apply_shape(w.app._show_id, 1, 320, 580, "0,0,320,580"))
                self.check_never_shown_bare(w)
                w.auto_shape = True

    def test_c11_with_no_outline_the_window_comes_back_after_the_wait(self):
        for case in ("no shape", "page never loads", "lost after fullscreen"):
            with self.subTest(case):
                w = World(self)
                if case == "lost after fullscreen":
                    w.tick(30)   ## Revealed, so the clock isn't running
                    w.fullscreen = True
                    w.tick(1)
                    w.fullscreen = False
                elif case == "page never loads":
                    w.app.mascot.events = mock.Mock(loaded=threading.Event())
                w.auto_shape = False
                with self.assertLogs("coco.mascot", "WARNING") as logs:
                    w.watch(window.SHAPE_WAIT_S - 0.5)
                    self.assertTrue(w.app.mascot_mode)
                    self.assertFalse(w.app._revealed)
                    w.watch(1.5)
                    if w.app._pausing:
                        w.app._pausing.join(5)
                self.assertEqual(len(logs.records), 1)
                self.assertFalse(w.app.mascot_mode or w.visible)
                self.assertIn(("main", "show()"), w.calls)
                self.check_never_shown_bare(w)

    def test_c11_time_hidden_for_fullscreen_doesnt_count_toward_the_wait(self):
        w = World(self)
        w.auto_shape = False
        w.watch(10)
        w.fullscreen = True
        w.watch(60)
        w.fullscreen = False
        w.watch(10)
        self.assertTrue(w.app.mascot_mode)

    def test_c13_two_fullscreen_polls_in_a_row_hide_her_one_does_not(self):
        import mascot_brain as mb
        w = World(self)
        w.tick(1)
        polls = []
        def poll(hwnd):
            self.assertEqual(hwnd, 1)   ## Her monitor, not any monitor
            return polls.pop(0) if polls else False
        with mock.patch.object(mb, "is_foreground_fullscreen", poll):
            polls[:] = [True, False, True, False, True]
            w.tick(2)
            self.assertEqual((w.visible, polls), (True, []))
            self.assertNotIn(("visible", False), w.log)
            polls[:] = [True, True]
            w.tick(2)
            self.assertIn(("visible", False), w.log)
        self.assertTrue(w.visible)   ## The first clear poll brought her back
        w.fullscreen = True
        w.tick(1)
        self.assertFalse(w.visible)
        w.log.clear()
        with mock.patch.object(mb, "is_foreground_fullscreen", poll):
            polls[:] = [True] * 3 + [False]
            w.tick(0.3)
            self.assertNotIn(("visible", True), w.log)

    def test_c13_she_is_never_shown_while_fullscreen_is_up(self):
        w = World(self)
        w.fullscreen = True
        w.tick(60)
        w.app.to_window()
        w.app.to_mascot()
        w.tick(60)
        self.assertNotIn(("visible", True), w.log)
        self.assertEqual(w.said("coco.pause(false"), [])
        self.assertTrue(w.app.mascot_mode)
        w.fullscreen = False
        w.tick(0.3)
        self.assertTrue(w.visible and w.app._revealed)

    def test_c14_back_at_the_window_at_any_point_leaves_her_hidden(self):
        for point in ("before the page loads", "while the brain decides", "before the shape", "during the pose"):
            with self.subTest(point):
                w = World(self)
                w.auto_shape = False
                if point == "before the page loads":
                    loaded = threading.Event()
                    w.app.mascot.events = mock.Mock(loaded=loaded)
                    w.tick(1)
                    w.app.to_window()
                    loaded.set()
                    w.app._mascot_loaded()
                elif point == "while the brain decides":
                    real = w.app.brain.step
                    def step(obs, dt, real=real, w=w):
                        ## Another thread, as a click is; _body_lock is held here, so World's check is off
                        with mock.patch.object(w, "outside", lambda what: None):
                            w.app.to_window()
                        return real(obs, dt)
                    w.app.brain.step = step
                    w.tick()
                elif point == "before the shape":
                    w.tick()
                    old = w.app._show_id
                    w.app.to_window()
                    self.assertFalse(w.app.apply_shape(old, 1, 320, 580, "0,0,320,580"))
                else:   ## The unpause for a showing that's over is skipped
                    w.tick()
                    w.app.handle_body_command("sit down")
                    w.tick(1)
                    w.app.to_window()
                    w.tick()
                    w.app.to_mascot()
                    w.calls.clear()
                    def js(win, call, w=w):
                        w.js(win, call)
                        if call == "coco.stand()":
                            w.app.to_window()
                    w.app._js = js
                    w.tick()
                    self.assertEqual(w.said("coco.stand"), ["coco.stand()"])
                    self.assertEqual(w.said("coco.pause(false"), [])
                w.tick(2)
                self.assertFalse(w.app.mascot_mode or w.visible or w.app._revealed)
                self.assertEqual(w.region, [])
                self.check_never_shown_bare(w)

    def test_a_show_that_was_replaced_is_not_unpaused_and_the_new_one_is(self):
        w = World(self)
        w.tick(1)
        w.app.handle_body_command("sit down")
        w.tick(1)
        w.app.to_window()
        w.tick()
        w.app.to_mascot()
        w.calls.clear()
        def js(win, call):
            w.js(win, call)
            if call == "coco.stand()":
                w.app.to_window()
                w.app.to_mascot()
        w.app._js = js
        w.tick()
        self.assertEqual(w.said("coco.pause(false"), [])
        w.tick()
        self.assertEqual(w.said("coco.pause(false"), [f"coco.pause(false, {w.app._show_id})"])
        self.assertTrue(w.visible and w.app._revealed)

    def test_a_window_nudged_a_pixel_or_two_is_left_alone(self):
        w = World(self)
        w.tick(1)
        home, moves = w.pos, len(w.moves)
        w.pos = (home[0] + 2, home[1] - 1)   ## Mixed-scale monitors report this
        w.tick(1)
        self.assertEqual(len(w.moves), moves)
        w.pos = (home[0], home[1] - 40)
        w.tick(1)
        self.assertEqual((w.pos, len(w.moves)), (home, moves + 1))


class Hook(threading.Event):
    """A pywebview event: handlers are added with +=, and it reads as set once it has fired."""
    def __init__(self):
        super().__init__()
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        self.set()
        for h in self.handlers:
            h()


class NewWindow(Page):
    def __init__(self, world, **kw):
        super().__init__(world, "mascot")
        self.kw, self.transparent, self.destroyed = kw, True, False
        self.events = mock.NonCallableMock()
        self.events.loaded, self.events.closed = Hook(), Hook()
        self.native = mock.Mock()
        self.native.Handle.ToInt64.return_value = 1
        if "x" in kw:
            world.pos = (kw["x"], kw["y"])

    def destroy(self):
        self.destroyed = True


class QuitHook(Hook):
    """Runs a step when a handler is added."""
    def __init__(self, added):
        super().__init__()
        self.added = added

    def __iadd__(self, handler):
        super().__iadd__(handler)
        self.added()
        return self


class MakeMascotTest(unittest.TestCase):
    def world(self, scale=1.0, work=(0, 0, 1920, 1032)):
        """A World still at the main window, with no mascot made and a fake pywebview to make her with."""
        w = World(self, work, scale=scale)
        w.app.mascot, w.app.mascot_mode, w.app._mascot_handle, w.app._api = None, False, 0, object()
        w.made, w.fail_create = [], 0
        def create(title, **kw):
            if w.fail_create:
                w.fail_create -= 1
                raise RuntimeError("no WebView2")
            w.made.append(NewWindow(w, **kw))
            return w.made[-1]
        w.webview = mock.Mock(create_window=mock.Mock(side_effect=create))
        for patch in (mock.patch.dict(sys.modules, {"webview": w.webview}),
                      mock.patch.object(window, "mascot_backdrop", lambda m: True)):
            patch.start()
            self.addCleanup(patch.stop)
        return w

    def test_c11_c19_she_is_made_off_screen_cut_to_nothing_then_placed_on_screen(self):
        import mascot_brain as mb
        for scale in (1.0, 1.25, 1.5, 2.0):
            with self.subTest(scale=scale):
                w = self.world(scale, (0, 0, 3840, 2088))
                w.app.to_mascot()
                mascot = w.made[0]
                self.assertEqual((mascot.kw["x"], mascot.kw["y"]), (window.OFFSCREEN_PX,) * 2)
                self.assertFalse(mascot.transparent)
                w_px, h_px = w.size
                margin = round(mb.MARGIN_PX * scale)
                self.assertEqual(w.pos, (3840 - w_px - margin, 2088 - h_px))
                self.assertEqual([e for e in w.log if e[0] != "main"][:2], [("region", []), ("move", w.pos)])
                self.assertNotIn(("visible", True), w.log)
                self.assertIs(w.app.mascot, mascot)
                mascot.events.loaded.fire()
                w.tick(1)
                self.assertTrue(w.visible and w.app._revealed)

    def test_she_is_sized_before_her_region_and_place_are_worked_out_without_the_lock(self):
        for works in (True, False):
            with self.subTest(works=works):
                w = self.world()
                w.size = (304, 541)   ## As pywebview really makes her
                def size(mascot, width, height, w=w, works=works):
                    self.assertFalse(w.app._view_lock.locked(), "the UI thread may be waiting for it")
                    w.log.append(("size", (width, height)))
                    if works:
                        w.size = (width, height)
                    return works
                with mock.patch.object(window, "size_mascot", size):
                    w.app.to_mascot()
                steps = [e[0] for e in w.log if e[0] != "main"]
                self.assertEqual(steps[:3], ["size", "region", "move"], w.log)
                self.assertIn(("size", (320, 580)), w.log)
                width, height = w.size
                self.assertEqual(w.pos, (1920 - width - 24 if works else 1920 - width - round(24 * 304 / 320),
                                         1032 - height))
                self.assertIs(w.app.mascot, w.made[0])

    def test_quit_at_any_step_of_creation_leaves_no_window(self):
        import mascot_brain as mb
        steps = ("before create_window", "in create_window", "size", "region", "rect", "move", "backdrop",
                 "loaded handler", "closed handler", "after")
        for step in steps:
            with self.subTest(step):
                w = self.world()
                quitting, hit = [], []
                def quit_now(at, w=w, step=step, quitting=quitting, hit=hit):
                    if at != step or hit:
                        return
                    hit.append(at)
                    t = threading.Thread(target=w.app.quit, daemon=True)
                    t.start()
                    quitting.append(t)
                    self.assertTrue(w.app.core.stopping.wait(5))
                    if not w.app._view_lock.locked():   ## Held: quit() waits there until this step is over
                        t.join(5)
                def after(real, at, quit_now=quit_now):
                    def call(*a, **kw):
                        out = real(*a, **kw)
                        quit_now(at)
                        return out
                    return call
                create = w.webview.create_window.side_effect
                def created(title, create=create, after=after, quit_now=quit_now, **kw):
                    made = create(title, **kw)
                    for name in ("loaded", "closed"):
                        hook = made.events.__dict__[name] = QuitHook(lambda n=name: quit_now(n + " handler"))
                        assert getattr(made.events, name) is hook
                    quit_now("in create_window")
                    return made
                w.webview.create_window.side_effect = created
                patches = [mock.patch.object(window, "size_mascot", after(lambda *a: True, "size")),
                           mock.patch.object(window, "mascot_backdrop", after(lambda m: True, "backdrop")),
                           mock.patch.object(mb, "set_window_region", after(mb.set_window_region, "region")),
                           mock.patch.object(mb, "get_window_rect", after(mb.get_window_rect, "rect")),
                           mock.patch.object(mb, "move_window", after(mb.move_window, "move"))]
                w.app.windows = [w.app.main]
                for patch in patches:
                    patch.start()
                try:
                    quit_now("before create_window")
                    w.app.to_mascot()
                    quit_now("after")
                finally:
                    for patch in reversed(patches):
                        patch.stop()
                self.assertEqual(hit, [step])
                quitting[0].join(5)
                self.assertFalse(quitting[0].is_alive())
                self.assertEqual(w.app.windows, [])
                self.assertEqual([m.destroyed for m in w.made], [True] * (step != "before create_window"))

    def test_c14_back_during_creation_or_before_load_she_stays_hidden(self):
        w = self.world()
        real = w.webview.create_window.side_effect
        def create(title, **kw):
            w.app.to_window()
            return real(title, **kw)
        w.webview.create_window.side_effect = create
        w.app.to_mascot()
        w.tick(1)
        w.made[0].events.loaded.fire()
        w.tick(1)
        self.assertFalse(w.app.mascot_mode or w.visible)
        self.assertEqual(w.region, [])
        self.assertNotIn(("visible", True), w.log)

    def test_a_mascot_that_cant_be_made_brings_the_window_back_and_is_retried(self):
        for where in ("create_window", "after it"):
            with self.subTest(where):
                w = self.world()
                if where == "create_window":
                    w.fail_create = 1
                    patch = mock.MagicMock()
                else:
                    patch = mock.patch.object(window, "mascot_backdrop", side_effect=RuntimeError("boom"))
                with patch, self.assertLogs("coco.mascot", "ERROR"):
                    w.app.to_mascot()
                self.assertFalse(w.app.mascot_mode)
                self.assertIsNone(w.app.mascot)
                self.assertEqual((w.app._mascot_handle, w.app.windows, w.app._making), (0, [], False))
                self.assertTrue(all(m.destroyed for m in w.made))   ## No orphan left on the desktop
                self.assertEqual(len(w.made), 0 if where == "create_window" else 1)
                self.assertEqual(w.calls[-2:], [("main", "show()"), ("main", "coco.pause(false)")])
                w.app.to_mascot()
                self.assertTrue(w.app.mascot_mode)
                self.assertIs(w.app.mascot, w.made[-1])
                self.assertFalse(w.app.mascot.destroyed)
                self.assertEqual(w.app.windows, [w.app.mascot])

    def test_minimize_restore_minimize_during_creation_makes_one_mascot_and_the_last_wins(self):
        for last in ("minimized", "restored"):
            with self.subTest(last):
                w = self.world()
                real = w.webview.create_window.side_effect
                creating, finish = threading.Event(), threading.Event()
                def create(title, creating=creating, finish=finish, real=real, **kw):
                    creating.set()
                    finish.wait(5)
                    return real(title, **kw)
                w.webview.create_window.side_effect = create
                first = threading.Thread(target=w.app.to_mascot, daemon=True)
                first.start()
                self.assertTrue(creating.wait(5))
                w.app.to_window()
                w.app.to_mascot()
                if last == "restored":
                    w.app.to_window()
                finish.set()
                first.join(5)
                self.assertFalse(first.is_alive())
                self.assertEqual((w.webview.create_window.call_count, len(w.made)), (1, 1))
                w.made[0].events.loaded.fire()
                w.tick(1)
                self.assertEqual((w.app.mascot_mode, w.visible), (last == "minimized",) * 2)
                main = [c for n, c in w.calls if n == "main" and c in ("show()", "hide()")]
                self.assertEqual(main[-1], "hide()" if last == "minimized" else "show()")


    def check_main_matches_the_mode(self, w):
        main = [c for n, c in w.calls if n == "main" and c in ("show()", "hide()")]
        self.assertEqual(main[-1], "hide()" if w.app.mascot_mode else "show()", w.calls)
        pause = [c for n, c in w.calls if n == "main" and c.startswith("coco.pause")]
        self.assertEqual(pause[-1], f"coco.pause({str(w.app.mascot_mode).lower()})", w.calls)

    def test_a_switch_while_the_other_is_still_at_the_main_window_has_the_last_word(self):
        for first, then, during in (("to_mascot", "to_window", "coco.pause(true)"),
                                    ("to_mascot", "to_window", "before hide"),
                                    ("to_mascot", "to_window", "after hide"),
                                    ("to_window", "to_mascot", "before show"),
                                    ("to_window", "to_mascot", "coco.pause(false)")):
            with self.subTest(first=first, during=during):
                w = self.world()
                if first == "to_window":
                    w.app.to_mascot()
                    w.tick(1)
                switched = []
                def switch(at, during=during, then=then, w=w, switched=switched):
                    if at == during and not switched:
                        switched.append(at)
                        getattr(w.app, then)()
                page = w.app.main
                def js(win, call, w=w, switch=switch):
                    w.js(win, call)
                    if win is w.app.main:
                        switch(call)
                def wrap(real, name, switch=switch):
                    def call():
                        switch("before " + name)
                        real()
                        switch("after " + name)
                    return call
                w.app._js = js
                page.hide, page.show = wrap(page.hide, "hide"), wrap(page.show, "show")
                getattr(w.app, first)()
                self.assertEqual(switched, [during])
                self.assertEqual(w.app.mascot_mode, then == "to_mascot")
                self.check_main_matches_the_mode(w)
                if w.made:
                    w.made[-1].events.loaded.set()
                w.tick(1)
                self.assertEqual(w.visible, w.app.mascot_mode)

    def test_a_minimize_right_after_a_failed_creation_makes_her(self):
        w = self.world()
        w.fail_create = 1
        show, again = w.app.main.show, []
        def show_then_minimize():
            show()
            if not again:
                again.append(1)
                w.app.to_mascot()   ## While the failure is still putting the window back
        w.app.main.show = show_then_minimize
        with self.assertLogs("coco.mascot", "ERROR"):
            w.app.to_mascot()
        self.assertEqual((w.app.mascot_mode, len(w.made), w.app._making), (True, 1, False))
        self.assertIs(w.app.mascot, w.made[0])
        self.check_main_matches_the_mode(w)
        w.made[0].events.loaded.fire()
        w.tick(1)
        self.assertTrue(w.visible)


class PlacementTest(unittest.TestCase):
    def inside(self, w):
        left, top, width, height = w.work
        x, y = w.pos
        self.assertTrue(left <= x and x + w.size[0] <= left + width and top <= y and y + w.size[1] <= top + height,
                        (w.pos, w.size, w.work, w.state))

    def walk(self, w, side):
        self.assertTrue(w.app.handle_body_command(f"walk {side}"))
        for _ in range(1000):
            w.tick()
            self.inside(w)
            if w.state != "walk":
                return
        self.fail("she never arrived")

    def perch(self, w, windows):
        w.windows = windows
        self.assertTrue(w.app.perch_on_window())
        for _ in range(1000):
            w.tick()
            self.inside(w)
            if w.state == "perched":
                return
        self.fail("she never got up there")

    def standing_walking_perching(self, w, scale):
        import mascot_brain as mb
        left, top, width, height = w.work
        floor = top + height - w.size[1]
        w.tick(1)
        self.inside(w)
        self.walk(w, "left")
        self.assertEqual(w.pos, (left + round(mb.MARGIN_PX * scale), floor))
        self.walk(w, "right")
        self.assertEqual(w.pos, (left + width - w.size[0] - round(mb.MARGIN_PX * scale), floor))
        ledge_top = top + height * 3 // 4
        self.perch(w, [ledge(7, left + 100, ledge_top, left + width - 100, top + height)])
        self.assertEqual(w.pos[1], ledge_top - w.size[1] + round(window.SEAT_OFFSET_PX * scale))
        w.app.handle_body_command("stand up")
        w.tick(1)
        self.perch(w, [])   ## The taskbar: at floor height, so her toolbar isn't below the work area
        self.assertEqual((w.app._perch[0], w.pos[1]), (0, floor))

    def test_c19_she_stays_inside_the_work_area_at_every_scale(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            with self.subTest(scale=scale):
                self.standing_walking_perching(World(self, (0, 0, 3840, 2088), scale=scale), scale)

    def test_c19_a_window_ledge_so_low_her_toolbar_would_hang_off_is_skipped(self):
        w = World(self)
        w.windows = [ledge(7, 300, 960, 1500, 1032)]
        w.tick(1)
        w.app.perch_on_window()
        self.assertEqual(w.app._perch[0], 0)

    def test_c20_negative_and_stacked_monitors(self):
        for work in ((-2560, 300, 2560, 1400), (200, -1440, 2560, 1392), (-1280, -1024, 1280, 984)):
            with self.subTest(work=work):
                w = World(self, work)
                self.standing_walking_perching(w, 1.0)
                w.app.handle_body_command("stand up")
                w.tick(1)
                hand = Hand(self, w)
                hand.move(-50, -200)
                drop_x, drop_y = w.pos[0], w.pos[1]
                hand.release()
                w.tick(1)
                self.assertEqual(w.pos, (drop_x, drop_y))

    def test_c20_a_removed_monitor_or_changed_work_area_puts_her_on_a_visible_floor_within_1_s(self):
        for perch in (None, "taskbar", "window"):
            for work in ((0, 0, 1920, 1032), (-1600, -900, 1600, 860)):
                with self.subTest(perch=perch, work=work):
                    w = World(self, (1920, 200, 2560, 1392))
                    w.tick(1)
                    if perch:
                        self.perch(w, [ledge(7, 2200, 1200, 4000, 1500)] if perch == "window" else [])
                    w.work = work
                    w.tick(1)
                    self.inside(w)
                    self.assertEqual(w.pos[1], work[1] + work[3] - 580)
                    self.assertNotEqual(w.state, "perched")

    def test_a_work_area_shorter_than_she_is_keeps_her_top_on_screen(self):
        w = World(self, (0, 0, 1280, 500))
        w.tick(1)
        self.assertEqual(w.pos[1], 0)


class MascotLoopTest(unittest.TestCase):
    def test_c22_a_failing_tick_is_logged_once_and_the_loop_carries_on(self):
        app = World(self).app
        app._wake = mock.Mock()
        ticks = []
        def tick(now):
            ticks.append(now)
            if len(ticks) >= 6:
                app.core.stopping.set()
            elif len(ticks) == 4:
                raise ValueError("a different one")
            elif len(ticks) != 5:
                raise OSError("boom")
        app._mascot_tick = tick
        with self.assertLogs("coco.mascot", "ERROR") as logs:
            app._mascot_loop()
        self.assertEqual(len(ticks), 6)
        self.assertEqual([r.exc_info[0] for r in logs.records], [OSError, ValueError])


class MascotTickTest(unittest.TestCase):
    def test_c1_a_perch_holds_without_looking_like_a_drag(self):
        for work in ((0, 0, 1920, 1032), (-2560, -1440, 2560, 1392)):   ## Also a monitor at negative coordinates
            with self.subTest(work=work):
                w = World(self, work)
                left, top = work[0] + 300, work[1] + 700
                w.windows = [ledge(7, left, top, left + 900, top + 300)]
                w.tick()
                self.assertTrue(w.app.perch_on_window())
                approach = []
                for _ in range(1000):   ## Bounded: she walks to under the ledge first
                    w.tick()
                    if w.state == "perched":
                        break
                    approach.append(w.state)
                self.assertEqual(set(approach), {"walk"})   ## Never "dragged" on the way
                seen = {(w.state, w.pos)}
                for _ in range(160):
                    w.tick()
                    seen.add((w.state, w.pos))
                self.assertEqual(len(seen), 1, seen)
                state, (x, y) = seen.pop()
                self.assertEqual((state, y), ("perched", top - 580 + 120))
                self.assertTrue(left <= x + 160 < left + 900)
                self.assertEqual(len(w.said("coco.sit(")), 1)

    def test_c2_a_moved_or_closed_window_puts_her_back_on_the_floor(self):
        for after in ([ledge(7, 500, 700, 1400, 900)], []):
            w = World(self)
            w.windows = [ledge(7, 300, 700, 1200, 1000)]
            w.tick()
            w.app.perch_on_window()
            w.tick(1)
            w.windows = after
            w.tick(0.4)
            self.assertEqual((w.state, w.pos[1]), ("idle", 1032 - 580))
            self.assertEqual(w.said("coco.stand")[-1], "coco.stand()")

    def test_c2_dragging_her_off_a_perch_ends_it_at_once(self):
        w = World(self)
        w.windows = [ledge(7, 300, 700, 1200, 1000)]
        w.tick()
        w.app.perch_on_window()
        w.tick(1)
        hand = Hand(self, w)   ## You picked her up
        hand.move(200 - w.pos[0], 100 - w.pos[1])
        w.tick()
        self.assertEqual((w.state, w.said("coco.stand")), ("dragged", ["coco.stand()"]))
        hand.release()

    def test_a_covered_ledge_is_skipped(self):
        w = World(self)
        w.windows = [ledge(3, 0, 100, 1920, 1032), ledge(7, 300, 700, 1200, 1000)]   ## Front one too high to sit on
        w.tick()
        self.assertTrue(w.app.perch_on_window())
        self.assertEqual(w.app._perch[0], 0)   ## The taskbar, not thin air over window 3

    def test_c7_half_an_hour_of_ticks_never_stands_a_standing_page(self):
        w = World(self, seed=3)
        w.windows = [ledge(7, 300, 700, 1200, 1000)]
        w.tick(1800, dt=0.25)
        seat = [c for c in w.said() if c.startswith(("coco.sit(", "coco.stand("))]
        self.assertTrue(seat)
        self.assertNotEqual(seat[0], "coco.stand()")
        self.assertTrue(all(a != "coco.stand()" or b != "coco.stand()" for a, b in pairwise(seat)), seat)
        self.assertFalse(w.said("coco.react"))
        self.assertTrue(w.said("coco.fidget"))
        self.assertGreaterEqual(len({c for c in seat if c != "coco.stand()"}), 2)
        self.assertIsNotNone(w.app._perch)   ## She perched at least once

    def test_c10_c11_away_and_back_on_the_wire_and_the_gaze_is_released_once(self):
        w = World(self)
        w.tick(1)
        w.mouse = (900, 500)
        w.tick(12)
        self.assertEqual(w.said("coco.gazeTo").count("coco.gazeTo(null, null)"), 1)
        self.assertEqual(w.said("coco.gazeTo")[-1], "coco.gazeTo(null, null)")
        w.idle = 400.0
        w.tick(2)
        self.assertEqual(len(w.said("coco.sit(")), 1)
        w.calls.clear()
        w.idle = 0.0
        back = w.now
        for _ in range(200):
            w.tick()
            if w.said("coco.stand"):
                break
        self.assertTrue(0.8 <= w.now - back <= 1.8, w.now - back)
        w.tick(5)
        self.assertEqual(w.said("coco.react"), ['coco.react("greet")'])

    def test_no_page_calls_over_many_unchanged_ticks(self):
        w = World(self)
        w.tick(5)
        w.calls.clear()
        moves = len(w.moves)
        w.tick(10)   ## Before the first roam (18 s) and action (30 s)
        self.assertEqual((w.calls, len(w.moves)), ([], moves))

    def test_fullscreen_during_perch_and_away_pauses_and_sends_no_gaze_or_cue(self):
        for away in (False, True):
            with self.subTest(away=away):
                w = World(self)
                w.tick(1)
                if away:
                    w.idle = 400.0
                else:
                    w.app.perch_on_window()
                w.tick(1)
                w.calls.clear()
                w.log.clear()
                w.fullscreen = True
                w.tick(1)
                self.assertEqual([e for e in w.log if e[0] != "move" and e[1:] != ("coco.stand()",)][:3],
                                 [("region", []), ("visible", False), ("mascot", "coco.pause(true)")])
                self.assertFalse(w.visible)
                self.assertEqual(w.said("coco.stand"), [] if away else ["coco.stand()"])
                w.calls.clear()
                w.tick(60)
                self.assertEqual(w.calls, [])
                w.log.clear()
                w.fullscreen, w.idle = False, 0.0
                w.tick(5)
                self.assertEqual(w.calls[0], ("mascot", f"coco.pause(false, {w.app._show_id})"))
                self.assertEqual([e[0] for e in w.log[:5]], ["region", "move", "visible", "mascot", "region"])
                self.assertTrue(w.visible and w.app._revealed)
                self.assertNotIn(("mascot", "show()"), w.calls)
                self.assertEqual(w.said("coco.stand"), ["coco.stand()"] if away else [])

    def test_a_mode_switch_while_seated_stands_the_page_up_on_return(self):
        w = World(self)
        w.tick(1)
        w.app.handle_body_command("sit down")
        w.tick(1)
        w.app.to_window()
        w.calls.clear()
        w.tick(2)
        self.assertEqual(w.calls, [])
        w.app.to_mascot()
        w.log.clear()
        w.tick(1)
        self.assertEqual(w.said("coco.stand"), ["coco.stand()"])
        ## Empty region, move, show, the pose, then the unpause, so her first fresh frame is already right
        self.assertEqual([e for e in w.log if e[0] != "move"][:4],
                         [("region", []), ("visible", True), ("mascot", "coco.stand()"),
                          ("mascot", f"coco.pause(false, {w.app._show_id})")])
        self.assertLess(w.log.index(("region", [])), [e[0] for e in w.log].index("move"))

    def test_c13_point_aims_left_or_right_of_her_typed_or_spoken(self):
        import json as js
        w = World(self)
        w.tick(1)
        def aim(x, say):
            w.mouse, w.calls = (x, 500), []
            say("point at this")
            return js.loads("[" + w.said("coco.pointAt(")[0][len("coco.pointAt("):-1] + "]")[0]
        api = window.Api(w.app)
        self.assertLess(aim(10, api.send), 0)             ## +x is her left, which is screen right
        self.assertGreater(aim(1900, api.send), 0)
        w.app.core.run_turn = fake_turn()
        self.assertLess(aim(10, lambda t: w.app.core.handle("voice", t)), 0)

    def test_a_perch_approach_moves_her_a_step_at_a_time(self):
        import mascot_brain as mb
        w = World(self)
        w.windows = [ledge(7, 1200, 700, 1900, 1000)]
        w.tick()
        start = w.pos
        self.assertTrue(w.app.perch_on_window())
        path = [start]
        while w.state != "perched" and len(path) < 1000:
            w.tick()
            path.append(w.pos)
        self.assertGreater(len(path), 10)
        floor, up = path[:-1], path[-1]
        self.assertEqual({y for _, y in floor}, {start[1]})
        stride = mb.WALK_SPEED_PX_S * 0.032 + 2
        self.assertTrue(all(abs(b[0] - a[0]) <= stride for a, b in pairwise(floor)), floor)
        self.assertLessEqual(abs(up[0] - floor[-1][0]), stride)
        self.assertLess(up[1], start[1])

    def test_can_you_point_at_this_sends_the_point_and_then_the_curious_reaction(self):
        w = World(self)
        w.tick(1)
        w.calls.clear()
        window.Api(w.app).send("can you point at this?")
        self.assertEqual(len(w.said("coco.pointAt(")), 1)
        events = [w.app.outbox.get_nowait() for _ in range(w.app.outbox.qsize())]
        self.assertIn({"type": "react", "emotion": "curious"}, events)   ## The page has to keep the point over this

    def test_c14_a_spoken_command_acts_and_still_reaches_the_agent(self):
        w = World(self)
        w.tick(1)
        got = []
        def run(text, history, on_text=None, input_mode="text"):
            got.append(text)
            return "Fine."
        w.app.core.run_turn = run
        w.app.core.handle("voice", "Coco, sit down")
        w.tick(1)
        self.assertEqual((w.state, len(w.said("coco.sit("))), ("sit", 1))
        w.app.core.handle("voice", "how do I stand up a server")
        w.tick(1)
        self.assertEqual(w.state, "sit")
        w.app.brain.command = mock.Mock(side_effect=RuntimeError("boom"))
        w.app.core.handle("voice", "stand up")
        self.assertEqual(got, ["Coco, sit down", "how do I stand up a server", "stand up"])

    def test_commands_from_other_threads_while_the_loop_ticks(self):
        w = World(self)
        w.tick(1)
        errors, stop = [], threading.Event()
        def speak():
            try:
                while not stop.is_set():
                    for text in ("sit down", "stand up", "walk left", "perch on a window", "stop walking"):
                        w.app.handle_body_command(text)
            except Exception as e:
                errors.append(e)
        ## The lock checks in World.outside would see the other thread's lock, so use plain fakes here
        w.outside = lambda what: None
        real_js = w.js
        def js(win, call):   ## World.js checks _view_lock too
            if call.startswith("coco.pause(false, "):
                real_js(win, call)
        w.app._js = js
        t = threading.Thread(target=speak, daemon=True)
        t.start()
        w.tick(30)
        stop.set()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(w.app.mascot_mode and w.app._revealed)

    def test_c18_app_events_get_a_reaction_and_a_successful_tool_does_not(self):
        w = World(self)
        for event, tag in (({"type": "notice", "text": "x"}, "greet"), ({"type": "approval", "id": "1"}, "curious"),
                           ({"type": "tool_done", "ok": False}, "annoyed"), ({"type": "tool_done", "ok": True}, None),
                           ({"type": "text", "text": "x"}, None)):
            w.app.post(event)
            got = [w.app.outbox.get_nowait() for _ in range(w.app.outbox.qsize())]
            self.assertEqual(got, [event] + ([{"type": "react", "emotion": tag}] if tag else []))



class StuckPageTest(unittest.TestCase):
    """A dead page never returns from evaluate_js, so the fallback can't live on the thread that calls it."""

    def stuck(self, w, when=lambda call: True):
        """Mascot page calls matching when never return (until the test ends). Set once one is stuck."""
        stuck, release = threading.Event(), threading.Event()
        def js(win, call):
            if win is not None and win.name == "mascot" and when(call) and not release.is_set():
                w.calls.append((win.name, call))
                stuck.set()
                release.wait(20)
                return
            w.js(win, call)
        w.app._js = js
        self.releases.append(release)
        return stuck

    def thread(self, target):
        t = threading.Thread(target=target, daemon=True)
        t.start()
        self.threads.append(t)
        return t

    def setUp(self):
        self.releases, self.threads = [], []

    def tearDown(self):
        for release in self.releases:
            release.set()
        for t in self.threads:
            t.join(5)
            self.assertFalse(t.is_alive())

    def check(self, w, after=0.0):
        """One watcher check, `after` seconds on. It has to come back even with the page stuck."""
        w.now += after
        t = self.thread(lambda: w.app._check_shape(w.now))
        t.join(5)
        self.assertFalse(t.is_alive(), "the check is stuck behind the page")

    def falls_back(self, w):
        self.check(w)
        self.check(w, window.SHAPE_WAIT_S - 0.1)
        self.assertTrue(w.app.mascot_mode)
        with self.assertLogs("coco.mascot", "WARNING"):
            self.check(w, 0.2)
        self.assertFalse(w.app.mascot_mode or w.visible)
        main = [c for n, c in w.calls if n == "main"]
        self.assertEqual([c for c in main if c in ("show()", "hide()")][-1], "show()")

    def test_the_window_comes_back_with_the_tick_stuck_in_a_page_call_every_time(self):
        w = World(self)
        stuck = self.stuck(w)
        self.thread(w.tick)
        self.assertTrue(stuck.wait(5))
        self.falls_back(w)
        first_pause = w.app._pausing
        for _ in range(2):   ## Minimized again, the tick still stuck in the old call
            w.app.to_mascot()
            self.falls_back(w)
        self.assertIs(w.app._pausing, first_pause)   ## One stuck pause at a time, not one a minimize

    def test_the_window_comes_back_when_she_cant_be_shown_again_after_fullscreen(self):
        w = World(self)
        w.tick(1)
        w.fullscreen = True
        w.tick(1)
        w.fullscreen = False
        stuck = self.stuck(w, lambda call: call.startswith("coco.pause(false"))
        self.thread(lambda: w.tick(1))
        self.assertTrue(stuck.wait(5))
        self.falls_back(w)

    def test_the_window_comes_back_when_create_window_never_returns(self):
        w = World(self)
        w.app.mascot, w.app.mascot_mode, w.app._mascot_handle, w.app._api = None, False, 0, object()
        creating, release = threading.Event(), threading.Event()
        self.releases.append(release)
        def create(*a, **kw):
            creating.set()
            release.wait(20)
            raise RuntimeError("gave up")
        patch = mock.patch.dict(sys.modules, {"webview": mock.Mock(create_window=create)})
        patch.start()
        self.addCleanup(patch.stop)
        def minimize():
            with self.assertLogs("coco.mascot", "ERROR"):
                w.app.to_mascot()
        self.thread(minimize)
        self.assertTrue(creating.wait(5))
        self.falls_back(w)
        w.app.to_mascot()   ## Still being made: returns at once, and is watched again
        self.falls_back(w)

    def test_it_never_fires_behind_fullscreen_or_once_a_shape_is_in(self):
        for case in ("fullscreen", "shape", "not minimized"):
            with self.subTest(case):
                w = World(self)
                w.auto_shape = case == "shape"
                w.tick(1)
                if case == "fullscreen":
                    w.fullscreen = True   ## The tick is stuck, say: she's still unrevealed, and rightly unseen
                elif case == "not minimized":
                    w.app.to_window()
                calls = len(w.calls)
                mode = w.app.mascot_mode
                with self.assertNoLogs("coco.mascot", "WARNING"):
                    for _ in range(200):
                        self.check(w, 0.5)
                self.assertEqual((w.app.mascot_mode, len(w.calls)), (mode, calls))

    def test_the_wait_starts_over_for_a_new_showing_and_an_old_one_is_ignored(self):
        w = World(self)
        w.auto_shape = False
        w.tick(1)
        self.check(w)
        old = (w.app._switches, w.app._show_id)
        w.now += 10
        w.app.to_window()
        w.app.to_mascot()
        w.tick(1)
        self.check(w)
        self.check(w, 10)   ## 20 s since the first check, 10 since this showing's
        self.assertTrue(w.app.mascot_mode)
        w.app.to_window(unanswered=old)   ## A verdict that arrives late
        self.assertTrue(w.app.mascot_mode and w.visible)
        now = (w.app._switches, w.app._show_id)
        self.assertTrue(w.app.apply_shape(w.app._show_id, 1, 320, 580, "0,0,320,580"))
        w.app.to_window(unanswered=now)   ## The shape came between the check and the switch
        self.assertTrue(w.app.mascot_mode and w.app._revealed)

    def test_the_watcher_checks_on_the_clock_survives_an_error_and_is_started(self):
        app = World(self).app
        checks, waits = [], []
        def check(now):
            checks.append(now)
            if len(checks) == 1:
                raise OSError("boom")
        app._check_shape = check
        app.core.stopping = mock.Mock(wait=lambda s: waits.append(s) or len(waits) > 3)
        with self.assertLogs("coco.mascot", "ERROR"):
            app._shape_watch()
        self.assertEqual((len(checks), set(waits)), (3, {window.SHAPE_CHECK_S}))

        started = []
        def thread(target=None, **kw):
            started.append(getattr(target, "__name__", ""))
            return mock.Mock()
        fakes = {"webview": mock.MagicMock(), "job_apply_server": mock.Mock()}
        with mock.patch.dict(sys.modules, fakes), mock.patch.object(window.threading, "Thread", thread):
            app.run()
        self.assertIn("_shape_watch", started)


class SizeTest(unittest.TestCase):
    def fake_net(self):
        return mock.patch.dict(sys.modules, {"System": mock.Mock(Action=lambda f: f),
                                             "System.Drawing": mock.Mock(Size=lambda w, h: (w, h))})

    def test_size_mascot_sets_the_client_size_at_the_display_scale_on_the_ui_thread(self):
        class Form:
            def __init__(self, scale):
                self._scale, self.invoking, self.sizes = scale, False, []

            def Invoke(self, action):
                self.invoking = True
                action()
                self.invoking = False

            def __setattr__(self, name, value):
                if name == "ClientSize":
                    self.sizes.append((value, self.invoking))
                super().__setattr__(name, value)

        for scale, size in ((1.0, (320, 580)), (1.25, (400, 725)), (1.5, (480, 870)), (2.0, (640, 1160))):
            form = Form(scale)
            with self.fake_net():
                self.assertTrue(window.size_mascot(mock.Mock(native=form), 320, 580))
            self.assertEqual(form.sizes, [(size, True)])

    def test_size_mascot_is_harmless_when_it_cant(self):
        broken = mock.Mock()
        broken.Invoke.side_effect = RuntimeError("closing")
        with self.fake_net():
            for native in (None, broken):
                self.assertFalse(window.size_mascot(mock.Mock(native=native), 320, 580))
        with mock.patch.dict(sys.modules, {"System": None}):   ## Not Windows
            self.assertFalse(window.size_mascot(mock.Mock(), 320, 580))

    @unittest.skipUnless(sys.platform == "win32", "WinForms is Windows only")
    def test_size_mascot_corrects_a_real_borderless_form_made_as_pywebview_does(self):
        ## In its own process: loading .NET changes this thread's COM setup. The form is never shown
        code = """
import sys, types
try:
    import clr
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    import System.Windows.Forms as forms
    from System.Drawing import Size
except Exception as e:
    print("unavailable:", e)
    sys.exit(3)
import window
class Form(forms.Form):
    pass
for scale in (1.0, 1.25):
    form = Form()
    try:
        form._scale = scale
        form.Handle
        want = (int(320 * scale), int(580 * scale))
        form.Size = Size(*want)
        form.FormBorderStyle = getattr(forms.FormBorderStyle, "None")
        shrunk = (form.ClientSize.Width, form.ClientSize.Height)
        assert shrunk[0] < want[0] and shrunk[1] < want[1], ("did not shrink", shrunk)
        assert window.size_mascot(types.SimpleNamespace(native=form), 320, 580)
        got = (form.ClientSize.Width, form.ClientSize.Height, form.Width, form.Height)
        assert got == want * 2, (got, want)
        assert not form.Visible
    finally:
        form.Dispose()
"""
        r = subprocess.run([sys.executable, "-c", code], cwd=LOOP, capture_output=True, text=True, timeout=60)
        if r.returncode == 3:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class JobsServerLifecycleTest(unittest.TestCase):
    def make_app(self):
        from types import SimpleNamespace
        return window.App(SimpleNamespace(speak=False, voice=False, tts=None, mic=None, speaker=None))

    def test_jobs_server_initialized_to_none_and_quit_is_safe_early(self):
        app = self.make_app()
        self.assertIsNone(app._jobs_server)
        app.quit()
        app.quit()   ## Idempotent

    def test_quit_shuts_down_and_closes_jobs_server_even_on_errors(self):
        app = self.make_app()
        server = mock.Mock()
        server.shutdown.side_effect = RuntimeError("boom")
        app._jobs_server = server
        with self.assertLogs("coco.jobs", level="ERROR") as logs:
            app.quit()
        server.shutdown.assert_called_once()
        server.server_close.assert_called_once()
        self.assertIsNone(app._jobs_server)
        self.assertTrue(any("Failed to shut down job_apply_server" in m for m in logs.output))
        ## Second quit() doesn't call shutdown again
        app.quit()
        server.shutdown.assert_called_once()

    def test_run_logs_jobs_server_startup_failure(self):
        import types
        class DummyEvent:
            def __iadd__(self, fn):
                return self
        app = self.make_app()
        fake_webview = mock.Mock()
        fake_win = mock.Mock()
        fake_win.events = types.SimpleNamespace(minimized=DummyEvent(), shown=DummyEvent(), closed=DummyEvent())
        fake_webview.create_window.return_value = fake_win
        fake_jobs = types.SimpleNamespace(serve_in_background=mock.Mock(side_effect=OSError("port busy")))
        with mock.patch.dict(sys.modules, {"webview": fake_webview, "job_apply_server": fake_jobs}), \
             mock.patch.object(window.threading, "Thread", return_value=mock.Mock()), \
             self.assertLogs("coco.jobs", level="ERROR") as logs:
            app.run()
        self.assertIsNone(app._jobs_server)
        self.assertTrue(any("Failed to start job_apply_server" in m for m in logs.output))


if __name__ == "__main__":
    unittest.main()
