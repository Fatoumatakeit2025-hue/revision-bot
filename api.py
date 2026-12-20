from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from db.accounts import (
    UsernameTaken, create_account, get_username, login, logout, user_for_token,
)
from db.database import DB_PATH, init_db
from services.security import (
    MAX_PASSWORD, MIN_PASSWORD, validate_password, validate_username,
)


@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(title="Assistant de révisions", lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)


class Credentials(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


def get_db_path():
    return DB_PATH


def bearer_token(creds: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if creds is None:
        raise HTTPException(status_code=401, detail="Connexion requise.")
    return creds.credentials


def current_user(token: str = Depends(bearer_token), path: str = Depends(get_db_path)):
    user_id = user_for_token(token, path)
    if user_id is None:
        raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
    return user_id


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