import argparse
import base64
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import requests
import yaml

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("flip_bot")

EXCLUDE_KEYWORDS = (
    "for parts", "parts only", "broken", "not working", "read description",
    "read!", "box only", "empty box", "replica", "cracked", "as-is", "untested",
)


def load_config(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    required = ("targets", "buy_in_min", "buy_in_max", "min_net_profit")
    missing = [key for key in required if key not in config]
    if missing:
        raise ValueError(f"Missing config setting(s): {', '.join(missing)}")
    if not isinstance(config["targets"], list) or not config["targets"]:
        raise ValueError("config.yaml must contain at least one target")
    for target in config["targets"]:
        for key in ("name", "query", "resale", "ship_out"):
            if key not in target:
                raise ValueError(f"Target is missing required setting: {key}")
    return config


def init_db(db_path: str) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS seen (
            item_id TEXT PRIMARY KEY,
            first_seen TEXT NOT NULL
        )""")


def is_seen(item_id: str, db_path: str) -> bool:
    with sqlite3.connect(db_path) as conn:
        return conn.execute("SELECT 1 FROM seen WHERE item_id = ?", (item_id,)).fetchone() is not None


def mark_seen(item_ids: list[str], db_path: str) -> None:
    if not item_ids:
        return
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO seen(item_id, first_seen) VALUES (?, ?)",
            [(item_id, now) for item_id in item_ids],
        )


def get_ebay_token(client_id: str, client_secret: str) -> str:
    encoded = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    response = requests.post(
        "https://api.ebay.com/identity/v1/oauth2/token",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {encoded}",
        },
        data={
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        },
        timeout=25,
    )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        raise RuntimeError("eBay OAuth response did not contain an access token")
    return token


def search_ebay(token: str, query: str, config: dict[str, Any]) -> list[dict[str, Any]]:
    minimum = int(float(config["buy_in_min"]))
    maximum = int(float(config["buy_in_max"]))
    response = requests.get(
        "https://api.ebay.com/buy/browse/v1/item_summary/search",
        headers={
            "Authorization": f"Bearer {token}",
            "X-EBAY-C-MARKETPLACE-ID": config.get("marketplace_id", "EBAY_US"),
        },
        params={
            "q": query,
            "filter": (
                f"buyingOptions:{{FIXED_PRICE}},price:[{minimum}..{maximum}],"
                f"priceCurrency:USD,itemLocationCountry:{config.get('item_location_country', 'US')}"
            ),
            "sort": "newlyListed",
            "limit": int(config.get("results_per_target", 50)),
        },
        timeout=25,
    )
    response.raise_for_status()
    return response.json().get("itemSummaries", [])


def estimate_candidate(item: dict[str, Any], target: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    item_id = str(item.get("itemId", "")).strip()
    title = (item.get("title") or "").strip()
    if not item_id or not title:
        return None
    if any(word in title.lower() for word in EXCLUDE_KEYWORDS):
        return None

    price_data = item.get("price") or {}
    if price_data.get("currency", "USD") != "USD":
        return None
    try:
        price = float(price_data.get("value", 0))
        shipping_options = item.get("shippingOptions") or []
        # Unknown shipping is not assumed to be free.
        if not shipping_options or not (shipping_options[0].get("shippingCost") or {}).get("value"):
            return None
        shipping = float(shipping_options[0]["shippingCost"]["value"])
    except (TypeError, ValueError, KeyError):
        return None

    buy_in = round(price + shipping, 2)
    if not float(config["buy_in_min"]) <= buy_in <= float(config["buy_in_max"]):
        return None

    resale = float(target["resale"])
    fee_rate = float(config.get("selling_fee_rate", 0.1325))
    fixed_fee = float(config.get("fixed_fee", 0.30))
    ship_out = float(target["ship_out"])
    net = round(resale - buy_in - (resale * fee_rate) - fixed_fee - ship_out, 2)
    if net < float(config["min_net_profit"]):
        return None

    return {
        "item_id": item_id,
        "target": target["name"],
        "title": title,
        "buy_in": buy_in,
        "resale": resale,
        "net_profit": net,
        "roi": round(net / buy_in * 100, 1),
        "url": item.get("itemWebUrl", ""),
    }


def send_discord(webhook_url: str, candidates: list[dict[str, Any]]) -> None:
    if not candidates:
        return
    if not webhook_url:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing; refusing to mark deals as notified")
    for start in range(0, len(candidates), 10):
        batch = candidates[start:start + 10]
        embeds = [{
            "title": f"[{candidate['target']}] {candidate['title'][:180]}",
            "url": candidate["url"] or None,
            "color": 3066993,
            "fields": [
                {"name": "Buy-in (incl. shipping)", "value": f"${candidate['buy_in']:.2f}", "inline": True},
                {"name": "Estimated resale", "value": f"${candidate['resale']:.2f}", "inline": True},
                {"name": "Estimated net profit", "value": f"${candidate['net_profit']:.2f} ({candidate['roi']:.1f}% ROI)", "inline": True},
            ],
        } for candidate in batch]
        response = requests.post(
            webhook_url,
            json={"content": f"Found {len(batch)} potential flip(s). Verify condition, sold comps, and fees before buying.", "embeds": embeds},
            timeout=20,
        )
        response.raise_for_status()


def scan(config: dict[str, Any], db_path: str) -> list[dict[str, Any]]:
    client_id = os.getenv("EBAY_CLIENT_ID", "").strip()
    client_secret = os.getenv("EBAY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET in GitHub Actions secrets.")
    init_db(db_path)
    token = get_ebay_token(client_id, client_secret)
    candidates = []
    considered_ids: set[str] = set()
    for target in config["targets"]:
        try:
            items = search_ebay(token, target["query"], config)
            log.info("Scanned %s: %d listing(s)", target["name"], len(items))
            for item in items:
                item_id = str(item.get("itemId", "")).strip()
                if not item_id or item_id in considered_ids or is_seen(item_id, db_path):
                    continue
                considered_ids.add(item_id)
                candidate = estimate_candidate(item, target, config)
                if candidate:
                    candidates.append(candidate)
        except requests.RequestException:
            log.exception("eBay request failed while scanning %s", target["name"])
            raise
    return candidates


def run(config_path: str, db_path: str) -> int:
    config = load_config(config_path)
    candidates = scan(config, db_path)
    if not candidates:
        log.info("Scan complete: no qualifying new listings.")
        return 0

    log.info("Found %d potential deal(s).", len(candidates))
    send_discord(os.getenv("DISCORD_WEBHOOK_URL", "").strip(), candidates)
    # Mark only after the alert is accepted by Discord. Failed alerts remain eligible next run.
    mark_seen([candidate["item_id"] for candidate in candidates], db_path)
    for candidate in candidates:
        log.info(
            "ALERTED | %s | buy-in $%.2f | est. net $%.2f | %s",
            candidate["title"], candidate["buy_in"], candidate["net_profit"], candidate["url"],
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="eBay resale opportunity scanner")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--db", default=os.getenv("DB_PATH", "seen_listings.db"))
    args = parser.parse_args()
    raise SystemExit(run(args.config, args.db))


if __name__ == "__main__":
    main()
