"""Registro de consumo de IA (custos, auditoria e limites dos planos)."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AIUsageLog


def record_ai_usage(
    db: Session,
    *,
    feature: str,
    status: str,
    model: str | None = None,
    company_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    entity_id: uuid.UUID | None = None,
    error: str | None = None,
) -> AIUsageLog:
    """Grava na transacao corrente (a organizacao vem da sessao)."""

    log = AIUsageLog(
        feature=feature,
        status=status,
        model=model,
        company_id=company_id,
        user_id=user_id,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        entity_id=entity_id,
        error=(error or None) and error[:300],
    )
    db.add(log)
    return log


def usage_summary(db: Session, since) -> dict:
    rows = db.execute(
        select(
            AIUsageLog.feature,
            func.count(),
            func.coalesce(func.sum(AIUsageLog.input_tokens), 0),
            func.coalesce(func.sum(AIUsageLog.output_tokens), 0),
        )
        .where(AIUsageLog.created_at >= since, AIUsageLog.status == "succeeded")
        .group_by(AIUsageLog.feature)
    ).all()
    return {
        feature: {"requests": count, "input_tokens": int(inp), "output_tokens": int(out)}
        for feature, count, inp, out in rows
    }
