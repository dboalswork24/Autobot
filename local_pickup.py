"""Local-pickup bundle evaluator using user-supplied completed-sale observations.

This module never scrapes Facebook Marketplace or invents sold-sale data. The
caller supplies sale prices with their source names; each observation remains
traceable in the report.
"""
import re
from datetime import date, datetime, timezone
import json
import math
import os
import statistics
from urllib.parse import urlparse

FACEBOOK_LOCAL_FEE_RATE = 0.0
EBAY_FEE_RATE = 0.136
EBAY_ORDER_FEE = 0.40


def _valid_https(url):
    parsed = urlparse(url or "")
    return parsed.scheme == "https" and bool(parsed.netloc)


def _percentile(values, fraction):
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


SUPPORTED_SOLD_MARKETPLACES = {"ebay", "mercari", "whatnot", "facebook_marketplace"}
AGGREGATOR_OR_RETAIL_SOURCES = {"pricecharting", "soldcomps", "gamestop", "game_stop"}


SALE_PATHS = {
    "ebay": ("ebay.com", r"/itm/(?:[^/]+/)?([0-9]+)"),
    "mercari": ("mercari.com", r"/(?:us/)?item/(m?[0-9]+)"),
    "facebook_marketplace": ("facebook.com", r"/marketplace/item/([0-9]+)"),
    "whatnot": ("whatnot.com", r"/(?:listing|product)/([a-z0-9-]+)"),
}


def sale_identity(marketplace, url, sold_at):
    """Validate supplied references, without claiming to authenticate a sale online."""
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", sold_at):
            return None
        age = datetime.now(timezone.utc).date() - date.fromisoformat(sold_at)
        if not 0 <= age.days < 90:
            return None
        parsed = urlparse(url)
        domain, pattern = SALE_PATHS[marketplace]
        if parsed.scheme != "https" or parsed.netloc.lower() not in (domain, "www."+domain, "m."+domain):
            return None
        match = re.fullmatch(pattern, parsed.path.rstrip("/").lower())
        if match:
            return marketplace, match[1]
    except (ValueError, KeyError):
        return None


def summarize_item(item, minimum_sales=5, minimum_sources=2):
    title = str(item.get("title", "")).strip()
    if not title:
        raise ValueError("Every lot item needs a title")
    observations, seen_records, rejected_sources = [], set(), set()
    for sale in item.get("sold_sales", []):
        if not isinstance(sale, dict):
            continue
        marketplace = str(sale.get("marketplace", "")).strip().lower()
        if marketplace in AGGREGATOR_OR_RETAIL_SOURCES:
            rejected_sources.add(marketplace)
            continue
        if marketplace not in SUPPORTED_SOLD_MARKETPLACES:
            if marketplace:
                rejected_sources.add(marketplace)
            continue
        sale_url = str(sale.get("sale_url", "")).strip()
        sold_at = str(sale.get("sold_at", "")).strip()
        key = sale_identity(marketplace, sale_url, sold_at)
        if (not key or isinstance(sale.get("price"), bool)
                or sale.get("currency", "USD") != "USD"
                or str(sale.get("status", "sold")).lower() not in ("sold", "completed")):
            continue
        try:
            price = float(sale.get("price"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(price) or price <= 0:
            continue
        if key in seen_records:
            continue
        seen_records.add(key)
        observations.append({"marketplace": marketplace, "price": round(price, 2),
                             "sold_at": sold_at, "sale_url": sale_url.split("?")[0].split("#")[0]})
    marketplaces = {sale["marketplace"] for sale in observations}
    prices = [sale["price"] for sale in observations]
    verified = len(prices) >= minimum_sales and len(marketplaces) >= minimum_sources
    if prices:
        return {
            "title": title, "sale_count": len(prices), "source_count": len(marketplaces),
            "observations": observations, "sources": sorted(marketplaces), "rejected_sources": sorted(rejected_sources),
            "median": round(statistics.median(prices), 2),
            "p25": round(_percentile(prices, 0.25), 2),
            "p75": round(_percentile(prices, 0.75), 2),
            "verified": verified,
            "status": "MULTI-MARKETPLACE COMPLETED SALES" if verified else "LIMITED COMPLETED-SALE DATA",
        }
    return {
        "title": title, "sale_count": 0, "source_count": 0, "sources": [],
        "rejected_sources": sorted(rejected_sources),
        "median": None, "p25": None, "p75": None, "verified": False,
        "status": "NO QUALIFYING COMPLETED SALES — NOT VERIFIED",
    }


def evaluate_bundle(listing_url, purchase_price, items, *, target_profit=15,
                    local_cost_per_item=0, ebay_shipping_per_item=7,
                    packing_per_item=1, ebay_fee_rate=EBAY_FEE_RATE,
                    ebay_order_fee=EBAY_ORDER_FEE, minimum_sales=5,
                    minimum_sources=2, risk_buffer_rate=0.10):
    if not _valid_https(listing_url):
        raise ValueError("Listing URL must be HTTPS")
    values = [purchase_price, target_profit, local_cost_per_item,
              ebay_shipping_per_item, packing_per_item, ebay_fee_rate,
              ebay_order_fee, risk_buffer_rate]
    if any(not math.isfinite(float(v)) or float(v) < 0 for v in values):
        raise ValueError("Prices, costs, and rates must be finite and non-negative")
    if not 0 <= ebay_fee_rate <= 1 or not 0 <= risk_buffer_rate <= 1:
        raise ValueError("Fee and risk-buffer rates must be between 0 and 1")
    if not isinstance(items, list) or not items:
        raise ValueError("Provide at least one lot item")

    rows = [summarize_item(item, minimum_sales, minimum_sources) for item in items]
    supported = [r for r in rows if r["p25"] is not None]
    verified = [r for r in supported if r["verified"]]
    # Use p25 only where multi-source evidence passes the configured threshold.
    conservative_gross = round(sum(r["p25"] for r in verified), 2)
    median_gross = round(sum(r["median"] for r in verified), 2)
    unsupported_count = len(rows) - len(verified)
    local_variable_cost = len(rows) * local_cost_per_item
    ebay_variable_cost = len(rows) * (ebay_shipping_per_item + packing_per_item)
    local_net_before_purchase = round(conservative_gross - local_variable_cost, 2)
    ebay_fee = round(conservative_gross * ebay_fee_rate + ebay_order_fee * len(rows), 2)
    ebay_net_before_purchase = round(conservative_gross - ebay_fee - ebay_variable_cost, 2)
    risk_reserve = round(conservative_gross * risk_buffer_rate, 2)
    safe_local_offer = min(30, round(max(0, local_net_before_purchase - risk_reserve - target_profit), 2))
    safe_ebay_offer = min(30, round(max(0, ebay_net_before_purchase - risk_reserve - target_profit), 2))

    return {
        "listing_url": listing_url,
        "purchase_price": round(float(purchase_price), 2),
        "item_count": len(rows),
        "items": rows,
        "verified_item_count": len(verified),
        "unsupported_item_count": unsupported_count,
        "conservative_verified_gross": conservative_gross,
        "median_verified_gross": median_gross,
        "local_pickup": {
            "fee_rate": FACEBOOK_LOCAL_FEE_RATE,
            "net_before_purchase": local_net_before_purchase,
            "estimated_profit_at_asking": round(local_net_before_purchase - purchase_price, 2),
            "maximum_offer_for_target": safe_local_offer,
        },
        "ebay": {
            "fee_rate": ebay_fee_rate,
            "estimated_fees": ebay_fee,
            "shipping_and_packing": round(ebay_variable_cost, 2),
            "net_before_purchase": ebay_net_before_purchase,
            "estimated_profit_at_asking": round(ebay_net_before_purchase - purchase_price, 2),
            "maximum_offer_for_target": safe_ebay_offer,
        },
        "risk_reserve": risk_reserve,
        "target_profit": round(float(target_profit), 2),
        "all_items_verified": len(verified) == len(rows),
        "verdict": (
            "INSUFFICIENT SOLD DATA — DO NOT CALL THIS A VERIFIED PROFIT"
            if unsupported_count else
            "MEETS TARGET ON AT LEAST ONE CHANNEL"
            if 0 < purchase_price <= min(30, max(safe_local_offer, safe_ebay_offer)) else
            "ASKING PRICE EXCEEDS SAFE OFFER"
        ),
        "method_note": (
            "Only manually supplied, individually traceable completed-sale records from supported marketplaces are counted. "
            "Submitted references are checked for domain, item ID and date within 90 days. Confirm the actual sale manually. "
            "PriceCharting, SoldComps, retail prices, active listings, and unknown sources do not count as independent marketplaces. "
            "P25 is used only when an item meets the sale-count and distinct-marketplace thresholds. Missing items are excluded, not guessed."
        ),
    }


def discord_message(report):
    lines = [
        "**AUTOBOT LOCAL-PICKUP BUNDLE REPORT**",
        f"Listing: {report['listing_url']}",
        f"Items: {report['item_count']} | Multi-source verified: {report['verified_item_count']}",
        f"Verified conservative gross (P25): ${report['conservative_verified_gross']:.2f}",
        f"Risk reserve: ${report['risk_reserve']:.2f}",
        f"Facebook/local pickup estimated profit at asking: ${report['local_pickup']['estimated_profit_at_asking']:.2f}",
        f"Facebook/local pickup maximum offer: ${report['local_pickup']['maximum_offer_for_target']:.2f}",
        f"eBay estimated profit at asking: ${report['ebay']['estimated_profit_at_asking']:.2f}",
        f"eBay maximum offer: ${report['ebay']['maximum_offer_for_target']:.2f}",
        f"Verdict: **{report['verdict']}**",
        "",
        "**Item evidence**",
    ]
    for item in report["items"]:
        prices = "no usable prices" if item["sale_count"] == 0 else (
            f"{item['sale_count']} sales / {item['source_count']} sources; "
            f"P25 ${item['p25']:.2f}, median ${item['median']:.2f}"
        )
        lines.append(f"• {item['title']}: {item['status']} ({prices})")
    lines.extend(["", report["method_note"], "No purchases were made. Verify condition, edition, sale URLs, sale dates, and marketplace records before buying."])
    return "\n".join(lines)


def main():
    webhook = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    deal_file = os.getenv("AUTOBOT_LOCAL_DEAL_FILE", "").strip()
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    if deal_file:
        with open(deal_file, encoding="utf-8") as stream:
            payload = json.load(stream)
        report = evaluate_bundle(
            payload["listing_url"], float(payload["purchase_price"]), payload["items"],
            target_profit=float(payload.get("target_profit", 15)),
            local_cost_per_item=float(payload.get("local_cost_per_item", 0)),
            ebay_shipping_per_item=float(payload.get("ebay_shipping_per_item", 7)),
            packing_per_item=float(payload.get("packing_per_item", 1)),
            minimum_sales=int(payload.get("minimum_sales", 5)),
            minimum_sources=int(payload.get("minimum_sources", 2)),
        )
    else:
        raw_items = os.getenv("AUTOBOT_LOCAL_ITEMS_JSON", "").strip()
        if not raw_items:
            raise RuntimeError("AUTOBOT_LOCAL_ITEMS_JSON is missing")
        items = json.loads(raw_items)
        report = evaluate_bundle(
            os.environ["AUTOBOT_LISTING_URL"],
            float(os.environ["AUTOBOT_PURCHASE_PRICE"]),
            items,
            target_profit=float(os.getenv("AUTOBOT_TARGET_PROFIT", "15")),
            local_cost_per_item=float(os.getenv("AUTOBOT_LOCAL_COST_PER_ITEM", "0")),
            ebay_shipping_per_item=float(os.getenv("AUTOBOT_EBAY_SHIPPING_PER_ITEM", "7")),
            packing_per_item=float(os.getenv("AUTOBOT_PACKING_PER_ITEM", "1")),
            minimum_sales=int(os.getenv("AUTOBOT_MINIMUM_SALES", "5")),
            minimum_sources=int(os.getenv("AUTOBOT_MINIMUM_SOURCES", "2")),
        )
    import requests
    response = requests.post(
        webhook, json={"content": discord_message(report)},
        headers={"User-Agent": "Autobot-Resale-Assistant/4.0"}, timeout=20,
    )
    response.raise_for_status()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
