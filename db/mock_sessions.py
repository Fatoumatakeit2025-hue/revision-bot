import json
from datetime import datetime, timedelta

from db.database import get_connection, DB_PATH

SESSION_HOURS = 24


class SessionNotFound(Exception):
    pass


class SessionExpired(Exception):
    pass


class SessionFinished(Exception):
    pass


def _ensure_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mock_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            questions TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY (course_id) REFERENCES courses(id)
        )
    """)


def create_session(user_id, course_id, questions, path=DB_PATH, now=None):
    now = now or datetime.now()
    with get_connection(path) as conn:
        _ensure_table(conn)
        cur = conn.execute(
            "INSERT INTO mock_sessions (course_id, user_id, questions, created_at) "
            "VALUES (?, ?, ?, ?)",
            (course_id, user_id, json.dumps(questions), now.isoformat()),
        )
    return cur.lastrowid


def get_open_session(user_id, session_id, path=DB_PATH, now=None):
    """Retourne la session si elle appartient à l'utilisateur, est ouverte et récente."""
    now = now or datetime.now()
    with get_connection(path) as conn:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT * FROM mock_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
    if row is None:
        raise SessionNotFound()
    if row["finished_at"]:
        raise SessionFinished()
    created = datetime.fromisoformat(row["created_at"])
    if created + timedelta(hours=SESSION_HOURS) <= now:
        raise SessionExpired()
    return {
        "id": row["id"],
        "course_id": row["course_id"],
        "questions": json.loads(row["questions"]),
    }


def finish_session(session_id, path=DB_PATH, now=None):
    """Ferme la session. Retourne False si quelqu'un l'avait déjà fermée."""
    now = now or datetime.now()
    with get_connection(path) as conn:
        _ensure_table(conn)
        cur = conn.execute(
            "UPDATE mock_sessions SET finished_at = ? WHERE id = ? AND finished_at IS NULL",
            (now.isoformat(), session_id),
        )
    return cur.rowcount == 1