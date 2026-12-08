
import hashlib
import secrets
import uuid

from datetime import datetime, timedelta, timezone

import jwt

from jwt.exceptions import InvalidTokenError

from pwdlib import PasswordHash

from fastapi import Depends, HTTPException, status

from fastapi.security import (
    HTTPBearer,
    HTTPAuthorizationCredentials
)

from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import User


_settings = get_settings()

JWT_SECRET_KEY = _settings.jwt_secret_key.get_secret_value()

JWT_ALGORITHM = _settings.jwt_algorithm

ACCESS_TOKEN_EXPIRE_MINUTES = _settings.access_token_expire_minutes


password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:

    return password_hash.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str
) -> bool:

    return password_hash.verify(
        plain_password,
        hashed_password
    )


def create_access_token(user_id: uuid.UUID, token_version: int = 0) -> str:

    now = datetime.now(timezone.utc)

    expiration = now + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )

    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": expiration,
        "type": "access",
        # Invalida todos os tokens do usuario ao sair de todas as sessoes
        # ou trocar a senha (users.token_version).
        "ver": token_version,
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM
    )

    return token


bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(
        bearer_scheme
    ),
    db: Session = Depends(get_db)
) -> User:

    authentication_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Token ausente, invalido ou expirado.",
        headers={"WWW-Authenticate": "Bearer"}
    )

    if credentials is None:
        raise authentication_error

    if credentials.scheme.lower() != "bearer":
        raise authentication_error

    try:

        payload = jwt.decode(
            credentials.credentials,
            JWT_SECRET_KEY,
            algorithms=[JWT_ALGORITHM],
            options={
                "require": ["exp", "sub", "type"]
            }
        )

        if payload.get("type") != "access":
            raise InvalidTokenError("Tipo de token invalido.")

        user_id = uuid.UUID(payload["sub"])

    except (InvalidTokenError, ValueError, TypeError):
        raise authentication_error

    user = db.get(User, user_id)

    if user is None or not user.is_active:
        raise authentication_error

    if int(payload.get("ver", 0)) != int(user.token_version or 0):
        raise authentication_error

    return user


def hash_token(token: str) -> str:
    """Tokens opacos (refresh, redefinicao de senha, convite) ficam so como hash."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_opaque_token() -> str:
    return secrets.token_urlsafe(48)
