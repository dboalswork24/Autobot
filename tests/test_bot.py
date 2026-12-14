from datetime import datetime, timezone, timedelta
TODAY = datetime.now(timezone.utc).date()
import os
import tempfile
import unittest
from argparse import Namespace
from unittest.mock import patch
import bot

class AutobotTests(unittest.TestCase):
    def setUp(self):
        self.cfg={"buy_in_min":1,"buy_in_max":30,"min_net_profit":15}
    def test_profit_includes_shipping_fees_and_packing(self):
        d=bot.calculate_profit(10,40,0,7,1,.136,.40)
        self.assertEqual(d["marketplace_fee"],5.84)
        self.assertEqual(d["net_profit"],16.16)
    def test_purchase_tax_is_included_in_profit_and_roi(self):
        d=bot.calculate_profit(10,40,0,7,1,.136,.40,purchase_tax=0.70)
        self.assertEqual(d["purchase_tax"],0.70)
        self.assertEqual(d["acquisition_cost"],10.70)
        self.assertEqual(d["net_profit"],15.46)
        self.assertAlmostEqual(d["roi"],144.5,places=1)
    def test_deal_quality_ranking_prefers_verified_strong_deals(self):
        deals=[{"net_profit":18,"roi":60,"sold_comp_count":8,"price_verification":"VERIFIED SOLD COMPS"},
               {"net_profit":16,"roi":50,"sold_comp_count":0,"price_verification":"UNVERIFIED ESTIMATE"}]
        ranked=bot.rank_deals(deals,15)
        self.assertGreater(ranked[0]["quality_score"],ranked[1]["quality_score"])
        self.assertEqual(ranked[0]["quality_label"],"Good")
    def test_rejects_negative_and_nonfinite_costs(self):
        for value in (-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError): bot.calculate_profit(value,40)
    def test_rejects_invalid_fee_rate(self):
        with self.assertRaises(ValueError): bot.calculate_profit(10,40,fee_rate=1.1)
    def test_manual_deal_requires_https(self):
        a=Namespace(title="Controller",url="http://example.com",source="Facebook Marketplace",purchase_price=5,resale_price=40,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        with self.assertRaises(ValueError): bot.manual_deal(a,self.cfg)
    def test_amazon_source_is_supported(self):
        a=Namespace(title="Bluetooth speaker",url="https://www.amazon.com/dp/example",source="Amazon",purchase_price=10,resale_price=45,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        d=bot.manual_deal(a,self.cfg)
        self.assertEqual(d["source"],"Amazon")
        self.assertEqual(d["verdict"],"MEETS PROFIT TARGET")
        self.assertIn("UNVERIFIED ESTIMATE",d["price_verification"])
    def test_manual_deal_calculates_verdict(self):
        a=Namespace(title="Controller",url="https://example.com/item",source="Facebook Marketplace",purchase_price=5,resale_price=40,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        self.assertEqual(bot.manual_deal(a,self.cfg)["verdict"],"MEETS PROFIT TARGET")
    def test_manual_deal_below_15_dollar_target(self):
        a=Namespace(title="Controller",url="https://example.com/item",source="Facebook Marketplace",purchase_price=5,resale_price=30,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        self.assertEqual(bot.manual_deal(a,self.cfg)["verdict"],"BELOW PROFIT TARGET")
    def test_rejects_broken_ebay_listing(self):
        self.assertIsNone(bot.estimate_candidate({"itemId":"1","title":"Broken controller"}, {"name":"x","resale":40,"ship_out":7},self.cfg))
    def test_accepts_qualifying_ebay_listing(self):
        item={"itemId":"2","title":"Used tested controller","price":{"value":"10","currency":"USD"},"shippingOptions":[{"shippingCost":{"value":"0.00"}}]}
        self.assertIsNotNone(bot.estimate_candidate(item,{"name":"x","resale":40,"ship_out":7},self.cfg))
    def test_database_deduplicates_deals(self):
        with tempfile.TemporaryDirectory() as td:
            path=os.path.join(td,"deals.db"); d={"source":"Local","title":"Item","purchase_price":5,"resale_price":20,"net_profit":10}
            self.assertFalse(bot.seen_deal("abc",path)); self.assertTrue(bot.record_deal("abc",d,path)); self.assertTrue(bot.seen_deal("abc",path))
    def test_ebay_scan_status_sends_discord_heartbeat(self):
        response=Namespace(raise_for_status=lambda:None)
        with patch("bot.requests.post",return_value=response) as post:
            bot.send_ebay_scan_status("https://discord.example/webhook",200,21,0,0,2)
        self.assertIn("eBay scan completed",post.call_args.kwargs["json"]["content"])
        self.assertIn("21",post.call_args.kwargs["json"]["content"])
        self.assertEqual(post.call_args.kwargs["headers"]["User-Agent"],"Autobot-Resale-Assistant/2.1")

    def test_failed_discord_send_does_not_record_deal(self):
        a=Namespace(title="Controller",url="https://example.com/item",source="Facebook Marketplace",purchase_price=5,resale_price=40,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"DISCORD_WEBHOOK_URL":"https://discord.com/api/webhooks/fake"}), patch("bot.send_discord",side_effect=RuntimeError("failed")):
            path=os.path.join(td,"deals.db")
            with self.assertRaises(RuntimeError): bot.run_manual(a,self.cfg,path)
            import hashlib
            key=hashlib.sha256(("Facebook Marketplace|https://example.com/item").encode()).hexdigest()
            self.assertFalse(bot.seen_deal(key,path))

if __name__=="__main__": unittest.main()


import unittest
import local_pickup


class LocalPickupTests(unittest.TestCase):
    def _sales(self):
        return [
            {"marketplace": "ebay", "price": 20, "sold_at": TODAY.isoformat(), "sale_url": "https://www.ebay.com/itm/1"},
            {"marketplace": "ebay", "price": 21, "sold_at": TODAY.isoformat(), "sale_url": "https://www.ebay.com/itm/2"},
            {"marketplace": "ebay", "price": 22, "sold_at": TODAY.isoformat(), "sale_url": "https://www.ebay.com/itm/3"},
            {"marketplace": "mercari", "price": 23, "sold_at": TODAY.isoformat(), "sale_url": "https://www.mercari.com/us/item/4"},
            {"marketplace": "mercari", "price": 24, "sold_at": TODAY.isoformat(), "sale_url": "https://www.mercari.com/us/item/5"},
        ]

    def test_multi_marketplace_completed_sales_are_verified(self):
        row = local_pickup.summarize_item({"title": "PS3 game", "sold_sales": self._sales()})
        self.assertTrue(row["verified"])
        self.assertEqual(row["sale_count"], 5)
        self.assertEqual(row["source_count"], 2)
        self.assertEqual(row["median"], 22)

    def test_price_guide_does_not_count_as_independent_marketplace(self):
        sales = self._sales()[:3] + [
            {"marketplace": "pricecharting", "price": 23, "sold_at": TODAY.isoformat(), "sale_url": "https://pricecharting.com/sold/4"},
            {"marketplace": "pricecharting", "price": 24, "sold_at": TODAY.isoformat(), "sale_url": "https://pricecharting.com/sold/5"},
        ]
        row = local_pickup.summarize_item({"title": "PS3 game", "sold_sales": sales})
        self.assertFalse(row["verified"])
        self.assertEqual(row["source_count"], 1)

    def test_single_marketplace_is_not_multi_marketplace_verified(self):
        sales = self._sales()[:3] + [
            {"marketplace": "ebay", "price": 23, "sold_at": TODAY.isoformat(), "sale_url": "https://www.ebay.com/itm/4"},
            {"marketplace": "ebay", "price": 24, "sold_at": TODAY.isoformat(), "sale_url": "https://www.ebay.com/itm/5"},
        ]
        row = local_pickup.summarize_item({"title": "PS3 game", "sold_sales": sales})
        self.assertFalse(row["verified"])
        self.assertEqual(row["status"], "LIMITED COMPLETED-SALE DATA")

    def test_missing_item_data_is_not_guessed(self):
        report = local_pickup.evaluate_bundle(
            "https://www.facebook.com/marketplace/item/123", 70,
            [{"title": "Unknown game", "sold_sales": []}],
        )
        self.assertEqual(report["conservative_verified_gross"], 0)
        self.assertEqual(report["verified_item_count"], 0)
        self.assertIn("INSUFFICIENT SOLD DATA", report["verdict"])

    def test_local_pickup_and_ebay_channels_are_separate(self):
        report = local_pickup.evaluate_bundle(
            "https://www.facebook.com/marketplace/item/123", 10,
            [{"title": "Game", "sold_sales": self._sales()}],
        )
        self.assertEqual(report["local_pickup"]["fee_rate"], 0)
        self.assertGreater(report["ebay"]["estimated_fees"], 0)
        self.assertGreater(report["local_pickup"]["net_before_purchase"],
                           report["ebay"]["net_before_purchase"])

    def test_safe_offer_includes_profit_target_and_risk_reserve(self):
        report = local_pickup.evaluate_bundle(
            "https://www.facebook.com/marketplace/item/123", 20,
            [{"title": "Game", "sold_sales": self._sales()}],
            target_profit=15, risk_buffer_rate=.10,
        )
        expected = round(report["conservative_verified_gross"] - report["risk_reserve"] - 15, 2)
        self.assertEqual(report["local_pickup"]["maximum_offer_for_target"], expected)

    def test_rejects_non_https_listing_url(self):
        with self.assertRaises(ValueError):
            local_pickup.evaluate_bundle("http://example.com", 10, [{"title": "x"}])

    def test_rejects_invalid_sale_prices(self):
        row = local_pickup.summarize_item({
            "title": "Game",
            "sold_sales": [{"marketplace": "ebay", "price": -2, "sold_at": TODAY.isoformat(),
                            "sale_url": "https://www.ebay.com/itm/bad"}],
        })
        self.assertEqual(row["sale_count"], 0)


    def test_manual_product_research_uses_conservative_sold_price(self):
        from argparse import Namespace
        args=Namespace(title="Invicta Pro Diver 36973",url="https://www.samsclub.com/item",
            source="Sam's Club",condition="new",purchase_price=98,inbound_shipping=0,
            purchase_tax=6.86,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.40,
            destination_zip="34946",inbound_shipping_status="CONFIRMED — test shipping amount")
        comps={"validated_count":8,"provider_count":20,"window_days":90,
               "stats":{"p25":50,"median":60}}
        def sold_lookup(*args,**kwargs): return comps
        def active_lookup(*args,**kwargs):
            return {"count":2,"items":[{"title":"Same watch","price":99.99,"shipping":0,
                                         "url":"https://www.ebay.com/itm/1"}]}
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"SOLDCOMPS_API_KEY":"test-key","EBAY_CLIENT_ID":"id","EBAY_CLIENT_SECRET":"secret"}), patch("bot.ebay_token",return_value="fake"):
            report=bot.analyze_manual_product(args,{"min_net_profit":15,"sold_comps":{"minimum_sales":5}},os.path.join(td,"db.sqlite"),
                sold_lookup=sold_lookup,active_lookup=active_lookup)
        self.assertTrue(report["verified"])
        self.assertEqual(report["sold_p25"],50)
        self.assertEqual(report["active_count"],2)
        self.assertEqual(report["verdict"],"PASS — conservative sold-price estimate is below target")
        self.assertLess(report["conservative_profit"]["net_profit"],0)

    def test_manual_product_research_requires_zip_shipping_quote_before_buy_verdict(self):
        from argparse import Namespace
        args=Namespace(title="Test item",url="https://www.samsclub.com/item",
            source="Sam's Club",condition="new",purchase_price=50,inbound_shipping=0,
            purchase_tax=3.50,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.40,
            destination_zip="34946",
            inbound_shipping_status="NOT AVAILABLE — no ZIP-specific checkout quote")
        comps={"validated_count":8,"provider_count":8,"window_days":90,
               "stats":{"p25":100,"median":110}}
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"SOLDCOMPS_API_KEY":"test-key"}):
            report=bot.analyze_manual_product(args,{"min_net_profit":15,"sold_comps":{"minimum_sales":5}},
                os.path.join(td,"db.sqlite"),sold_lookup=lambda *a,**k:comps,
                active_lookup=lambda *a,**k:{"count":0,"items":[]})
        self.assertIn("NEEDS SHIPPING CONFIRMATION",report["verdict"])
        self.assertEqual(report["destination_zip"],"34946")
        self.assertEqual(report["conservative_profit"]["purchase_tax"],3.50)

    def test_manual_product_research_refuses_to_invent_resale_value(self):
        from argparse import Namespace
        args=Namespace(title="Unknown product model",url="https://www.walmart.com/item",
            source="Walmart",condition="new",purchase_price=20,inbound_shipping=0,
            purchase_tax=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.40)
        comps={"validated_count":2,"provider_count":2,"window_days":90,
               "stats":{"p25":30,"median":35}}
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"SOLDCOMPS_API_KEY":"test-key"}):
            report=bot.analyze_manual_product(args,{"min_net_profit":15,"sold_comps":{"minimum_sales":5}},os.path.join(td,"db.sqlite"),
                sold_lookup=lambda *a,**k:comps,active_lookup=lambda *a,**k:{"count":0,"items":[]})
        self.assertFalse(report["verified"])
        self.assertIsNone(report["conservative_profit"])
        self.assertIn("NEEDS RESEARCH",report["verdict"])

    def test_manual_research_discord_report_includes_purchase_and_resale_costs(self):
        from types import SimpleNamespace
        report={"title":"Test product","url":"https://example.com/product","source":"Other",
                "purchase_price":20,"condition":"new","verdict":"BUY CANDIDATE",
                "sold_status":"Retrieved eBay completed-sale records from SoldComps.io",
                "sold_comp_count":8,"sold_p25":40,"sold_median":45,"verified":True,
                "conservative_profit":{"net_profit":8,"marketplace_fee":5.84,
                    "purchase_tax":1.4,"inbound_shipping":2,"outbound_shipping":7,"packing_cost":1},
                "median_profit":{"net_profit":12},"active_status":"Current eBay asking prices",
                "active_count":2,"active_items":[],"minimum_profit":15}
        response=SimpleNamespace(raise_for_status=lambda:None)
        with patch("bot.requests.post",return_value=response) as post:
            bot.send_manual_research_discord("https://discord.example/webhook",report)
        fields=post.call_args.kwargs["json"]["embeds"][0]["fields"]
        names={field["name"] for field in fields}
        self.assertIn("Purchase tax",names)
        self.assertIn("Inbound shipping",names)
        self.assertIn("Estimated selling fee",names)

if __name__ == "__main__":
    unittest.main()
