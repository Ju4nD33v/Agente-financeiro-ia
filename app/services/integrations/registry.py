"""Catalogo de conectores e execucao de teste/sincronizacao."""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.config import get_settings
from app.crypto import CredentialsError, decrypt_json
from app.models import Company, Integration
from app.services.integrations.base import Connector, IntegrationContext, IntegrationError, SyncResult
from app.services.integrations.erp.connector import ERPConnector
from app.services.integrations.nfe.connector import FiscalXMLConnector, NFSeNacionalConnector
from app.services.integrations.open_finance.connector import OpenFinanceConnector
from app.services.integrations.receita_federal.client import ReceitaFederalCBSConnector


CONNECTORS: dict[str, type[Connector]] = {
    cls.provider: cls
    for cls in (
        ReceitaFederalCBSConnector,
        OpenFinanceConnector,
        FiscalXMLConnector,
        NFSeNacionalConnector,
        ERPConnector,
    )
}

# Transportes HTTP injetados nos testes (provider -> httpx transport).
TEST_TRANSPORTS: dict = {}


def catalog() -> list[dict]:
    return [cls.describe() for cls in CONNECTORS.values()]


def get_connector_class(provider: str) -> type[Connector]:
    try:
        return CONNECTORS[provider]
    except KeyError:
        raise IntegrationError("Provedor de integração desconhecido.")


def build_connector(
    db: Session, integration: Integration, company: Company, *, user_id=None, storage=None,
) -> Connector:
    try:
        credentials = decrypt_json(integration.encrypted_credentials) if integration.encrypted_credentials else {}
    except CredentialsError:
        raise IntegrationError("Não foi possível ler as credenciais. Cadastre-as novamente.")
    context = IntegrationContext(
        db=db, integration=integration, company=company, credentials=credentials,
        settings=get_settings(), user_id=user_id,
        transport=TEST_TRANSPORTS.get(integration.provider), storage=storage,
    )
    return get_connector_class(integration.provider)(context)


def run_sync(db: Session, integration: Integration, company: Company, *, user_id=None, storage=None) -> SyncResult:
    """Sincroniza e registra o resultado na integracao (sem commit)."""

    integration.last_sync_at = datetime.now(timezone.utc)
    try:
        connector = build_connector(db, integration, company, user_id=user_id, storage=storage)
        result = connector.sync()
    except IntegrationError as error:
        integration.last_sync_status = "failed"
        integration.last_error = str(error)[:500]
        integration.status = "error"
        raise
    integration.last_sync_status = "succeeded"
    integration.last_error = None
    integration.status = "active"
    return result
