import os
import tempfile
import unittest

import bot


class BotTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "buy_in_min": 100,
            "buy_in_max": 350,
            "min_net_profit": 50,
            "selling_fee_rate": 0.1325,
            "fixed_fee": 0.30,
        }
        self.target = {"name": "Test item", "resale": 300, "ship_out": 10}

    def test_rejects_missing_id_or_title(self):
        self.assertIsNone(bot.estimate_candidate({}, self.target, self.config))
        self.assertIsNone(bot.estimate_candidate({"itemId": "1"}, self.target, self.config))

    def test_rejects_damaged_listing(self):
        item = {
            "itemId": "1",
            "title": "Broken console",
            "price": {"value": "120.00", "currency": "USD"},
            "shippingOptions": [{"shippingCost": {"value": "10.00"}}],
        }
        self.assertIsNone(bot.estimate_candidate(item, self.target, self.config))

    def test_estimates_profitable_listing(self):
        item = {
            "itemId": "2",
            "title": "Clean console bundle",
            "price": {"value": "120.00", "currency": "USD"},
            "shippingOptions": [{"shippingCost": {"value": "10.00"}}],
            "itemWebUrl": "https://www.ebay.com/itm/2",
        }
        result = bot.estimate_candidate(item, self.target, self.config)
        self.assertIsNotNone(result)
        self.assertEqual(result["buy_in"], 130.0)
        self.assertEqual(result["item_id"], "2")
        self.assertGreaterEqual(result["net_profit"], 50)

    def test_seen_database_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "seen.db")
            bot.init_db(db_path)
            self.assertFalse(bot.is_seen("item-1", db_path))
            bot.mark_seen(["item-1"], db_path)
            self.assertTrue(bot.is_seen("item-1", db_path))


if __name__ == "__main__":
    unittest.main()
