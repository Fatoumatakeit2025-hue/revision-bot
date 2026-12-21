import os
import sqlite3
import tempfile
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from api import app, get_db_path, get_exam_generator, get_exam_grader
from db.database import init_db

QUESTIONS = [
    {"question": "Q1", "model_answer": "R1", "points": 10},
    {"question": "Q2", "model_answer": "R2", "points": 10},
]
NOTES = [
    {"score": 10, "comment": "Bien"},
    {"score": 4, "comment": "Partiel"},
]


def panne(*args, **kwargs):
    raise RuntimeError("IA en panne")


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    app.dependency_overrides[get_exam_generator] = lambda: (lambda text, target: QUESTIONS)
    app.dependency_overrides[get_exam_grader] = lambda: (lambda questions, answers: NOTES)
    c = TestClient(app)
    c.db_path = path
    yield c
    app.dependency_overrides.clear()


def creer_compte(client, nom):
    r = client.post(
        "/auth/register", json={"username": nom, "password": "un-bon-mot-de-passe"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def creer_cours(client, headers, contenu="TCP est fiable."):
    r = client.post(
        "/courses", json={"title": "Réseaux", "content": contenu}, headers=headers
    )
    return r.json()["id"]


def demarrer(client, headers, cid):
    return client.post(f"/courses/{cid}/mock-exam", headers=headers)


def test_demarrage_masque_les_reponses_types(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    r = demarrer(client, h, cid)
    assert r.status_code == 201
    assert len(r.json()["questions"]) == 2
    assert "model_answer" not in r.text


def test_correction_et_note(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    r = client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a", "b"]}, headers=h)
    assert r.status_code == 200
    assert r.json()["score"] == 14
    assert r.json()["reached"] is True
    assert r.json()["results"][0]["model_answer"] == "R1"


def test_objectif_pris_dans_l_examen(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    exam = {
        "exam_date": (date.today() + timedelta(days=10)).isoformat(),
        "target_grade": 16,
        "hours_per_day": 2,
    }
    assert client.put(f"/courses/{cid}/exam", json=exam, headers=h).status_code == 200
    sid = demarrer(client, h, cid).json()["session_id"]
    r = client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a", "b"]}, headers=h)
    assert r.json()["target_grade"] == 16
    assert r.json()["reached"] is False


def test_historique_des_notes(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a", "b"]}, headers=h)
    historique = client.get(f"/courses/{cid}/mock-exams", headers=h).json()
    assert len(historique) == 1
    assert historique[0]["score"] == 14


def test_double_soumission_refusee(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    corps = {"answers": ["a", "b"]}
    assert client.post(f"/mock-exams/{sid}/submit", json=corps, headers=h).status_code == 200
    assert client.post(f"/mock-exams/{sid}/submit", json=corps, headers=h).status_code == 409


def test_nombre_de_reponses_incorrect(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    r = client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a"]}, headers=h)
    assert r.status_code == 422


def test_examen_d_un_autre_utilisateur(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid = creer_cours(client, alice)
    sid = demarrer(client, alice, cid).json()["session_id"]
    assert demarrer(client, bob, cid).status_code == 404
    r = client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a", "b"]}, headers=bob)
    assert r.status_code == 404
    assert client.get(f"/courses/{cid}/mock-exams", headers=bob).status_code == 404


def test_correction_indisponible_garde_la_session(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    corps = {"answers": ["a", "b"]}
    app.dependency_overrides[get_exam_grader] = lambda: panne
    assert client.post(f"/mock-exams/{sid}/submit", json=corps, headers=h).status_code == 503
    app.dependency_overrides[get_exam_grader] = lambda: (lambda questions, answers: NOTES)
    assert client.post(f"/mock-exams/{sid}/submit", json=corps, headers=h).status_code == 200


def test_ia_indisponible_a_la_creation(client):
    app.dependency_overrides[get_exam_generator] = lambda: panne
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert demarrer(client, h, cid).status_code == 503


def test_session_expiree(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    sid = demarrer(client, h, cid).json()["session_id"]
    conn = sqlite3.connect(client.db_path)
    conn.execute("UPDATE mock_sessions SET created_at = '2000-01-01T00:00:00'")
    conn.commit()
    conn.close()
    r = client.post(f"/mock-exams/{sid}/submit", json={"answers": ["a", "b"]}, headers=h)
    assert r.status_code == 410


def test_quota_applique(client, monkeypatch):
    monkeypatch.setenv("AI_USER_DAILY_LIMIT", "1")
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert demarrer(client, h, cid).status_code == 201
    assert demarrer(client, h, cid).status_code == 429


def test_cours_sans_texte(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h, contenu="")
    assert demarrer(client, h, cid).status_code == 422