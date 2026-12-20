import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from api import app, get_answerer, get_db_path, get_generator
from db.database import init_db


def panne(question, courses):
    raise RuntimeError("IA en panne")


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    app.dependency_overrides[get_answerer] = lambda: (lambda q, courses: "Réponse de test")
    app.dependency_overrides[get_generator] = lambda: (
        lambda text, n=5: [{"question": "Q ?", "answer": "R"}]
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def creer_compte(client, nom):
    r = client.post(
        "/auth/register", json={"username": nom, "password": "un-bon-mot-de-passe"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def creer_cours(client, headers, titre="Réseaux", contenu="TCP est fiable."):
    r = client.post("/courses", json={"title": titre, "content": contenu}, headers=headers)
    return r.json()["id"]


def test_courses_sans_connexion(client):
    assert client.get("/courses").status_code == 401


def test_creer_et_lister_un_cours(client):
    h = creer_compte(client, "alice_01")
    creer_cours(client, h)
    cours = client.get("/courses", headers=h).json()
    assert [c["title"] for c in cours] == ["Réseaux"]


def test_isolation_entre_utilisateurs(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid = creer_cours(client, alice)
    assert client.get("/courses", headers=bob).json() == []
    assert client.get(f"/courses/{cid}", headers=bob).status_code == 404
    assert client.get(f"/courses/{cid}/due", headers=bob).status_code == 404
    r = client.post(f"/courses/{cid}/ask", json={"question": "Q ?"}, headers=bob)
    assert r.status_code == 404


def test_titre_vide_refuse(client):
    h = creer_compte(client, "alice_01")
    r = client.post("/courses", json={"title": "   ", "content": "x"}, headers=h)
    assert r.status_code == 422


def test_generation_puis_sauvegarde_des_fiches(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    gen = client.post(f"/courses/{cid}/flashcards/generate", headers=h)
    assert gen.status_code == 200
    cartes = gen.json()["cards"]
    assert cartes == [{"question": "Q ?", "answer": "R"}]
    saved = client.post(f"/courses/{cid}/flashcards", json={"cards": cartes}, headers=h)
    assert saved.json() == {"saved": 1}
    assert len(client.get(f"/courses/{cid}/due", headers=h).json()) == 1


def test_revision_planifie_la_prochaine_date(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    client.post(
        f"/courses/{cid}/flashcards",
        json={"cards": [{"question": "Q ?", "answer": "R"}]},
        headers=h,
    )
    carte = client.get(f"/courses/{cid}/due", headers=h).json()[0]
    r = client.post(f"/questions/{carte['id']}/review", json={"success": True}, headers=h)
    assert r.status_code == 200
    assert r.json()["level"] == 1
    assert client.get(f"/courses/{cid}/due", headers=h).json() == []


def test_fiche_d_un_autre_utilisateur(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid = creer_cours(client, alice)
    client.post(
        f"/courses/{cid}/flashcards",
        json={"cards": [{"question": "Q ?", "answer": "R"}]},
        headers=alice,
    )
    carte = client.get(f"/courses/{cid}/due", headers=alice).json()[0]
    r = client.post(f"/questions/{carte['id']}/review", json={"success": True}, headers=bob)
    assert r.status_code == 404


def test_question_repond_avec_l_ia(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    r = client.post(f"/courses/{cid}/ask", json={"question": "Que fait TCP ?"}, headers=h)
    assert r.json() == {"answer": "Réponse de test", "source": "ai"}


def test_question_repli_sur_la_recherche(client):
    app.dependency_overrides[get_answerer] = lambda: panne
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h, "Graphes", "Dijkstra calcule les plus courts chemins.")
    r = client.post(f"/courses/{cid}/ask", json={"question": "Que fait Dijkstra ?"}, headers=h)
    assert r.json()["source"] == "search"
    assert "Dijkstra" in r.json()["answer"]


def test_cours_sans_texte_pas_de_fiches(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h, "Vide", "")
    r = client.post(f"/courses/{cid}/flashcards/generate", headers=h)
    assert r.status_code == 422