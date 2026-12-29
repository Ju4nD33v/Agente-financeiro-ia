"""Integracoes: catalogo, cadastro com credenciais cifradas, teste e sincronizacao (Modulo 8)."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.crypto import decrypt_json, encrypt_json, mask_secret
from app.database import get_db
from app.models import BankAccount, Integration, IntegrationLog
from app.permissions import CompanyAccess, Role, company_member, company_viewer, require_company_access
from app.routes import documents as documents_routes
from app.schemas import (
    IntegrationIn,
    IntegrationLogOut,
    IntegrationOut,
    IntegrationUpdateIn,
    SyncResultOut,
)
from app.services.billing import INTEGRATION_FEATURES, check_quota, require_subscription
from app.services.integrations import registry
from app.services.integrations.base import IntegrationError


router = APIRouter(prefix="/integrations", tags=["Integrações"])
company_admin = require_company_access(Role.admin)
company_admin_deactivate = require_company_access(Role.admin, check_payment=False)

# Chaves de configuracao que nunca devem receber segredos.
FORBIDDEN_CONFIG_KEYS = {"password", "senha", "secret", "client_secret", "token", "api_key", "apikey"}


def _audit(db, access, action, integration_id, details=None):
    record_event(
        db, action=action, actor_user_id=access.user.id, tenant_id=access.company.tenant_id,
        company_id=access.company_id, entity_type="integration", entity_id=integration_id,
        details=details,
    )


def _out(integration: Integration) -> dict:
    cls = registry.CONNECTORS.get(integration.provider)
    secret_names = {f.name for f in cls.credential_fields if f.secret} if cls else set()
    try:
        credentials = decrypt_json(integration.encrypted_credentials)
    except Exception:
        credentials = {}
    masked = {
        key: (mask_secret(value) if key in secret_names or key not in _public(cls) else value)
        for key, value in credentials.items()
    }
    # Certificado: so indica que existe.
    if "certificate_pfx_base64" in masked:
        masked["certificate_pfx_base64"] = "cadastrado"
    return {
        "id": integration.id, "company_id": integration.company_id, "provider": integration.provider,
        "name": integration.name, "status": integration.status, "config": integration.config,
        "bank_account_id": integration.bank_account_id, "credentials": masked,
        "sync_cursor": integration.sync_cursor, "last_sync_at": integration.last_sync_at,
        "last_sync_status": integration.last_sync_status, "last_error": integration.last_error,
        "created_at": integration.created_at,
    }


def _public(cls) -> set[str]:
    return {f.name for f in cls.credential_fields if not f.secret} if cls else set()


def _validate_payload(db, access, provider, credentials, config, bank_account_id):
    require_subscription(db, access.company.tenant_id, INTEGRATION_FEATURES.get(provider))
    try:
        cls = registry.get_connector_class(provider)
    except IntegrationError as error:
        raise HTTPException(status_code=422, detail=str(error))

    allowed = {f.name for f in cls.credential_fields}
    unknown = set(credentials) - allowed
    if unknown:
        raise HTTPException(status_code=422, detail="Credenciais desconhecidas: " + ", ".join(sorted(unknown)))

    if any(key.lower() in FORBIDDEN_CONFIG_KEYS for key in config):
        raise HTTPException(status_code=422, detail="Segredos devem ir em 'credentials', não em 'config'.")
    if config.get("sandbox") and not cls.supports_sandbox:
        raise HTTPException(status_code=422, detail="Este provedor não possui modo de demonstração.")

    if bank_account_id is not None:
        account = db.scalar(select(BankAccount).where(
            BankAccount.id == bank_account_id, BankAccount.company_id == access.company_id
        ))
        if account is None:
            raise HTTPException(status_code=422, detail="Conta bancária não encontrada nesta empresa.")
    return cls


def _get(db, access, integration_id, lock=False) -> Integration:
    query = select(Integration).where(
        Integration.id == integration_id, Integration.company_id == access.company_id
    )
    if lock:
        query = query.with_for_update()
    integration = db.scalar(query)
    if integration is None:
        raise HTTPException(status_code=404, detail="Integração não encontrada.")
    return integration


@router.get("/providers")
def list_providers(access: CompanyAccess = Depends(company_viewer)):
    return registry.catalog()


@router.post("", response_model=IntegrationOut, status_code=201)
def create_integration(
    payload: IntegrationIn,
    access: CompanyAccess = Depends(company_admin),
    db: Session = Depends(get_db),
):
    _validate_payload(db, access, payload.provider, payload.credentials, payload.config, payload.bank_account_id)
    check_quota(db, access.company.tenant_id, "integrations")

    integration = Integration(
        id=uuid.uuid4(), company_id=access.company_id, provider=payload.provider,
        name=payload.name, status="active",
        encrypted_credentials=encrypt_json(payload.credentials) if payload.credentials else None,
        config=payload.config, bank_account_id=payload.bank_account_id, created_by=access.user.id,
    )
    db.add(integration)
    db.flush()
    _audit(db, access, "integration.created", integration.id, {
        "provider": payload.provider, "credential_fields": sorted(payload.credentials),
    })
    db.commit()
    db.refresh(integration)
    return _out(integration)


@router.get("", response_model=list[IntegrationOut])
def list_integrations(access: CompanyAccess = Depends(company_viewer), db: Session = Depends(get_db)):
    integrations = db.scalars(
        select(Integration).where(Integration.company_id == access.company_id)
        .order_by(Integration.created_at)
    ).all()
    return [_out(i) for i in integrations]


@router.get("/{integration_id}", response_model=IntegrationOut)
def get_integration(
    integration_id: uuid.UUID,
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    return _out(_get(db, access, integration_id))


@router.patch("/{integration_id}", response_model=IntegrationOut)
def update_integration(
    integration_id: uuid.UUID,
    payload: IntegrationUpdateIn,
    access: CompanyAccess = Depends(company_admin),
    db: Session = Depends(get_db),
):
    integration = _get(db, access, integration_id, lock=True)
    fields = payload.model_fields_set
    _validate_payload(
        db, access, integration.provider, payload.credentials or {},
        payload.config if payload.config is not None else {},
        payload.bank_account_id if "bank_account_id" in fields else None,
    )

    changed = []
    if payload.name is not None:
        integration.name = payload.name
        changed.append("name")
    if payload.config is not None:
        integration.config = payload.config
        changed.append("config")
    if "bank_account_id" in fields:
        integration.bank_account_id = payload.bank_account_id
        changed.append("bank_account_id")
    if payload.credentials:
        current = decrypt_json(integration.encrypted_credentials) if integration.encrypted_credentials else {}
        current.update(payload.credentials)
        integration.encrypted_credentials = encrypt_json(current)
        changed.append("credentials")
    if payload.status is not None:
        if payload.status == "active" and integration.status == "inactive":
            check_quota(db, access.company.tenant_id, "integrations")
        integration.status = payload.status
        changed.append("status")

    _audit(db, access, "integration.updated", integration.id, {
        "fields": changed, "credential_fields": sorted(payload.credentials or {}),
    })
    db.commit()
    db.refresh(integration)
    return _out(integration)


@router.post("/{integration_id}/deactivate", response_model=IntegrationOut)
def deactivate_integration(
    integration_id: uuid.UUID,
    access: CompanyAccess = Depends(company_admin_deactivate),
    db: Session = Depends(get_db),
):
    integration = _get(db, access, integration_id, lock=True)
    integration.status = "inactive"
    # Credenciais apagadas: reativar exige cadastra-las de novo.
    integration.encrypted_credentials = None
    _audit(db, access, "integration.deactivated", integration.id)
    db.commit()
    db.refresh(integration)
    return _out(integration)


@router.post("/{integration_id}/test")
def test_integration(
    integration_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    integration = _get(db, access, integration_id)
    require_subscription(db, access.company.tenant_id, INTEGRATION_FEATURES.get(integration.provider))
    try:
        connector = registry.build_connector(db, integration, access.company, user_id=access.user.id, storage=documents_routes.storage)
        result = connector.test_connection()
    except IntegrationError as error:
        _audit(db, access, "integration.test_failed", integration.id, {"error": str(error)[:200]})
        db.commit()
        raise HTTPException(status_code=502, detail=str(error))
    _audit(db, access, "integration.tested", integration.id)
    db.commit()
    return result


@router.post("/{integration_id}/sync", response_model=SyncResultOut)
def sync_integration(
    integration_id: uuid.UUID,
    access: CompanyAccess = Depends(company_member),
    db: Session = Depends(get_db),
):
    integration = _get(db, access, integration_id, lock=True)
    if integration.status == "inactive":
        raise HTTPException(status_code=409, detail="Integração inativa.")
    require_subscription(db, access.company.tenant_id, INTEGRATION_FEATURES.get(integration.provider))
    if integration.provider in ("open_finance", "nfe", "nfse_nacional", "erp_generic"):
        check_quota(db, access.company.tenant_id, "documents_per_month")

    try:
        result = registry.run_sync(db, integration, access.company, user_id=access.user.id, storage=documents_routes.storage)
    except IntegrationError as error:
        _audit(db, access, "integration.sync_failed", integration.id, {"error": str(error)[:200]})
        # Mantem os logs das chamadas e o estado de erro.
        db.commit()
        raise HTTPException(status_code=502, detail=str(error))

    _audit(db, access, "integration.synced", integration.id, {
        "records": result.records, "created": result.created,
        "updated": result.updated, "skipped": result.skipped,
    })
    db.commit()
    return {
        "integration_id": integration.id, "status": integration.last_sync_status,
        "records": result.records, "created": result.created, "updated": result.updated,
        "skipped": result.skipped, "details": result.details,
    }


@router.get("/{integration_id}/logs", response_model=list[IntegrationLogOut])
def integration_logs(
    integration_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=500),
    access: CompanyAccess = Depends(company_viewer),
    db: Session = Depends(get_db),
):
    _get(db, access, integration_id)
    return db.scalars(
        select(IntegrationLog).where(IntegrationLog.integration_id == integration_id)
        .order_by(IntegrationLog.created_at.desc()).limit(limit)
    ).all()
