"""Local-pickup bundle evaluator using user-supplied completed-sale observations.

This module never scrapes Facebook Marketplace or invents sold-sale data. The
caller supplies sale prices with their source names; each observation remains
traceable in the report.
"""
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


def summarize_item(item, minimum_sales=5, minimum_sources=2):
    title = str(item.get("title", "")).strip()
    if not title:
        raise ValueError("Every lot item needs a title")
    observations = []
    source_names = set()
    for source, prices in (item.get("sold_prices_by_source") or {}).items():
        source = str(source).strip()
        if not source or not isinstance(prices, list):
            continue
        valid_prices = []
        for value in prices:
            try:
                price = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(price) and price > 0:
                valid_prices.append(round(price, 2))
        if valid_prices:
            source_names.add(source)
            observations.extend(valid_prices)
    verified = len(observations) >= minimum_sales and len(source_names) >= minimum_sources
    if observations:
        return {
            "title": title,
            "sale_count": len(observations),
            "source_count": len(source_names),
            "sources": sorted(source_names),
            "median": round(statistics.median(observations), 2),
            "p25": round(_percentile(observations, 0.25), 2),
            "p75": round(_percentile(observations, 0.75), 2),
            "verified": verified,
            "status": "MULTI-SOURCE SOLD DATA" if verified else "LIMITED SOLD DATA",
        }
    return {
        "title": title, "sale_count": 0, "source_count": 0, "sources": [],
        "median": None, "p25": None, "p75": None, "verified": False,
        "status": "NO SOLD DATA — DO NOT TREAT AS VERIFIED",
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
    safe_local_offer = round(max(0, local_net_before_purchase - risk_reserve - target_profit), 2)
    safe_ebay_offer = round(max(0, ebay_net_before_purchase - risk_reserve - target_profit), 2)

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
            if not verified else
            "MEETS TARGET ON AT LEAST ONE CHANNEL"
            if max(safe_local_offer, safe_ebay_offer) >= purchase_price else
            "ASKING PRICE EXCEEDS SAFE OFFER"
        ),
        "method_note": (
            "Only manually supplied completed-sale observations are counted. "
            "P25 is used only when an item has at least the required sales from "
            "the required number of independent named sources. Missing items "
            "are excluded from verified gross, not guessed."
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
    lines.extend(["", report["method_note"], "No purchases were made. Verify condition, edition, and sale records before buying."])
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
