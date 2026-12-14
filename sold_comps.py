"""SoldComps.io client and SQLite queue/cache for conservative eBay sold-price checks."""
import hashlib
import json
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import requests

API_URL = "https://www.soldcomps.io/v1/sold"
SOURCE_URL = "https://www.soldcomps.io"


class DailyLookupLimit(Exception):
    """Raised when the configured free-tier daily lookup budget is exhausted."""


def init_storage(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS sold_comp_queue (
            item_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, queued_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS sold_comp_usage (
            usage_date TEXT PRIMARY KEY, lookups INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS sold_comp_cache (
            query_key TEXT PRIMARY KEY, query_text TEXT NOT NULL,
            payload_json TEXT NOT NULL, cached_at TEXT NOT NULL
        )""")


def normalize_query(title):
    # Remove common condition/marketing words while retaining model identifiers.
    ignored = {
        "used", "preowned", "pre-owned", "tested", "working", "works",
        "excellent", "good", "fair", "condition", "fast", "shipping",
        "free", "oem", "genuine", "original", "authentic",
    }
    title = re.sub(r"\(?\bmodel\s+unknown\b\)?", "", title, flags=re.IGNORECASE)
    words = [w.strip(" ,|/") for w in title.split()]
    words = [w for w in words if w and w.lower().strip(".,:;()[]") not in ignored]
    normalized = " ".join(words)
    # Search the provider using the compact alias most commonly used in sold titles.
    normalized = re.sub(r"\bplaystation\s+1\b", "PS1", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bps\s+one\b", "PS1", normalized, flags=re.IGNORECASE)
    return normalized[:180].strip()


def _tokens(value):
    """Tokenize titles and normalize common console-name aliases."""
    raw = re.findall(r"[a-z0-9]+", (value or "").casefold())
    joined = " ".join(raw)
    # These names refer to the original PlayStation console. Keep PS One
    # separate from later PlayStation generations (PS2, PS3, etc.).
    if (re.search(r"\bps\s*1\b", joined)
            or re.search(r"\bplaystation\s*1\b", joined)
            or re.search(r"\bps\s+one\b", joined)
            or re.search(r"\bsony\s+ps\s*one\b", joined)):
        raw = [token for token in raw if token not in {"playstation", "one", "1"}]
        raw.append("ps1")
    return set(raw)

def validate_sold_comp_response(data, query, minimum_sales=5, condition="used", allow_insufficient=False):
    """Validate item-level matches and derive conservative prices from those clean records."""
    if not isinstance(data, dict) or not isinstance(data.get("stats"), dict):
        raise ValueError("Sold comps response is missing statistics")
    provider_stats = data["stats"]
    if provider_stats.get("currency") != "USD":
        raise ValueError("Sold comps response was not in USD")
    try:
        provider_count = int(data.get("count", 0) or 0)
    except (TypeError, ValueError):
        raise ValueError("Sold comps response has an invalid result count")
    items = data.get("items")
    if not isinstance(items, list):
        raise ValueError("Sold comps response is missing item-level sales")

    generic = {"used", "tested", "working", "condition", "excellent", "good", "fair", "oem", "genuine",
               "original", "authentic", "controller", "controllers", "calculator", "calculators", "bundle",
               "lot", "wireless", "black", "white", "with", "for", "the", "and", "new", "preowned", "pre"}
    query_tokens = _tokens(normalize_query(query)) - generic
    numeric = {token for token in query_tokens if token.isdigit()}
    required = {token for token in query_tokens if len(token) >= 2}
    valid = []
    for item in items:
        if not isinstance(item, dict) or item.get("flags") != []:
            continue
        title_tokens = _tokens(item.get("title", ""))
        if numeric and not numeric.issubset(title_tokens):
            continue
        overlap = len(required & title_tokens) / max(1, len(required))
        if required and overlap < 0.70:
            continue
        item_condition = (item.get("condition") or "").casefold()
        if condition == "used" and not any(term in item_condition for term in ("used", "pre-owned", "pre owned")):
            continue
        if condition == "new" and not any(term in item_condition for term in ("new", "brand new")):
            continue
        price = item.get("sold_price") or {}
        if price.get("currency") != "USD":
            continue
        try:
            amount = float(price.get("value", 0))
            if amount <= 0 or not math.isfinite(amount):
                continue
        except (TypeError, ValueError):
            continue
        if item.get("best_offer_price_known") is False:
            continue
        valid.append({**item, "_validated_price": amount})

    prices = sorted(item["_validated_price"] for item in valid)
    if len(prices) < minimum_sales and not allow_insufficient:
        raise ValueError(
            f"Insufficient item-level matches: {len(prices)} clean examples, "
            f"{provider_count} provider results; need {minimum_sales}"
        )

    if not prices:
        return {
            **data,
            "provider_stats": provider_stats,
            "stats": {"currency": "USD", "p25": None, "median": None, "min": None, "max": None},
            "validated_items": [],
            "validated_count": 0,
            "provider_count": provider_count,
        }

    # Nearest-rank 25th percentile, deliberately calculated from validated rows,
    # not the provider's aggregate (which may include less relevant results).
    p25_index = max(0, math.ceil(0.25 * len(prices)) - 1)
    midpoint = len(prices) // 2
    median = prices[midpoint] if len(prices) % 2 else (prices[midpoint - 1] + prices[midpoint]) / 2
    clean_stats = {
        "currency": "USD",
        "p25": round(prices[p25_index], 2),
        "median": round(median, 2),
        "min": round(prices[0], 2),
        "max": round(prices[-1], 2),
    }
    return {
        **data,
        "provider_stats": provider_stats,
        "stats": clean_stats,
        "validated_items": valid,
        "validated_count": len(prices),
        "provider_count": provider_count,
    }

def daily_usage(db_path):
    """Return the number of new sold-comparable API lookups used today (UTC)."""
    today=datetime.now(timezone.utc).date().isoformat()
    init_storage(db_path)
    with sqlite3.connect(db_path) as conn:
        row=conn.execute("SELECT lookups FROM sold_comp_usage WHERE usage_date=?",(today,)).fetchone()
    return int(row[0]) if row else 0


def query_key(query, condition="used"):
    return hashlib.sha256((condition.casefold() + "|" + query.casefold()).encode("utf-8")).hexdigest()


def enqueue(item_id, payload, db_path):
    init_storage(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sold_comp_queue VALUES (?,?,?)",
            (str(item_id), json.dumps(payload, separators=(",", ":")),
             datetime.now(timezone.utc).isoformat()),
        )


def queued_items(db_path):
    init_storage(db_path)
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT item_id,payload_json FROM sold_comp_queue ORDER BY queued_at ASC"
        ).fetchall()
    return [(item_id, json.loads(payload)) for item_id, payload in rows]


def complete(item_id, db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM sold_comp_queue WHERE item_id=?", (str(item_id),))


def get_cached(query, db_path, cache_days=30, condition="used"):
    init_storage(db_path)
    key = query_key(query, condition)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT payload_json,cached_at FROM sold_comp_cache WHERE query_key=?",
            (key,),
        ).fetchone()
    if not row:
        return None
    try:
        cached_at = datetime.fromisoformat(row[1])
        if datetime.now(timezone.utc) - cached_at > timedelta(days=cache_days):
            return None
        return json.loads(row[0])
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def lookup_sold_comps(query, api_key, db_path, *, limit=10, days=90,
                      max_daily_lookups=2, cache_days=30, minimum_sales=1,
                      condition="used", session=requests):
    if not api_key:
        raise ValueError("SOLDCOMPS_API_KEY is not configured")
    query = normalize_query(query)
    if not query:
        return None
    if condition not in ("new", "used"):
        raise ValueError("Sold-comp condition must be 'new' or 'used'")
    cached = get_cached(query, db_path, cache_days=cache_days, condition=condition)
    if cached is not None and cached.get("items"):
        return validate_sold_comp_response(cached, query, minimum_sales=minimum_sales, condition=condition, allow_insufficient=True)

    init_storage(db_path)
    today = datetime.now(timezone.utc).date().isoformat()
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT lookups FROM sold_comp_usage WHERE usage_date=?", (today,)
        ).fetchone()
        used = row[0] if row else 0
    if used >= max_daily_lookups:
        raise DailyLookupLimit(f"Daily sold-comp budget reached ({used}/{max_daily_lookups})")

    response = session.get(
        API_URL,
        params={"q": query, "site": "EBAY_US", "condition": condition,
                "days": int(days), "limit": int(limit)},
        headers={"Authorization": f"Bearer {api_key}",
                 "User-Agent": "Autobot-Resale-Assistant/3.0"},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    # Cache only a structurally valid response with item-level support, and
    # return the validated summary (not the raw provider aggregates).
    validated = validate_sold_comp_response(data, query, minimum_sales=minimum_sales, condition=condition, allow_insufficient=True)
    stats = data.get("stats") or {}
    if "count" not in data or not isinstance(stats, dict):
        raise ValueError("Sold comps response is missing sales statistics")
    now = datetime.now(timezone.utc).isoformat()
    key = query_key(query, condition)
    with sqlite3.connect(db_path) as conn:
        if data.get("items"):
            conn.execute(
                """INSERT OR REPLACE INTO sold_comp_cache
               (query_key,query_text,payload_json,cached_at) VALUES (?,?,?,?)""",
            (key, query, json.dumps(data, separators=(",", ":")), now),
        )
        conn.execute(
            """INSERT INTO sold_comp_usage (usage_date,lookups) VALUES (?,1)
               ON CONFLICT(usage_date) DO UPDATE SET lookups=lookups+1""",
            (today,),
        )
    if not validated["validated_count"] and used + 1 < max_daily_lookups:
        alternate = re.sub(r"\bSony\s+PS1\s+Console\b", "PS1 Console", query, flags=re.IGNORECASE)
        if alternate != query:
            retry = lookup_sold_comps(alternate, api_key, db_path, limit=limit, days=days,
                                      max_daily_lookups=max_daily_lookups, cache_days=cache_days,
                                      minimum_sales=minimum_sales, condition=condition, session=session)
            if retry and retry["validated_count"]:
                return retry
    return validated
