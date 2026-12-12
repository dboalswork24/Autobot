import unittest
import dropship


class DropshipTests(unittest.TestCase):
    def test_profit_includes_supplier_shipping_payment_fee_and_reserve(self):
        q = dropship.calculate_quote(4, 2, 20)
        self.assertEqual(q["landed_supplier_cost"], 6)
        self.assertEqual(q["payment_fee"], 0.88)
        self.assertEqual(q["refund_reserve"], 1.0)
        self.assertEqual(q["net_profit"], 12.12)

    def test_customer_shipping_is_revenue_and_fee_bearing(self):
        q = dropship.calculate_quote(4, 2, 20, customer_shipping=3)
        self.assertEqual(q["revenue"], 23)
        self.assertEqual(q["payment_fee"], 0.97)

    def test_rejects_negative_costs_and_invalid_rates(self):
        with self.assertRaises(ValueError):
            dropship.calculate_quote(-1, 2, 20)
        with self.assertRaises(ValueError):
            dropship.calculate_quote(1, 2, 20, payment_fee_rate=1.1)

    def test_requires_https_supplier_link(self):
        data = self.good_candidate()
        data["supplier_url"] = "http://supplier.example/product"
        with self.assertRaises(ValueError):
            dropship.evaluate_candidate(data)

    def test_us_stock_sample_and_return_policy_gate_publish_readiness(self):
        candidate = dropship.evaluate_candidate(self.good_candidate())
        self.assertEqual(candidate["commercial_screen"], "PASS — candidate merits further review")
        self.assertEqual(candidate["publish_readiness"], "READY FOR HUMAN REVIEW")
        self.assertTrue(candidate["purchase_approval_required"])
        self.assertFalse(candidate["automatic_ordering_enabled"])

    def test_unconfirmed_us_stock_holds_candidate(self):
        data = self.good_candidate()
        data["us_stock_confirmed"] = "false"
        candidate = dropship.evaluate_candidate(data)
        self.assertIn("HOLD", candidate["commercial_screen"])

    def test_power_adapter_requires_safety_documents_and_sample(self):
        data = self.good_candidate()
        data["product_type"] = "wall charger"
        data["safety_documents_confirmed"] = "false"
        candidate = dropship.evaluate_candidate(data)
        self.assertEqual(candidate["publish_readiness"], "NOT READY — sample, documentation, or supplier checks outstanding")
        self.assertFalse(candidate["checks"]["safety_documents_confirmed"])

    @staticmethod
    def good_candidate():
        return {
            "title": "USB-C cable bundle",
            "supplier": "Example supplier",
            "supplier_url": "https://supplier.example/product/123",
            "product_cost": 4,
            "supplier_shipping": 2,
            "selling_price": 20,
            "customer_shipping": 0,
            "warehouse": "US",
            "delivery_days": 5,
            "product_type": "cable",
            "us_stock_confirmed": "true",
            "sample_passed": "true",
            "return_policy_confirmed": "true",
            "safety_documents_confirmed": "true"
        }


if __name__ == "__main__":
    unittest.main()
