import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

import bot
import price_research
import sold_comps

TITLE = "Used Sony PlayStation 1 Console (Model Unknown)"
TODAY = datetime.now(timezone.utc).date().isoformat()


def sale(i, **changes):
    return {"item_id": str(i), "title": "PS1 System", "condition": "Pre-Owned",
            "sold_price": {"value": 75, "currency": "USD"}, "flags": [],
            "sold_at": TODAY, **changes}


def response(*items):
    result = Mock()
    result.json.return_value = {"count": len(items), "stats": {"currency": "USD"},
                                "items": list(items)}
    return result


class PriceResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = os.path.join(tmp.name, "state.db")
        self.session = Mock()

    def lookup(self, title=TITLE, **kwargs):
        return sold_comps.lookup_sold_comps(title, "test", self.db, session=self.session, **kwargs)

    def test_zero_then_compact_success_reused_after_budget_exhausted(self):
        self.session.get.side_effect = [response(), response(*(sale(i) for i in range(5)))]
        result = self.lookup()
        self.assertEqual(result["attempt_counts"], [0, 5])
        self.assertEqual(result["validated_count"], 5)
        self.assertEqual([call.kwargs["params"]["q"] for call in self.session.get.call_args_list],
                         ["Sony PS1 Console", "PS1 Console"])
        self.assertTrue(self.lookup()["cached"])
        self.assertIsNone(sold_comps.get_cached("Sony PS1 Console", self.db))
        self.assertEqual(sold_comps.daily_usage(self.db), 2)
        with self.assertRaises(sold_comps.DailyLookupLimit):
            self.lookup(condition="new")
        self.assertEqual(self.session.get.call_count, 2)

    def test_irrelevant_rows_dont_block_retry_or_enter_cache(self):
        self.session.get.side_effect = [response(sale(1, title="PS2 Console")), response()]
        self.assertEqual(self.lookup()["attempt_counts"], [1, 0])
        self.assertIsNone(sold_comps.get_cached("Sony PS1 Console", self.db))
        self.assertIsNone(sold_comps.get_cached("PS1 Console", self.db))

    def test_retry_keeps_exact_model(self):
        self.session.get.side_effect = [response(), response(sale(1, title="PS1 Console SCPH-5501"))]
        self.assertEqual(self.lookup("Sony PS1 Console SCPH-9001")["validated_count"], 0)

    def test_last_slot_and_failed_calls_count(self):
        self.session.get.side_effect = [requests.Timeout(), response()]
        with self.assertRaises(requests.Timeout):
            self.lookup()
        self.assertTrue(self.lookup()["retry_skipped"])
        self.assertEqual(sold_comps.daily_usage(self.db), 2)

    def test_only_unique_recent_known_sold_prices(self):
        self.session.get.return_value = response(
            sale(1), sale(1), sale(2, status="active"), sale(3, sold_at="2001-01-01"),
            sale(4, title="Cable for Sony PS1 console"), sale(5, title="PS1 Classic Mini console"),
            sale(6, best_offer_accepted=True), sale(7, condition="New"), sale(8, item_id=""),
            sale(9, sold_at=None), sale(10, sold_price="invalid"))
        result = self.lookup()
        self.assertEqual(result["validated_count"], 1)
        self.assertEqual(result["validated_items"][0]["url"], "https://www.ebay.com/itm/1")

    def test_pricecharting_only_completed_loose_rows(self):
        row = f'''<tr id="ebay-123"><td class="date">{TODAY}</td>
            <td><a class="js-ebay-completed-sale" href="https://www.ebay.com/itm/123?ref=x">
            Sony PlayStation 1 console</a></td>
            <td class="numeric"><span class="js-price">$52.99</span></td></tr>'''
        html = (row.replace("123", "999") + '<div class="completed-auctions-used">' +
                row + row + row.replace("123", "444").replace(TODAY, "2000-01-01") + '</div>')
        rows = price_research.parse_ps1_sales(html, 90)
        self.assertEqual([r["_validated_price"] for r in rows], [52.99])
        self.assertIsNone(price_research.ps1_cross_check(TITLE, "new", 90))
        self.session.get.side_effect = requests.Timeout()
        self.assertEqual(price_research.ps1_cross_check(TITLE, "used", 90, self.session), [])

    @patch.dict(os.environ, {"SOLDCOMPS_API_KEY":"test", "EBAY_CLIENT_ID":"id",
                             "EBAY_CLIENT_SECRET":"test"}, clear=True)
    @patch("bot.ebay_token", return_value="test")
    @patch("bot.requests.post")
    def test_cross_check_and_asks_cannot_trigger_buy(self, post, token):
        args = SimpleNamespace(title=TITLE, condition="used", purchase_price=10,
                               url="https://example.org", inbound_shipping_status="CONFIRMED")
        active = {"count":1, "items":[{"title":"PS1", "price":999, "url":"https://www.ebay.com/itm/8"}]}
        extra = [{"url":"https://www.ebay.com/itm/123", "sold_at":TODAY, "_validated_price":99}]*5
        with patch("price_research.ps1_cross_check", return_value=extra):
            report = bot.analyze_manual_product(args, {"min_net_profit":15}, self.db,
                sold_lookup=lambda *a, **kw: None, active_lookup=lambda *a: active)
        self.assertFalse(report["verified"])
        self.assertIsNone(report["conservative_profit"])
        bot.send_manual_research_discord("test", report)
        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertIn("NEEDS RESEARCH", embed["description"])
        self.assertIn("itm/123", str(embed))
        self.assertIn("asking prices", str(embed))
        self.assertIn("LH_Sold=1", str(embed))

    @patch("bot.requests.post")
    def test_scanner_embed_has_completed_sale_links(self, post):
        deal = bot.calculate_profit(10, 75)
        deal.update(title=TITLE, source="eBay", sold_comp_count=5,
                    sold_comp_p25=75, sold_comp_median=75,
                    sold_items=[{"url":"https://www.ebay.com/itm/123", "sold_at":TODAY,
                                 "_validated_price":75}])
        bot.send_discord("test", [deal])
        self.assertIn("itm/123", str(post.call_args.kwargs["json"]))
