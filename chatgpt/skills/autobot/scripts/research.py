"""Local calculations. No network, credentials or order operations."""
import json
import math
import sys
from urllib.parse import quote_plus


def portfolio(items):
    """Summarize user-maintained inventory locally. Match possible duplicates by GTIN."""
    seen = {}
    duplicates = []
    ids = set()
    realized = invested = 0
    for row in items:
        key = row["id"]
        if not key or key in ids:
            raise ValueError("Supply a distinct ID for each inventory unit")
        ids.add(key)
        gtin = str(row.get("gtin") or "").replace("-", "").strip()
        if gtin.isdigit() and len(gtin) in (8, 12, 13, 14):
            code = gtin.zfill(14)
            if code in seen:
                duplicates.append([seen[code], key])
            else:
                seen[code] = key
        cost = row["total_cost"]
        proceeds = row.get("proceeds")
        for value in [cost] + ([] if proceeds is None else [proceeds]):
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("Invalid ledger amount")
        if proceeds is None:
            invested += cost
        else:
            realized += proceeds - cost
    return {"units":len(ids), "unsold_cost":round(invested,2), "realized_profit":round(realized,2),
            "potential_duplicates":duplicates}


def demand(sold, available, days):
    """Both inputs must refer to the same measured cohort over one period."""
    if (any(type(v) is not int for v in (sold, available, days))
            or days < 1 or available < 1 or not 0 <= sold <= available):
        raise ValueError("Supply matched sales and total units available for the same period")
    return {"period_days":days, "sell_through_percent":round(100 * sold/available, 2)}


def screen(model, price, inbound=None, outbound=7, resale=None, return_rate=0, loss_per_return=0):
    if not 0 <= return_rate <= 1:
        raise ValueError("Invalid return probability")
    reserve = round(return_rate * loss_per_return, 2)
    if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0
           for n in (price, inbound, outbound, resale, return_rate, loss_per_return) if n is not None) or not price:
        raise ValueError("Invalid USD amount")
    query = quote_plus(model[:120])
    result = dict(model=model, zip="34946", manual_approval=True, target=15, cap=30,
                  return_reserve=reserve, purchase_tax=round(price * .07, 2), inbound=inbound, outbound=outbound,
                  sold_search=f"https://www.ebay.com/sch/i.html?_nkw={query}&LH_Sold=1&LH_Complete=1",
                  mercari=f"https://www.mercari.com/search/?keyword={query}&status=sold_out",
                  guide=f"https://www.pricecharting.com/search-products?q={query}&type=prices")
    if inbound is None:
        return dict(result, status="Confirm shipping to 34946")
    result["over_cap"] = price + inbound > 30
    result["required_resale"] = math.ceil((price + result["purchase_tax"] + inbound +
                                           outbound + 1 + .40 + 15 + reserve) / .864 * 100) / 100
    if resale is not None:
        result["scenario"] = calculate_profit(price, resale, inbound, outbound, 1,
                                              purchase_tax=result["purchase_tax"])
        result["net_after_reserve"] = round(result["scenario"]["net_profit"] - reserve, 2)
        maximum = min(30 - inbound, (resale*.864 - .40 - inbound - outbound - 1 - 15 - reserve)/1.07)
        result["max_offer"] = max(0, math.floor(maximum*100)/100)
    return result


# The package builder inserts the project's calculation functions here.


if __name__ == "__main__":
    inputs = json.load(sys.stdin)
    operation = inputs.pop("mode", "screen")
    handlers = {"portfolio": portfolio, "demand": demand, "screen": screen, "dropship": calculate_quote, "bundle": evaluate_bundle}
    print(json.dumps(handlers[operation](**inputs), allow_nan=False))
