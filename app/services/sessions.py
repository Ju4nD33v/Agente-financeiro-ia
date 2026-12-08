"""Sessoes: refresh tokens com rotacao e deteccao de reuso."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import get_settings
from app.models import RefreshToken, User
from app.security import ACCESS_TOKEN_EXPIRE_MINUTES, create_access_token, hash_token, new_opaque_token


INVALID = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Sessão inválida ou expirada. Entre novamente.",
    headers={"WWW-Authenticate": "Bearer"},
)


def _client(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    ip = request.client.host if request.client else None
    return ip, (request.headers.get("user-agent") or "")[:300] or None


def issue_tokens(db: Session, user: User, request: Request | None = None) -> tuple[dict, RefreshToken]:
    raw = new_opaque_token()
    ip, agent = _client(request)
    token = RefreshToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        expires_at=datetime.now(timezone.utc) + timedelta(days=get_settings().refresh_token_expire_days),
        ip_address=ip,
        user_agent=agent,
    )
    db.add(token)
    db.flush()
    return {
        "access_token": create_access_token(user.id, user.token_version or 0),
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "refresh_token": raw,
    }, token


def revoke_all(db: Session, user: User, *, bump_version: bool = True) -> int:
    """Encerra todas as sessoes: revoga refresh tokens e invalida access tokens."""
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if bump_version:
        user.token_version = (user.token_version or 0) + 1
    return result.rowcount or 0


def rotate(db: Session, raw: str, request: Request | None = None) -> dict:
    token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)).with_for_update()
    )
    if token is None:
        raise INVALID

    user = db.get(User, token.user_id)
    now = datetime.now(timezone.utc)

    if token.revoked_at is not None:
        # Token ja usado: possivel roubo. Encerra todas as sessoes do usuario.
        if token.replaced_by is not None and user is not None:
            revoke_all(db, user)
            record_event(db, action="auth.refresh_reuse_detected", actor_user_id=user.id,
                         entity_type="refresh_token", entity_id=token.id)
            db.commit()
        raise INVALID

    if token.expires_at <= now or user is None or not user.is_active:
        raise INVALID

    tokens, new = issue_tokens(db, user, request)
    token.revoked_at = now
    token.replaced_by = new.id
    return tokens
