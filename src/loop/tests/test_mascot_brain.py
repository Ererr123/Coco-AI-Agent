"""Tests for Stage 4 roaming mascot brain (src/loop/mascot_brain.py)."""
import random
import sys
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
