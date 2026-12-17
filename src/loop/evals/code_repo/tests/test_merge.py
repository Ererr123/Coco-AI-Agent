import unittest

from shoplist.items import Item
from shoplist.merge import merge_items


class Merge(unittest.TestCase):
    def test_adds_quantities(self):
        merged = merge_items([Item("eggs", 2), Item("eggs", 3)])
        self.assertEqual([(i.name, i.qty) for i in merged], [("eggs", 5)])

    def test_ignores_case_keeps_first_spelling(self):
        merged = merge_items([Item("Milk", 1), Item("milk", 1)])
        self.assertEqual([(i.name, i.qty) for i in merged], [("Milk", 2)])

    def test_different_units_stay_apart(self):
        merged = merge_items([Item("flour", 1, "kg"), Item("flour", 500, "g")])
        self.assertEqual(len(merged), 2)

    def test_done_only_if_all_done(self):
        self.assertFalse(merge_items([Item("tea", done=True), Item("tea")])[0].done)
        self.assertTrue(merge_items([Item("tea", done=True), Item("tea", done=True)])[0].done)

    def test_does_not_change_input(self):
        first = Item("eggs", 2)
        merge_items([first, Item("eggs", 3)])
        self.assertEqual(first.qty, 2)


if __name__ == "__main__":
    unittest.main()
