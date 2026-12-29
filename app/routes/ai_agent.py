"""Assistente conversacional (Modulo 6): responde so com dados do sistema."""

import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import AgentMessage
from app.permissions import CompanyAccess, Role, require_company_access
from app.rate_limit import limiter
from app.schemas import AgentAnswerOut, AgentMessageOut, AgentQuestionIn
from app.services.agent import engine
from app.services.agent.tools import TOOLS
from app.services.ai.openai_client import AIServiceError
from app.services.ai.usage import record_ai_usage
from app.services.billing import check_quota


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/ai-agent", tags=["Agente de IA"])
plan_viewer = require_company_access(Role.user, feature="agente_ia")

HISTORY_MESSAGES = 10
# Cliente HTTP injetavel nos testes.
ai_http_client = None


def _history(db, access, conversation_id) -> list[dict]:
    messages = db.scalars(
        select(AgentMessage).where(
            AgentMessage.company_id == access.company_id,
            AgentMessage.user_id == access.user.id,
            AgentMessage.conversation_id == conversation_id,
        ).order_by(AgentMessage.created_at.desc()).limit(HISTORY_MESSAGES)
    ).all()
    return [{"role": m.role, "content": m.content} for m in reversed(messages)]


@router.get("/capabilities")
def capabilities(access: CompanyAccess = Depends(plan_viewer)):
    settings = get_settings()
    return {
        "engine": "llm" if settings.ai_agent_enabled else "rules",
        "tools": [{"name": name, "description": spec[1]} for name, spec in TOOLS.items()],
        "help": engine.HELP,
    }


@router.post("/ask", response_model=AgentAnswerOut)
@limiter.limit("30/minute")
def ask(
    request: Request,
    payload: AgentQuestionIn,
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    conversation_id = payload.conversation_id or uuid.uuid4()

    if payload.conversation_id is not None:
        owner = db.scalar(
            select(func.count(AgentMessage.id)).where(
                AgentMessage.conversation_id == conversation_id,
                AgentMessage.company_id == access.company_id,
                AgentMessage.user_id == access.user.id,
            )
        )
        if not owner:
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")

    history = _history(db, access, conversation_id)
    result = None

    if settings.ai_agent_enabled:
        check_quota(db, access.company.tenant_id, "ai_requests_per_month")
        try:
            result = engine.answer_with_llm(
                db, access.company, payload.question, history, settings, client=ai_http_client,
            )
            record_ai_usage(
                db, feature="agent", status="succeeded", model=settings.openai_model,
                company_id=access.company_id, user_id=access.user.id,
                input_tokens=result.input_tokens, output_tokens=result.output_tokens,
            )
        except AIServiceError as error:
            logger.warning("Agente com IA indisponivel; usando regras: %s", error)
            record_ai_usage(
                db, feature="agent", status="failed", model=settings.openai_model,
                company_id=access.company_id, user_id=access.user.id,
                input_tokens=getattr(error, "input_tokens", 0),
                output_tokens=getattr(error, "output_tokens", 0), error=str(error),
            )
            result = None

    if result is None:
        result = engine.answer_with_rules(db, access.company, payload.question)

    db.add(AgentMessage(
        company_id=access.company_id, user_id=access.user.id, conversation_id=conversation_id,
        role="user", content=payload.question,
    ))
    db.flush()
    message = AgentMessage(
        company_id=access.company_id, user_id=access.user.id, conversation_id=conversation_id,
        role="assistant", content=result.answer, tools_used=result.tools_used, engine=result.engine,
    )
    db.add(message)
    db.commit()
    db.refresh(message)

    return {
        "conversation_id": conversation_id, "message_id": message.id, "answer": result.answer,
        "engine": result.engine, "tools_used": result.tools_used,
        "data": json.loads(json.dumps(result.data, default=str)),
    }


@router.get("/conversations")
def list_conversations(
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(AgentMessage.conversation_id, func.min(AgentMessage.created_at), func.max(AgentMessage.created_at),
               func.count(AgentMessage.id))
        .where(AgentMessage.company_id == access.company_id, AgentMessage.user_id == access.user.id)
        .group_by(AgentMessage.conversation_id)
        .order_by(func.max(AgentMessage.created_at).desc())
        .limit(50)
    ).all()
    return [
        {"conversation_id": cid, "started_at": first, "last_message_at": last, "messages": count}
        for cid, first, last, count in rows
    ]


@router.get("/conversations/{conversation_id}", response_model=list[AgentMessageOut])
def get_conversation(
    conversation_id: uuid.UUID,
    limit: int = Query(200, ge=1, le=500),
    access: CompanyAccess = Depends(plan_viewer),
    db: Session = Depends(get_db),
):
    messages = db.scalars(
        select(AgentMessage).where(
            AgentMessage.company_id == access.company_id,
            AgentMessage.user_id == access.user.id,
            AgentMessage.conversation_id == conversation_id,
        ).order_by(AgentMessage.created_at).limit(limit)
    ).all()
    if not messages:
        raise HTTPException(status_code=404, detail="Conversa não encontrada.")
    return messages
