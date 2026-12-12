import argparse, hashlib, logging, math, os, sqlite3
from datetime import datetime, timezone
from urllib.parse import urlparse
import base64
import requests, yaml
import sold_comps

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("autobot")
EXCLUDE = ("for parts", "parts only", "broken", "not working", "read description", "box only", "empty box", "replica", "cracked", "as-is", "untested")

def load_config(path):
    with open(path, encoding="utf-8") as f: cfg = yaml.safe_load(f) or {}
    for key in ("targets", "buy_in_min", "buy_in_max", "min_net_profit"):
        if key not in cfg: raise ValueError(f"Missing config setting: {key}")
    if not isinstance(cfg["targets"], list) or not cfg["targets"]: raise ValueError("At least one target is required")
    for t in cfg["targets"]:
        if any(k not in t for k in ("name", "query", "resale", "ship_out")): raise ValueError("Each target needs name, query, resale, ship_out")
    return cfg

def init_db(path):
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS seen (item_id TEXT PRIMARY KEY, first_seen TEXT NOT NULL)")
        c.execute("""CREATE TABLE IF NOT EXISTS deals (deal_id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL,
          purchase_cost REAL NOT NULL, resale_price REAL NOT NULL, estimated_profit REAL NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL)""")

def is_seen(item_id, path):
    with sqlite3.connect(path) as c: return c.execute("SELECT 1 FROM seen WHERE item_id=?", (item_id,)).fetchone() is not None

def mark_seen(ids, path):
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(path) as c: c.executemany("INSERT OR IGNORE INTO seen VALUES (?,?)", [(i,now) for i in ids])

def calculate_profit(purchase_price, resale_price, inbound_shipping=0, outbound_shipping=0, packing_cost=0, fee_rate=.136, fixed_fee=.40, purchase_tax=0):
    vals=(purchase_price,resale_price,inbound_shipping,outbound_shipping,packing_cost,fee_rate,fixed_fee,purchase_tax)
    if any(not math.isfinite(x) or x<0 for x in vals) or fee_rate>1: raise ValueError("Costs and fee rate must be finite and non-negative; fee rate cannot exceed 1")
    landed=purchase_price+inbound_shipping
    acquisition=landed+purchase_tax
    fee=resale_price*fee_rate+fixed_fee
    total=acquisition+outbound_shipping+packing_cost+fee
    net=round(resale_price-total,2)
    return {"purchase_price":round(purchase_price,2),"inbound_shipping":round(inbound_shipping,2),"landed_cost":round(landed,2),
      "purchase_tax":round(purchase_tax,2),"acquisition_cost":round(acquisition,2),
      "resale_price":round(resale_price,2),"marketplace_fee":round(fee,2),"outbound_shipping":round(outbound_shipping,2),
      "packing_cost":round(packing_cost,2),"total_cost":round(total,2),"net_profit":net,"roi":round(net/acquisition*100,1) if acquisition else 0}

def estimate_candidate(item, target, cfg):
    iid=str(item.get("itemId","")).strip(); title=(item.get("title") or "").strip()
    if not iid or not title or any(w in title.lower() for w in EXCLUDE): return None
    try:
        price=item.get("price") or {}; ships=item.get("shippingOptions") or []
        if price.get("currency","USD")!="USD" or not ships or "value" not in (ships[0].get("shippingCost") or {}): return None
        buy=float(price["value"]); inbound=float(ships[0]["shippingCost"]["value"])
    except (TypeError,ValueError,KeyError): return None
    landed=buy+inbound
    if buy<=0 or not float(cfg["buy_in_min"])<=landed<=float(cfg["buy_in_max"]): return None
    p=calculate_profit(buy,float(target["resale"]),inbound,float(target["ship_out"]),float(cfg.get("packing_cost",1)),float(cfg.get("selling_fee_rate",.136)),float(cfg.get("fixed_fee",.40)),purchase_tax=buy*float(cfg.get("purchase_tax_rate",0)))
    if p["net_profit"]<float(cfg["min_net_profit"]): return None
    return {"item_id":iid,"source":"eBay","target":target["name"],"title":title,"url":item.get("itemWebUrl",""),**p}

def is_https_url(url):
    try:
        u=urlparse(url); return u.scheme=="https" and bool(u.netloc)
    except ValueError: return False

def manual_deal(args,cfg):
    if not args.title.strip(): raise ValueError("A product title is required")
    if not is_https_url(args.url): raise ValueError("Listing URL must be a valid HTTPS link")
    p=calculate_profit(args.purchase_price,args.resale_price,args.inbound_shipping,args.outbound_shipping,args.packing_cost,args.fee_rate,args.fixed_fee,getattr(args,"purchase_tax",0))
    return {"source":args.source,"title":args.title.strip(),"url":args.url,"price_verification":"UNVERIFIED ESTIMATE — user-entered resale price; no sold-comps check",**p,
      "verdict":"MEETS PROFIT TARGET" if p["net_profit"]>=float(cfg["min_net_profit"]) else "BELOW PROFIT TARGET"}

def seen_deal(deal_id,path):
    init_db(path)
    with sqlite3.connect(path) as c: return c.execute("SELECT 1 FROM deals WHERE deal_id=?", (deal_id,)).fetchone() is not None

def record_deal(deal_id,d,path):
    init_db(path)
    with sqlite3.connect(path) as c:
        cur=c.execute("INSERT OR IGNORE INTO deals VALUES (?,?,?,?,?,?,?,?)",(deal_id,d["source"],d["title"],d["purchase_price"],d["resale_price"],d["net_profit"],"alerted",datetime.now(timezone.utc).isoformat()))
        return cur.rowcount==1

def score_deal(deal, min_profit=15):
    """Transparent 0-100 screening score; not a prediction of sale probability."""
    profit=max(0.0,float(deal.get("net_profit",0)))
    roi=max(0.0,float(deal.get("roi",0)))
    sales=max(0,int(deal.get("sold_comp_count",0) or 0))
    score=min(40,profit/max(float(min_profit),1)*20)
    score+=min(30,roi/100*30)
    score+=min(20,sales/20*20)
    if str(deal.get("price_verification","")).startswith("VERIFIED SOLD COMPS"):
        score+=10
    verified = str(deal.get("price_verification","")).startswith("VERIFIED SOLD COMPS")
    score=int(round(min(100,score)))
    # Profit projections without clean sold evidence are leads, not verified deals.
    if not verified:
        score=min(score,54)
        label="Unverified"
    else:
        label="Strong" if score>=75 else "Good" if score>=55 else "Review"
    return {**deal,"quality_score":score,"quality_label":label}

def rank_deals(deals, min_profit=15):
    return sorted((score_deal(d,min_profit) for d in deals),
                  key=lambda d:(-d["quality_score"],-d.get("net_profit",0)))

def send_discord(url,deals):
    if not url: raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    deals=rank_deals(deals)
    headers={"User-Agent":"Autobot-Resale-Assistant/2.0 (GitHub Actions)"}
    # Discord allows 10 embeds per message; batching does not impose a daily alert cap.
    for i in range(0,len(deals),10):
        batch=deals[i:i+10]; embeds=[]
        for d in batch:
            embeds.append({"title":f"[{d['source']}] {d['title'][:180]}","url":d.get("url") or None,
              "color":3066993 if d["net_profit"]>=10 else 15105570,"fields":[
              {"name":"PRICE VERIFICATION","value":d.get("price_verification","UNVERIFIED ESTIMATE"),"inline":false},
              {"name":"Buy + inbound","value":f"${d['landed_cost']:.2f}","inline":True},
              {"name":"Purchase tax","value":f"${d.get('purchase_tax',0):.2f}","inline":True},
              {"name":"Expected resale","value":f"${d['resale_price']:.2f}","inline":True},
              {"name":"Estimated net","value":f"${d['net_profit']:.2f} ({d['roi']:.1f}% ROI)","inline":True},
              {"name":"Marketplace fee","value":f"${d['marketplace_fee']:.2f}","inline":True},
              {"name":"Shipping + packing","value":f"${d['outbound_shipping']+d['packing_cost']:.2f}","inline":True},
              {"name":"DEAL QUALITY","value":f"{d.get('quality_label','Needs review')} — {d.get('quality_score',0)}/100","inline":False}]})
            if d.get("sold_comp_count") is not None:
                embeds[-1]["fields"].extend([
                    {"name":"Clean sold matches","value":f"{d['sold_comp_count']} / {d.get('sold_comp_days',90)} days","inline":True},
                    {"name":"Provider result count","value":str(d.get('sold_comp_provider_count',d['sold_comp_count'])),"inline":True},
                    {"name":"Conservative resale (25th percentile)","value":f"${d['sold_comp_p25']:.2f}","inline":True},
                    {"name":"Sold median","value":f"${d['sold_comp_median']:.2f}","inline":True},
                    {"name":"Data source","value":"[SoldComps.io](https://www.soldcomps.io)","inline":False},
                ])
        r=requests.post(url,json={"content":f"Autobot found {len(batch)} potential resale deal(s). Verify sold comps, condition, fees and availability before buying.","embeds":embeds},headers=headers,timeout=20)
        r.raise_for_status()

def send_ebay_scan_status(webhook, scanned, queued, processed, alerts, daily_limit):
    """Send a Discord heartbeat when an eBay scan has no qualifying deal alerts."""
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    message=(
        "Autobot eBay scan completed: no new qualifying deals this run. "
        f"Listings scanned: {scanned}; sold-comparable lookups used: {daily_limit}; "
        f"queued candidates waiting: {queued}; candidates processed: {processed}. "
        "No purchases were made. The scanner will check again on its next scheduled run."
    )
    response=requests.post(webhook,json={"content":message},
        headers={"User-Agent":"Autobot-Resale-Assistant/2.1"},timeout=20)
    response.raise_for_status()
    log.info("Discord eBay scan-status notification delivered successfully")

def run_manual(a,cfg,db):
    d=manual_deal(a,cfg); key=hashlib.sha256((d["source"]+"|"+d["url"].strip().lower()).encode()).hexdigest()
    if seen_deal(key,db): log.info("Duplicate listing suppressed"); return 0
    d["title"]=f"{d['verdict']}: {d['title']}"
    send_discord(os.getenv("DISCORD_WEBHOOK_URL","").strip(),[d])
    record_deal(key,d,db) # Only record after Discord confirms delivery.
    log.info("Alert sent: estimated net $%.2f, ROI %.1f%%",d["net_profit"],d["roi"])
    return 0

def ebay_token(cid,secret):
    auth=base64.b64encode(f"{cid}:{secret}".encode()).decode()
    r=requests.post("https://api.ebay.com/identity/v1/oauth2/token",headers={"Content-Type":"application/x-www-form-urlencoded","Authorization":f"Basic {auth}"},data={"grant_type":"client_credentials","scope":"https://api.ebay.com/oauth/api_scope"},timeout=25)
    r.raise_for_status(); token=r.json().get("access_token")
    if not token: raise RuntimeError("eBay OAuth returned no access token")
    return token

def ebay_search(token,query,cfg):
    r=requests.get("https://api.ebay.com/buy/browse/v1/item_summary/search",headers={"Authorization":f"Bearer {token}","X-EBAY-C-MARKETPLACE-ID":cfg.get("marketplace_id","EBAY_US")},
      params={"q":query,"filter":f"buyingOptions:{{FIXED_PRICE}},price:[{cfg['buy_in_min']}..{cfg['buy_in_max']}],priceCurrency:USD,itemLocationCountry:US","sort":"newlyListed","limit":min(int(cfg.get("results_per_target",50)),200)},timeout=25)
    r.raise_for_status(); return r.json().get("itemSummaries",[])

def sold_comp_candidate(item, target, cfg):
    iid=str(item.get("itemId","")).strip(); title=(item.get("title") or "").strip()
    if not iid or not title or any(w in title.lower() for w in EXCLUDE): return None
    try:
        price=item.get("price") or {}; ships=item.get("shippingOptions") or []
        if price.get("currency","USD")!="USD" or not ships or "value" not in (ships[0].get("shippingCost") or {}): return None
        buy=float(price["value"]); inbound=float(ships[0]["shippingCost"]["value"])
    except (TypeError,ValueError,KeyError): return None
    landed=buy+inbound
    if buy<=0 or not float(cfg["buy_in_min"])<=landed<=float(cfg["buy_in_max"]): return None
    return {"item_id":iid,"title":title,"url":item.get("itemWebUrl",""),
      "target":target["name"],"purchase_price":buy,"inbound_shipping":inbound,
      "outbound_shipping":float(target["ship_out"]),
      "packing_cost":float(cfg.get("packing_cost",1)),
      "purchase_tax":buy*float(cfg.get("purchase_tax_rate",0)),
      "fee_rate":float(cfg.get("selling_fee_rate",.136)),
      "fixed_fee":float(cfg.get("fixed_fee",.40))}


def run_ebay(cfg,db):
    cid=os.getenv("EBAY_CLIENT_ID","").strip(); secret=os.getenv("EBAY_CLIENT_SECRET","").strip()
    if not cid or not secret:
        log.warning("eBay scan skipped: API credentials not configured. Local deal intake remains available."); return 0
    init_db(db); token=ebay_token(cid,secret); found=[]; checked=set(); scanned_count=0
    comps_key=os.getenv("SOLDCOMPS_API_KEY","").strip()
    if not comps_key:
        log.warning("SOLDCOMPS_API_KEY is not configured; using legacy resale assumptions. Add the GitHub secret to enable sold-price checks.")
        for t in cfg["targets"]:
            items=ebay_search(token,t["query"],cfg); scanned_count+=len(items); log.info("Scanned %s: %d listings",t["name"],len(items))
            for item in items:
                iid=str(item.get("itemId","")).strip()
                if not iid or iid in checked or is_seen(iid,db): continue
                checked.add(iid); d=estimate_candidate(item,t,cfg)
                if d:
                    d["price_verification"]="UNVERIFIED ESTIMATE — legacy resale assumption; no sold-comps check"
                    found.append(d)
        if found:
            send_discord(os.getenv("DISCORD_WEBHOOK_URL","").strip(),found)
            mark_seen([d["item_id"] for d in found],db)
        else:
            send_ebay_scan_status(os.getenv("DISCORD_WEBHOOK_URL","").strip(),scanned_count,0,0,0,0)
        log.info("eBay scan complete; sent %d legacy-estimate alerts; no daily cap",len(found)); return 0

    sold_comps.init_storage(db)
    queued_ids={item_id for item_id,_ in sold_comps.queued_items(db)}
    for t in cfg["targets"]:
        items=ebay_search(token,t["query"],cfg); scanned_count+=len(items); log.info("Scanned %s: %d listings",t["name"],len(items))
        for item in items:
            iid=str(item.get("itemId","")).strip()
            if not iid or iid in checked or is_seen(iid,db) or iid in queued_ids: continue
            checked.add(iid); candidate=sold_comp_candidate(item,t,cfg)
            if candidate:
                sold_comps.enqueue(iid,candidate,db); queued_ids.add(iid)

    sold_cfg=cfg.get("sold_comps",{}) or {}
    max_daily=int(sold_cfg.get("max_lookups_per_day",2))
    min_sales=int(sold_cfg.get("minimum_sales",5))
    limit=int(sold_cfg.get("results_limit",10))
    days=int(sold_cfg.get("lookback_days",90))
    cache_days=int(sold_cfg.get("cache_days",30))
    processed=0; alerted=0
    for iid,candidate in sold_comps.queued_items(db):
        try:
            comps=sold_comps.lookup_sold_comps(
                candidate["title"],comps_key,db,limit=limit,days=days,
                max_daily_lookups=max_daily,cache_days=cache_days,minimum_sales=min_sales,
            )
        except sold_comps.DailyLookupLimit as exc:
            log.info("%s; %d candidates remain queued for later scans",exc,len(sold_comps.queued_items(db)))
            break
        except requests.RequestException as exc:
            log.warning("Sold-comps request failed for %s; keeping it queued: %s",candidate["title"],exc)
            break
        except (ValueError,KeyError,TypeError) as exc:
            log.warning("Sold-comps data could not be used for %s; keeping it queued: %s",candidate["title"],exc)
            break
        if not comps:
            sold_comps.complete(iid,db); mark_seen([iid],db); processed+=1; continue
        count=int(comps.get("validated_count",0)); stats=comps.get("stats") or {}
        if count<min_sales:
            log.info("Skipping %s: only %d matching sold comps (need %d)",candidate["title"],count,min_sales)
            sold_comps.complete(iid,db); mark_seen([iid],db); processed+=1; continue
        conservative=float(stats.get("p25") or stats.get("median") or 0)
        median=float(stats.get("median") or 0)
        if conservative<=0 or median<=0:
            log.warning("Skipping %s: sold comps returned no usable price",candidate["title"])
            sold_comps.complete(iid,db); mark_seen([iid],db); processed+=1; continue
        p=calculate_profit(candidate["purchase_price"],conservative,
            candidate["inbound_shipping"],candidate["outbound_shipping"],
            candidate["packing_cost"],candidate["fee_rate"],candidate["fixed_fee"],purchase_tax=candidate["purchase_tax"])
        if p["net_profit"]>=float(cfg["min_net_profit"]):
            deal={"item_id":iid,"source":"eBay","title":candidate["title"],"url":candidate["url"],**p,
              "price_verification":"VERIFIED SOLD COMPS — clean item-level matches from SoldComps.io; independently review before purchase","sold_comp_count":count,"sold_comp_provider_count":int(comps.get("provider_count",comps.get("count",0))),"sold_comp_days":int(comps.get("window_days",days)),
              "sold_comp_p25":conservative,"sold_comp_median":median}
            found.append(deal)
            alerted+=1
            processed+=1
            continue
            log.info("Sold-comp-qualified alert sent: %s; %d sales; conservative resale $%.2f; estimated net $%.2f",
                candidate["title"],count,conservative,p["net_profit"])
        else:
            log.info("Rejected %s: conservative sold-comp estimate gives $%.2f net (target $%.2f)",
                candidate["title"],p["net_profit"],float(cfg["min_net_profit"]))
        sold_comps.complete(iid,db); mark_seen([iid],db); processed+=1
    if found:
        send_discord(os.getenv("DISCORD_WEBHOOK_URL","").strip(),found)
        completed_ids=[d["item_id"] for d in found]
        for item_id in completed_ids:
            sold_comps.complete(item_id,db)
        mark_seen(completed_ids,db)
    else:
        remaining=len(sold_comps.queued_items(db))
        send_ebay_scan_status(os.getenv("DISCORD_WEBHOOK_URL","").strip(),
            scanned_count,remaining,processed,
            sold_comps.daily_usage(db),max_daily)
    log.info("eBay sold-comps scan complete; processed %d queued candidates, sent %d qualified alerts; max %d new sold lookups/day",
        processed,alerted,max_daily)
    return 0

def main():
    p=argparse.ArgumentParser(description="Autobot multi-source resale deal assistant")
    p.add_argument("--config",default="config.yaml"); p.add_argument("--db",default=os.getenv("DB_PATH","seen_listings.db"))
    p.add_argument("--manual-deal",action="store_true"); p.add_argument("--source",choices=("Amazon","Facebook Marketplace","Local pickup","Other"),default="Other")
    p.add_argument("--title",default=""); p.add_argument("--url",default="")
    for arg,default in (("purchase-price",0),("resale-price",0),("inbound-shipping",0),("outbound-shipping",0),("packing-cost",1),("fee-rate",.136),("fixed-fee",.40),("purchase-tax",0)):
        p.add_argument("--"+arg,type=float,default=default)
    a=p.parse_args()
    # Map CLI names to Python attributes.
    a.purchase_price=a.purchase_price; a.resale_price=a.resale_price
    cfg=load_config(a.config)
    raise SystemExit(run_manual(a,cfg,a.db) if a.manual_deal else run_ebay(cfg,a.db))

if __name__=="__main__": main()
