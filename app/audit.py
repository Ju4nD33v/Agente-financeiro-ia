"""
Registro de auditoria.

Uso: chame `record_event(db, ...)` ANTES do `db.commit()` da operacao,
para que a alteracao e o registro sejam gravados na mesma transacao.

IP e user-agent da requisicao sao capturados pelo middleware
`audit_request_context` (registrado em app/main.py).
"""

import uuid
from contextvars import ContextVar
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from app.models import AuditLog


_request_info: ContextVar[dict | None] = ContextVar(
    "audit_request_info",
    default=None,
)


async def audit_request_context(request: Request, call_next):
    token = _request_info.set(
        {
            "ip_address": request.client.host if request.client else None,
            "user_agent": (request.headers.get("user-agent") or "")[:300] or None,
        }
    )

    try:
        return await call_next(request)
    finally:
        _request_info.reset(token)


def record_event(
    db: Session,
    *,
    action: str,
    actor_user_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:

    info = _request_info.get() or {}

    event = AuditLog(
        tenant_id=tenant_id,
        company_id=company_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=jsonable_encoder(details) if details else None,
        ip_address=info.get("ip_address"),
        user_agent=info.get("user_agent"),
    )

    db.add(event)
    return event


def changes(before: dict, after: dict) -> dict:
    """Somente os campos que mudaram, no formato {campo: {de, para}}."""

    return {
        key: {"from": before.get(key), "to": after.get(key)}
        for key in after
        if before.get(key) != after.get(key)
    }
