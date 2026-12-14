"""Supplemental evidence for manual research. Never used to score a deal."""
import re
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

from sold_comps import console_match, normalize_query, ps1_console, recent_sale

PS1_URL = "https://www.pricecharting.com/game/playstation/playstation-system"


def research_links(title, condition):
    query = quote_plus(normalize_query(title)[:100])
    condition_id = 3000 if condition == "used" else 1000
    return (
        f"[eBay sold search](https://www.ebay.com/sch/i.html?_nkw={query}"
        f"&LH_Sold=1&LH_Complete=1&LH_ItemCondition={condition_id}) • "
        f"[Mercari sold search](https://www.mercari.com/search/?keyword={query}&status=sold_out)\n"
        f"[PriceCharting guide](https://www.pricecharting.com/search-products?q={query}&type=prices)"
    )


def parse_ps1_sales(html, days):
    """Read only loose, completed eBay sales, excluding guides and live offers."""
    page = BeautifulSoup(html, "html.parser")
    rows = {}
    for row in page.select("div.completed-auctions-used tr[id^=ebay-]"):
        link = row.select_one("a.js-ebay-completed-sale[href]")
        date = row.select_one("td.date")
        price = row.select_one("td.numeric:not(.listed-price) span.js-price")
        if not (link and date and price):
            continue
        item_id = row["id"][5:]
        url = f"https://www.ebay.com/itm/{item_id}"
        if not item_id.isdigit() or link["href"].split("?")[0] != url:
            continue
        sold_at = date.get_text(strip=True)
        title = link.get_text(" ", strip=True)
        amount = price.get_text(strip=True)
        if not recent_sale(sold_at, days) or not console_match(title):
            continue
        if not re.fullmatch(r"\$[0-9]{1,5}\.[0-9]{2}", amount) or float(amount[1:]) <= 0:
            continue
        rows[url] = {"url": url, "sold_at": sold_at, "title": title, "_validated_price": float(amount[1:])}
    return list(rows.values())


def ps1_cross_check(title, condition, days, session=requests):
    if condition != "used" or not ps1_console(title) or re.search(r"\bSCPH|\d{3,}", title, re.I):
        return None
    try:
        response = session.get(PS1_URL, timeout=8)
        response.raise_for_status()
        return parse_ps1_sales(response.text, days)
    except requests.RequestException:
        return []


def sale_links(rows, limit=4):
    return "\n".join(
        f"[{sale['sold_at']} · $" + f"{sale['_validated_price']:.2f}]({sale['url']})"
        for sale in rows[:limit]
    )
