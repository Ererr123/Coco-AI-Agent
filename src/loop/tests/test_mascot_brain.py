"""Tests for Stage 4 roaming mascot brain (src/loop/mascot_brain.py)."""
import random
import subprocess
import sys
import unittest
from itertools import pairwise
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mascot_brain as mb


class MascotBrainTests(unittest.TestCase):
    def test_fullscreen_hides_mascot(self):
        brain = mb.MascotBrain(start_x=500, start_y=400)
        d = brain.step(mb.Observation(fullscreen=True, now=1.0), 0.05)
        self.assertEqual(d.state, "hidden")
        self.assertFalse(d.visible)

    def test_dragging_and_release_keeps_drop_x_and_lands_on_taskbar(self):
        brain = mb.MascotBrain(start_x=300, start_y=200)
        d1 = brain.step(mb.Observation(dragging=True, window_x=820, taskbar_y=1000, now=5.0), 0.05)
        self.assertEqual(d1.state, "dragged")
        self.assertEqual(d1.x, 820)
        d2 = brain.step(mb.Observation(dragging=False, window_x=850, taskbar_y=1000, now=6.0), 0.05)
        self.assertEqual(d2.state, "idle")
        self.assertEqual(d2.x, 850)
        self.assertEqual(d2.y, 1000 - brain.height)

    def test_away_stops_roaming_and_does_not_immediately_walk_on_return(self):
        brain = mb.MascotBrain(start_x=500, start_y=500, rng=random.Random(2))
        brain.target_x = 100.0
        brain.next_roam_at = 1.0
        d = brain.step(mb.Observation(idle_s=mb.AWAY_SECONDS + 10, now=100.0), 0.1)
        self.assertEqual(d.state, "away")
        self.assertIsNone(brain.target_x)
        # First active tick back must stay idle instead of bolting away
        d2 = brain.step(mb.Observation(idle_s=0.0, now=101.0), 0.1)
        self.assertEqual(d2.state, "idle")

    def test_walks_smoothly_and_handles_screen_shrink(self):
        brain = mb.MascotBrain(start_x=100, start_y=500, rng=random.Random(1))
        brain.target_x = 400.0
        d = brain.step(mb.Observation(screen_w=1920, taskbar_y=1032, now=1.0), 0.1)
        self.assertEqual(d.state, "walk")
        self.assertEqual(d.facing, "right")
        self.assertGreater(d.x, 100)
        # Shrink screen mid-walk: target_x re-clamps so she arrives cleanly instead of skating forever
        for i in range(40):
            d = brain.step(mb.Observation(screen_w=640, taskbar_y=1032, now=1.1 + i * 0.1), 0.1)
        self.assertEqual(d.state, "idle")
        self.assertEqual(d.facing, "front")
        self.assertLessEqual(d.x, 640 - brain.width - mb.MARGIN_PX)

    def test_bored_holds_past_one_frame(self):
        brain = mb.MascotBrain(start_x=500, start_y=500)
        brain.bored_until = 20.0
        d1 = brain.step(mb.Observation(now=15.0), 0.05)
        d2 = brain.step(mb.Observation(now=16.0), 0.05)
        self.assertEqual(d1.state, "bored")
        self.assertEqual(d2.state, "bored")
        d3 = brain.step(mb.Observation(now=21.0), 0.05)
        self.assertEqual(d3.state, "idle")

    def test_gaze_tracks_mouse_direction(self):
        brain = mb.MascotBrain(start_x=500, start_y=500)
        d_left = brain.step(mb.Observation(mouse_x=50, mouse_y=500, now=1.0), 0.05)
        d_right = brain.step(mb.Observation(mouse_x=1800, mouse_y=500, now=1.1), 0.05)
        self.assertLess(d_left.gaze[0], 0)
        self.assertGreater(d_right.gaze[0], 0)

    def test_private_windll_does_not_mutate_shared_setwindowpos(self):
        if sys.platform != "win32":
            self.skipTest("win32 only")
        import ctypes
        self.assertIsNone(ctypes.windll.user32.SetWindowPos.argtypes)
        wa = mb.get_work_area(None)
        self.assertEqual(len(wa), 4)
        self.assertGreater(wa[2], 0)
        self.assertGreater(wa[3], 0)
        self.assertIsNone(mb.get_window_rect(0))
        self.assertIsInstance(mb.is_foreground_fullscreen(0), bool)
        self.assertGreater(mb.WALK_SPEED_PX_S, 150.0)


def run(brain, t0, seconds, dt=0.1, each=None, **obs):
    """Step the brain from t0 for seconds; returns [(t, Decision)]."""
    out = []
    for i in range(1, int(round(seconds / dt)) + 1):
        t = t0 + i * dt
        seen = {k: (v(t) if callable(v) else v) for k, v in obs.items()}
        out.append((t, brain.step(mb.Observation(now=t, **seen), dt)))
        if each:
            each(*out[-1])
    return out


def make(seed=1, x=600):
    brain = mb.MascotBrain(start_x=x, start_y=452, rng=random.Random(seed))
    brain.reset(x, 1000.0)
    return brain


class ReactivityBrainTests(unittest.TestCase):
    """docs/tickets/coco-reactivity.md; the numbers in the names are its acceptance criteria."""

    def test_c2_a_perch_expires_in_time_and_drag_fullscreen_away_or_a_lost_window_end_it(self):
        ## Negative coordinates: a monitor left of and above the main one
        screen = dict(work_left=-1920, work_top=-1080, taskbar_y=-48, mouse_x=-900, mouse_y=-500)
        floor = -48 - mb.MASCOT_HEIGHT

        def arrive(brain):
            """Walks her to the ledge; returns (time she got up there, the approach's decisions)."""
            brain.perch(-1400, -900, 1000.0)
            seen = []
            for i in range(1, 300):
                t = 1000.0 + i * 0.1
                d = brain.step(mb.Observation(now=t, **screen), 0.1)
                if d.state == "perched":
                    return t, seen
                seen.append(d)
            self.fail("she never got up there")

        for seed in range(5):
            brain = make(seed, x=-900)
            up, approach = arrive(brain)
            self.assertTrue(approach)
            self.assertEqual({(d.state, d.sit, d.y) for d in approach}, {("walk", None, floor)})
            held = [(brain.x, brain.y)]
            for t, d in run(brain, up, 100, **screen):
                if d.state != "perched":
                    break
                held.append((d.x, d.y))
            self.assertEqual(set(held), {(-1400, -900)})
            self.assertTrue(30 <= t - up <= 90, t - up)   ## Timed from arrival, not from setting off
            self.assertEqual((d.sit, d.y), (None, floor))
        for name, change in {"drag": dict(dragging=True, window_x=-700), "fullscreen": dict(fullscreen=True),
                             "away": dict(idle_s=mb.AWAY_SECONDS + 1), "lost": dict(perch_ok=False)}.items():
            with self.subTest(name):
                brain = make(3, x=-900)
                up, _ = arrive(brain)
                self.assertIsNotNone(brain.perched)
                d = brain.step(mb.Observation(now=up + 0.1, **{**screen, **change}), 0.1)
                self.assertIsNone(brain.perched)
                self.assertEqual(d.y, -900 if name == "drag" else floor)
                if name == "away":
                    self.assertEqual(d.state, "away")   ## Seated on the floor, not standing
                else:
                    self.assertIsNone(d.sit)

    def test_sitting_mode_holds_cross_legged_and_preserves_drop_y(self):
        brain = make(1, x=600)
        self.assertEqual(brain.set_mode("sitting", 10.0), "sitting")
        d = brain.step(mb.Observation(now=10.2, window_x=600, window_y=220, dragging=True), 0.1)
        self.assertEqual(d.y, 220)
        d2 = brain.step(mb.Observation(now=10.5, window_x=600, window_y=220, dragging=False), 0.1)
        self.assertEqual((d2.state, d2.sit, d2.y), ("sit", "cross legged", 220))
        self.assertEqual(mb.parse_body_command("sitting mode"), "sit_mode")
        self.assertEqual(mb.parse_body_command("idle mode"), "idle_mode")
        self.assertEqual(mb.parse_body_command("walk outward"), "front")
        self.assertEqual(mb.parse_body_command("walk inward"), "back")
        self.assertTrue(brain.command("back", 11.0))
        d3 = brain.step(mb.Observation(now=11.1), 0.1)
        self.assertEqual((d3.state, d3.facing), ("walk", "back"))

    def test_c7_thirty_minutes_of_unprompted_actions_are_spaced_and_varied(self):
        for seed, width in ((1, 1280), (2, 1920), (3, 5120), (4, 1920), (5, 2560)):
            with self.subTest(seed=seed, width=width):
                brain, actions, last, seats, ups = make(seed), [], [None], [], []

                def watch(t, d, brain=brain, actions=actions, last=last, seats=seats, ups=ups):
                    if d.cue and d.cue[0] == "perch":
                        actions.append((t, "perch", None))
                        brain.perch(700, 200, t)   ## She walks over first: no seat until she's there
                    elif d.cue:
                        actions.append((t, *d.cue))
                    elif d.state == "sit" and last[0] is None:
                        actions.append((t, "sit", d.sit))
                    if d.sit and d.sit != last[0]:   ## Every new seated clip, on the floor or on arrival
                        seats.append(d.sit)
                        if d.state == "perched" and last[0] is None:
                            ups.append(t)
                    last[0] = d.sit

                run(brain, 1000.0, 1800, each=watch, screen_w=width, idle_s=2.0)
                gaps = [b[0] - a[0] for a, b in pairwise(actions)]
                self.assertTrue(all(30 <= g <= 150 for g in gaps), (min(gaps), max(gaps)))
                kinds = [a[1] for a in actions]
                self.assertEqual(set(kinds), {"fidget", "sit", "perch"})   ## No react without an event
                self.assertTrue(all(a != b for a, b in pairwise(kinds)), kinds)
                self.assertIn(kinds.count("perch") - len(ups), (0, 1))   ## Each arrives (the last may be on its way)
                self.assertGreaterEqual(len({a[2] for a in actions if a[1] == "sit"}), 2)
                fidgets = [a[2] for a in actions if a[1] == "fidget"]
                self.assertTrue(all(a != b for a, b in pairwise(fidgets)), fidgets)
                self.assertTrue(all(a != b for a, b in pairwise(seats)), seats)   ## Perches share the seats

    def test_c8_an_unprompted_sit_ends_and_the_away_seat_rotates(self):
        brain = make(1)
        brain.next_action_at = 1000.05
        brain._actions = mb.Bag(("sit",), brain.rng)
        brain.next_roam_at = 9999.0
        seen = run(brain, 1000.0, 100)
        start = next(t for t, d in seen if d.sit)
        lasted = next(t for t, d in seen if t > start and not d.sit) - start
        self.assertTrue(20 <= lasted <= 90, lasted)

        away = run(make(2), 1000.0, 1800, dt=0.25, idle_s=mb.AWAY_SECONDS + 1)
        changes = [(t, b.sit) for (_, a), (t, b) in pairwise(away) if a.sit != b.sit]
        gaps = [b[0] - a[0] for a, b in pairwise(changes)]
        self.assertTrue(gaps and all(59.7 <= g <= 180.3 for g in gaps), gaps)
        self.assertEqual({d.sit for _, d in away}, {"hands resting", "cross legged", "impatiently"})
        self.assertEqual({d.state for _, d in away}, {"away"})

    def test_c10_she_rises_slowly_greets_once_per_ten_minutes_even_after_fullscreen(self):
        for between in (False, True):
            with self.subTest(fullscreen_between=between):
                brain, t = make(4), 1000.0

                def leave_and_return(t, between=between, brain=brain):
                    run(brain, t, 5, idle_s=mb.AWAY_SECONDS + 1)
                    if between:
                        run(brain, t + 5, 5, fullscreen=True)
                    back = run(brain, t + 10, 6)
                    stood = next(tt for tt, d in back if d.sit is None) - (t + 10)
                    self.assertTrue(0.8 <= stood <= 1.7, stood)
                    greets = [tt - (t + 10) for tt, d in back if d.cue == ("react", "greet")]
                    self.assertTrue(all(g >= stood + 0.5 for g in greets), greets)
                    return len(greets)

                self.assertEqual(leave_and_return(t), 1)
                self.assertEqual(leave_and_return(t + 100), 0)
                self.assertEqual(leave_and_return(t + 800), 1)

    def test_c11_the_cursor_holds_her_gaze_only_while_it_moves_and_for_8_s_at_most(self):
        brain = make(5)
        still = run(brain, 1000.0, 10)
        held = [t for t, d in still if d.gaze is not None]
        self.assertTrue(3.5 <= held[-1] - held[0] <= 4.1, held[-1] - held[0])
        brain = make(5)
        moving = run(brain, 1000.0, 60, mouse_x=lambda t: 200 + int(t * 100) % 900)
        stretch = longest = 0
        for _, d in moving:
            stretch = stretch + 1 if d.gaze is not None else 0
            longest = max(longest, stretch)
        self.assertTrue(70 <= longest <= 81, longest)
        self.assertIsNone(next(d for t, d in moving if t > 1008.5).gaze)

    def test_c14_a_body_command_is_the_whole_utterance(self):
        yes = {"sit down": "sit", "Coco, sit down.": "sit", "please take a seat": "sit", "Stand up, please!": "stand",
               "stop walking": "stop", "perch on a window": "perch", "walk left": "left", "go for a walk": "walk",
               "point at this": "point", "point here": "point", "point at that!": "point",
               "can you sit down for a bit?": "sit", "hey Coco, would you stand up now": "stand",
               "go and sit on the taskbar": "sit"}
        for text, kind in yes.items():
            self.assertEqual(mb.parse_body_command(text), kind, text)
        for text in ("how do I stand up a server", "can you stand up a server", "I need to sit down with my boss",
                     "don't sit down", "what's the point", "point at the bug in this file", "", None):
            self.assertIsNone(mb.parse_body_command(text), text)

    def test_c14_a_spoken_command_counts_as_activity(self):
        brain = make(6)
        run(brain, 1000.0, 1)
        self.assertTrue(brain.command("sit", 1001.0))
        d = run(brain, 1001.0, 5, idle_s=mb.AWAY_SECONDS + 60)[-1][1]   ## Talking doesn't reset the OS idle timer
        self.assertEqual(d.state, "sit")
        self.assertTrue(brain.command("stand", 1007.0))
        self.assertIsNone(run(brain, 1007.0, 1, idle_s=mb.AWAY_SECONDS + 60)[-1][1].sit)

    def test_c17_ten_window_switches_give_at_most_one_glance(self):
        brain = make(7)
        run(brain, 1000.0, 10, foreground=1, fg_x=100, fg_y=100)
        seen = run(brain, 1010.0, 5, foreground=lambda t: 2 + int((t - 1010.0) * 2), fg_x=100, fg_y=100)
        seen += run(brain, 1015.0, 20, foreground=99, fg_x=100, fg_y=100)
        looks = [t for (_, a), (t, b) in pairwise(seen) if a.gaze is None and b.gaze is not None]
        self.assertEqual(len(looks), 1, looks)
        self.assertTrue(0.5 <= looks[0] - 1010.0 <= 1.7, looks[0])
        self.assertLess(next(d for t, d in seen if t > looks[0] + 0.1).gaze[0], 0)

    def test_c19_after_a_drop_she_waits_then_fidgets_once(self):
        for seed in range(5):
            brain = make(seed)
            run(brain, 1000.0, 1, dragging=True, window_x=800)
            after = run(brain, 1001.0, 20)
            cues = [(t - 1001.0, d.cue) for t, d in after if d.cue]
            self.assertEqual(len(cues), 1, cues)
            self.assertEqual(cues[0][1][0], "fidget")
            self.assertTrue(1.0 <= cues[0][0] <= 2.2, cues)

    def test_nothing_happens_the_moment_she_is_back_from_a_long_fullscreen(self):
        for seed in range(8):
            brain = make(seed)
            run(brain, 1000.0, 600, dt=0.25, fullscreen=True)   ## Every timer is long overdue
            back = run(brain, 1600.0, 8)
            self.assertEqual({(d.state, d.sit, d.cue, d.x) for _, d in back}, {("idle", None, None, 600)}, seed)
        brain = make(1)
        self.assertTrue(brain.command("walk", 1000.0))
        x = run(brain, 1000.0, 0.5)[-1][1].x
        run(brain, 1000.5, 1, fullscreen=True)
        self.assertEqual({(d.state, d.x) for _, d in run(brain, 1001.5, 8)}, {("idle", x)})

    def test_a_perch_approach_is_skipped_when_close_and_cancelled_by_anything_that_takes_over(self):
        for dx, state in ((mb.PERCH_NEAR_PX, "perched"), (mb.PERCH_NEAR_PX + 1, "walk")):
            brain = make(2)
            brain.perch(600 + dx, 200, 1000.0)
            self.assertEqual(brain.state, state, dx)

        def step(**obs):
            return lambda brain: run(brain, 1001.0, 0.1, **obs)

        cancels = {"lost window": step(perch_ok=False), "drag": step(dragging=True, window_x=300),
                   "fullscreen": step(fullscreen=True), "away": step(idle_s=mb.AWAY_SECONDS + 1),
                   "reset": lambda b: b.reset(300, 1001.0)}
        for kind in ("stop", "stand", "sit", "left"):
            cancels[kind] = lambda b, kind=kind: self.assertTrue(b.command(kind, 1001.0))
        for name, cancel in cancels.items():
            with self.subTest(name):
                brain = make(3, x=100)
                brain.perch(1400, 200, 1000.0)
                self.assertEqual(run(brain, 1000.0, 1)[-1][1].state, "walk")
                cancel(brain)
                after = run(brain, 1001.1, 30)
                self.assertNotIn("perched", {d.state for _, d in after})
                self.assertIsNone(brain.perched)
                self.assertLess(max(d.x for _, d in after), 1400)

    def test_a_body_command_takes_the_recognizers_spellings_of_her_name(self):
        yes = {"Coco. Sit down.": "sit", "cocoa, sit down": "sit", "Koko! Stand up": "stand", "hi coco sit down": "sit",
               "okay Coco, walk left": "left", "so sit down": "sit", "So, Coco. Walk right.": "right",
               "can you point at this?": "point", "sit down, cocoa": "sit"}
        for text, kind in yes.items():
            self.assertEqual(mb.parse_body_command(text), kind, text)
        for text in ("so I sit down with my boss", "Coco. How do I stand up a server?", "so can you stand up a server",
                     "cocoa is how I stand up in the morning", "so don't sit down", "so what's the point"):
            self.assertIsNone(mb.parse_body_command(text), text)

    def test_a_repeated_name_cannot_hang_the_parser(self):
        code = ("import mascot_brain as mb\n"
                "for part in ('Hey Coco. ', 'coco, ', 'please '):\n"
                "    assert mb.parse_body_command(part * 300 + 'what is up') is None\n"
                "    assert mb.parse_body_command('sit down, ' + part * 300 + 'what is up') is None\n"
                "    assert mb.parse_body_command(part * 300 + 'sit down') == 'sit'\n")
        ## In a child process: re can't be interrupted, so a hang here would hang the whole suite
        subprocess.run([sys.executable, "-c", code], cwd=Path(mb.__file__).parent, timeout=20, check=True)

    def test_stopping_to_point_holds_off_an_overdue_action(self):
        for seed in range(8):
            brain = make(seed)
            brain.next_action_at = 1002.0
            self.assertTrue(brain.command("stop", 1000.5))
            after = run(brain, 1000.5, 10)   ## Longer than any point clip
            self.assertEqual({(d.state, d.sit, d.cue) for _, d in after}, {("idle", None, None)}, seed)

    def test_busy_starts_nothing(self):
        brain = make(8)
        for _, d in run(brain, 1000.0, 600, dt=0.25, busy=True):
            self.assertEqual((d.state, d.sit, d.cue), ("idle", None, None))


class ScaleTests(unittest.TestCase):
    def test_c19_distances_grow_with_her_window(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            with self.subTest(scale=scale):
                brain = make(1, x=1000)
                brain.resize(round(320 * scale), round(580 * scale))
                self.assertEqual(brain.scale, scale)
                obs = mb.Observation(screen_w=3840, screen_h=2088, taskbar_y=2088, now=1000.1)
                brain.target_x = 3000.0
                self.assertAlmostEqual(brain.step(obs, 0.1).x - 1000, mb.WALK_SPEED_PX_S * scale * 0.1, delta=1)
                brain.command("left", 1000.2)
                self.assertEqual(brain.target_x, mb.MARGIN_PX * scale)
                brain.command("right", 1000.3)
                self.assertEqual(brain.target_x, 3840 - brain.width - mb.MARGIN_PX * scale)
                near = mb.PERCH_NEAR_PX * scale
                for dx, state in ((near, "perched"), (near + 1, "walk")):
                    brain.reset(1000, 1001.0)
                    brain.perch(int(1000 + dx), 200, 1001.0)
                    self.assertEqual(brain.state, state, dx)


@unittest.skipUnless(sys.platform == "win32", "win32 only")
class Win32HelperTests(unittest.TestCase):
    """The mascot's window calls, with a faked user32 or a window that is never shown."""

    def test_c23_every_call_is_declared_on_a_private_handle(self):
        used = {mb._user32: ("GetCursorPos", "GetLastInputInfo", "ShowWindow", "SetWindowRgn", "GetAsyncKeyState",
                             "GetSystemMetrics", "SetWindowPos", "GetWindowRect", "GetForegroundWindow",
                             "GetClassNameW", "MonitorFromWindow", "GetMonitorInfoW", "SystemParametersInfoW",
                             "GetWindowThreadProcessId"),
                mb._gdi32: ("CreateRectRgn", "ExtCreateRegion", "DeleteObject"), mb._kernel32: ("GetTickCount",)}
        for dll, names in used.items():
            for name in names:
                f = getattr(dll, name)
                self.assertIsNotNone(f.argtypes, name)
                self.assertIsNot(f.restype, None, name)
        source = Path(mb.__file__).read_text(encoding="utf-8")
        code = "\n".join(line.split("#")[0] for line in source.splitlines())
        self.assertNotIn("windll.", code)
        ## A fresh process: other suites' imports may set argtypes on the shared handles
        check = ("import ctypes, mascot_brain\n"
                 "u, g = ctypes.windll.user32, ctypes.windll.gdi32\n"
                 "for f in (u.ShowWindow, u.SetWindowRgn, u.GetCursorPos, u.GetAsyncKeyState, g.ExtCreateRegion):\n"
                 "    assert f.argtypes is None\n")
        subprocess.run([sys.executable, "-c", check], cwd=Path(mb.__file__).parent, timeout=20, check=True)

    def test_c13_only_a_fullscreen_app_on_her_own_monitor_counts(self):
        her, app = 10, 20
        desk = {"class": "Chrome_WidgetWin_1", "rect": (0, 0, 1920, 1080), "monitors": {her: 1, app: 1}, "fg": app}

        class User32:
            def GetForegroundWindow(self):
                return desk["fg"]

            def GetClassNameW(self, hwnd, buf, n):
                buf.value = desk["class"]
                return len(buf.value)

            def GetWindowRect(self, hwnd, ref):
                r = ref._obj
                r.left, r.top, r.right, r.bottom = desk["rect"]
                return 1

            def MonitorFromWindow(self, hwnd, flags):
                return desk["monitors"][hwnd]

            def GetMonitorInfoW(self, monitor, ref):
                m = ref._obj.rcMonitor
                m.left, m.top, m.right, m.bottom = (0, 0, 1920, 1080)
                return 1

        with mock.patch.object(mb, "_user32", User32()):
            self.assertTrue(mb.is_foreground_fullscreen(her))
            desk["monitors"][app] = 2
            self.assertFalse(mb.is_foreground_fullscreen(her))
            self.assertTrue(mb.is_foreground_fullscreen(0))   ## Any monitor
            desk["monitors"][app] = 1
            desk["rect"] = (0, 0, 1920, 1032)   ## Maximized, above the taskbar
            self.assertFalse(mb.is_foreground_fullscreen(her))
            desk["rect"] = (0, 0, 1920, 1080)
            for shell in ("Progman", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "ForegroundStaging"):
                desk["class"] = shell
                self.assertFalse(mb.is_foreground_fullscreen(her), shell)
            desk["class"], desk["fg"] = "Chrome_WidgetWin_1", her
            self.assertFalse(mb.is_foreground_fullscreen(her))

    def test_c15_c16_showing_never_activates(self):
        user32 = mock.Mock()
        user32.ShowWindow.return_value = 0   ## "Was hidden", not a failure
        with mock.patch.object(mb, "_user32", user32):
            self.assertTrue(mb.show_window(5, True))
            self.assertTrue(mb.show_window(5, False))
            self.assertFalse(mb.show_window(0, True))
        self.assertEqual(user32.ShowWindow.call_args_list, [mock.call(5, 4), mock.call(5, 0)])

    def test_the_main_button_follows_the_swap_setting(self):
        for swapped, key in ((0, 0x01), (1, 0x02)):
            user32 = mock.Mock()
            user32.GetSystemMetrics.return_value = swapped
            user32.GetAsyncKeyState.side_effect = lambda k, key=key: -32768 if k == key else 0
            with mock.patch.object(mb, "_user32", user32):
                self.assertTrue(mb.primary_button_down(), swapped)
            user32.GetSystemMetrics.assert_called_once_with(23)
            user32.GetAsyncKeyState.side_effect = lambda k: 1   ## Pressed earlier, up now
            with mock.patch.object(mb, "_user32", user32):
                self.assertFalse(mb.primary_button_down())

    def test_a_region_windows_refuses_is_freed(self):
        for boxes in ((), [0, 0, 10, 10]):
            for taken in (0, 1):
                with self.subTest(boxes=boxes, taken=taken):
                    user32, gdi32 = mock.Mock(), mock.Mock()
                    gdi32.CreateRectRgn.return_value = gdi32.ExtCreateRegion.return_value = 77
                    user32.SetWindowRgn.return_value = taken
                    with mock.patch.object(mb, "_user32", user32), mock.patch.object(mb, "_gdi32", gdi32):
                        self.assertEqual(mb.set_window_region(5, boxes), bool(taken))
                    ## Taken: Windows owns it and it mustn't be freed. Refused: it's still ours
                    self.assertEqual(gdi32.DeleteObject.call_args_list, [] if taken else [mock.call(77)])

    def test_off_windows_the_new_helpers_do_nothing(self):
        with mock.patch.object(mb, "_user32", None):
            self.assertEqual((mb.set_window_region(5), mb.show_window(5, True), mb.primary_button_down(),
                              mb.is_foreground_fullscreen(5)), (False, False, False, False))

    def test_c11_the_region_is_really_set_on_a_window(self):
        import ctypes
        from ctypes import wintypes
        user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                           *[ctypes.c_int] * 4, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
                                           wintypes.LPVOID]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.GetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN]
        gdi32.CreateRectRgn.argtypes = [ctypes.c_int] * 4
        gdi32.CreateRectRgn.restype = wintypes.HRGN
        gdi32.PtInRegion.argtypes = [wintypes.HRGN, ctypes.c_int, ctypes.c_int]
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        ## WS_POPUP without WS_VISIBLE, far off screen: never seen
        hwnd = user32.CreateWindowExW(0, "STATIC", None, 0x80000000, -10000, -10000, 320, 580, None, None, None, None)
        self.assertTrue(hwnd)
        self.addCleanup(user32.DestroyWindow, hwnd)
        held = gdi32.CreateRectRgn(0, 0, 0, 0)
        self.addCleanup(gdi32.DeleteObject, held)

        def inside(*point):
            return bool(gdi32.PtInRegion(held, *point))

        self.assertTrue(mb.set_window_region(hwnd))
        self.assertEqual(user32.GetWindowRgn(hwnd, held), 1)   ## NULLREGION: there is a region, and it is empty
        self.assertTrue(mb.set_window_region(hwnd, [10, 0, 20, 10, 30, 0, 40, 10, 0, 10, 50, 20]))
        self.assertEqual(user32.GetWindowRgn(hwnd, held), 3)
        for point, want in (((10, 0), True), ((25, 5), False), ((35, 9), True), ((0, 15), True), ((20, 0), False),
                            ((0, 20), False)):
            self.assertEqual(inside(*point), want, point)
        many = [v for i in range(mb.MAX_SHAPE_RECTS) for v in (i % 100 * 3, i // 100 * 2, i % 100 * 3 + 2,
                                                              i // 100 * 2 + 1)]
        self.assertTrue(mb.set_window_region(hwnd, many))
        user32.GetWindowRgn(hwnd, held)
        self.assertTrue(inside(297, 98))
        for bad in (many + [0, 200, 1, 201], [0, 0, 1]):
            self.assertFalse(mb.set_window_region(hwnd, bad))
        user32.GetWindowRgn(hwnd, held)
        self.assertTrue(inside(297, 98))   ## Refused: nothing changed
        self.assertTrue(mb.set_window_region(hwnd))
        self.assertEqual(user32.GetWindowRgn(hwnd, held), 1)


if __name__ == "__main__":
    unittest.main()
