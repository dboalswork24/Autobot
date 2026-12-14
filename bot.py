import argparse, hashlib, logging, math, os, sqlite3
from datetime import datetime, timezone
from urllib.parse import urlparse
import base64
import requests, yaml
import sold_comps
import price_research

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
    if item.get("itemEndDate"):
        try:
            if datetime.fromisoformat(item["itemEndDate"].replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                return None
        except (ValueError, TypeError, AttributeError):
            return None
    try:
        price=item.get("price") or {}; ships=item.get("shippingOptions") or []
        if price.get("currency","USD")!="USD" or not ships or "value" not in (ships[0].get("shippingCost") or {}): return None
        if ships[0]["shippingCost"].get("currency","USD") != "USD": return None
        buy=float(price["value"]); inbound=float(ships[0]["shippingCost"]["value"])
    except (TypeError,ValueError,KeyError): return None
    landed=buy+inbound
    if buy<=0 or not float(cfg["buy_in_min"])<=landed<=float(cfg["buy_in_max"]): return None
    p=calculate_profit(buy,float(target["resale"]),inbound,float(target["ship_out"]),float(cfg.get("packing_cost",1)),float(cfg.get("selling_fee_rate",.136)),float(cfg.get("fixed_fee",.40)),purchase_tax=round(buy*float(cfg.get("purchase_tax_rate",0)), 2))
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
    # Leave room for sale links within the combined 6000-character message limit.
    for i in range(0,len(deals),4):
        batch=deals[i:i+4]; embeds=[]
        for d in batch:
            embeds.append({"title":f"[{d['source']}] {d['title'][:180]}","url":d.get("url") or None,
              "color":3066993 if d["net_profit"]>=10 else 15105570,"fields":[
              {"name":"PRICE VERIFICATION","value":d.get("price_verification","UNVERIFIED ESTIMATE"),"inline":False},
              {"name":"Buy + inbound","value":f"${d['landed_cost']:.2f}","inline":True},
              {"name":"Purchase tax","value":f"${d.get('purchase_tax',0):.2f}","inline":True},
              {"name":"Expected resale","value":f"${d['resale_price']:.2f}","inline":True},
              {"name":"Estimated net","value":f"${d['net_profit']:.2f} ({d['roi']:.1f}% ROI)","inline":True},
              {"name":"Marketplace fee","value":f"${d['marketplace_fee']:.2f}","inline":True},
              {"name":"Shipping + packing","value":f"${d['outbound_shipping']+d['packing_cost']:.2f}","inline":True},
              {"name":"DEAL QUALITY","value":f"{d.get('quality_label','Needs review')} — {d.get('quality_score',0)}/100","inline":False}]})
            if "max_offer" in d:
                embeds[-1]["fields"].append({"name":"Maximum offer before inbound shipping",
                                              "value":f"$"+format(d["max_offer"], ".2f"),"inline":True})
            if d.get("sold_comp_count") is not None:
                embeds[-1]["fields"].extend([
                    {"name":"Clean sold matches","value":f"{d['sold_comp_count']} / {d.get('sold_comp_days',90)} days","inline":True},
                    {"name":"Provider result count","value":str(d.get('sold_comp_provider_count',d['sold_comp_count'])),"inline":True},
                    {"name":"Conservative resale (25th percentile)","value":f"${d['sold_comp_p25']:.2f}","inline":True},
                    {"name":"Sold median","value":f"${d['sold_comp_median']:.2f}","inline":True},
                    {"name":"Data source","value":"[SoldComps.io](https://www.soldcomps.io)\n"+price_research.sale_links(d.get("sold_items", []), 2),"inline":False},
                ])
        r=requests.post(url,json={"content":f"Autobot found {len(batch)} potential resale deal(s). Verify sold comps, condition, fees and availability before buying.","embeds":embeds},headers=headers,timeout=20)
        r.raise_for_status()

def send_ebay_scan_status(webhook, scanned, queued, processed, usage, daily_limit, details=""):
    """Send a Discord heartbeat when an eBay scan has no qualifying deal alerts."""
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    message=(
        "Autobot eBay scan completed: no new qualifying deals this run. "
        f"Listings scanned: {scanned}; daily sold lookups used: {usage}/{daily_limit}; "
        f"queued candidates waiting: {queued}; candidates processed: {processed}. "
        f"{details} No purchases were made. The scanner will check again on its next scheduled run."
    )
    response=requests.post(webhook,json={"content":message, "allowed_mentions":{"parse":[]}},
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


def ebay_active_comps(token, query, limit=10):
    """Fetch current eBay asking prices; these are not completed-sale evidence."""
    response=requests.get(
        "https://api.ebay.com/buy/browse/v1/item_summary/search",
        headers={"Authorization":f"Bearer {token}",
                 "X-EBAY-C-MARKETPLACE-ID":"EBAY_US"},
        params={"q":query,
                "filter":"buyingOptions:{FIXED_PRICE},priceCurrency:USD,itemLocationCountry:US",
                "sort":"price","limit":min(max(int(limit),1),50)},
        timeout=25,
    )
    response.raise_for_status()
    payload=response.json()
    rows=[]
    for item in payload.get("itemSummaries",[]):
        price=item.get("price") or {}
        if price.get("currency","USD")!="USD":
            continue
        try:
            amount=float(price.get("value"))
            if amount<=0 or not math.isfinite(amount):
                continue
        except (TypeError,ValueError):
            continue
        shipping=None
        options=item.get("shippingOptions") or []
        if options:
            cost=(options[0].get("shippingCost") or {}).get("value")
            try:
                shipping=float(cost) if cost is not None else None
            except (TypeError,ValueError):
                shipping=None
        rows.append({"title":item.get("title","")[:160],"price":amount,
                     "shipping":shipping,"url":item.get("itemWebUrl","")})
    return {"count":int(payload.get("total",len(rows)) or 0),"items":rows}


def analyze_manual_product(args,cfg,db,sold_lookup=None,active_lookup=None):
    """Research a user-submitted product using sold evidence and optional active asks."""
    title=(getattr(args,"title","") or "").strip()
    url=(getattr(args,"url","") or "").strip()
    if not title:
        raise ValueError("A product title or exact model number is required")
    if not is_https_url(url):
        raise ValueError("Product/source URL must be a valid HTTPS link")
    condition=getattr(args,"condition","new")
    if condition not in ("new","used"):
        raise ValueError("Condition must be new or used")
    purchase=float(args.purchase_price)
    if purchase<=0 or not math.isfinite(purchase):
        raise ValueError("Purchase price must be greater than zero")
    sold_cfg=cfg.get("sold_comps",{}) or {}
    minimum=int(sold_cfg.get("minimum_sales",5))
    days=int(sold_cfg.get("lookback_days",90))
    limit=int(sold_cfg.get("results_limit",10))
    cache_days=int(sold_cfg.get("cache_days",30))
    max_daily=int(sold_cfg.get("max_lookups_per_day",2))
    key=os.getenv("SOLDCOMPS_API_KEY","").strip()
    comps=None
    sold_status="NOT CHECKED — SOLDCOMPS_API_KEY is not configured"
    lookup=sold_lookup or sold_comps.lookup_sold_comps
    if key:
        try:
            comps=lookup(title,key,db,limit=limit,days=days,
                         max_daily_lookups=max_daily,cache_days=cache_days,
                         minimum_sales=1,condition=condition)
            sold_status="[SoldComps.io](https://www.soldcomps.io) • eBay completed sales"
            if not comps:
                sold_status += " — no searchable terms"
            elif comps.get("cached"):
                sold_status += " — cached"
            elif comps.get("attempt_counts"):
                sold_status += " — raw results per search " + " → ".join(map(str, comps["attempt_counts"]))
                if comps.get("retry_skipped"):
                    sold_status += " (daily limit reached)"
        except sold_comps.DailyLookupLimit as exc:
            sold_status=str(exc)
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc:
            sold_status="NO VERIFIED SOLD DATA — SoldComps.io unavailable or invalid response"
    clean_count=int((comps or {}).get("validated_count",0) or 0)
    stats=(comps or {}).get("stats") or {}
    verified=clean_count>=minimum and bool(stats.get("p25")) and bool(stats.get("median"))
    p25=float(stats.get("p25") or 0) if verified else 0
    median=float(stats.get("median") or 0) if verified else 0
    common={
        "purchase_price":purchase,
        "inbound_shipping":float(getattr(args,"inbound_shipping",0)),
        "outbound_shipping":float(getattr(args,"outbound_shipping",7)),
        "packing_cost":float(getattr(args,"packing_cost",1)),
        "fee_rate":float(getattr(args,"fee_rate",.136)),
        "fixed_fee":float(getattr(args,"fixed_fee",.40)),
        "purchase_tax":float(getattr(args,"purchase_tax",0)),
    }
    destination_zip=str(getattr(args,"destination_zip",os.getenv("DESTINATION_ZIP","34946"))).strip()
    shipping_status=str(getattr(args,"inbound_shipping_status","NOT AVAILABLE — retailer did not expose a ZIP-specific checkout quote"))
    conservative=calculate_profit(resale_price=p25,**common) if verified else None
    typical=calculate_profit(resale_price=median,**common) if verified else None

    active={"count":0,"items":[]}
    active_status="NOT CHECKED — eBay developer credentials are not configured"
    cid=os.getenv("EBAY_CLIENT_ID","").strip()
    secret=os.getenv("EBAY_CLIENT_SECRET","").strip()
    if cid and secret:
        try:
            token=ebay_token(cid,secret)
            active=(active_lookup or ebay_active_comps)(token,title,10)
            active_status="Current eBay asking prices (not sold prices)"
        except (requests.RequestException,ValueError,KeyError,TypeError,RuntimeError):
            active_status="eBay active listings unavailable"

    extra = None if verified else price_research.ps1_cross_check(title, condition, days)
    target=float(cfg["min_net_profit"])
    if not verified:
        verdict="NEEDS RESEARCH — not enough clean sold matches"
    elif shipping_status.startswith(("NOT AVAILABLE","PAGE METADATA")):
        verdict=f"NEEDS SHIPPING CONFIRMATION — verify delivery cost to ZIP {destination_zip}"
    elif conservative["net_profit"]>=target:
        if purchase + common["inbound_shipping"] > float(cfg.get("buy_in_max", 30)):
            verdict="OVER BUY LIMIT — manual review required"
        else:
            verdict="BUY CANDIDATE — manual approval required"
    else:
        verdict="PASS — conservative sold-price estimate is below target"
    return {
        "source":getattr(args,"source","Other"),"title":title,"url":url,
        "condition":condition,"purchase_price":purchase,
        "sold_items":(comps or {}).get("validated_items", []), "cross_check":extra,
        "sold_status":sold_status,"sold_comp_count":clean_count,
        "sold_provider_count":int((comps or {}).get("provider_count",(comps or {}).get("count",0)) or 0),
        "sold_days":int((comps or {}).get("window_days",days) or days),
        "sold_p25":p25,"sold_median":median,"verified":verified,
        "conservative_profit":conservative,"median_profit":typical,
        "active_status":active_status,"active_count":active["count"],
        "active_items":active["items"],"minimum_profit":target,
        "destination_zip":destination_zip,"inbound_shipping_status":shipping_status,
        "purchase_tax_rate":float(getattr(args,"purchase_tax_rate",0)),
        "verdict":verdict,
    }


def send_manual_research_discord(webhook,report):
    if not webhook:
        raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
    fields=[
        {"name":"PURCHASE COST","value":f"${report['purchase_price']:.2f}","inline":True},
        {"name":"CONDITION","value":report["condition"].upper(),"inline":True},
        {"name":"DECISION","value":report["verdict"],"inline":False},
        {"name":"SOLD DATA","value":report["sold_status"][:1024],"inline":False},
        {"name":"Clean matching sold records","value":str(report["sold_comp_count"]),"inline":True},
        {"name":"Raw provider sold results","value":str(report.get("sold_provider_count",0)),"inline":True},
        {"name":"Delivery destination","value":report.get("destination_zip","Not set"),"inline":True},
        {"name":"Inbound shipping to destination","value":report.get("inbound_shipping_status","Not verified")[:1024],"inline":False},
    ]
    sales = price_research.sale_links(report.get("sold_items", []))
    if sales:
        fields.append({"name":"Matched eBay sales via SoldComps.io", "value":sales})
    if report.get("cross_check") is not None:
        links = price_research.sale_links(report["cross_check"])
        fields.append({"name":"Additional eBay sales for review • excluded from profit",
                       "value":f"[PriceCharting console history]({price_research.history_source(report['title'])[0]})\n" +
                               (links or "No usable records available")})
    fields.append({"name":"Research links • excluded from profit",
                   "value":price_research.research_links(report["title"], report["condition"])})
    if report.get("purchase_tax_rate",0)>0:
        fields.append({"name":"Purchase tax rate","value":f"{report['purchase_tax_rate']*100:.1f}% planning estimate","inline":True})
    if report["verified"]:
        low=report["conservative_profit"]
        med=report["median_profit"]
        fields.extend([
            {"name":"Conservative resale (25th percentile)","value":f"${report['sold_p25']:.2f}","inline":True},
            {"name":"Sold median","value":f"${report['sold_median']:.2f}","inline":True},
            {"name":"Estimated net at conservative resale","value":f"${low['net_profit']:.2f}","inline":True},
            {"name":"Estimated net at sold median","value":f"${med['net_profit']:.2f}","inline":True},
            {"name":"Estimated selling fee","value":f"${low['marketplace_fee']:.2f}","inline":True},
            {"name":"Purchase tax","value":f"${low['purchase_tax']:.2f}","inline":True},
            {"name":"Inbound shipping","value":f"${low['inbound_shipping']:.2f}","inline":True},
            {"name":"Outbound shipping + packing","value":f"${low['outbound_shipping']+low['packing_cost']:.2f}","inline":True},
        ])
    fields.append({"name":"ACTIVE EBAY LISTINGS","value":report["active_status"][:1024],"inline":False})
    active_lines=[]
    for item in report["active_items"][:5]:
        shipping=f" + ${item['shipping']:.2f} ship" if item.get("shipping") is not None else " + shipping unknown"
        link=f" — {item['url']}" if item.get("url") else ""
        active_lines.append(f"${item['price']:.2f}{shipping}: {item['title']}{link}")
    if active_lines:
        fields.append({"name":f"Current eBay asking prices ({report['active_count']} found)",
                       "value":"\n".join(active_lines)[:1024],"inline":False})
    embed={"title":f"Manual product research: {report['title'][:180]}",
           "url":report["url"],"description":report["verdict"],
           "color":3066993 if report["verdict"].startswith("BUY CANDIDATE") else 15105570,
           "fields":fields,
           "footer":{"text":"Active listings show asking prices only • Every purchase requires manual approval"}}
    response=requests.post(webhook,json={"content":"Autobot finished your manual product research. Review exact model, condition, fees and shipping before buying.","embeds":[embed]},
        headers={"User-Agent":"Autobot-Manual-Product-Research/1.0"},timeout=20)
    response.raise_for_status()


def run_manual_research(args,cfg,db):
    report=analyze_manual_product(args,cfg,db)
    send_manual_research_discord(os.getenv("DISCORD_WEBHOOK_URL","").strip(),report)
    log.info("Manual research sent to Discord: %s",report["verdict"])
    return 0


def ebay_token(cid,secret):
    auth=base64.b64encode(f"{cid}:{secret}".encode()).decode()
    r=requests.post("https://api.ebay.com/identity/v1/oauth2/token",headers={"Content-Type":"application/x-www-form-urlencoded","Authorization":f"Basic {auth}"},data={"grant_type":"client_credentials","scope":"https://api.ebay.com/oauth/api_scope"},timeout=25)
    r.raise_for_status(); token=r.json().get("access_token")
    if not token: raise RuntimeError("eBay OAuth returned no access token")
    return token

def ebay_search(token,query,cfg):
    r=requests.get("https://api.ebay.com/buy/browse/v1/item_summary/search",headers={"Authorization":f"Bearer {token}","X-EBAY-C-ENDUSERCTX":"contextualLocation=country%3DUS%2Czip%3D34946","X-EBAY-C-MARKETPLACE-ID":cfg.get("marketplace_id","EBAY_US")},
      params={"q":query,"filter":f"buyingOptions:{{FIXED_PRICE}},price:[{cfg['buy_in_min']}..{cfg['buy_in_max']}],priceCurrency:USD,itemLocationCountry:US","sort":"newlyListed","limit":min(int(cfg.get("results_per_target",50)),200)},timeout=25)
    r.raise_for_status(); return r.json().get("itemSummaries",[])

def sold_comp_candidate(item, target, cfg):
    iid=str(item.get("itemId","")).strip(); title=(item.get("title") or "").strip()
    if not iid or not title or any(w in title.lower() for w in EXCLUDE): return None
    if item.get("itemEndDate"):
        try:
            if datetime.fromisoformat(item["itemEndDate"].replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                return None
        except (ValueError, TypeError, AttributeError):
            return None
    try:
        price=item.get("price") or {}; ships=item.get("shippingOptions") or []
        if price.get("currency","USD")!="USD" or not ships or "value" not in (ships[0].get("shippingCost") or {}): return None
        if ships[0]["shippingCost"].get("currency","USD") != "USD": return None
        buy=float(price["value"]); inbound=float(ships[0]["shippingCost"]["value"])
    except (TypeError,ValueError,KeyError): return None
    if not math.isfinite(inbound) or inbound < 0:
        return None
    condition = str(item.get("condition") or "used").casefold()
    if condition in ("new", "brand new"):
        condition = "new"
    elif condition.startswith(("used", "pre-owned", "pre owned")):
        condition = "used"
    else:
        return None
    landed=buy+inbound
    if buy<=0 or not float(cfg["buy_in_min"])<=landed<=float(cfg["buy_in_max"]): return None
    return {"item_id":iid,"condition":condition,"title":title,"url":item.get("itemWebUrl",""),
      "target":target["name"],"purchase_price":buy,"inbound_shipping":inbound,
      "outbound_shipping":float(target["ship_out"]),
      "packing_cost":float(cfg.get("packing_cost",1)),
      "purchase_tax":round(buy*float(cfg.get("purchase_tax_rate",0)), 2),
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
            send_ebay_scan_status(os.getenv("DISCORD_WEBHOOK_URL","").strip(),scanned_count,0,0,0,0,details="Sold data unavailable. Only legacy estimates checked.")
        log.info("eBay scan complete; sent %d legacy-estimate alerts; no daily cap",len(found)); return 0

    sold_comps.init_storage(db)
    candidates = {}
    for t in cfg["targets"]:
        items=ebay_search(token,t.get("sold_query",t["query"]),cfg); scanned_count+=len(items); log.info("Scanned %s: %d listings",t["name"],len(items))
        for item in items:
            iid=str(item.get("itemId","")).strip()
            if not iid or iid in checked or is_seen(iid,db): continue
            checked.add(iid); candidate=sold_comp_candidate(item,t,cfg)
            if candidate:
                candidates[iid] = candidate
    expired = sold_comps.refresh_queue(candidates, db)
    log.info("Refreshed %d current candidates, removed %d absent or ineligible listings", len(candidates), expired)

    sold_cfg=cfg.get("sold_comps",{}) or {}
    max_daily=int(sold_cfg.get("max_lookups_per_day",2))
    min_sales=int(sold_cfg.get("minimum_sales",5))
    limit=int(sold_cfg.get("results_limit",10))
    days=int(sold_cfg.get("lookback_days",90))
    cache_days=int(sold_cfg.get("cache_days",30))
    processed=0; alerted=0
    initial_usage = sold_comps.daily_usage(db)
    cache_only = initial_usage >= max_daily
    cache_hits = deferred = errors = below_target = 0
    results = {}
    examples = []
    # Stable order within each group. A single identified model can price many listings.
    def priority(row):
        title = row[1]["title"]
        return 0 if sold_comps.scanner_model(title) else 2 if sold_comps.is_lot(title) else 1

    for iid,candidate in sorted(sold_comps.queued_items(db), key=priority):
        query = sold_comps.scanner_query(candidate["title"])
        condition = candidate.get("condition", "used")
        key = (query.casefold(), condition)
        if key not in results:
            try:
                comps = sold_comps.lookup_sold_comps(
                    query, comps_key, db, limit=limit, days=days, condition=condition,
                    max_daily_lookups=max_daily, cache_days=cache_days,
                    minimum_sales=min_sales, cache_only=cache_only,
                )
            except sold_comps.DailyLookupLimit:
                cache_only = True
                deferred += 1
                continue
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                log.warning("Sold search failed (%s), retaining candidate", type(exc).__name__)
                cache_only = True
                errors += 1
                continue
            results[key] = comps
            if comps:
                cache_hits += int(bool(comps.get("cached")))
                raw = comps.get("provider_count", 0)
                clean = comps["validated_count"]
                log.info("Sold search %s (%s): %d raw, %d clean", query, condition, raw, clean)
                if len(examples) < 2:
                    link = price_research.sale_links(comps.get("validated_items", []), 1)
                    examples.append(f"{query[:65]} ({condition}): {raw} raw, {clean} clean {link}")
        comps = results[key]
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
            available = (conservative * (1 - candidate["fee_rate"]) - candidate["fixed_fee"]
                         - candidate["outbound_shipping"] - candidate["packing_cost"]
                         - candidate["inbound_shipping"] - float(cfg["min_net_profit"]))
            maximum = min(float(cfg["buy_in_max"]) - candidate["inbound_shipping"],
                          available / (1 + float(cfg.get("purchase_tax_rate", 0))))
            deal={"max_offer":max(0, math.floor(maximum * 100) / 100), "item_id":iid,"source":"eBay","title":candidate["title"],"url":candidate["url"],**p,
              "price_verification":"VERIFIED SOLD COMPS — clean item-level matches from SoldComps.io; independently review before purchase","sold_comp_count":count,"sold_comp_provider_count":int(comps.get("provider_count",comps.get("count",0))),"sold_comp_days":int(comps.get("window_days",days)),
              "sold_items":comps.get("validated_items", []),"sold_comp_p25":conservative,"sold_comp_median":median}
            found.append(deal)
            alerted+=1
            processed+=1
            continue
        else:
            below_target += 1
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
        used = sold_comps.daily_usage(db)
        details = (f"This scan used {used-initial_usage} new lookups and {cache_hits} cached searches. "
                   f"{below_target} below profit target. ")
        if errors:
            details += f"{errors} provider errors. Unchecked listings remain queued. "
        if deferred and used >= max_daily:
            details += f"Daily limit reached. {deferred} waiting for lookup slots at 00:00 UTC. "
        details += "\n" + "\n".join(examples) + "\n"
        send_ebay_scan_status(os.getenv("DISCORD_WEBHOOK_URL","").strip(),
            scanned_count,remaining,processed,
            used,max_daily,details=details)
    if os.getenv("AUTOBOT_CHAT_HISTORY") == "1":
        from chat_backend import save_scan
        save_scan(db, found, scanned_count)
    log.info("eBay sold-comps scan complete; processed %d queued candidates, sent %d qualified alerts; max %d new sold lookups/day",
        processed,alerted,max_daily)
    return 0

def main():
    p=argparse.ArgumentParser(description="Autobot multi-source resale deal assistant")
    p.add_argument("--config",default="config.yaml"); p.add_argument("--db",default=os.getenv("DB_PATH","seen_listings.db"))
    p.add_argument("--manual-deal",action="store_true"); p.add_argument("--manual-research",action="store_true")
    p.add_argument("--source",choices=("Sam's Club","Walmart","Costco","Amazon","Facebook Marketplace","Local pickup","Other"),default="Other")
    p.add_argument("--condition",choices=("new","used"),default="new")
    p.add_argument("--title",default=""); p.add_argument("--url",default="")
    for arg,default in (("purchase-price",0),("resale-price",0),("inbound-shipping",0),("outbound-shipping",0),("packing-cost",1),("fee-rate",.136),("fixed-fee",.40),("purchase-tax",0)):
        p.add_argument("--"+arg,type=float,default=default)
    p.add_argument("--destination-zip",default=os.getenv("DESTINATION_ZIP","34946"))
    p.add_argument("--inbound-shipping-status",default="NOT AVAILABLE — retailer did not expose a ZIP-specific checkout quote")
    p.add_argument("--purchase-tax-rate",type=float,default=0)
    a=p.parse_args()
    # Map CLI names to Python attributes.
    a.purchase_price=a.purchase_price; a.resale_price=a.resale_price
    cfg=load_config(a.config)
    if a.manual_research:
        if a.purchase_tax_rate and not a.purchase_tax:
            a.purchase_tax = round(a.purchase_price * a.purchase_tax_rate, 2)
        raise SystemExit(run_manual_research(a,cfg,a.db))
    raise SystemExit(run_manual(a,cfg,a.db) if a.manual_deal else run_ebay(cfg,a.db))

if __name__=="__main__": main()
