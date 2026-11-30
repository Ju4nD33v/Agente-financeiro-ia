"""
Logs estruturados, identificador de requisicao e erros inesperados.

- Toda requisicao recebe um X-Request-ID (o do cliente/proxy, se valido,
  ou um novo), devolvido na resposta e presente em todos os logs.
- Erros nao tratados viram 500 com mensagem generica e o request_id;
  detalhes ficam apenas no log.
- Nao registra corpo, query string nem cabecalhos (dados financeiros
  e tokens).
"""

import json
import logging
import re
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import JSONResponse

from app.config import Settings


request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,64}")

_STANDARD_ATTRS = set(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"message", "asctime"}

access_logger = logging.getLogger("app.access")
error_logger = logging.getLogger("app.errors")


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.fromtimestamp(
                record.created, tz=timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value

        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())

    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"
        ))

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level)

    # O log de acesso proprio substitui o do uvicorn.
    logging.getLogger("uvicorn.access").disabled = True


def _incoming_request_id(request: Request) -> str:
    value = request.headers.get("x-request-id", "")
    if _VALID_REQUEST_ID.fullmatch(value):
        return value
    return uuid.uuid4().hex


async def request_context(request: Request, call_next):
    request_id = _incoming_request_id(request)
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    status_code = 500

    try:
        try:
            response = await call_next(request)
            status_code = response.status_code

        except Exception:
            error_logger.exception(
                "Erro nao tratado",
                extra={"method": request.method, "path": request.url.path},
            )
            response = JSONResponse(
                status_code=500,
                content={
                    "detail": "Erro interno. Informe o codigo ao suporte.",
                    "request_id": request_id,
                },
            )

        response.headers["X-Request-ID"] = request_id
        return response

    finally:
        access_logger.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
        request_id_var.reset(token)


# ---------------------------------------------------------------- Sentry

_SENSITIVE_HEADERS = {"authorization", "cookie", "x-company-id"}


def _scrub_event(event, hint):
    """Remove cabecalhos sensiveis antes de enviar ao Sentry."""

    request = event.get("request") or {}
    headers = request.get("headers") or {}

    if isinstance(headers, dict):
        request["headers"] = {
            key: ("[removido]" if key.lower() in _SENSITIVE_HEADERS else value)
            for key, value in headers.items()
        }

    request.pop("data", None)
    request.pop("cookies", None)
    request.pop("query_string", None)

    return event


def init_sentry(settings: Settings) -> bool:
    """Ativa o Sentry somente com SENTRY_DSN definido."""

    if not settings.sentry_dsn:
        return False

    import sentry_sdk

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.environment,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        # Dados financeiros e tokens nao saem do servidor.
        send_default_pii=False,
        max_request_body_size="never",
        include_local_variables=False,
        before_send=_scrub_event,
    )

    return True
