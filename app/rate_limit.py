"""
Limite de tentativas por IP (slowapi).

- Limites lidos da configuracao a cada requisicao (LOGIN_RATE_LIMIT,
  REGISTER_RATE_LIMIT).
- Armazenamento em memoria por padrao; com mais de um processo use
  RATE_LIMIT_STORAGE_URI=redis://...
- Atras de proxy, o IP real so chega se o uvicorn rodar com
  --proxy-headers e --forwarded-allow-ips (ver Dockerfile).
"""

import logging

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.config import get_settings


logger = logging.getLogger(__name__)

_settings = get_settings()

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=_settings.rate_limit_storage_uri,
    enabled=_settings.rate_limit_enabled,
)


def login_limit() -> str:
    return get_settings().login_rate_limit


def register_limit() -> str:
    return get_settings().register_rate_limit


def rate_limit_exceeded(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    logger.warning(
        "Limite de tentativas excedido",
        extra={"path": request.url.path, "limit": str(exc.limit.limit)},
    )

    # Janela do limite violado (ex.: 60 para "10/minute").
    retry_after = exc.limit.limit.get_expiry()

    return JSONResponse(
        status_code=429,
        content={"detail": "Muitas tentativas. Aguarde e tente novamente."},
        headers={"Retry-After": str(retry_after)},
    )
