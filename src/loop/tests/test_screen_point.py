"""Tests for Stage 5 screen targeting helpers (src/loop/screen_point.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import screen_point as sp


class ScreenPointTests(unittest.TestCase):
    def test_ocr_beats_uia_and_vision(self):
        ocr = [{"text": "Submit Application", "x": 100, "y": 200, "w": 120, "h": 40}]
        uia = [{"name": "Submit Application", "x": 500, "y": 500, "w": 100, "h": 30}]
        hit = sp.locate_target("submit", ocr_boxes=ocr, uia_elements=uia, vision_reply="[0, 0, 100, 100]")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.source, "ocr")
        self.assertEqual((hit.x, hit.y), (160, 220))

    def test_falls_back_to_uia_then_vision(self):
        uia = [{"name": "Save Draft", "x": 400, "y": 300, "w": 80, "h": 32}]
        hit_uia = sp.locate_target("save draft", ocr_boxes=[], uia_elements=uia, vision_reply="[0, 0, 50, 50]")
        self.assertIsNotNone(hit_uia)
        self.assertEqual(hit_uia.source, "uia")
        self.assertEqual((hit_uia.x, hit_uia.y), (440, 316))

        hit_vis = sp.locate_target("the chart", ocr_boxes=[], uia_elements=[], vision_reply='{"box": [500, 250, 900, 750]}')
        self.assertIsNotNone(hit_vis)
        self.assertEqual(hit_vis.source, "vision")
        self.assertEqual((hit_vis.x, hit_vis.y), (1344, 540))

    def test_parse_vision_box_normalized_0_1(self):
        hit = sp.parse_vision_box("Box is [0.25, 0.5, 0.75, 1.0]", 1920, 1080, query="chart")
        self.assertIsNotNone(hit)
        self.assertEqual((hit.x, hit.y), (960, 810))
        self.assertEqual((hit.w, hit.h), (960, 540))

    def test_exact_match_beats_longer_substring(self):
        ocr = [
            {"text": "Apply to all jobs", "x": 10, "y": 10, "w": 100, "h": 20},
            {"text": "Apply", "x": 300, "y": 400, "w": 60, "h": 24},
        ]
        hit = sp.find_in_boxes("apply", ocr, "ocr")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.label, "Apply")
        self.assertEqual((hit.x, hit.y), (330, 412))

    def test_walk_side_stays_inside_work_area_and_faces_target(self):
        x_mid, face_mid = sp.walk_side_for_target(500, work_left=0, work_w=1920, mascot_w=260)
        self.assertGreater(x_mid, 500)
        self.assertEqual(face_mid, "left")

        x_edge, face_edge = sp.walk_side_for_target(1820, work_left=0, work_w=1920, mascot_w=260)
        self.assertLess(x_edge + 260, 1820)
        self.assertEqual(face_edge, "right")

    def test_aim_vector_direction_signs(self):
        dx_r, dy_u, dz = sp.aim_vector_from_screen(1500, 200, mascot_x=800, mascot_y=450)
        self.assertGreater(dx_r, 0)
        self.assertGreater(dy_u, 0)
        self.assertGreater(dz, 0)

        dx_l, dy_d, _ = sp.aim_vector_from_screen(200, 950, mascot_x=800, mascot_y=450)
        self.assertLess(dx_l, 0)
        self.assertLess(dy_d, 0)

    def test_exact_uia_beats_weak_ocr_substring(self):
        ocr = [{"text": "Unsaved changes", "x": 10, "y": 10, "w": 120, "h": 24}]
        uia = [{"name": "Save", "x": 400, "y": 300, "w": 60, "h": 24}]
        hit = sp.locate_target("save", ocr_boxes=ocr, uia_elements=uia)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.source, "uia")
        self.assertEqual(hit.label, "Save")

    def test_coord_mode_qwen_and_offscreen_box(self):
        hit = sp.parse_vision_box("[250, 500, 750, 1000]", 800, 600, coord_mode="qwen")
        self.assertIsNotNone(hit)
        self.assertEqual((hit.x, hit.y), (400, 450))
        self.assertIsNone(sp.parse_vision_box("[2200, 100, 2400, 200]", 1920, 1080, coord_mode="pixels"))
        self.assertIsNone(sp.find_in_boxes("ok", [{"text": "ok", "x": None, "y": 10}], "ocr"))


if __name__ == "__main__":
    unittest.main()
