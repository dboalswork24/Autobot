import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from ebay_digest import slot
import bot
import sold_comps

BATMAN = "Batman Arkham Bundle Microsoft Xbox 360 2 Game Lot Complete Tested"
MASS_EFFECT = "Mass Effect Trilogy 1 2 3 PlayStation 3 Game Lot Set Bundle Tested No Slip"
CALC = "Texas Instruments TI-84 Plus Graphing Calculator Black Tested Working"


def listing(i, title, condition="Used"):
    return {"itemId": str(i), "title": title, "condition": condition,
            "price": {"value": "15", "currency": "USD"},
            "shippingOptions": [{"shippingCost": {"value": "2"}}]}


def sales(title, price=75, count=5):
    rows = [{"item_id": str(i), "title": title, "flags": [], "condition": "Pre-Owned",
             "sold_at": datetime.now(timezone.utc).date().isoformat(),
             "sold_price": {"value": price, "currency": "USD"}} for i in range(count)]
    response = Mock()
    response.json.return_value = {"items": rows, "count": count, "stats": {"currency": "USD"}}
    return response


class ScannerTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.db = os.path.join(tmp, "db")
        self.cfg = bot.load_config("config.yaml")
        self.cfg["targets"] = self.cfg["targets"][:1]
        self.enterContext(patch.dict(os.environ, dict(EBAY_CLIENT_ID="test", EBAY_CLIENT_SECRET="test",
                          SOLDCOMPS_API_KEY="test", DISCORD_WEBHOOK_URL="test"), clear=True))
        self.enterContext(patch("bot.ebay_token", return_value="test"))
        self.search = self.enterContext(patch("bot.ebay_search"))
        self.get = self.enterContext(patch("bot.requests.get"))
        self.slot = self.enterContext(patch("ebay_digest.slot", return_value="am"))
        self.post = self.enterContext(patch("bot.requests.post"))

    def scan(self, *items):
        self.search.return_value = items
        self.post.reset_mock()
        with self.assertLogs("autobot", level="INFO") as logs:
            bot.run_ebay(self.cfg, self.db)
        self.logs = " ".join(logs.output)
        return self.post.call_args.kwargs["json"] if self.post.called else {}

    def test_eastern_windows_follow_dst(self):
        for month, offset in [(1, 5), (7, 4)]:
            def window(hour):
                return slot(datetime(2026, month, 1, hour+offset, tzinfo=timezone.utc))
            self.assertIsNone(window(7))
            self.assertEqual(window(8), window(17))
            self.assertNotEqual(window(17), window(18))

    def test_batch_across_scans_and_limit_one_post_per_window(self):
        self.slot.return_value = None
        self.get.return_value = sales("TI-84 Plus")
        self.scan(*(listing(i, CALC) for i in range(6)))
        self.post.assert_not_called()
        self.slot.return_value = "am"
        msg = self.scan()
        self.post.assert_called_once()
        self.assertEqual(len(msg["embeds"]), 4)
        self.assertIn("4 of 6", msg["content"])
        self.scan(listing(7, CALC))
        self.post.assert_not_called()
        self.slot.return_value = "pm"
        self.assertEqual(len(self.scan()["embeds"]), 1)
        self.scan()
        self.post.assert_not_called()

    def test_failed_delivery_retries_pending_deals(self):
        self.get.return_value = sales("TI-84 Plus")
        self.post.side_effect = bot.requests.Timeout()
        with self.assertRaises(bot.requests.Timeout):
            self.scan(listing(1, CALC))
        self.post.side_effect = None
        self.assertEqual(len(self.scan()["embeds"]), 1)

    def test_missing_key_suppresses_estimates(self):
        del os.environ["SOLDCOMPS_API_KEY"]
        self.scan(listing(1, CALC))
        self.post.assert_not_called()


    def test_prioritize_models_and_share_one_check_for_two_calculators(self):
        self.get.side_effect = [sales("TI 84 Plus Calculator"), sales("Xbox Wireless Controller 1914")]
        payload = self.scan(listing(1, BATMAN), listing(2, MASS_EFFECT), listing(3, CALC),
                            listing(4, "TI-84+ Graphing Calculator"),
                            listing(5, "Microsoft Xbox Wireless Controller Black Model 1914"))
        queries = [c.kwargs["params"]["q"] for c in self.get.call_args_list]
        self.assertEqual(queries, ["TI-84 Plus", "Xbox controller 1914"])
        self.assertEqual(len(payload["embeds"]), 3)
        self.assertEqual([i for i, _ in sold_comps.queued_items(self.db)], ["1", "2"])
        self.assertEqual(sold_comps.daily_usage(self.db), 2)

    def test_exhausted_budget_still_uses_cache_after_first_miss(self):
        self.cfg["sold_comps"]["max_lookups_per_day"] = 1
        self.get.return_value = sales("TI-84 Plus")
        sold_comps.lookup_sold_comps("TI-84 Plus", "test", self.db)
        payload = self.scan(listing(1, "Xbox controller 1914"), listing(2, CALC))
        self.assertEqual(len(payload["embeds"]), 1)
        self.assertTrue(bot.is_seen("2", self.db))
        self.assertFalse(bot.is_seen("1", self.db))
        self.scan(listing(1, "Xbox controller 1914"))
        self.post.assert_not_called()
        self.assertIn("Daily limit reached", self.logs)
        self.assertEqual(self.get.call_count, 1)

    def test_new_and_used_do_not_share_results(self):
        self.get.side_effect = [sales("TI-84 Plus CE"), sales("TI-84 Plus")]
        payload = self.scan(listing(1, CALC), listing(2, CALC, "Brand New"))
        self.assertEqual([c.kwargs["params"]["condition"] for c in self.get.call_args_list],
                         ["used", "new"])
        self.assertNotIn("embeds", payload)
        self.assertIn("5 raw, 0 clean", self.logs)

    def test_status_distinguishes_below_profit_from_empty(self):
        self.get.side_effect = [sales("TI-84 Plus", price=21), sales("", count=0)]
        payload = self.scan(listing(1, CALC), listing(2, BATMAN))
        self.assertIn("1 below profit target", self.logs)
        self.assertIn("5 raw, 5 clean", self.logs)
        self.assertIn("0 raw, 0 clean", self.logs)
        self.assertIn("ebay.com/itm/", self.logs)

    def test_timeout_retains_candidate_and_does_not_retry_this_scan(self):
        self.get.side_effect = bot.requests.Timeout()
        self.scan(listing(1, CALC), listing(2, BATMAN))
        self.assertIn("provider errors", self.logs)
        self.assertEqual(len(sold_comps.queued_items(self.db)), 2)
        self.assertEqual(self.get.call_count, 1)

    def test_shortening_preserves_platform_quantity_and_model(self):
        self.assertEqual(sold_comps.scanner_query(BATMAN), "Batman Arkham Xbox 360 2 lot")
        self.assertEqual(sold_comps.scanner_query(MASS_EFFECT), "Mass Effect Trilogy 1 2 3 PS3 lot")
        self.assertEqual(sold_comps.scanner_query("TI-84 Plus CE Python Tested"), "TI-84 Plus CE Python")
        for title in ("Case for TI-84 Plus", "TI-84 Plus replacement keypad",
                      "Xbox controller 1914 battery cover", "TI-84 Plus lot of 2"):
            self.assertIsNone(sold_comps.scanner_model(title))

    def test_stale_queue_is_refreshed_before_lookup(self):
        sold_comps.enqueue("1", {"title":"Missing listing"}, self.db)
        sold_comps.enqueue("2", {"title":"Old price", "purchase_tax":0}, self.db)
        expired = dict(listing(3, CALC), itemEndDate="2000-01-01T00:00:00Z")
        self.get.return_value = sales("TI-84 Plus")
        result = self.scan(listing(2, CALC), expired)
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(sold_comps.queued_items(self.db), [])
        fields = {f["name"]:f["value"] for f in result["embeds"][0]["fields"]}
        self.assertEqual(fields["Purchase tax"], "$1.05")
        self.assertEqual(fields["Maximum offer before inbound shipping"], "$28.00")

    def test_tax_prevents_false_positive(self):
        item = listing(1, CALC)
        item["price"]["value"] = "18"
        self.get.return_value = sales("TI-84 Plus", price=51)
        self.scan(item)
        self.assertIn("1 below profit target", self.logs)
