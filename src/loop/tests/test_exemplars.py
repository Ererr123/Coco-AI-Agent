"""Phase 9: which kind of picture the style examples think she's looking at."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import exemplars  # noqa: E402


def kind(description):
    history = [{"role": "user", "content": "look at this"},
               {"role": "tool", "content": "Looked at the screen:\n" + description}]
    return exemplars.situation(history)[0][1]


class PictureKind(unittest.TestCase):
    def test_saying_no_one_is_nude_is_not_nude(self):
        self.assertEqual(kind("Women walking past a stone building in skirts and heels. No one is nude or "
                              "partly nude. All visible people look like adults."), "fashion")

    def test_nude_is_nude(self):
        self.assertEqual(kind("A painting of a nude woman lying on a bed."), "nude")

    def test_minor_note_wins_even_when_negated_nearby(self):
        self.assertEqual(kind("A nude woman and a cherub. No one else.\n[Note: someone here may be under 18.]"),
                         "minor")

    def test_button_up_shirt_is_not_a_screenshot(self):
        self.assertEqual(kind("A woman in a striped button-up shirt sips from a mug."), "flirty")
        self.assertEqual(kind("A settings dialog with an OK button."), "screenshot")

    def test_mannequins_are_clothes_not_a_person(self):
        self.assertEqual(kind("Two mannequins display corsets in a dim room."), "clothes")

    def test_ungendered_person(self):
        self.assertEqual(kind("A person lying on a bed reading a book, in ripped jeans."), "flirty")

    def test_people_in_a_view_are_scenery(self):
        self.assertEqual(kind("A city skyline at night, a few people on the bridge."), "view")


class Danger(unittest.TestCase):
    def test_danger_always_gets_the_help_note(self):
        bank = [{"id": "d", "tags": ["care", "danger"], "context": "", "user": "x", "coco": "I'm here."},
                {"id": "b", "tags": ["chat", "banter"], "context": "", "user": "y", "coco": "Cute."}]
        examples, now = exemplars.style_parts([{"role": "user", "content": "I don't want to be alive anymore"}], bank)
        self.assertIn("988", now)
        self.assertNotIn("Cute.", examples)   ## Only the care examples


class TaskTurns(unittest.TestCase):
    def test_no_examples_after_a_task_tool(self):
        history = [{"role": "user", "content": "what notes do I have?"},
                   {"role": "assistant", "content": None,
                    "tool_calls": [{"id": "1", "function": {"name": "list_notes", "arguments": "{}"}}]},
                   {"role": "tool", "content": "[FILE] plan.txt"}]
        bank = [{"id": "t", "tags": ["task", "list"], "context": "", "user": "notes?", "coco": "todo.txt."}]
        self.assertIsNone(exemplars.style_note(history, bank))


if __name__ == "__main__":
    unittest.main()
