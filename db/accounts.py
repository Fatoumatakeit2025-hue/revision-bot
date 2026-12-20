import sqlite3
from datetime import datetime, timedelta

from db.database import get_connection, DB_PATH
from services.security import (
    hash_password, verify_password, new_token, hash_token,
)

SESSION_DAYS = 30
MAX_LOGIN_FAILS = 5
LOCK_MINUTES = 15
_DUMMY_HASH = hash_password("mot-de-passe-factice")


class UsernameTaken(Exception):
    pass


class LoginLocked(Exception):
    pass


def _ensure_failures_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS login_failures (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            fails INTEGER NOT NULL,
            locked_until TEXT
        )
    """)


def _ensure_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (
            user_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
    """)


def create_account(username, password, path=DB_PATH):
    now = datetime.now().isoformat()
    try:
        with get_connection(path) as conn:
            _ensure_tables(conn)
            # préfixe "app_" : ne se mélange pas avec les utilisateurs du terminal
            cur = conn.execute(
                "INSERT INTO users (name, created_at) VALUES (?, ?)",
                (f"app_{username.lower()}", now),
            )
            user_id = cur.lastrowid
            conn.execute(
                "INSERT INTO accounts (user_id, username, password_hash, created_at) "
                "VALUES (?, ?, ?, ?)",
                (user_id, username, hash_password(password), now),
            )
    except sqlite3.IntegrityError:
        raise UsernameTaken()
    return user_id


def login(username, password, path=DB_PATH, now=None):
    """Retourne (jeton, expiration), None si les identifiants sont faux, ou lève LoginLocked."""
    now = now or datetime.now()
    with get_connection(path) as conn:
        _ensure_tables(conn)
        _ensure_failures_table(conn)
        failure = conn.execute(
            "SELECT fails, locked_until FROM login_failures WHERE username = ?",
            (username,),
        ).fetchone()
        if (
            failure
            and failure["locked_until"]
            and datetime.fromisoformat(failure["locked_until"]) > now
        ):
            raise LoginLocked()

        row = conn.execute(
            "SELECT user_id, password_hash FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
        stored = row["password_hash"] if row else _DUMMY_HASH
        ok = verify_password(password, stored)
        if row is None:
            return None
        if not ok:
            fails = (failure["fails"] if failure else 0) + 1
            locked_until = None
            if fails >= MAX_LOGIN_FAILS:
                locked_until = (now + timedelta(minutes=LOCK_MINUTES)).isoformat()
                fails = 0
            conn.execute(
                "INSERT INTO login_failures (username, fails, locked_until) VALUES (?, ?, ?) "
                "ON CONFLICT(username) DO UPDATE SET "
                "fails = excluded.fails, locked_until = excluded.locked_until",
                (username, fails, locked_until),
            )
            return None

        conn.execute("DELETE FROM login_failures WHERE username = ?", (username,))
        token = new_token()
        expires = now + timedelta(days=SESSION_DAYS)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (hash_token(token), row["user_id"], expires.isoformat()),
        )
    return token, expires


def user_for_token(token, path=DB_PATH):
    with get_connection(path) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT user_id FROM sessions WHERE token_hash = ? AND expires_at > ?",
            (hash_token(token), datetime.now().isoformat()),
        ).fetchone()
    return row["user_id"] if row else None


def logout(token, path=DB_PATH):
    with get_connection(path) as conn:
        _ensure_tables(conn)
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))


def get_username(user_id, path=DB_PATH):
    with get_connection(path) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT username FROM accounts WHERE user_id = ?", (user_id,)
        ).fetchone()
    return row["username"] if row else None