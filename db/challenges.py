import json
import secrets
import sqlite3
from datetime import datetime, timedelta

from db.database import get_connection, DB_PATH

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sans 0, O, 1, I
CODE_LENGTH = 8
MAX_FAILED_CODES_PER_DAY = 10


class ChallengeNotFound(Exception):
    pass


class ChallengeExpired(Exception):
    pass


class TooManyAttempts(Exception):
    pass


class AlreadyFinished(Exception):
    def __init__(self, challenge_id):
        super().__init__()
        self.challenge_id = challenge_id


def _ensure_tables(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            code TEXT NOT NULL UNIQUE,
            questions TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (owner_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS challenge_players (
            challenge_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            score INTEGER,
            duration_s REAL,
            PRIMARY KEY (challenge_id, user_id),
            FOREIGN KEY (challenge_id) REFERENCES challenges(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS code_failures (
            user_id INTEGER NOT NULL,
            day TEXT NOT NULL,
            fails INTEGER NOT NULL,
            PRIMARY KEY (user_id, day)
        );
    """)


def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def create_challenge(owner_id, title, questions, days=7, path=DB_PATH, now=None):
    now = now or datetime.now()
    expires = now + timedelta(days=days)
    for _ in range(5):
        code = new_code()
        try:
            with get_connection(path) as conn:
                _ensure_tables(conn)
                cur = conn.execute(
                    "INSERT INTO challenges "
                    "(owner_id, title, code, questions, created_at, expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (owner_id, title, code, json.dumps(questions),
                     now.isoformat(), expires.isoformat()),
                )
            return {"id": cur.lastrowid, "code": code, "expires_at": expires}
        except sqlite3.IntegrityError:
            continue  # code déjà utilisé : on en tire un autre
    raise RuntimeError("Impossible de générer un code unique.")


def join_challenge(user_id, code, path=DB_PATH, now=None):
    """Retourne le challenge SANS les bonnes réponses, et démarre le chrono."""
    now = now or datetime.now()
    day = now.date().isoformat()
    code = code.strip().upper()
    with get_connection(path) as conn:
        _ensure_tables(conn)
        row = conn.execute(
            "SELECT fails FROM code_failures WHERE user_id = ? AND day = ?",
            (user_id, day),
        ).fetchone()
        if row and row["fails"] >= MAX_FAILED_CODES_PER_DAY:
            raise TooManyAttempts()

        ch = conn.execute("SELECT * FROM challenges WHERE code = ?", (code,)).fetchone()
        if ch is None:
            conn.execute(
                "INSERT INTO code_failures (user_id, day, fails) VALUES (?, ?, 1) "
                "ON CONFLICT(user_id, day) DO UPDATE SET fails = fails + 1",
                (user_id, day),
            )
            conn.commit()  # on garde l'échec même si on lève l'exception
            raise ChallengeNotFound()

        if datetime.fromisoformat(ch["expires_at"]) <= now:
            raise ChallengeExpired()

        player = conn.execute(
            "SELECT finished_at FROM challenge_players "
            "WHERE challenge_id = ? AND user_id = ?",
            (ch["id"], user_id),
        ).fetchone()
        if player and player["finished_at"]:
            raise AlreadyFinished(ch["id"])
        if player is None:
            conn.execute(
                "INSERT INTO challenge_players (challenge_id, user_id, started_at) "
                "VALUES (?, ?, ?)",
                (ch["id"], user_id, now.isoformat()),
            )

    questions = json.loads(ch["questions"])
    return {
        "id": ch["id"],
        "title": ch["title"],
        "expires_at": ch["expires_at"],
        "questions": [
            {"question": q["question"], "options": q["options"]} for q in questions
        ],
    }


def submit_answers(user_id, challenge_id, answers, path=DB_PATH, now=None):
    now = now or datetime.now()
    with get_connection(path) as conn:
        _ensure_tables(conn)
        ch = conn.execute(
            "SELECT questions, expires_at FROM challenges WHERE id = ?",
            (challenge_id,),
        ).fetchone()
        player = conn.execute(
            "SELECT started_at, finished_at FROM challenge_players "
            "WHERE challenge_id = ? AND user_id = ?",
            (challenge_id, user_id),
        ).fetchone()
        if ch is None or player is None:
            raise ChallengeNotFound()
        if player["finished_at"]:
            raise AlreadyFinished(challenge_id)
        if datetime.fromisoformat(ch["expires_at"]) <= now:
            raise ChallengeExpired()

        questions = json.loads(ch["questions"])
        if len(answers) != len(questions):
            raise ValueError("Nombre de réponses incorrect.")
        score = sum(1 for q, a in zip(questions, answers) if a == q["answer_index"])
        duration = max(
            0.0, (now - datetime.fromisoformat(player["started_at"])).total_seconds()
        )
        conn.execute(
            "UPDATE challenge_players SET finished_at = ?, score = ?, duration_s = ? "
            "WHERE challenge_id = ? AND user_id = ?",
            (now.isoformat(), score, duration, challenge_id, user_id),
        )
    return {
        "score": score,
        "total": len(questions),
        "duration_s": round(duration, 1),
        "correct": [q["answer_index"] for q in questions],
    }


def leaderboard(user_id, challenge_id, path=DB_PATH):
    with get_connection(path) as conn:
        _ensure_tables(conn)
        me = conn.execute(
            "SELECT 1 FROM challenge_players WHERE challenge_id = ? AND user_id = ?",
            (challenge_id, user_id),
        ).fetchone()
        if me is None:
            raise ChallengeNotFound()
        rows = conn.execute(
            "SELECT a.username, p.score, p.duration_s FROM challenge_players p "
            "JOIN accounts a ON a.user_id = p.user_id "
            "WHERE p.challenge_id = ? AND p.finished_at IS NOT NULL "
            "ORDER BY p.score DESC, p.duration_s ASC, p.user_id ASC",
            (challenge_id,),
        ).fetchall()
    return [
        {"rank": i, "username": r["username"], "score": r["score"],
         "duration_s": round(r["duration_s"], 1)}
        for i, r in enumerate(rows, 1)
    ]