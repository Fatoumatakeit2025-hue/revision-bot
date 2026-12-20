import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from api import app, get_db_path
from db.database import init_db
from services.security import (
    hash_password, verify_password, validate_username, validate_password,
)


@pytest.fixture()
def client():
    path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(path)
    app.dependency_overrides[get_db_path] = lambda: path
    yield TestClient(app)
    app.dependency_overrides.clear()


def inscrire(client, username="alice_01", password="un-bon-mot-de-passe"):
    return client.post("/auth/register", json={"username": username, "password": password})


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_hachage_et_verification():
    h = hash_password("un-bon-mot-de-passe")
    assert "un-bon-mot-de-passe" not in h
    assert h != hash_password("un-bon-mot-de-passe")  # sel aléatoire
    assert verify_password("un-bon-mot-de-passe", h)
    assert not verify_password("autre-mot-de-passe", h)


def test_validation_des_champs():
    assert validate_username("alice_01")
    assert not validate_username("al")
    assert not validate_username("alice@mail")
    assert validate_password("0123456789")
    assert not validate_password("court")


def test_inscription_puis_me(client):
    r = inscrire(client)
    assert r.status_code == 201
    token = r.json()["token"]
    me = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "alice_01"


def test_nom_deja_pris_sans_tenir_compte_des_majuscules(client):
    assert inscrire(client, "Alice_01").status_code == 201
    assert inscrire(client, "alice_01").status_code == 409


def test_mauvais_mot_de_passe(client):
    inscrire(client)
    r = client.post("/auth/login", json={"username": "alice_01", "password": "mauvais-mot-de-passe"})
    assert r.status_code == 401


def test_connexion_reussie(client):
    inscrire(client)
    r = client.post("/auth/login", json={"username": "alice_01", "password": "un-bon-mot-de-passe"})
    assert r.status_code == 200
    assert "token" in r.json()


def test_me_sans_jeton(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer faux"}).status_code == 401


def test_deconnexion_invalide_le_jeton(client):
    token = inscrire(client).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/auth/logout", headers=headers).status_code == 200
    assert client.get("/me", headers=headers).status_code == 401