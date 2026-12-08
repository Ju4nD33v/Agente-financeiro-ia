"""Cabecalhos de seguranca HTTP aplicados a todas as respostas."""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings


# Paginas da documentacao interativa carregam scripts de CDN.
DOCS_PATHS = ("/docs", "/redoc")

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}

API_CSP = "default-src 'none'; frame-ancestors 'none'"

# Interface web (app/web): somente recursos do proprio servidor.
WEB_PATH = "/app"
WEB_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

HSTS = "max-age=63072000; includeSubDomains"


def security_headers(settings: Settings):

    async def middleware(request: Request, call_next):
        response = await call_next(request)

        for name, value in BASE_HEADERS.items():
            response.headers.setdefault(name, value)

        path = request.url.path
        if path == WEB_PATH or path.startswith(WEB_PATH + "/"):
            response.headers.setdefault("Content-Security-Policy", WEB_CSP)
        elif not path.startswith(DOCS_PATHS):
            response.headers.setdefault("Content-Security-Policy", API_CSP)

        # Respostas contem dados financeiros: nao guardar em cache.
        response.headers.setdefault("Cache-Control", "no-store")

        # So faz sentido atras de HTTPS (producao).
        if settings.is_production:
            response.headers.setdefault("Strict-Transport-Security", HSTS)

        return response

    return middleware


def add_cors(app: FastAPI, settings: Settings) -> None:
    if not settings.cors_origins:
        return

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        # Autenticacao por cabecalho Authorization, sem cookies.
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Company-Id", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Content-Disposition"],
        max_age=600,
    )
