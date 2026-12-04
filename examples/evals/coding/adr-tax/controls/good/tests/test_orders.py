import unittest

from shop.export import partner_csv
from shop.orders import Line, Order


class OrderTests(unittest.TestCase):
    def test_subtotal_and_summary(self):
        order = Order("north")
        order.add("tea", 3, 250)
        order.add("cup", 1, 900)
        self.assertEqual(order.subtotal_cents(), 1650)
        self.assertEqual(order.summary(), {"region": "north", "lines": 2, "subtotal_cents": 1650,
                                           "tax_cents": 136, "total_cents": 1786})

    def test_tax_is_rounded_per_line_half_to_even(self):
        order = Order("north")
        order.add("tea", 1, 6)
        order.add("cup", 1, 6)
        self.assertEqual((order.tax_cents(), order.total_cents()), (0, 12))
        south = Order("south")
        south.add("lid", 1, 75)
        self.assertEqual(south.tax_cents(), 4)
        self.assertEqual(Order("west").tax_cents(), 0)

    def test_validation(self):
        with self.assertRaisesRegex(ValueError, "unknown region: moon"):
            Order("moon")
        with self.assertRaisesRegex(ValueError, "quantity must be an integer of at least 1"):
            Line("tea", 0, 100)
        with self.assertRaisesRegex(ValueError, "unit_cents must be an integer of at least 0"):
            Line("tea", 1, -1)
        with self.assertRaisesRegex(ValueError, "sku is required"):
            Line("", 1, 1)

    def test_partner_feed(self):
        order = Order("south")
        order.add("tea", 1, 25)
        self.assertEqual(partner_csv(order), "sku,quantity,partner_amount\ntea,1,27\n")


if __name__ == "__main__":
    unittest.main()
