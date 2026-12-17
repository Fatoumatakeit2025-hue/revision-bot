import os
from datetime import date

from db.database import get_connection, DB_PATH


class QuotaExceeded(Exception):
    pass


def daily_limit():
    try:
        return int(os.getenv("AI_DAILY_LIMIT", "50"))
    except ValueError:
        return 50


def _ensure_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_usage (
            day TEXT PRIMARY KEY,
            calls INTEGER NOT NULL
        )
    """)


def calls_today(path=DB_PATH, today=None):
    today = today or date.today()
    with get_connection(path) as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT calls FROM ai_usage WHERE day = ?", (today.isoformat(),)
        ).fetchone()
    return row["calls"] if row else 0


def register_call(path=DB_PATH, today=None, limit=None):
    """Compte un appel à l'IA, ou lève QuotaExceeded si la limite du jour est atteinte."""
    today = today or date.today()
    limit = limit if limit is not None else daily_limit()
    with get_connection(path) as conn:
        _ensure_table(conn)
        conn.execute(
            "INSERT OR IGNORE INTO ai_usage (day, calls) VALUES (?, 0)",
            (today.isoformat(),),
        )
        cur = conn.execute(
            "UPDATE ai_usage SET calls = calls + 1 WHERE day = ? AND calls < ?",
            (today.isoformat(), limit),
        )
        if cur.rowcount == 0:
            raise QuotaExceeded(f"Limite de {limit} appels IA atteinte pour aujourd'hui.")