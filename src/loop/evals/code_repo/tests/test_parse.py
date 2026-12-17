import unittest

from shoplist.parse import parse_line, parse_list


class ParseLine(unittest.TestCase):
    def test_plain_name(self):
        item = parse_line("milk")
        self.assertEqual((item.name, item.qty, item.unit, item.done), ("milk", 1, "", False))

    def test_quantity_and_unit_first(self):
        item = parse_line("2 kg flour")
        self.assertEqual((item.name, item.qty, item.unit), ("flour", 2, "kg"))

    def test_quantity_without_unit(self):
        item = parse_line("3 lemons")
        self.assertEqual((item.name, item.qty, item.unit), ("lemons", 3, ""))

    def test_quantity_last(self):
        item = parse_line("eggs x12")
        self.assertEqual((item.name, item.qty), ("eggs", 12))

    def test_plural_unit_normalized(self):
        self.assertEqual(parse_line("2 packs butter").unit, "pack")

    def test_ticked(self):
        item = parse_line("[x] bread")
        self.assertEqual((item.name, item.done), ("bread", True))

    def test_unticked_box(self):
        item = parse_line("[ ] bread")
        self.assertEqual((item.name, item.done), ("bread", False))

    def test_skipped_lines(self):
        for line in ["", "   ", "# weekly shop", "due: friday"]:
            self.assertIsNone(parse_line(line), line)


class ParseList(unittest.TestCase):
    def test_list(self):
        items = parse_list("# shop\nmilk\n\n2 kg flour\n[x] eggs x6\n")
        self.assertEqual([i.name for i in items], ["milk", "flour", "eggs"])


if __name__ == "__main__":
    unittest.main()
