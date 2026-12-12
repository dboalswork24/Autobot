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
    def test_failed_discord_send_does_not_record_deal(self):
        a=Namespace(title="Controller",url="https://example.com/item",source="Facebook Marketplace",purchase_price=5,resale_price=40,inbound_shipping=0,outbound_shipping=7,packing_cost=1,fee_rate=.136,fixed_fee=.4)
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ,{"DISCORD_WEBHOOK_URL":"https://discord.com/api/webhooks/fake"}), patch("bot.send_discord",side_effect=RuntimeError("failed")):
            path=os.path.join(td,"deals.db")
            with self.assertRaises(RuntimeError): bot.run_manual(a,self.cfg,path)
            import hashlib
            key=hashlib.sha256(("Facebook Marketplace|https://example.com/item").encode()).hexdigest()
            self.assertFalse(bot.seen_deal(key,path))

if __name__=="__main__": unittest.main()
