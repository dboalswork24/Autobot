import argparse
import logging
import os
import random
import time
from typing import Any, Dict, List
import yaml
from dotenv import load_dotenv

from ebay_client import EbayBrowseClient
from evaluator import FlipCandidate, evaluate_listing
from notifier import send_discord_alerts, send_email_alerts
from storage import ListingStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("flip_bot")


MOCK_ITEMS = [
    {
        "itemId": "v1|mock_ps5_001|0",
        "title": "Sony PlayStation 5 PS5 Disc Edition Console Bundle - Tested Works",
        "condition": "Used",
        "price": {"value": "255.00", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "15.00", "currency": "USD"}}],
        "itemWebUrl": "https://www.ebay.com/itm/mock_ps5_001",
    },
    {
        "itemId": "v1|mock_ps5_junk|0",
        "title": "Sony PlayStation 5 Disc Edition - FOR PARTS NOT WORKING",
        "condition": "For parts or not working",
        "price": {"value": "150.00", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "0.00", "currency": "USD"}}],
        "itemWebUrl": "https://www.ebay.com/itm/mock_ps5_junk",
    },
    {
        "itemId": "v1|mock_milwaukee_002|0",
        "title": "Milwaukee M18 Fuel Hammer Drill Impact Kit 2997-22 New Open Box",
        "condition": "Open box",
        "price": {"value": "210.00", "currency": "USD"},
        "shippingOptions": [{"shippingCost": {"value": "0.00", "currency": "USD"}}],
        "itemWebUrl": "https://www.ebay.com/itm/mock_milwaukee_002",
    },
]


def load_config(path: str = "config.yaml") -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def run_scan(config: Dict[str, Any], store: ListingStore, dry_run: bool = False) -> List[FlipCandidate]:
    new_flips: List[FlipCandidate] = []
    targets = config.get("targets", [])

    if dry_run:
        logger.info("Running in DRY-RUN mode with sample listings...")
        for target in targets[:3]:
            for item in MOCK_ITEMS:
                if store.is_seen(item["itemId"]):
                    continue
                candidate = evaluate_listing(item, target, config)
                if candidate:
                    new_flips.append(candidate)
                    store.mark_seen(
                        candidate.item_id,
                        candidate.target_name,
                        candidate.title,
                        candidate.total_buy_in,
                        candidate.est_net_profit,
                        candidate.url,
                    )
        return new_flips

    client_id = os.getenv("EBAY_CLIENT_ID", "").strip()
    client_secret = os.getenv("EBAY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError(
            "EBAY_CLIENT_ID and EBAY_CLIENT_SECRET must be set in .env (or use --dry-run to test)."
        )

    client = EbayBrowseClient(
        client_id=client_id,
        client_secret=client_secret,
        marketplace_id=config.get("marketplace_id", "EBAY_US"),
    )

    buy_min = float(config.get("buy_in_min", 100.0))
    buy_max = float(config.get("buy_in_max", 350.0))
    country = config.get("item_location_country", "US")

    for target in targets:
        try:
            items = client.search_newly_listed(
                query=target["query"],
                min_price=buy_min,
                max_price=buy_max,
                country=country,
            )
            logger.info("Target '%s': fetched %d listings", target["name"], len(items))

            for item in items:
                item_id = str(item.get("itemId", ""))
                if not item_id or store.is_seen(item_id):
                    continue
                candidate = evaluate_listing(item, target, config)
                if candidate:
                    new_flips.append(candidate)
                    store.mark_seen(
                        candidate.item_id,
                        candidate.target_name,
                        candidate.title,
                        candidate.total_buy_in,
                        candidate.est_net_profit,
                        candidate.url,
                    )
        except Exception as exc:
            logger.error("Error scanning target '%s': %s", target["name"], exc)

    return new_flips


def dispatch_alerts(candidates: List[FlipCandidate], dry_run: bool = False) -> None:
    if not candidates:
        logger.info("No new profitable flips found this cycle.")
        return

    for c in candidates:
        logger.info(
            "FLIP FOUND | %s | Buy-In: $%.2f | Resale: $%.2f | Net Profit: $%.2f (%.1f%% ROI) | %s",
            c.title[:60],
            c.total_buy_in,
            c.target_resale_price,
            c.est_net_profit,
            c.roi_percent,
            c.url,
        )

    if dry_run:
        return

    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            send_discord_alerts(webhook_url, candidates)
            logger.info("Sent %d flip(s) to Discord.", len(candidates))
        except Exception as exc:
            logger.error("Discord alert failed: %s", exc)

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    to_email = os.getenv("ALERT_TO_EMAIL", "").strip()
    if smtp_host and smtp_user and smtp_pass and to_email:
        try:
            send_email_alerts(smtp_host, smtp_port, smtp_user, smtp_pass, to_email, candidates)
            logger.info("Sent %d flip(s) via email.", len(candidates))
        except Exception as exc:
            logger.error("Email alert failed: %s", exc)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Automated eBay Flip Scanner Bot")
    parser.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    parser.add_argument("--db", default=os.getenv("DB_PATH", "seen_listings.db"), help="Path to SQLite database")
    parser.add_argument("--loop", action="store_true", help="Run continuously on a schedule")
    parser.add_argument("--dry-run", action="store_true", help="Test scoring with mock listings")
    args = parser.parse_args()

    config = load_config(args.config)
    store = ListingStore(args.db)

    if not args.loop:
        flips = run_scan(config, store, dry_run=args.dry_run)
        dispatch_alerts(flips, dry_run=args.dry_run)
        return

    base_interval = int(config.get("poll_interval_seconds", 300))
    backoff = 60
    logger.info("Starting continuous monitor (interval: ~%ds)...", base_interval)

    while True:
        try:
            flips = run_scan(config, store, dry_run=args.dry_run)
            dispatch_alerts(flips, dry_run=args.dry_run)
            backoff = 60
            sleep_for = base_interval + random.randint(5, 30)
            logger.info("Sleeping %ds before next scan...", sleep_for)
            time.sleep(sleep_for)
        except KeyboardInterrupt:
            logger.info("Stopped by user.")
            break
        except Exception as exc:
            logger.error("Scan cycle failed: %s. Retrying in %ds...", exc, backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 1800)


if __name__ == "__main__":
    main()
