from fastapi import FastAPI

from app.audit import audit_request_context
from app.config import Settings, get_settings
from app.http_security import add_cors, security_headers
from app.observability import configure_logging, request_context
from slowapi.errors import RateLimitExceeded

from app.rate_limit import limiter, rate_limit_exceeded
from app.routes import documents
from app.routes.audit import router as audit_router
from app.routes.auth import router as auth_router
from app.routes.companies import router as companies_router
from app.routes.reconciliations import router as reconciliations_router
from app.routes.tenants import router as tenants_router
from app.routes.transactions import router as transactions_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    configure_logging(settings)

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

    # Middlewares: o ultimo registrado e o mais externo.
    # Disponibiliza IP e user-agent para o registro de auditoria.
    application.middleware("http")(audit_request_context)
    application.middleware("http")(security_headers(settings))
    # request_id, log de acesso e resposta generica para erros.
    application.middleware("http")(request_context)
    # CORS por fora de tudo: inclusive respostas de erro levam os cabecalhos.
    add_cors(application, settings)

    application.include_router(documents.router)
    application.include_router(auth_router)
    application.include_router(companies_router)
    application.include_router(reconciliations_router)
    application.include_router(transactions_router)
    application.include_router(tenants_router)
    application.include_router(audit_router)

    @application.get("/health")
    def verificar_sistema():
        return {
            "status": "ok",
            "mensagem": "API funcionando corretamente",
        }

    return application


app = create_app()
