"""Owner-only Actions bridge. Accept only public product identifiers, never buyer details."""
import base64
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import requests
from nacl.exceptions import CryptoError
from nacl.public import PublicKey, SealedBox
from nacl.secret import SecretBox

import amazon_deals
import bot
import price_research
import sold_comps


def history_box():
    key = os.environ["SOLDCOMPS_API_KEY"].strip().encode()
    if not key:
        raise ValueError("No key for history")
    return SecretBox(hmac.digest(key, b"autobot/scanner-history/v1", "sha256"))


def save_scan(db, deals, scanned):
    """Retain up to 48 hours of encrypted eBay screening results in the existing cache."""
    try:
        box = history_box()
        rows = []
        for deal in deals:
            row = {k: deal.get(k) for k in ("title", "url", "landed_cost", "net_profit", "max_offer",
                   "sold_comp_count", "sold_comp_p25", "price_verification", "purchase_tax")}
            row["sale_links"] = price_research.sale_links(deal.get("sold_items", []))
            rows.append(row)
        data = box.encrypt(json.dumps({"scanned": scanned, "deals": rows}).encode())
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS chat_history (at TEXT, data BLOB)")
            conn.execute("DELETE FROM chat_history WHERE at < datetime('now','-48 hours')")
            conn.execute("INSERT INTO chat_history VALUES(datetime('now'),?)", (bytes(data),))
    except (KeyError, ValueError, sqlite3.Error):
        bot.log.warning("Optional chat history unavailable")


def recent(db):
    result = {"ebay_scans": 0, "ebay_deals": [], "history": "No recent scanner data available"}
    try:
        box = history_box()
        with sqlite3.connect(db) as conn:
            for at, data in conn.execute(
                "SELECT at,data FROM chat_history WHERE at >= datetime('now','-24 hours') ORDER BY at DESC"
            ):
                scan = json.loads(box.decrypt(data))
                result.setdefault("last_scan_utc", at)
                result["ebay_scans"] += 1
                result["history"] = "Available cached eBay scans from the past 24 hours"
                result["ebay_deals"].extend(dict(row, seen_utc=at) for row in scan["deals"])
    except (KeyError, ValueError, CryptoError, sqlite3.Error):
        result["history"] = "Scanner history missing or incomplete"
    result["sold_lookups_used"] = sold_comps.daily_usage(db)
    try:
        feed = requests.get(amazon_deals.FEED_URL, timeout=12)
        feed.raise_for_status()
        candidates = amazon_deals.filter_candidates(amazon_deals.parse_feed(feed.text))
        result["current_amazon_feed_unverified"] = amazon_deals.rank_candidates(candidates)[:15]
    except (requests.RequestException, ValueError, SyntaxError):
        result["current_amazon_feed_unverified"] = None
    return result


def respond(payload, db):
    if set(payload) != {"mode", "model", "condition", "recipient"}:
        raise ValueError("Unexpected request fields")
    recipient = PublicKey(bytes.fromhex(payload["recipient"]))
    if payload["mode"] == "recent":
        result = recent(db)
    elif payload["mode"] == "research":
        title = payload["model"]
        if not re.fullmatch(r"[\w +.,()'/-]{2,120}", title) or "/" in title or "www." in title.lower():
            raise ValueError("Expected a public product name")
        # Reuse the manual evidence pipeline. Discard all placeholder financial outputs.
        args = SimpleNamespace(title=title, condition=payload["condition"], purchase_price=1,
                               url="https://www.ebay.com/")
        report = bot.analyze_manual_product(args, bot.load_config("config.yaml"), db)
        result = {k: report[k] for k in ("title", "condition", "sold_status", "sold_comp_count",
                  "sold_provider_count", "sold_days", "verified", "active_status", "active_items",
                  "cross_check")}
        result["sold_items"] = [{k: item[k] for k in ("title", "url", "sold_at", "_validated_price")}
                                for item in report["sold_items"]]
        if report["verified"]:
            result.update(p25=report["sold_p25"], median=report["sold_median"])
        result["research_links"] = price_research.research_links(title, args.condition)
    else:
        raise ValueError("Unknown operation")
    result["generated_utc"] = datetime.now(timezone.utc).isoformat()
    return SealedBox(recipient).encrypt(json.dumps(result, allow_nan=False).encode())


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    encrypted = respond(event["client_payload"], "seen_listings.db")
    Path("response.bin").write_bytes(encrypted)
    # Only ciphertext leaves the runner. Some clients cannot access artifact storage.
    encoded = base64.b64encode(encrypted).decode("ascii")
    for start in range(0, len(encoded), 2048):
        print("AUTOBOT_SEALED_V1 " + encoded[start:start+2048])
