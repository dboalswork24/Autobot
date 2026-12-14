from datetime import datetime, timezone
import os
import tempfile
import unittest
from unittest.mock import Mock

import sold_comps


def dated(data):
    for i, item in enumerate(data["items"]):
        item.update(item_id=str(100000000000+i), sold_at=datetime.now(timezone.utc).date().isoformat())
    return data


class SoldCompsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "state.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_query_removes_condition_words(self):
        self.assertEqual(
            sold_comps.normalize_query("Used Tested OEM Xbox Series X Controller"),
            "Xbox Series X Controller",
        )

    def test_queue_deduplicates_by_listing_id(self):
        sold_comps.enqueue("123", {"title": "Controller"}, self.db)
        sold_comps.enqueue("123", {"title": "Different title"}, self.db)
        self.assertEqual(len(sold_comps.queued_items(self.db)), 1)

    def test_cache_round_trip(self):
        sold_comps.init_storage(self.db)
        import json
        from datetime import datetime, timezone
        with __import__("sqlite3").connect(self.db) as conn:
            conn.execute(
                "INSERT INTO sold_comp_cache VALUES (?,?,?,?)",
                (sold_comps.query_key("Xbox controller"), "Xbox controller",
                 json.dumps({"count": 8, "stats": {"median": 30, "currency": "USD"}}),
                 datetime.now(timezone.utc).isoformat()),
            )
        cached = sold_comps.get_cached("Xbox controller", self.db)
        self.assertEqual(cached["count"], 8)

    def test_sold_comps_requires_item_level_clean_matches(self):
        data={"count":5,"stats":{"p25":30,"median":40,"currency":"USD"},
              "items":[{"title":"Xbox Series X wireless controller","condition":"Pre-Owned",
                        "flags":[],"sold_price":{"value":40,"currency":"USD"},
                        "best_offer_price_known":True} for _ in range(5)]}
        result=sold_comps.validate_sold_comp_response(dated(data),"Xbox Series X wireless controller",5)
        self.assertEqual(result["validated_count"],5)
    def test_conservative_prices_are_calculated_from_clean_rows_not_provider_aggregates(self):
        amounts = [10, 20, 30, 40, 100]
        data = {
            "count": 50,
            "stats": {"p25": 90, "median": 95, "currency": "USD"},
            "items": [
                {"title": "Xbox Series X wireless controller", "condition": "Pre-Owned",
                 "flags": [], "sold_price": {"value": value, "currency": "USD"}}
                for value in amounts
            ],
        }
        result = sold_comps.validate_sold_comp_response(
            dated(data), "Xbox Series X wireless controller", 5
        )
        self.assertEqual(result["validated_count"], 5)
        self.assertEqual(result["provider_count"], 50)
        self.assertEqual(result["stats"]["p25"], 20)
        self.assertEqual(result["stats"]["median"], 30)
        self.assertEqual(result["provider_stats"]["p25"], 90)

    def test_unverified_estimates_cannot_receive_strong_quality_label(self):
        deal = {"net_profit": 100, "roi": 500, "sold_comp_count": 0,
                "price_verification": "UNVERIFIED ESTIMATE"}
        scored = __import__("bot").score_deal(deal, 15)
        self.assertLessEqual(scored["quality_score"], 54)
        self.assertEqual(scored["quality_label"], "Unverified")

    def test_new_and_used_condition_filters_are_separate(self):
        new_data={"count":5,"stats":{"currency":"USD"},
                  "items":[{"title":"Invicta Pro Diver 36973","condition":"Brand New",
                            "flags":[],"sold_price":{"value":98,"currency":"USD"}}
                           for _ in range(5)]}
        result=sold_comps.validate_sold_comp_response(
            dated(new_data),"Invicta Pro Diver 36973",5,condition="new"
        )
        self.assertEqual(result["validated_count"],5)
        self.assertEqual(result["stats"]["median"],98)
        self.assertNotEqual(sold_comps.query_key("Invicta Pro Diver 36973","new"),
                            sold_comps.query_key("Invicta Pro Diver 36973","used"))

    def test_sold_comps_rejects_aggregate_only_or_mismatched_results(self):
        data={"count":20,"stats":{"p25":30,"median":40,"currency":"USD"},"items":[]}
        with self.assertRaises(ValueError):
            sold_comps.validate_sold_comp_response(dated(data),"Xbox Series X controller",5)
    def test_rejects_too_few_clean_item_examples_even_when_total_count_is_high(self):
        data={"count":25,"stats":{"p25":30,"median":40,"currency":"USD"},
              "items":[{"title":"Xbox Series X controller","condition":"Pre-Owned","flags":[],
                        "sold_price":{"value":40,"currency":"USD"}}]}
        with self.assertRaises(ValueError):
            sold_comps.validate_sold_comp_response(dated(data),"Xbox Series X controller",5)

    def test_lookup_uses_api_and_caches_success(self):
        response = Mock()
        response.json.return_value = {
            "count": 8, "stats": {"median": 40, "p25": 32, "currency": "USD"},
            "items": [
                {"title":"Xbox Series X controller","condition":"Pre-Owned","flags":[],
                 "sold_price":{"value":40,"currency":"USD"},"best_offer_price_known":True}
                for _ in range(8)
            ],
        }
        dated(response.json.return_value)
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response
        data = sold_comps.lookup_sold_comps(
            "Used Xbox controller", "test-key", self.db, session=session
        )
        self.assertEqual(data["stats"]["p25"], 40)
        self.assertEqual(data["validated_count"], 8)
        self.assertEqual(sold_comps.get_cached("Xbox controller", self.db)["count"], 8)
        self.assertEqual(session.get.call_args.kwargs["params"]["limit"], 10)

    def test_daily_budget_stops_additional_lookups(self):
        sold_comps.init_storage(self.db)
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).date().isoformat()
        with __import__("sqlite3").connect(self.db) as conn:
            conn.execute("INSERT INTO sold_comp_usage VALUES (?,2)", (today,))
        with self.assertRaises(sold_comps.DailyLookupLimit):
            sold_comps.lookup_sold_comps("Xbox controller", "test-key", self.db)

    def test_missing_key_is_rejected(self):
        with self.assertRaises(ValueError):
            sold_comps.lookup_sold_comps("Xbox controller", "", self.db)


    def test_playstation_1_aliases_match_ps1_and_ps_one_titles(self):
        data = {
            "count": 3,
            "stats": {"currency": "USD"},
            "items": [
                {"title": "Sony PS1 Console", "condition": "Used", "flags": [],
                 "sold_price": {"value": 45, "currency": "USD"}},
                {"title": "Sony PlayStation 1 Console", "condition": "Pre-Owned", "flags": [],
                 "sold_price": {"value": 50, "currency": "USD"}},
                {"title": "Sony PS One Console", "condition": "Used", "flags": [],
                 "sold_price": {"value": 48, "currency": "USD"}},
            ],
        }
        result = sold_comps.validate_sold_comp_response(
            dated(data), "PlayStation 1", minimum_sales=1, condition="used"
        )
        self.assertEqual(result["validated_count"], 3)

    def test_lookup_preserves_provider_count_when_no_clean_matches(self):
        response = Mock()
        response.json.return_value = {
            "count": 12, "stats": {"currency": "USD"},
            "items": [
                {"title": "Sony PS2 Console", "condition": "Used", "flags": [],
                 "sold_price": {"value": 40, "currency": "USD"}}
            ],
        }
        dated(response.json.return_value)
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response
        result = sold_comps.lookup_sold_comps(
            "PlayStation 1", "test-key", self.db, session=session,
            minimum_sales=5, condition="used"
        )
        self.assertEqual(result["validated_count"], 0)
        self.assertEqual(result["provider_count"], 12)

if __name__ == "__main__":
    unittest.main()
