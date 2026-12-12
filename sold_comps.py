"""SoldComps.io client and SQLite queue/cache for conservative eBay sold-price checks."""
import hashlib
import json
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
    words = [w.strip(" ,|/") for w in title.split()]
    words = [w for w in words if w and w.lower().strip(".,:;()[]") not in ignored]
    return " ".join(words)[:180].strip()


def query_key(query):
    return hashlib.sha256(query.casefold().encode("utf-8")).hexdigest()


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


def get_cached(query, db_path, cache_days=30):
    init_storage(db_path)
    key = query_key(query)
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
                      max_daily_lookups=2, cache_days=30, session=requests):
    if not api_key:
        raise ValueError("SOLDCOMPS_API_KEY is not configured")
    query = normalize_query(query)
    if not query:
        return None
    cached = get_cached(query, db_path, cache_days=cache_days)
    if cached is not None:
        return cached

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
        params={"q": query, "site": "EBAY_US", "condition": "used",
                "days": int(days), "limit": int(limit)},
        headers={"Authorization": f"Bearer {api_key}",
                 "User-Agent": "Autobot-Resale-Assistant/3.0"},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    stats = data.get("stats") or {}
    if stats.get("currency") != "USD":
        raise ValueError("Sold comps response was not in USD")
    # Cache only a well-formed response; failed requests do not consume our local budget.
    if "count" not in data or not isinstance(stats, dict):
        raise ValueError("Sold comps response is missing sales statistics")
    now = datetime.now(timezone.utc).isoformat()
    key = query_key(query)
    with sqlite3.connect(db_path) as conn:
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
    return data
