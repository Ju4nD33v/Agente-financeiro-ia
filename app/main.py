from fastapi import FastAPI

from app.audit import audit_request_context
from app.config import get_settings
from app.observability import configure_logging, request_context

from app.routes.reconciliations import router as reconciliations_router

from app.routes import documents

from app.routes.auth import router as auth_router

from app.routes.companies import router as companies_router

from app.routes.transactions import router as transactions_router

from app.routes.tenants import router as tenants_router

from app.routes.audit import router as audit_router

settings = get_settings()

configure_logging(settings)

app = FastAPI(
    title="Agente de Conciliacao Bancaria IA",
    description="API para automacao de conciliacao bancaria",
    version="0.1.0",
)


# Disponibiliza IP e user-agent para o registro de auditoria.
app.middleware("http")(audit_request_context)

# Mais externo (registrado por ultimo): request_id, log de acesso
# e resposta generica para erros nao tratados.
app.middleware("http")(request_context)


app.include_router(documents.router)

app.include_router(auth_router)

app.include_router(companies_router)

app.include_router(reconciliations_router)

app.include_router(transactions_router)

app.include_router(tenants_router)

app.include_router(audit_router)


@app.get("/health")
def verificar_sistema():

    return {
        "status": "ok",
        "mensagem": "API funcionando corretamente",
    }
