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


def parse_ps1_sales(html, days, matches=console_match):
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
        if not recent_sale(sold_at, days) or not matches(title):
            continue
        if not re.fullmatch(r"\$[0-9]{1,5}\.[0-9]{2}", amount) or float(amount[1:]) <= 0:
            continue
        rows[url] = {"url": url, "sold_at": sold_at, "title": title, "_validated_price": float(amount[1:])}
    return list(rows.values())


OTHER_CONSOLES = {
    r"(?:ps\s*2|playstation\s*2)": "playstation-2/playstation-2-system",
    r"(?:n64|nintendo\s*64)": "nintendo-64/nintendo-64-system",
}


def history_source(title):
    if re.search(r"\bSCPH|\d{3,}", title, re.I):
        return None
    if ps1_console(title):
        return PS1_URL, console_match
    for pattern, path in OTHER_CONSOLES.items():
        def matches(value, family=pattern):
            return (re.search(rf"\b{family}\b", value, re.I)
                    and re.search(r"\b(console|system)\b", value, re.I)
                    and not re.search(r"\b(for|parts|broken|mini|slim|lot|bundle|untested|replacement|shell|box|case|repair)\b", value, re.I))
        if matches(title):
            return "https://www.pricecharting.com/game/" + path, matches
    return None


def ps1_cross_check(title, condition, days, session=requests):
    source = history_source(title)
    if condition != "used" or not source:
        return None
    url, matches = source
    try:
        response = session.get(url, timeout=8)
        response.raise_for_status()
        return parse_ps1_sales(response.text, days, matches)
    except requests.RequestException:
        return []


def sale_links(rows, limit=4):
    return "\n".join(
        f"[{sale['sold_at']} · $" + f"{sale['_validated_price']:.2f}]({sale['url']})"
        for sale in rows[:limit]
    )
