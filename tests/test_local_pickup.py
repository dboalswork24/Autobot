import unittest
from local_pickup import summarize_item, evaluate_bundle

def sale(marketplace, n, price):
    return {"marketplace": marketplace, "price": price, "sold_at": "2026-12-01",
            "sale_url": f"https://{marketplace}.example/sold/{n}"}

class TestIndependentSoldSources(unittest.TestCase):
    def test_two_marketplaces_and_five_records_verify(self):
        item = {"title": "PS3 game", "sold_sales": [
            sale("ebay", 1, 10), sale("ebay", 2, 11), sale("ebay", 3, 12),
            sale("mercari", 4, 13), sale("mercari", 5, 14)]}
        result = summarize_item(item)
        self.assertTrue(result["verified"])
        self.assertEqual(result["source_count"], 2)
        self.assertEqual(result["sale_count"], 5)

    def test_pricecharting_cannot_be_second_independent_source(self):
        item = {"title": "PS3 game", "sold_sales": [
            sale("ebay", 1, 10), sale("ebay", 2, 11), sale("ebay", 3, 12),
            sale("ebay", 4, 13), sale("pricecharting", 5, 14)]}
        result = summarize_item(item)
        self.assertFalse(result["verified"])
        self.assertEqual(result["source_count"], 1)
        self.assertIn("pricecharting", result["rejected_sources"])

    def test_aggregator_only_is_not_a_sale_source(self):
        result = summarize_item({"title": "Game", "sold_sales": [
            sale("soldcomps", 1, 10), sale("pricecharting", 2, 12)]})
        self.assertFalse(result["verified"])
        self.assertEqual(result["sale_count"], 0)

    def test_duplicate_sale_url_counts_once(self):
        one = sale("ebay", 1, 10)
        duplicate = dict(one, marketplace="mercari")
        result = summarize_item({"title": "Game", "sold_sales": [one, duplicate]})
        self.assertEqual(result["sale_count"], 1)
        self.assertFalse(result["verified"])

    def test_bad_or_untraceable_record_is_ignored(self):
        result = summarize_item({"title": "Game", "sold_sales": [
            {"marketplace": "ebay", "price": 10, "sold_at": "2026-12-01",
             "sale_url": "http://not-https.example/sold/1"},
            sale("ebay", 2, -2)]})
        self.assertEqual(result["sale_count"], 0)
        self.assertFalse(result["verified"])

    def test_missing_item_does_not_inflate_bundle_gross(self):
        report = evaluate_bundle("https://facebook.com/marketplace/item/123", 20,
                                 [{"title": "Unpriced item", "sold_sales": []}])
        self.assertEqual(report["conservative_verified_gross"], 0)
        self.assertFalse(report["all_items_verified"])
        self.assertIn("INSUFFICIENT", report["verdict"])

if __name__ == "__main__":
    unittest.main()
