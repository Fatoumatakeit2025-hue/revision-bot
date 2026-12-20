import os
import sqlite3
import tempfile

import pytest
from fastapi.testclient import TestClient

from api import app, get_db_path, get_qcm_generator
from db.database import init_db

QUESTIONS = [
    {"question": "Q1 ?", "options": ["A", "B", "C", "D"], "answer_index": 0},
    {"question": "Q2 ?", "options": ["A", "B", "C", "D"], "answer_index": 1},
    {"question": "Q3 ?", "options": ["A", "B", "C", "D"], "answer_index": 2},
]


def panne(text, n=5):
    raise RuntimeError("IA en panne")


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    app.dependency_overrides[get_qcm_generator] = lambda: (lambda text, n=5: QUESTIONS)
    c = TestClient(app)
    c.db_path = path
    yield c
    app.dependency_overrides.clear()


def creer_compte(client, nom):
    r = client.post(
        "/auth/register", json={"username": nom, "password": "un-bon-mot-de-passe"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def creer_cours(client, headers):
    r = client.post(
        "/courses", json={"title": "Réseaux", "content": "TCP est fiable."}, headers=headers
    )
    return r.json()["id"]


def creer_challenge(client, headers):
    cours = creer_cours(client, headers)
    r = client.post(f"/courses/{cours}/challenges", json={"n": 3, "days": 7}, headers=headers)
    return r.json()["id"], r.json()["code"]


def test_creation_donne_un_code(client):
    h = creer_compte(client, "alice_01")
    cours = creer_cours(client, h)
    r = client.post(f"/courses/{cours}/challenges", json={"n": 3, "days": 7}, headers=h)
    assert r.status_code == 201
    assert len(r.json()["code"]) == 8
    assert r.json()["nb_questions"] == 3


def test_rejoindre_masque_les_bonnes_reponses(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    _, code = creer_challenge(client, alice)
    r = client.post("/challenges/join", json={"code": code.lower()}, headers=bob)
    assert r.status_code == 200
    assert len(r.json()["questions"]) == 3
    assert "answer_index" not in r.text


def test_score_et_classement(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid, code = creer_challenge(client, alice)
    client.post("/challenges/join", json={"code": code}, headers=alice)
    client.post("/challenges/join", json={"code": code}, headers=bob)
    r1 = client.post(f"/challenges/{cid}/submit", json={"answers": [0, 1, 2]}, headers=alice)
    r2 = client.post(f"/challenges/{cid}/submit", json={"answers": [0, 0, 0]}, headers=bob)
    assert r1.json()["score"] == 3
    assert r1.json()["correct"] == [0, 1, 2]
    assert r2.json()["score"] == 1
    classement = client.get(f"/challenges/{cid}/leaderboard", headers=bob).json()
    assert [(c["rank"], c["username"], c["score"]) for c in classement] == [
        (1, "alice_01", 3),
        (2, "bob_02", 1),
    ]


def test_participation_unique(client):
    alice = creer_compte(client, "alice_01")
    cid, code = creer_challenge(client, alice)
    client.post("/challenges/join", json={"code": code}, headers=alice)
    client.post(f"/challenges/{cid}/submit", json={"answers": [0, 1, 2]}, headers=alice)
    r = client.post(f"/challenges/{cid}/submit", json={"answers": [0, 1, 2]}, headers=alice)
    assert r.status_code == 409


def test_code_invalide(client):
    bob = creer_compte(client, "bob_02")
    r = client.post("/challenges/join", json={"code": "AAAAAAAA"}, headers=bob)
    assert r.status_code == 404


def test_blocage_apres_trop_d_essais(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    _, code = creer_challenge(client, alice)
    for _ in range(10):
        r = client.post("/challenges/join", json={"code": "AAAAAAAA"}, headers=bob)
        assert r.status_code == 404
    r = client.post("/challenges/join", json={"code": code}, headers=bob)
    assert r.status_code == 429


def test_soumission_sans_avoir_rejoint(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid, _ = creer_challenge(client, alice)
    r = client.post(f"/challenges/{cid}/submit", json={"answers": [0, 1, 2]}, headers=bob)
    assert r.status_code == 404
    assert client.get(f"/challenges/{cid}/leaderboard", headers=bob).status_code == 404


def test_nombre_de_reponses_incorrect(client):
    alice = creer_compte(client, "alice_01")
    cid, code = creer_challenge(client, alice)
    client.post("/challenges/join", json={"code": code}, headers=alice)
    r = client.post(f"/challenges/{cid}/submit", json={"answers": [0]}, headers=alice)
    assert r.status_code == 422


def test_challenge_expire(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    _, code = creer_challenge(client, alice)
    conn = sqlite3.connect(client.db_path)
    conn.execute("UPDATE challenges SET expires_at = '2000-01-01T00:00:00'")
    conn.commit()
    conn.close()
    r = client.post("/challenges/join", json={"code": code}, headers=bob)
    assert r.status_code == 410


def test_creation_sur_le_cours_d_un_autre(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cours = creer_cours(client, alice)
    r = client.post(f"/courses/{cours}/challenges", json={"n": 3}, headers=bob)
    assert r.status_code == 404


def test_ia_indisponible(client):
    app.dependency_overrides[get_qcm_generator] = lambda: panne
    alice = creer_compte(client, "alice_01")
    cours = creer_cours(client, alice)
    r = client.post(f"/courses/{cours}/challenges", json={"n": 3}, headers=alice)
    assert r.status_code == 503