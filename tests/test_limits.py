import os
import tempfile
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api import app, get_answerer, get_db_path, get_generator
from db.accounts import LoginLocked, create_account, login
from db.database import init_db
from services.quota import QuotaExceeded, register_user_call


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    app.dependency_overrides[get_answerer] = lambda: (lambda q, courses: "Réponse de test")
    app.dependency_overrides[get_generator] = lambda: (
        lambda text, n=5: [{"question": "Q ?", "answer": "R"}]
    )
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


def connexion(client, mdp, nom="alice_01"):
    return client.post("/auth/login", json={"username": nom, "password": mdp})


def test_quota_par_utilisateur(client):
    path = client.db_path
    jour = date(2026, 12, 20)
    register_user_call(1, path, jour, limit=2)
    register_user_call(1, path, jour, limit=2)
    with pytest.raises(QuotaExceeded):
        register_user_call(1, path, jour, limit=2)
    register_user_call(2, path, jour, limit=2)  # un autre utilisateur n'est pas touché
    register_user_call(1, path, jour + timedelta(days=1), limit=2)  # nouveau jour


def test_generation_refusee_quand_le_quota_est_atteint(client, monkeypatch):
    monkeypatch.setenv("AI_USER_DAILY_LIMIT", "1")
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert client.post(f"/courses/{cid}/flashcards/generate", headers=h).status_code == 200
    assert client.post(f"/courses/{cid}/flashcards/generate", headers=h).status_code == 429


def test_question_repli_quand_le_quota_est_atteint(client, monkeypatch):
    monkeypatch.setenv("AI_USER_DAILY_LIMIT", "1")
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    q = {"question": "Que fait TCP ?"}
    assert client.post(f"/courses/{cid}/ask", json=q, headers=h).json()["source"] == "ai"
    r = client.post(f"/courses/{cid}/ask", json=q, headers=h)
    assert r.json()["source"] == "search"


def test_quotas_independants(client, monkeypatch):
    monkeypatch.setenv("AI_USER_DAILY_LIMIT", "1")
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    ca = creer_cours(client, alice)
    cb = creer_cours(client, bob)
    assert client.post(f"/courses/{ca}/flashcards/generate", headers=alice).status_code == 200
    assert client.post(f"/courses/{ca}/flashcards/generate", headers=alice).status_code == 429
    assert client.post(f"/courses/{cb}/flashcards/generate", headers=bob).status_code == 200


def test_verrouillage_apres_5_mauvais_mots_de_passe(client):
    creer_compte(client, "alice_01")
    for _ in range(5):
        assert connexion(client, "mauvais-mot-de-passe").status_code == 401
    assert connexion(client, "un-bon-mot-de-passe").status_code == 429


def test_verrouillage_expire(client):
    path = client.db_path
    create_account("alice_01", "un-bon-mot-de-passe", path)
    t = datetime(2026, 12, 20, 12, 0)
    for _ in range(5):
        assert login("alice_01", "mauvais-mot-de-passe", path, now=t) is None
    with pytest.raises(LoginLocked):
        login("alice_01", "un-bon-mot-de-passe", path, now=t + timedelta(minutes=5))
    assert login(
        "alice_01", "un-bon-mot-de-passe", path, now=t + timedelta(minutes=16)
    ) is not None


def test_reussite_remet_le_compteur_a_zero(client):
    creer_compte(client, "alice_01")
    for _ in range(2):
        for _ in range(4):
            assert connexion(client, "mauvais-mot-de-passe").status_code == 401
        assert connexion(client, "un-bon-mot-de-passe").status_code == 200


def test_compte_inconnu_jamais_verrouille(client):
    for _ in range(8):
        assert connexion(client, "mauvais-mot-de-passe", "fantome_99").status_code == 401


def test_me_affiche_l_usage(client, monkeypatch):
    monkeypatch.setenv("AI_USER_DAILY_LIMIT", "5")
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    client.post(f"/courses/{cid}/flashcards/generate", headers=h)
    info = client.get("/me", headers=h).json()
    assert info["ai_calls_today"] == 1
    assert info["ai_daily_limit"] == 5