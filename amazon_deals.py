import hashlib, json, logging, os, re, time, xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse
import requests

FEED_URL = os.getenv("AMAZON_DEALS_FEED", "https://slickdeals.net/rss.php")
DB_PATH = Path(os.getenv("AMAZON_SEEN_FILE", "amazon_seen.json"))
WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
KEYWORDS = ("controller", "calculator", "video game", "gaming", "tool", "socket", "ratchet",
            "lego", "electronics", "headphones", "speaker", "router", "ssd", "memory",
            "computer", "camera", "drill", "battery", "charger", "accessory", "monitor")
PRICE_RE = re.compile(r"\$\s*([0-9,]+(?:\.\d{1,2})?)")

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

def send_alerts(deals):
    if not deals: return
    if not WEBHOOK: raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    for start in range(0,len(deals),10):
        embeds=[]
        for d in deals[start:start+10]:
            price=f"${d['price']:.2f}" if d["price"] is not None else "Check listing"
            embeds.append({"title":d["title"],"url":d["url"] or None,"description":
                f"**Deal-feed price:** {price}\n**Status:** Candidate only — resale value and the $15 net-profit target are NOT verified. Check current Amazon price, condition, restrictions, and recent sold comps before buying."})
        r=requests.post(WEBHOOK,json={"content":"Autobot Amazon deal-feed discoveries — manual review required; no purchases are made.","embeds":embeds},
                        headers={"User-Agent":"Autobot-Resale-Assistant/2.0"},timeout=20)
        r.raise_for_status()

def main():
    seen=load_seen()
    r=requests.get(FEED_URL,headers={"User-Agent":"Autobot-Resale-Assistant/2.0"},timeout=25)
    r.raise_for_status()
    candidates=parse_feed(r.text)
    fresh=[d for d in candidates if d["id"] not in seen]
    logging.info("Amazon-linked feed entries: %d; new candidates: %d",len(candidates),len(fresh))
    send_alerts(fresh)
    seen.update(d["id"] for d in fresh)
    save_seen(seen)

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s [%(levelname)s] %(message)s")
    main()
