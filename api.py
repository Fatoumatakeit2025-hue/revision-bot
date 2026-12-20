import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from db.accounts import (
    UsernameTaken, create_account, get_username, login, logout, user_for_token,
)
from db.courses import get_owned_course, owns_question
from db.database import (
    DB_PATH, add_course, add_question, get_courses, get_due_questions,
    init_db, record_answer,
)
from services.ai import answer_with_ai, generate_flashcards
from services.answering import answer
from services.security import (
    MAX_PASSWORD, MIN_PASSWORD, validate_password, validate_username,
)
from services.validation import (
    MAX_ANSWER_CHARS, MAX_COURSE_CHARS, MAX_QUESTION_CHARS, MAX_TITLE, clean_text,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    logging.basicConfig(
        filename="app.log",
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    init_db()
    yield


app = FastAPI(title="Assistant de révisions", lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)


# ---------- Modèles de données ----------

class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class CourseIn(BaseModel):
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    content: str = Field(max_length=MAX_COURSE_CHARS)


class CardIn(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    answer: str = Field(min_length=1, max_length=MAX_ANSWER_CHARS)


class CardsIn(BaseModel):
    cards: list[CardIn] = Field(max_length=30)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)


class ReviewIn(BaseModel):
    success: bool


# ---------- Dépendances ----------

def get_db_path():
    return DB_PATH


def get_answerer():
    return answer_with_ai


def get_generator():
    return generate_flashcards


def bearer_token(creds: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if creds is None:
        raise HTTPException(status_code=401, detail="Connexion requise.")
    return creds.credentials


def current_user(token: str = Depends(bearer_token), path: str = Depends(get_db_path)):
    user_id = user_for_token(token, path)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
    return user_id


def owned_course_or_404(user_id, course_id, path):
    course = get_owned_course(user_id, course_id, path)
    if course is None:
        raise HTTPException(status_code=404, detail="Cours introuvable.")
    return course


# ---------- Général et comptes ----------

@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/auth/register", status_code=201)
def register(data: Credentials, path: str = Depends(get_db_path)):
    if not validate_username(data.username):
        raise HTTPException(
            status_code=422,
            detail="Nom d'utilisateur : 3 à 30 caractères (lettres, chiffres, _).",
        )
    if not validate_password(data.password):
        raise HTTPException(
            status_code=422,
            detail=f"Mot de passe : entre {MIN_PASSWORD} et {MAX_PASSWORD} caractères.",
        )
    try:
        create_account(data.username, data.password, path)
    except UsernameTaken:
        raise HTTPException(status_code=409, detail="Ce nom d'utilisateur est déjà pris.")
    token, expires = login(data.username, data.password, path)
    return {"token": token, "expires_at": expires.isoformat()}


@app.post("/auth/login")
def connexion(data: Credentials, path: str = Depends(get_db_path)):
    result = login(data.username, data.password, path)
    if result is None:
        raise HTTPException(status_code=401, detail="Identifiants incorrects.")
    token, expires = result
    return {"token": token, "expires_at": expires.isoformat()}


@app.post("/auth/logout")
def deconnexion(token: str = Depends(bearer_token), path: str = Depends(get_db_path)):
    logout(token, path)
    return {"status": "ok"}


@app.get("/me")
def me(user_id: int = Depends(current_user), path: str = Depends(get_db_path)):
    return {"username": get_username(user_id, path)}


# ---------- Cours ----------

@app.post("/courses", status_code=201)
def create_course(
    data: CourseIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    title = clean_text(data.title, MAX_TITLE)
    content = clean_text(data.content, MAX_COURSE_CHARS)
    if not title:
        raise HTTPException(status_code=422, detail="Le titre est vide.")
    course_id = add_course(user_id, title, content, path)
    return {"id": course_id, "title": title}


@app.get("/courses")
def list_courses(user_id: int = Depends(current_user), path: str = Depends(get_db_path)):
    return [
        {"id": c["id"], "title": c["title"], "created_at": c["created_at"]}
        for c in get_courses(user_id, path)
    ]


@app.get("/courses/{course_id}")
def read_course(
    course_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    course = owned_course_or_404(user_id, course_id, path)
    return {"id": course["id"], "title": course["title"], "content": course["content"]}


# ---------- Fiches et révision ----------

@app.post("/courses/{course_id}/flashcards/generate")
def generate_cards(
    course_id: int,
    n: int = Query(5, ge=1, le=20),
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
    generator=Depends(get_generator),
):
    course = owned_course_or_404(user_id, course_id, path)
    if not course["content"].strip():
        raise HTTPException(status_code=422, detail="Ce cours n'a pas de texte.")
    try:
        cards = generator(course["content"], n=n)
    except Exception as e:
        logger.warning("Génération de fiches échouée : %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="L'IA est indisponible pour le moment.")
    return {"cards": cards}


@app.post("/courses/{course_id}/flashcards", status_code=201)
def save_cards(
    course_id: int,
    data: CardsIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    owned_course_or_404(user_id, course_id, path)
    saved = 0
    for card in data.cards:
        question = clean_text(card.question, MAX_QUESTION_CHARS)
        reponse = clean_text(card.answer, MAX_ANSWER_CHARS)
        if question and reponse:
            add_question(course_id, question, reponse, path)
            saved += 1
    return {"saved": saved}


@app.get("/courses/{course_id}/due")
def due_cards(
    course_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    owned_course_or_404(user_id, course_id, path)
    return get_due_questions(course_id, path=path)


@app.post("/questions/{question_id}/review")
def review_card(
    question_id: int,
    data: ReviewIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    if not owns_question(user_id, question_id, path):
        raise HTTPException(status_code=404, detail="Fiche introuvable.")
    level, when = record_answer(question_id, data.success, path=path)
    return {"level": level, "next_review": when.isoformat()}


# ---------- Questions à l'IA ----------

@app.post("/courses/{course_id}/ask")
def ask_course(
    course_id: int,
    data: AskIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
    answerer=Depends(get_answerer),
):
    course = owned_course_or_404(user_id, course_id, path)
    question = clean_text(data.question, MAX_QUESTION_CHARS)
    if not question:
        raise HTTPException(status_code=422, detail="La question est vide.")
    try:
        return {"answer": answerer(question, [course]), "source": "ai"}
    except Exception as e:
        logger.warning("IA indisponible : %s", type(e).__name__)
    results = answer(question, [course])
    if not results:
        raise HTTPException(
            status_code=503,
            detail="L'IA est indisponible et rien n'a été trouvé dans ce cours.",
        )
    return {"answer": "\n\n".join(p for _, _, p in results), "source": "search"}