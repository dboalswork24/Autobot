"""Batch verified eBay results across scans in the shared Actions cache."""
import json
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from nacl.exceptions import CryptoError

import bot
from chat_backend import history_box


def slot(now):
    local = now.astimezone(ZoneInfo("America/New_York"))
    if local.hour < 8:
        return None
    return f"{local.date()}-{'am' if local.hour < 18 else 'pm'}"


def collect(db, deals, scanned, now):
    """Persist first, then acknowledge a window only after Discord accepts it."""
    box = history_box()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS digest_pending (id TEXT PRIMARY KEY, data BLOB, at REAL)")
        conn.execute("CREATE TABLE IF NOT EXISTS digest_state (id INTEGER PRIMARY KEY, last_slot TEXT, scans INTEGER, listings INTEGER)")
        conn.execute("INSERT OR IGNORE INTO digest_state VALUES (1, NULL, 0, 0)")
        conn.execute("UPDATE digest_state SET scans=scans+1, listings=listings+?", (scanned,))
        conn.execute("DELETE FROM digest_pending WHERE at < ?", (now.timestamp() - 86400,))
        for deal in deals:
            data = box.encrypt(json.dumps(deal).encode())
            conn.execute("INSERT OR REPLACE INTO digest_pending VALUES (?, ?, ?)",
                         (deal["item_id"], bytes(data), now.timestamp()))


def deliver(db, now):
    window = slot(now)
    if not window:
        return
    box = history_box()
    with sqlite3.connect(db) as conn:
        last, scans, listings = conn.execute("SELECT last_slot, scans, listings FROM digest_state").fetchone()
        if last == window:
            return
        pending = []
        for (data,) in conn.execute("SELECT data FROM digest_pending"):
            try:
                pending.append(json.loads(box.decrypt(data)))
            except CryptoError:
                bot.log.warning("Cannot decrypt an earlier eBay result after key change")
        message = f"**eBay** · {scans} scans · {listings:,} listings including repeats. "
        url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
        if not url:
            raise RuntimeError("DISCORD_WEBHOOK_URL is missing")
        if pending:
            best = bot.rank_deals(pending)[:4]
            message += f"Showing {len(best)} of {len(pending)} verified deals. Recheck availability. Manual approval required."
            bot.send_discord(url, best, content=message)
        else:
            message += "No new verified deals to report."
            response = bot.requests.post(url, json={"content": message, "allowed_mentions": {"parse": []}},
                                         headers={"User-Agent": "Autobot-Resale-Assistant/2.1"}, timeout=20)
            response.raise_for_status()
        conn.execute("DELETE FROM digest_pending")
        conn.execute("UPDATE digest_state SET last_slot=?, scans=0, listings=0", (window,))
