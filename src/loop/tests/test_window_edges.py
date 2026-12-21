"""Tests for Stage 6 window-edge perch helpers (src/loop/window_edges.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import window_edges as we


class WindowEdgesTests(unittest.TestCase):
    def test_filters_narrow_offscreen_self_and_low_headroom_windows(self):
        wins = [
            we.WindowEdge(1, "Self", 200, 620, 1000, 950),
            we.WindowEdge(2, "Too Narrow", 200, 620, 320, 900),
            we.WindowEdge(3, "Too High", 200, 300, 1000, 700),
            we.WindowEdge(4, "Offscreen Right", 2100, 620, 2600, 900),
            we.WindowEdge(5, "Editor", 300, 620, 1300, 980),
        ]
        found = we.find_sit_surfaces(wins, work_left=0, work_top=0, work_w=1920, work_h=1032, exclude_hwnd=1)
        self.assertEqual([w.title for w in found], ["Editor"])

    def test_seat_offset_and_partial_offscreen_clamp(self):
        # With seat_offset_px=200, a window at top=420 has enough headroom (420 >= 580-200=380)
        win = we.WindowEdge(6, "Low Top", -100, 420, 400, 900)
        found = we.find_sit_surfaces([win], seat_offset_px=200)
        self.assertEqual(len(found), 1)
        x, y = we.pick_perch_spot(win, work_left=0, work_w=1920, mascot_w=260, mascot_h=580, seat_offset_px=200)
        self.assertGreaterEqual(x, 24)
        self.assertLessEqual(x + 260, 400)
        self.assertEqual(y, 420 - 580 + 200)

    def test_pick_perch_spot_aligns_with_title_bar_and_clamps(self):
        edge = we.WindowEdge(10, "Browser", 300, 620, 1200, 980)
        x, y = we.pick_perch_spot(edge, work_left=0, work_top=0, work_w=1920, mascot_w=260, mascot_h=580)
        self.assertGreaterEqual(x, 300)
        self.assertLessEqual(x + 260, 1920)
        self.assertEqual(y, 620 - 580)

    def test_taskbar_ledge_fallback(self):
        tb = we.taskbar_ledge(work_left=0, work_top=0, work_w=1920, work_h=1032)
        self.assertEqual(tb.title, "Taskbar")
        self.assertEqual(tb.top, 1032)
        self.assertEqual(tb.width, 1920)


if __name__ == "__main__":
    unittest.main()
