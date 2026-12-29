import logging
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.audit import audit_request_context
from app.config import Settings, get_settings
from app.database import get_db
from app.http_security import add_cors, security_headers
from app.observability import configure_logging, init_sentry, request_context
from slowapi.errors import RateLimitExceeded

from app.rate_limit import limiter, rate_limit_exceeded
from app.routes import documents
from app.routes.ai_agent import router as ai_agent_router
from app.routes.audit import router as audit_router
from app.routes.bank_accounts import router as bank_accounts_router
from app.routes.billing import router as billing_router
from app.routes.auth import router as auth_router
from app.routes.companies import router as companies_router
from app.routes.fiscal import router as fiscal_router
from app.routes.financial import router as financial_router
from app.routes.integrations import router as integrations_router
from app.routes.legal import router as legal_router
from app.routes.tax import router as tax_router
from app.routes.reconciliations import router as reconciliations_router
from app.routes.reports import router as reports_router
from app.routes.tenants import router as tenants_router
from app.routes.transactions import router as transactions_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    configure_logging(settings)
    init_sentry(settings)

    docs = settings.show_docs

    application = FastAPI(
        title="Agente de Conciliacao Bancaria IA",
        description="API para automacao de conciliacao bancaria",
        version="0.1.0",
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )

    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, rate_limit_exceeded)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # O formato padrão do Pydantic pode repetir senhas, tokens ou o
        # payload inteiro em "input". Devolva só localização e mensagem.
        detail = [{"loc": list(error["loc"]), "msg": error["msg"], "type": error["type"]}
                  for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})

    # Middlewares: o ultimo registrado e o mais externo.
    # Disponibiliza IP e user-agent para o registro de auditoria.
    application.middleware("http")(audit_request_context)
    # request_id, log de acesso e resposta genérica para erros.
    application.middleware("http")(request_context)
    # CORS também cobre erros tratados; segurança por fora inclui 500 e preflight.
    add_cors(application, settings)
    application.middleware("http")(security_headers(settings))

    application.include_router(documents.router)
    application.include_router(auth_router)
    application.include_router(legal_router)
    application.include_router(companies_router)
    application.include_router(reconciliations_router)
    application.include_router(transactions_router)
    application.include_router(tenants_router)
    application.include_router(audit_router)
    application.include_router(bank_accounts_router)
    application.include_router(fiscal_router)
    application.include_router(financial_router)
    application.include_router(integrations_router)
    application.include_router(tax_router)
    application.include_router(ai_agent_router)
    application.include_router(reports_router)
    application.include_router(billing_router)

    # Interface web (SPA estatica). A API continua nas rotas acima.
    web_dir = Path(__file__).parent / "web"
    application.mount("/app", StaticFiles(directory=web_dir, html=True), name="web")

    @application.get("/", include_in_schema=False)
    def raiz():
        return RedirectResponse("/app/")

    @application.get("/health", tags=["Saude"])
    def verificar_sistema():
        """Processo no ar (liveness)."""
        return {
            "status": "ok",
            "mensagem": "API funcionando corretamente",
        }

    @application.get("/health/ready", tags=["Saude"])
    def verificar_prontidao(db: Session = Depends(get_db)):
        """Pronto para receber trafego: banco respondendo (readiness)."""
        try:
            db.execute(text("SELECT 1"))
        except Exception:
            logging.getLogger("app.health").exception("Banco indisponivel")
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "database": "error"},
            )

        return {"status": "ok", "database": "ok"}

    return application


app = create_app()
