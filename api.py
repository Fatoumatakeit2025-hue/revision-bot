from datetime import date

from db.exams import get_exam, get_mock_results, save_mock_result, set_exam
from db.mock_sessions import (
    SessionExpired, SessionFinished, SessionNotFound,
    create_session, finish_session, get_open_session,
)
from services.mock_exam import final_score, generate_mock_exam, grade_exam
from services.daily import daily_summary
from services.planner import plan_revision
from services.schedule import day_by_day
from db.challenges import (
    AlreadyFinished, ChallengeExpired, ChallengeNotFound, TooManyAttempts,
    create_challenge, join_challenge, leaderboard, submit_answers,
)
from services.qcm import generate_qcm
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from db.accounts import (
    LoginLocked, UsernameTaken, create_account, get_username, login, logout,
    user_for_token,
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
from services.quota import (
    QuotaExceeded, register_user_call, user_calls_today, user_daily_limit,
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

def charge_ai_quota(user_id, path):
    try:
        register_user_call(user_id, path)
    except QuotaExceeded:
        raise HTTPException(
            status_code=429, detail="Quota d'IA du jour atteint. Réessaie demain."
        )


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
    try:
        result = login(data.username, data.password, path)
    except LoginLocked:
        raise HTTPException(
            status_code=429, detail="Trop d'essais. Réessaie dans 15 minutes."
        )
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
    return {
        "username": get_username(user_id, path),
        "ai_calls_today": user_calls_today(user_id, path),
        "ai_daily_limit": user_daily_limit(),
    }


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
    charge_ai_quota(user_id, path)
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
    quota_atteint = False
    try:
        register_user_call(user_id, path)
        return {"answer": answerer(question, [course]), "source": "ai"}
    except QuotaExceeded:
        quota_atteint = True
    except Exception as e:
        logger.warning("IA indisponible : %s", type(e).__name__)
    results = answer(question, [course])
    if not results:
        if quota_atteint:
            raise HTTPException(
                status_code=429,
                detail="Quota d'IA du jour atteint et rien trouvé dans ce cours.",
            )
        raise HTTPException(
            status_code=503,
            detail="L'IA est indisponible et rien n'a été trouvé dans ce cours.",
        )
    return {"answer": "\n\n".join(p for _, _, p in results), "source": "search"}

def get_qcm_generator():
    return generate_qcm


class ChallengeIn(BaseModel):
    title: str = Field(default="", max_length=MAX_TITLE)
    n: int = Field(default=5, ge=3, le=20)
    days: int = Field(default=7, ge=1, le=14)


class JoinIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class SubmitIn(BaseModel):
    answers: list[int] = Field(max_length=20)


@app.post("/courses/{course_id}/challenges", status_code=201)
def create_challenge_endpoint(
    course_id: int,
    data: ChallengeIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
    generator=Depends(get_qcm_generator),
):
    course = owned_course_or_404(user_id, course_id, path)
    if not course["content"].strip():
        raise HTTPException(status_code=422, detail="Ce cours n'a pas de texte.")
    charge_ai_quota(user_id, path)
    try:
        questions = generator(course["content"], n=data.n)
    except Exception as e:
        logger.warning("Création du QCM échouée : %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="L'IA est indisponible pour le moment.")
    if len(questions) < 3:
        raise HTTPException(
            status_code=503,
            detail="L'IA n'a pas produit assez de questions valides. Réessaie.",
        )
    title = clean_text(data.title, MAX_TITLE) or course["title"]
    created = create_challenge(user_id, title, questions, data.days, path)
    return {
        "id": created["id"],
        "code": created["code"],
        "title": title,
        "nb_questions": len(questions),
        "expires_at": created["expires_at"].isoformat(),
    }


@app.post("/challenges/join")
def join(
    data: JoinIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    try:
        return join_challenge(user_id, data.code, path)
    except TooManyAttempts:
        raise HTTPException(
            status_code=429, detail="Trop de codes invalides aujourd'hui. Réessaie demain."
        )
    except ChallengeNotFound:
        raise HTTPException(status_code=404, detail="Code invalide.")
    except ChallengeExpired:
        raise HTTPException(status_code=410, detail="Ce challenge est terminé.")
    except AlreadyFinished as e:
        raise HTTPException(
            status_code=409,
            detail=f"Tu as déjà participé à ce challenge (n° {e.challenge_id}).",
        )


@app.post("/challenges/{challenge_id}/submit")
def submit(
    challenge_id: int,
    data: SubmitIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    if any(a < -1 or a > 3 for a in data.answers):
        raise HTTPException(status_code=422, detail="Réponse invalide.")
    try:
        return submit_answers(user_id, challenge_id, data.answers, path)
    except ChallengeNotFound:
        raise HTTPException(status_code=404, detail="Challenge introuvable.")
    except ChallengeExpired:
        raise HTTPException(status_code=410, detail="Ce challenge est terminé.")
    except AlreadyFinished:
        raise HTTPException(status_code=409, detail="Tu as déjà participé.")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.get("/challenges/{challenge_id}/leaderboard")
def ranking(
    challenge_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    try:
        return leaderboard(user_id, challenge_id, path)
    except ChallengeNotFound:
        raise HTTPException(status_code=404, detail="Challenge introuvable.")
    # ---------- Examen, planning et programme du jour ----------

MAX_EXAM_HORIZON_DAYS = 365


class ExamIn(BaseModel):
    exam_date: date
    target_grade: float = Field(ge=0, le=20)
    hours_per_day: float = Field(gt=0, le=12)


def exam_payload(exam, today=None):
    today = today or date.today()
    days_left = (exam["exam_date"] - today).days
    info = {
        "exam_date": exam["exam_date"],
        "target_grade": exam["target_grade"],
        "hours_per_day": exam["hours_per_day"],
        "days_left": days_left,
        "plan": None,
        "schedule": [],
    }
    if days_left > 0:
        info["plan"] = plan_revision(
            exam["exam_date"], exam["target_grade"], exam["hours_per_day"], today
        )
    if days_left >= 0:
        info["schedule"] = day_by_day(exam["exam_date"], exam["hours_per_day"], today)
    return info


@app.put("/courses/{course_id}/exam")
def put_exam(
    course_id: int,
    data: ExamIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    owned_course_or_404(user_id, course_id, path)
    if (data.exam_date - date.today()).days > MAX_EXAM_HORIZON_DAYS:
        raise HTTPException(
            status_code=422, detail="La date de l'examen doit être dans moins d'un an."
        )
    try:
        plan_revision(data.exam_date, data.target_grade, data.hours_per_day)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    set_exam(course_id, data.exam_date, data.target_grade, data.hours_per_day, path)
    return exam_payload(get_exam(course_id, path))


@app.get("/courses/{course_id}/exam")
def read_exam(
    course_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    owned_course_or_404(user_id, course_id, path)
    exam = get_exam(course_id, path)
    if exam is None:
        raise HTTPException(status_code=404, detail="Aucun examen enregistré pour ce cours.")
    return exam_payload(exam)


@app.get("/today")
def today_program(user_id: int = Depends(current_user), path: str = Depends(get_db_path)):
    today = date.today()
    program = []
    for course in get_courses(user_id, path):
        exam = get_exam(course["id"], path)
        nb_due = len(get_due_questions(course["id"], path=path))
        summary = daily_summary(
            course, exam, nb_due, get_mock_results(course["id"], path), today
        )
        summary["course_id"] = course["id"]
        summary["today"] = None
        if exam and exam["exam_date"] >= today:
            summary["today"] = day_by_day(
                exam["exam_date"], exam["hours_per_day"], today
            )[0]
        program.append(summary)
    return program
# ---------- Examen blanc ----------

def get_exam_generator():
    return generate_mock_exam


def get_exam_grader():
    return grade_exam


class MockSubmitIn(BaseModel):
    answers: list[str] = Field(max_length=20)


@app.post("/courses/{course_id}/mock-exam", status_code=201)
def start_mock_exam(
    course_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
    generator=Depends(get_exam_generator),
):
    course = owned_course_or_404(user_id, course_id, path)
    if not course["content"].strip():
        raise HTTPException(status_code=422, detail="Ce cours n'a pas de texte.")
    exam = get_exam(course_id, path)
    target = exam["target_grade"] if exam else 12
    charge_ai_quota(user_id, path)
    try:
        questions = generator(course["content"], target)
    except Exception as e:
        logger.warning("Création de l'examen blanc échouée : %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="L'IA est indisponible pour le moment.")
    if not questions:
        raise HTTPException(
            status_code=503, detail="L'IA n'a pas produit d'examen exploitable. Réessaie."
        )
    session_id = create_session(user_id, course_id, questions, path)
    return {
        "session_id": session_id,
        "target_grade": target,
        "questions": [
            {"question": q["question"], "points": q["points"]} for q in questions
        ],
    }


@app.post("/mock-exams/{session_id}/submit")
def submit_mock_exam(
    session_id: int,
    data: MockSubmitIn,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
    grader=Depends(get_exam_grader),
):
    try:
        session = get_open_session(user_id, session_id, path)
    except SessionNotFound:
        raise HTTPException(status_code=404, detail="Examen introuvable.")
    except SessionFinished:
        raise HTTPException(status_code=409, detail="Cet examen est déjà corrigé.")
    except SessionExpired:
        raise HTTPException(
            status_code=410, detail="Cet examen a expiré (24 h). Recommence-en un."
        )
    questions = session["questions"]
    if len(data.answers) != len(questions):
        raise HTTPException(status_code=422, detail="Nombre de réponses incorrect.")
    answers = [clean_text(a, MAX_ANSWER_CHARS) for a in data.answers]

    charge_ai_quota(user_id, path)
    try:
        results = grader(questions, answers)
    except Exception as e:
        logger.warning("Correction échouée : %s", type(e).__name__)
        results = None
    if results is None:
        raise HTTPException(
            status_code=503,
            detail="La correction automatique est indisponible. Réessaie dans un moment.",
        )
    if not finish_session(session_id, path):
        raise HTTPException(status_code=409, detail="Cet examen est déjà corrigé.")

    note = final_score(results)
    save_mock_result(session["course_id"], note, path)
    exam = get_exam(session["course_id"], path)
    target = exam["target_grade"] if exam else 12
    return {
        "score": note,
        "target_grade": target,
        "reached": note >= target,
        "results": [
            {
                "question": q["question"],
                "points": q["points"],
                "score": r["score"],
                "comment": r["comment"],
                "model_answer": q["model_answer"],
            }
            for q, r in zip(questions, results)
        ],
    }


@app.get("/courses/{course_id}/mock-exams")
def mock_history(
    course_id: int,
    user_id: int = Depends(current_user),
    path: str = Depends(get_db_path),
):
    owned_course_or_404(user_id, course_id, path)
    return get_mock_results(course_id, path)