import os
import tempfile
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from api import app, get_db_path
from db.database import init_db


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    yield TestClient(app)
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


def examen(jours, note=14, heures=2):
    return {
        "exam_date": (date.today() + timedelta(days=jours)).isoformat(),
        "target_grade": note,
        "hours_per_day": heures,
    }


def test_enregistrer_et_lire_l_examen(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    r = client.put(f"/courses/{cid}/exam", json=examen(10), headers=h)
    assert r.status_code == 200
    assert r.json()["days_left"] == 10
    assert len(r.json()["schedule"]) == 11
    assert r.json()["plan"]["nb_fiches"] >= 5
    lu = client.get(f"/courses/{cid}/exam", headers=h)
    assert lu.status_code == 200
    assert lu.json()["target_grade"] == 14


def test_lecture_sans_examen(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert client.get(f"/courses/{cid}/exam", headers=h).status_code == 404


def test_date_passee_refusee(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert client.put(f"/courses/{cid}/exam", json=examen(-1), headers=h).status_code == 422


def test_date_trop_lointaine_refusee(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert client.put(f"/courses/{cid}/exam", json=examen(400), headers=h).status_code == 422


def test_note_invalide_refusee(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    assert client.put(f"/courses/{cid}/exam", json=examen(10, note=25), headers=h).status_code == 422


def test_examen_d_un_autre_utilisateur(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    cid = creer_cours(client, alice)
    assert client.put(f"/courses/{cid}/exam", json=examen(10), headers=bob).status_code == 404
    assert client.get(f"/courses/{cid}/exam", headers=bob).status_code == 404


def test_programme_du_jour(client):
    h = creer_compte(client, "alice_01")
    cid = creer_cours(client, h)
    client.post(
        f"/courses/{cid}/flashcards",
        json={"cards": [{"question": "Q ?", "answer": "R"}]},
        headers=h,
    )
    client.put(f"/courses/{cid}/exam", json=examen(10), headers=h)
    prog = client.get("/today", headers=h).json()
    assert len(prog) == 1
    assert prog[0]["course_id"] == cid
    assert prog[0]["title"] == "Réseaux"
    assert prog[0]["due"] == 1
    assert prog[0]["days_left"] == 10
    assert prog[0]["today"]["days_left"] == 10


def test_programme_du_jour_isole(client):
    alice = creer_compte(client, "alice_01")
    bob = creer_compte(client, "bob_02")
    creer_cours(client, alice)
    assert client.get("/today", headers=bob).json() == []