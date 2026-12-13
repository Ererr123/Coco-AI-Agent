import io
import tempfile
import unittest
from pathlib import Path

from shoplist.cli import main
from shoplist.format import format_item
from shoplist.items import Item


def run(text: str | None, *flags: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "list.txt"
        if text is not None:
            path.write_text(text, encoding="utf-8")
        out = io.StringIO()
        main([str(path), *flags], out=out)
        return out.getvalue()


class Format(unittest.TestCase):
    def test_single_item_has_no_amount(self):
        self.assertEqual(format_item(Item("milk")), "[ ] milk")

    def test_amount_and_unit(self):
        self.assertEqual(format_item(Item("flour", 1.5, "kg", done=True)), "[x] 1.5 kg flour")


class Cli(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(run("milk\n2 eggs\n"), "[ ] milk\n[ ] 2 eggs\n")

    def test_merge_and_sort(self):
        self.assertEqual(run("eggs x2\nbread\nEggs x4\n", "--merge", "--sort"), "[ ] bread\n[ ] 6 eggs\n")

    def test_hide_done(self):
        self.assertEqual(run("[x] milk\nbread\n", "--hide-done"), "[ ] bread\n")

    def test_due_line(self):
        self.assertTrue(run("due: 2026-12-24\nmilk\n").startswith("Due 2026-12-24\n"))

    def test_missing_file_is_an_empty_list(self):
        self.assertEqual(run(None), "\n")


if __name__ == "__main__":
    unittest.main()
