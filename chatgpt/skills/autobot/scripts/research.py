"""Local calculations. No network, credentials or order operations."""
import json
import math
import sys
from urllib.parse import quote_plus


def screen(model, price, inbound=None, outbound=7, resale=None):
    if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0
           for n in (price, inbound, outbound, resale) if n is not None) or not price:
        raise ValueError("Invalid USD amount")
    query = quote_plus(model[:120])
    result = dict(model=model, zip="34946", manual_approval=True, target=15, cap=30,
                  purchase_tax=round(price * .07, 2), inbound=inbound, outbound=outbound,
                  sold_search=f"https://www.ebay.com/sch/i.html?_nkw={query}&LH_Sold=1&LH_Complete=1",
                  mercari=f"https://www.mercari.com/search/?keyword={query}&status=sold_out",
                  guide=f"https://www.pricecharting.com/search-products?q={query}&type=prices")
    if inbound is None:
        return dict(result, status="Confirm shipping to 34946")
    result["over_cap"] = price + inbound > 30
    result["required_resale"] = math.ceil((price + result["purchase_tax"] + inbound +
                                           outbound + 1 + .40 + 15) / .864 * 100) / 100
    if resale is not None:
        result["scenario"] = calculate_profit(price, resale, inbound, outbound, 1,
                                              purchase_tax=result["purchase_tax"])
        maximum = min(30 - inbound, (resale*.864 - .40 - inbound - outbound - 1 - 15)/1.07)
        result["max_offer"] = max(0, math.floor(maximum*100)/100)
    return result


# The package builder inserts the project's calculation functions here.


if __name__ == "__main__":
    inputs = json.load(sys.stdin)
    operation = inputs.pop("mode", "screen")
    handlers = {"screen": screen, "dropship": calculate_quote, "bundle": evaluate_bundle}
    print(json.dumps(handlers[operation](**inputs), allow_nan=False))
