import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from nacl.public import PrivateKey

import build_plugin
import chat_backend
from chatgpt.skills.autobot.scripts import live


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / "test.db"
        self.enterContext(patch.dict(os.environ, {"SOLDCOMPS_API_KEY": "test"}, clear=True))
        self.post = self.enterContext(patch("bot.requests.post", side_effect=AssertionError))
        self.get = self.enterContext(patch("bot.requests.get"))

    def test_package_is_current_and_calculators_run_without_network(self):
        path = self.root / "Autobot.zip"
        build_plugin.build(path)
        self.assertEqual(path.read_bytes(), Path("Autobot.zip").read_bytes())
        with ZipFile(path) as z:
            self.assertEqual(json.loads(z.read(".codex-plugin/plugin.json"))["name"], "autobot")
            self.assertEqual(len(z.namelist()), 4)
            script = z.read("skills/autobot/scripts/research.py").decode()
        def run(**data):
            return json.loads(subprocess.check_output([sys.executable, "-I", "-c", script],
                                                       input=json.dumps(data).encode()))
        self.assertEqual(run(model="PS1", price=20, inbound=0)["required_resale"], 51.86)
        self.assertEqual(run(model="PS1", price=20, inbound=0, resale=100)["max_offer"], 30)
        self.assertNotIn("scenario", run(model="PS1", price=20, resale=100))
        self.assertEqual(run(mode="demand", sold=2, available=8, days=30)["sell_through_percent"], 25)
        self.assertEqual(run(model="PS1", price=20, inbound=0, resale=51, return_rate=.1,
                             loss_per_return=10)["net_after_reserve"], 13.26)
        inventory = run(mode="portfolio", items=[
            dict(id="a", gtin="012345678900", total_cost=25, proceeds=46),
            dict(id="b", gtin="00012345678900", total_cost=23)])
        self.assertEqual(inventory["potential_duplicates"], [["a","b"]])
        self.assertEqual(inventory["realized_profit"], 21)
        self.assertEqual(inventory["unsold_cost"], 23)
        self.assertIn("net_profit", run(mode="dropship", product_cost=5, supplier_shipping=4, selling_price=30))
        self.assertTrue(run(mode="bundle", listing_url="https://example.org", purchase_price=20,
                            items=[{"title":"Game", "sold_sales":[]}]))

    def bridge(self, path, payload=None):
        if path.startswith("actions/workflows/"):
            return b'{"state":"active"}'
        if path == "dispatches":
            self.sealed = chat_backend.respond(payload["client_payload"], self.db)
            return b""
        if path.startswith("actions/artifacts?"):
            return b'{"artifacts":[{"id":1}]}'
        self.assertEqual(path, "actions/artifacts/1/zip")
        buf = io.BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("response.bin", self.sealed)
        return buf.getvalue()

    def fetch(self, *args):
        with patch.object(live, "api", self.bridge), patch.object(live.time, "sleep"):
            return live.fetch(*args)

    def test_research_roundtrip_has_no_private_costs_or_discord(self):
        self.get.return_value.json.return_value = {"count":0,"items":[],"stats":{"currency":"USD"}}
        result = self.fetch("research", "TI-84 Plus", "used")
        self.assertFalse(result["verified"])
        self.assertNotIn("purchase_price", result)
        self.assertNotIn(b"TI-84", self.sealed)
        self.post.assert_not_called()
        self.assertEqual(chat_backend.sold_comps.daily_usage(self.db), 1)

    def test_history_and_feed_are_separate(self):
        self.get.return_value.text = "<rss/>"
        self.assertEqual(self.fetch("recent")["ebay_scans"], 0)
        chat_backend.save_scan(self.db, [{"title":"Example calculator"}], 200)
        self.assertNotIn(b"Example calculator", self.db.read_bytes())
        result = self.fetch("recent")
        self.assertEqual(result["ebay_deals"][0]["title"], "Example calculator")
        self.assertEqual(result["current_amazon_feed_unverified"], [])
        self.assertEqual(result["sold_lookups_used"], 0)
        self.post.assert_not_called()

    def test_blocked_artifact_uses_sealed_log_without_redispatch(self):
        self.get.return_value.text = "<rss/>"
        def route(path, payload=None):
            if path.startswith("actions/artifacts?"):
                return b'{"artifacts":[{"id":1,"workflow_run":{"id":123}}]}'
            if path.endswith("/zip"):
                raise subprocess.CalledProcessError(1, "gh")
            if path == "actions/runs/123":
                return b'{"status":"completed"}'
            if path.endswith("/logs"):
                buf = io.BytesIO()
                encoded = base64.b64encode(self.sealed)
                with ZipFile(buf, "w") as archive:
                    archive.writestr("0_research.txt", b"AUTOBOT_SEALED_V1 " + encoded[:40]
                                     + b"\nAUTOBOT_SEALED_V1 " + encoded[40:])
                return buf.getvalue()
            return self.bridge(path, payload)
        with patch.object(live, "api", side_effect=route) as handler, patch.object(live.time, "sleep"):
            self.assertEqual(live.fetch("recent")["ebay_scans"], 0)
            self.assertEqual(sum(call.args[0] == "dispatches" for call in handler.call_args_list), 1)

    def test_forbidden_inputs_fail_before_dispatch(self):
        with patch.object(live, "api") as api:
            for args in [("order",), ("research","https://example.org/private"), ("research","x@y.net")]:
                with self.assertRaises(ValueError):
                    live.fetch(*args)
            api.assert_not_called()
        with self.assertRaises(ValueError):
            chat_backend.respond(dict(recipient=bytes(PrivateKey.generate().public_key).hex(),
                                      mode="buy", model="PS1", condition="used"), self.db)
