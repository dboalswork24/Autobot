import math, hashlib, json, logging, os, re, time, xml.etree.ElementTree as ET
from pathlib import Path
import requests

FEED_URL = os.getenv("AMAZON_DEALS_FEED", "https://slickdeals.net/rss.php")
DB_PATH = Path(os.getenv("AMAZON_SEEN_FILE", "amazon_seen.json"))
WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
KEYWORDS = ("controller", "calculator", "video game", "gaming", "tool", "socket", "ratchet",
            "lego", "electronics", "headphones", "speaker", "router", "ssd", "memory",
            "computer", "camera", "drill", "battery", "charger", "accessory", "monitor")
PRICE_RE = re.compile(r"\$\s*([0-9,]+(?:\.\d{1,2})?)")

# Conservative screening assumptions; these are not live marketplace quotes.
MIN_NET_PROFIT = float(os.getenv("MIN_NET_PROFIT", "15"))
SELLING_FEE_RATE = float(os.getenv("SELLING_FEE_RATE", "0.136"))
FIXED_FEE = float(os.getenv("FIXED_FEE", "0.40"))
PACKING_COST = float(os.getenv("PACKING_COST", "1.00"))
DEFAULT_OUTBOUND_SHIPPING = float(os.getenv("DEFAULT_OUTBOUND_SHIPPING", "7.00"))
MAX_BUY_PRICE = float(os.getenv("MAX_BUY_PRICE", "30.00"))

def required_sale_price(buy_price, min_profit=MIN_NET_PROFIT, fee_rate=SELLING_FEE_RATE, fixed_fee=FIXED_FEE, packing=PACKING_COST, shipping=DEFAULT_OUTBOUND_SHIPPING):
    """Sale price needed to reach the target after assumed fees and costs."""
    if buy_price is None or buy_price < 0 or not 0 <= fee_rate < 1:
        return None
    return math.ceil((buy_price + round(buy_price * .07, 2) + min_profit + fixed_fee + packing + shipping) * 100 / (1 - fee_rate)) / 100

def rank_candidates(deals):
    """Rank priced candidates by lowest required resale price; unknown prices go last."""
    return sorted(deals, key=lambda deal: (required_sale_price(deal.get("price")) is None, required_sale_price(deal.get("price")) or float("inf")))

def filter_candidates(deals, max_buy_price=MAX_BUY_PRICE):
    """Keep only candidates with a known feed price within the configured buy cap.

    The feed does not provide verified resale comps, so this is a conservative
    intake screen—not proof that the $15 target is achievable.
    """
    return [
        deal for deal in deals
        if deal.get("price") is not None
        and 0 <= deal["price"] <= max_buy_price
        and required_sale_price(deal["price"]) is not None
    ]


def load_seen():
    try: return set(json.loads(DB_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError): return set()

def save_seen(seen):
    DB_PATH.write_text(json.dumps(sorted(seen)[-5000:], indent=2), encoding="utf-8")

def item_text(item):
    return " ".join((node.text or "") for node in item.iter()).strip()

def item_url(item):
    for node in item.findall("link"):
        if node.text and node.text.strip(): return node.text.strip()
        href=node.attrib.get("href")
        if href: return href
    return ""

def parse_feed(xml_text):
    root=ET.fromstring(xml_text)
    out=[]
    for item in root.findall(".//item"):
        title=(item.findtext("title") or "").strip()
        desc=(item.findtext("description") or "").strip()
        link=item_url(item)
        combined=(title+" "+desc+" "+link).lower()
        # Restrict to deals that clearly mention Amazon or contain an Amazon product URL.
        has_amazon=("amazon" in combined or "amzn.to/" in combined or "amzn.com/" in combined)
        if not has_amazon: continue
        if not any(k in combined for k in KEYWORDS): continue
        price_match=PRICE_RE.search(title+" "+desc)
        price=float(price_match.group(1).replace(",","")) if price_match else None
        guid=(item.findtext("guid") or link or title).strip()
        deal_id=hashlib.sha256(guid.encode()).hexdigest()
        out.append({"id":deal_id,"title":title[:240] or "Amazon-linked deal","url":link,
                    "price":price,"published":(item.findtext("pubDate") or "").strip()})
    return out

def send_scan_status(total_candidates, new_candidates, webhook=WEBHOOK):
    """Send a Discord heartbeat when a scan finds no new deals."""
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    skipped = total_candidates - new_candidates
    message = (
        "Autobot Amazon scan completed: no new qualifying deals this run. "
        f"Feed entries: {total_candidates}; previously seen: {skipped}. "
        "The scanner is running normally and will check again in about 30 minutes."
    )
    response = requests.post(
        webhook,
        json={"content": message},
        headers={"User-Agent": "Autobot-Resale-Assistant/2.1"},
        timeout=20,
    )
    response.raise_for_status()
    logging.info("Discord scan-status notification delivered successfully")


def send_alerts(deals):
    if not deals: return
    deals = rank_candidates(deals)
    if not WEBHOOK: raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    for start in range(0,len(deals),10):
        embeds=[]
        for d in deals[start:start+10]:
            price=f"${d['price']:.2f}" if d["price"] is not None else "Check listing"
            required = required_sale_price(d["price"])
            screening = (f"**Minimum resale price needed to target ${MIN_NET_PROFIT:.0f} net:** ${required:.2f}"
                         if required is not None else
                         "**Minimum resale price needed:** unavailable until the current purchase price is checked")
            embeds.append({"title":d["title"],"url":d["url"] or None,"description":
                f"**PRICE VERIFICATION: UNVERIFIED ESTIMATE**\n**Feed price (unverified):** {price}\n{screening}\n"
                f"**Assumptions:** 7% purchase tax, {SELLING_FEE_RATE:.1%} selling fee + ${FIXED_FEE:.2f} fixed fee + "
                f"${PACKING_COST:.2f} packing + ${DEFAULT_OUTBOUND_SHIPPING:.2f} outbound shipping.\n"
                "**PRICE STATUS:** No completed-sale price check was performed for this candidate.\n"
                "**Important:** This is a break-even screening aid, NOT a verified profit estimate. "
                "Confirm the Amazon checkout price, item condition, restrictions, and recent sold comps before buying. "
                "Manual approval required; Autobot never purchases automatically."})
        r=requests.post(WEBHOOK,json={"content":f"Autobot Amazon candidates passed the known-price / ${MAX_BUY_PRICE:.0f} buy-cap screen — manual review required; no purchases are made.\n" "The feed does not include verified resale comps; confirm sold prices before buying.","embeds":embeds},
                        headers={"User-Agent":"Autobot-Resale-Assistant/2.0"},timeout=20)
        r.raise_for_status()
        logging.info("Discord deal alert batch delivered successfully (%d deals)", len(embeds))

def main():
    seen=load_seen()
    r=requests.get(FEED_URL,headers={"User-Agent":"Autobot-Resale-Assistant/2.0"},timeout=25)
    r.raise_for_status()
    feed_candidates=parse_feed(r.text)
    candidates=rank_candidates(filter_candidates(feed_candidates))
    fresh=[d for d in candidates if d["id"] not in seen]
    logging.info(
        "Amazon-linked feed entries: %d; passed price screen: %d; new candidates: %d",
        len(feed_candidates), len(candidates), len(fresh)
    )
    if fresh:
        send_alerts(fresh)
    else:
        send_scan_status(len(feed_candidates), len(fresh))
    # Mark only deals that passed the screen; a previously unpriced or
    # over-budget deal can alert later if the feed supplies a usable price.
    seen.update(d["id"] for d in fresh)
    save_seen(seen)

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s [%(levelname)s] %(message)s")
    main()
