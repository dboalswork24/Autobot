"""Dropshipping product quote screener. No ordering, publishing, or supplier API calls."""
import argparse
import json
import math
import os
from urllib.parse import urlparse

import requests


def valid_https_url(value):
    try:
        parsed = urlparse(value)
        return parsed.scheme == "https" and bool(parsed.netloc)
    except (TypeError, ValueError):
        return False


def calculate_quote(
    product_cost,
    supplier_shipping,
    selling_price,
    customer_shipping=0.0,
    payment_fee_rate=0.029,
    payment_fixed_fee=0.30,
    refund_reserve_rate=0.05,
    ad_cost=0.0,
    monthly_platform_allocation=0.0,
):
    values = (
        product_cost, supplier_shipping, selling_price, customer_shipping,
        payment_fee_rate, payment_fixed_fee, refund_reserve_rate, ad_cost,
        monthly_platform_allocation,
    )
    if any(not math.isfinite(float(v)) or float(v) < 0 for v in values):
        raise ValueError("All prices, costs, and rates must be finite and non-negative.")
    if payment_fee_rate > 1 or refund_reserve_rate > 1:
        raise ValueError("Fee and reserve rates must be between 0 and 1.")
    if selling_price <= 0:
        raise ValueError("Selling price must be greater than zero.")

    revenue = selling_price + customer_shipping
    landed_supplier_cost = product_cost + supplier_shipping
    payment_fee = revenue * payment_fee_rate + payment_fixed_fee
    refund_reserve = revenue * refund_reserve_rate
    total_cost = (
        landed_supplier_cost + payment_fee + refund_reserve + ad_cost
        + monthly_platform_allocation
    )
    net_profit = round(revenue - total_cost, 2)
    margin = round(net_profit / revenue * 100, 2)
    break_even_revenue = (
        (landed_supplier_cost + payment_fixed_fee + refund_reserve + ad_cost
         + monthly_platform_allocation) / (1 - payment_fee_rate - refund_reserve_rate)
        if payment_fee_rate + refund_reserve_rate < 1 else None
    )
    return {
        "revenue": round(revenue, 2),
        "product_cost": round(product_cost, 2),
        "supplier_shipping": round(supplier_shipping, 2),
        "landed_supplier_cost": round(landed_supplier_cost, 2),
        "payment_fee": round(payment_fee, 2),
        "refund_reserve": round(refund_reserve, 2),
        "ad_cost": round(ad_cost, 2),
        "monthly_platform_allocation": round(monthly_platform_allocation, 2),
        "total_cost": round(total_cost, 2),
        "net_profit": net_profit,
        "net_margin_percent": margin,
        "break_even_revenue": round(break_even_revenue, 2) if break_even_revenue is not None else None,
    }


def evaluate_candidate(data):
    required = ("title", "supplier", "supplier_url", "product_cost",
                "supplier_shipping", "selling_price", "warehouse", "delivery_days")
    missing = [key for key in required if data.get(key) in (None, "")]
    if missing:
        raise ValueError("Missing required fields: " + ", ".join(missing))
    if not valid_https_url(data["supplier_url"]):
        raise ValueError("Supplier product URL must be a valid HTTPS URL.")

    numeric = {}
    for key in ("product_cost", "supplier_shipping", "selling_price",
                "customer_shipping", "payment_fee_rate", "payment_fixed_fee",
                "refund_reserve_rate", "ad_cost", "monthly_platform_allocation",
                "delivery_days"):
        raw = data.get(key, 0)
        try:
            numeric[key] = float(raw)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be numeric.")
    quote = calculate_quote(
        numeric["product_cost"], numeric["supplier_shipping"],
        numeric["selling_price"], numeric["customer_shipping"],
        numeric["payment_fee_rate"] if "payment_fee_rate" in data else 0.029,
        numeric["payment_fixed_fee"] if "payment_fixed_fee" in data else 0.30,
        numeric["refund_reserve_rate"] if "refund_reserve_rate" in data else 0.05,
        numeric["ad_cost"], numeric["monthly_platform_allocation"],
    )

    warehouse = str(data["warehouse"]).strip().lower()
    us_warehouse = warehouse in ("us", "usa", "united states", "us warehouse", "united states warehouse")
    delivery_days = numeric["delivery_days"]
    landed = quote["landed_supplier_cost"]
    power_adapter = str(data.get("product_type", "")).lower() in (
        "wall charger", "power adapter", "charging brick", "car charger", "power bank"
    )
    docs_confirmed = str(data.get("safety_documents_confirmed", "false")).lower() in ("true", "yes", "1")
    sample_passed = str(data.get("sample_passed", "false")).lower() in ("true", "yes", "1")
    stock_confirmed = str(data.get("us_stock_confirmed", "false")).lower() in ("true", "yes", "1")
    return_policy_confirmed = str(data.get("return_policy_confirmed", "false")).lower() in ("true", "yes", "1")

    checks = {
        "us_warehouse": us_warehouse,
        "us_stock_confirmed": stock_confirmed,
        "delivery_within_7_days": delivery_days <= 7,
        "landed_supplier_cost_at_most_8": landed <= 8,
        "selling_price_between_15_and_25": 15 <= numeric["selling_price"] <= 25,
        "net_profit_at_least_5": quote["net_profit"] >= 5,
        "net_margin_at_least_25_percent": quote["net_margin_percent"] >= 25,
        "sample_passed": sample_passed,
        "return_policy_confirmed": return_policy_confirmed,
    }
    if power_adapter:
        checks["safety_documents_confirmed"] = docs_confirmed

    commercial_pass = all(checks[k] for k in (
        "us_warehouse", "us_stock_confirmed", "delivery_within_7_days",
        "landed_supplier_cost_at_most_8", "selling_price_between_15_and_25",
        "net_profit_at_least_5", "net_margin_at_least_25_percent",
        "return_policy_confirmed",
    ))
    ready_to_publish = commercial_pass and sample_passed and (not power_adapter or docs_confirmed)
    return {
        "title": str(data["title"]).strip(),
        "supplier": str(data["supplier"]).strip(),
        "supplier_url": data["supplier_url"],
        "warehouse": str(data["warehouse"]).strip(),
        "delivery_days": delivery_days,
        "product_type": str(data.get("product_type", "accessory")),
        "power_adapter_safety_review_required": power_adapter,
        "checks": checks,
        "commercial_screen": "PASS — candidate merits further review" if commercial_pass else "HOLD — one or more screening checks failed",
        "publish_readiness": "READY FOR HUMAN REVIEW" if ready_to_publish else "NOT READY — sample, documentation, or supplier checks outstanding",
        "quote": quote,
        "purchase_approval_required": True,
        "automatic_ordering_enabled": False,
        "automatic_publishing_enabled": False,
    }


def format_discord(candidate):
    q = candidate["quote"]
    failed = [name for name, passed in candidate["checks"].items() if not passed]
    return {
        "content": (
            f"**Dropship product review: {candidate['title']}**\n"
            f"Supplier: {candidate['supplier']} | Warehouse: {candidate['warehouse']}\n"
            f"Estimated net: **${q['net_profit']:.2f}** ({q['net_margin_percent']:.1f}% margin)\n"
            f"Commercial screen: {candidate['commercial_screen']}\n"
            f"Publish status: {candidate['publish_readiness']}\n"
            f"Supplier quote: ${q['landed_supplier_cost']:.2f} landed | "
            f"Customer revenue: ${q['revenue']:.2f}\n"
            f"Checks needing attention: {', '.join(failed) if failed else 'none'}\n"
            f"Supplier listing: {candidate['supplier_url']}\n"
            "No order was placed and no product was published."
        )
    }


def main():
    parser = argparse.ArgumentParser(description="Screen one dropshipping supplier quote.")
    parser.add_argument("--input", required=True, help="JSON file containing a supplier quote")
    args = parser.parse_args()
    with open(args.input, encoding="utf-8") as handle:
        candidate = evaluate_candidate(json.load(handle))
    print(json.dumps(candidate, indent=2))
    webhook = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if webhook:
        response = requests.post(webhook, json=format_discord(candidate), timeout=20)
        response.raise_for_status()
        print("Discord notification delivered.")


if __name__ == "__main__":
    main()
