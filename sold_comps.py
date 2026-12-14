"""SoldComps.io client and SQLite queue/cache for conservative eBay sold-price checks."""
import hashlib
import json
import math
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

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
    title = re.sub(r"\(?\b(?:model\s*:?\s*unknown|unknown\s+model)\b\)?", "", title, flags=re.IGNORECASE)
    words = [w.strip(" ,|/") for w in title.split()]
    words = [w for w in words if w and w.lower().strip(".,:;()[]") not in ignored]
    normalized = " ".join(words)
    # Search the provider using the compact alias most commonly used in sold titles.
    normalized = re.sub(r"\b(?:play\s*station|ps)\s*1\b", "PS1", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\bps\s*one\b", "PS1", normalized, flags=re.IGNORECASE)
    return normalized[:180].strip()


def is_lot(title):
    return bool(re.search(r"\b(?:lots?|bundles?|multipack|set of \d+|\d+[- ]pack)\b", title, re.I))


def scanner_model(title):
    """Recognize common models without collapsing price-sensitive variants."""
    text = title.casefold()
    if is_lot(title) or re.search(
        r"\b(?:for|replacement|shell|repair|cover|case|manual|parts|drift|battery|buttons?|"
        r"thumbsticks?|joysticks?|skins?|faceplate|stand|dock|broken|untested|defective)\b", text
    ):
        return None
    calc = re.search(r"\bti[- ]?(8[34])(?!\d)\s*(plus|\+)?", text)
    if calc:
        if re.search(r"\b(?:cable|charger|batteries|manual|screen|keypad|housing|adapter)\b", text):
            return None
        version = "TI-" + calc[1]
        if calc[2]:
            version += " Plus"
        if re.search(r"\bce\b", text):
            version += " CE"
        elif re.search(r"\bc\b", text):
            version += " C"
        if re.search(r"\b(?:silver|se)\b", text):
            version += " Silver Edition"
        if "python" in text:
            version += " Python"
        return version
    controller = re.search(r"\b(1537|1697|1708|1914)\b", text)
    if controller and "xbox" in text and "controller" in text and "wired" not in text:
        return "Xbox controller " + controller[1]
    return None


def scanner_query(title):
    model = scanner_model(title)
    if model:
        return model
    # Retain platform, game names, quantities and lot identity.
    text = normalize_query(title)
    text = re.sub(r"\b(?:microsoft\s+xbox|sony\s+playstation)\b",
                  lambda m: m[0].split()[-1], text, flags=re.I)
    text = re.sub(r"\bplaystation\s*([2-5])\b", r"PS\1", text, flags=re.I)
    if is_lot(text):
        text = re.sub(r"\b(?:bundle|lot|set|games?|complete|no slip)\b", "", text, flags=re.I)
        text += " lot"
    return " ".join(text.split())


def _tokens(value):
    tokens = set(re.findall(r"[a-z0-9]+", normalize_query(value).casefold()))
    for generation in ("2", "3", "4", "5"):
        if re.search(rf"\b(?:playstation|ps)\s*{generation}\b", value, re.I):
            tokens.add("ps" + generation)
    if "ps1" in tokens:
        tokens.discard("sony")
        if "system" in tokens:
            tokens.discard("system")
            tokens.add("console")
    return tokens


def ps1_console(query):
    tokens = _tokens(query)
    return "ps1" in tokens and (tokens == {"ps1"} or "console" in tokens) and not (
        tokens & {"classic", "mini", "replacement", "shell", "case", "cover", "stand"}
    )


def console_match(title):
    tokens = _tokens(title)
    return {"ps1", "console"} <= tokens and not (
        tokens & {"ps2", "ps3", "ps4", "ps5", "mini", "classic", "replacement",
                  "shell", "stand", "cover", "case", "broken", "untested", "parts",
                  "repair", "as-is", "lot", "bundle", "box", "read"}
        or re.search(r"\b(?:for (?:the )?(?:sony )?(?:ps|playstation)|as.is|not working|playstation\s*[2-5])", title, re.I)
    )


def recent_sale(value, days):
    try:
        age = datetime.now(timezone.utc).date() - date.fromisoformat(value)
        return 0 <= age.days < days
    except (TypeError, ValueError):
        return False


def validate_sold_comp_response(data, query, minimum_sales=5, condition="used", allow_insufficient=False, days=90):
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
    model = scanner_model(query)
    if model and query == model:
        required = _tokens(model)
        numeric = {token for token in required if token.isdigit()}
    lot = is_lot(query)
    console = ps1_console(query)
    if console:
        required -= {"video", "game", "gaming", "gray", "grey"}
    seen = set()
    valid = []
    for item in items:
        if not isinstance(item, dict) or item.get("flags") != []:
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title or not required:
            continue
        if console and not console_match(title):
            continue
        item_id = str(item.get("item_id", ""))
        if not re.fullmatch(r"[0-9]+", item_id) or item_id in seen:
            continue
        if not recent_sale(item.get("sold_at"), days):
            continue
        if str(item.get("status", "sold")).casefold() != "sold":
            continue
        if lot != is_lot(title):
            continue
        if model and scanner_model(title) != model:
            continue
        title_tokens = _tokens(model if query == model else title)
        if numeric and not numeric.issubset(title_tokens):
            continue
        overlap = len(required & title_tokens) / max(1, len(required))
        if required and overlap < (1.0 if lot else 0.70):
            continue
        item_condition = str(item.get("condition", "")).strip().casefold()
        if condition == "used" and item_condition not in {"used", "pre-owned", "pre owned", "preowned"}:
            continue
        if condition == "new" and item_condition not in {"new", "brand new", "new with tags"}:
            continue
        price = item.get("sold_price") or {}
        if not isinstance(price, dict) or isinstance(price.get("value"), bool) or price.get("currency") != "USD":
            continue
        try:
            amount = float(price.get("value", 0))
            if amount <= 0 or not math.isfinite(amount):
                continue
        except (TypeError, ValueError):
            continue
        if item.get("best_offer_price_known", not item.get("best_offer_accepted")) is not True:
            continue
        seen.add(item_id)
        valid.append({**item, "_validated_price": amount, "url": f"https://www.ebay.com/itm/{item_id}"})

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


def refresh_queue(candidates, db_path):
    """Refresh the working set only after every Browse search succeeds."""
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db_path) as conn:
        previous = {row[0] for row in conn.execute("SELECT item_id FROM sold_comp_queue")}
        expired = previous - candidates.keys()
        conn.executemany("DELETE FROM sold_comp_queue WHERE item_id=?", [(i,) for i in expired])
        conn.executemany(
            """INSERT INTO sold_comp_queue VALUES (?,?,?)
               ON CONFLICT(item_id) DO UPDATE SET payload_json=excluded.payload_json""",
            [(i, json.dumps(row), now) for i, row in candidates.items()],
        )
    return len(expired)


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
                      condition="used", session=requests, cache_only=False):
    if not api_key:
        raise ValueError("SOLDCOMPS_API_KEY is not configured")
    query = normalize_query(query)
    if not query:
        return None
    if condition not in ("new", "used"):
        raise ValueError("Sold-comp condition must be 'new' or 'used'")
    searches = [query]
    if ps1_console(query):
        searches.append("PS1 Console" if query.casefold() != "ps1 console" else "PlayStation 1 Console")

    def validate(data):
        return validate_sold_comp_response(data, query, minimum_sales=minimum_sales,
                                           condition=condition, allow_insufficient=True, days=days)

    # Check all aliases first, even after the daily budget has been consumed.
    for search in searches:
        cached = get_cached(search, db_path, cache_days=cache_days, condition=condition)
        if isinstance(cached, dict) and cached.get("window_days", 90) == days:
            try:
                result = validate(cached)
            except ValueError:
                continue
            if result["validated_count"]:
                return {**result, "cached": True}

    if cache_only:
        raise DailyLookupLimit("Only cached comparisons available")
    attempts = []
    for search in searches:
        # Reserve atomically before sending. Timeouts may still consume a credit.
        today = datetime.now(timezone.utc).date().isoformat()
        with sqlite3.connect(db_path) as conn:
            conn.execute("INSERT OR IGNORE INTO sold_comp_usage VALUES (?,0)", (today,))
            reserved = conn.execute(
                "UPDATE sold_comp_usage SET lookups=lookups+1 WHERE usage_date=? AND lookups<?",
                (today, max_daily_lookups),
            ).rowcount
        if not reserved:
            if attempts:
                result["retry_skipped"] = True
                break
            raise DailyLookupLimit(f"Daily sold-comp budget reached ({max_daily_lookups} lookups)")

        response = session.get(
            API_URL, params={"q": search, "site": "EBAY_US", "condition": condition,
                             "days": int(days), "limit": int(limit)},
            headers={"Authorization": f"Bearer {api_key}",
                     "User-Agent": "Autobot-Resale-Assistant/3.0"}, timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or "count" not in data:
            raise ValueError("Missing sold result count")
        result = validate(data)
        attempts.append(result["provider_count"])
        if result["validated_count"]:
            # Only cache the actual search. Revalidate against the original model on reuse.
            payload = {k: data[k] for k in ("count", "stats", "items")}
            payload["window_days"] = days
            with sqlite3.connect(db_path) as conn:
                conn.execute("INSERT OR REPLACE INTO sold_comp_cache VALUES (?,?,?,?)",
                             (query_key(search, condition), "", json.dumps(payload),
                              datetime.now(timezone.utc).isoformat()))
            break
    return {**result, "attempt_counts": attempts}
