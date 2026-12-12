import os
import tempfile
import unittest
from unittest.mock import Mock

import sold_comps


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

    def test_lookup_uses_api_and_caches_success(self):
        response = Mock()
        response.json.return_value = {
            "count": 8, "stats": {"median": 40, "p25": 32, "currency": "USD"},
            "items": [],
        }
        response.raise_for_status.return_value = None
        session = Mock()
        session.get.return_value = response
        data = sold_comps.lookup_sold_comps(
            "Used Xbox controller", "test-key", self.db, session=session
        )
        self.assertEqual(data["stats"]["p25"], 32)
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


if __name__ == "__main__":
    unittest.main()
