"""Infraestrutura comum dos conectores."""

import logging
import ssl
import tempfile
import time
import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Company, Integration, IntegrationLog


logger = logging.getLogger(__name__)


class IntegrationError(Exception):
    """Falha esperada da integracao, com mensagem segura para o usuario."""


@dataclass
class CredentialField:
    name: str
    label: str
    secret: bool = True
    required: bool = True


@dataclass
class SyncResult:
    records: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    details: dict = field(default_factory=dict)


@dataclass
class IntegrationContext:
    db: Session
    integration: Integration
    company: Company
    credentials: dict
    settings: Settings
    user_id: object = None
    transport: httpx.BaseTransport | None = None  # testes e modo sandbox
    storage: object = None

    @property
    def config(self) -> dict:
        return self.integration.config or {}


def safe_endpoint(url: str) -> str:
    """Caminho da URL sem query string (pode conter CPF/CNPJ ou tokens)."""
    parts = urlsplit(str(url))
    return f"{parts.netloc}{parts.path}"[:300]


class LoggedClient:
    """
    Cliente HTTP que registra cada chamada em integration_logs:
    metodo, endpoint (sem query), status, duracao. Nunca o corpo.
    """

    def __init__(self, context: IntegrationContext, client: httpx.Client, operation_prefix: str):
        self.context = context
        self.client = client
        self.prefix = operation_prefix

    def request(self, method: str, url: str, *, operation: str, records_key=None, **kwargs) -> httpx.Response:
        started = time.monotonic()
        status_code = None
        error = None
        try:
            response = self.client.request(method, url, **kwargs)
            status_code = response.status_code
            if response.status_code >= 400:
                error = f"HTTP {response.status_code}"
            return response
        except httpx.HTTPError as exc:
            error = type(exc).__name__
            raise IntegrationError(f"Falha de comunicação com o serviço externo ({error}).")
        finally:
            self.context.db.add(IntegrationLog(
                integration_id=self.context.integration.id,
                operation=f"{self.prefix}.{operation}"[:60],
                method=method,
                endpoint=safe_endpoint(url),
                status_code=status_code,
                duration_ms=int((time.monotonic() - started) * 1000),
                success=error is None,
                error=error,
                triggered_by=self.context.user_id,
            ))

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


@contextmanager
def client_certificate(credentials: dict):
    """
    Certificado digital A1 (PFX/P12 em base64) para mTLS, se informado.
    A chave privada so existe em arquivo temporario durante a chamada.
    """

    pfx_b64 = credentials.get("certificate_pfx_base64")
    if not pfx_b64:
        yield None
        return

    from cryptography.hazmat.primitives.serialization import (
        Encoding, NoEncryption, PrivateFormat, pkcs12,
    )

    try:
        key, cert, chain = pkcs12.load_key_and_certificates(
            base64.b64decode(pfx_b64),
            (credentials.get("certificate_password") or "").encode() or None,
        )
    except Exception:
        raise IntegrationError("Certificado digital inválido ou senha incorreta.")

    with tempfile.NamedTemporaryFile(suffix=".pem") as cert_file, \
            tempfile.NamedTemporaryFile(suffix=".key") as key_file:
        cert_file.write(cert.public_bytes(Encoding.PEM))
        for extra in chain or []:
            cert_file.write(extra.public_bytes(Encoding.PEM))
        key_file.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        cert_file.flush()
        key_file.flush()
        context = ssl.create_default_context()
        context.load_cert_chain(cert_file.name, key_file.name)
        yield context


@contextmanager
def http_client(context: IntegrationContext, *, base_url: str = "", mtls: bool = False, headers=None):
    timeout = context.settings.integration_request_timeout_seconds
    if context.transport is not None:
        with httpx.Client(base_url=base_url, transport=context.transport, timeout=timeout,
                          headers=headers) as client:
            yield client
        return

    with client_certificate(context.credentials if mtls else {}) as ssl_context:
        kwargs = {"verify": ssl_context} if ssl_context is not None else {}
        with httpx.Client(base_url=base_url, timeout=timeout, headers=headers, **kwargs) as client:
            yield client


class Connector:
    """Contrato de um conector."""

    provider: str = ""
    display_name: str = ""
    description: str = ""
    credential_fields: list[CredentialField] = []
    config_fields: list[str] = []
    supports_sandbox: bool = False

    def __init__(self, context: IntegrationContext):
        self.context = context

    def validate(self) -> None:
        missing = [
            f.label for f in self.credential_fields
            if f.required and not self.context.credentials.get(f.name)
        ]
        if missing and not self.is_sandbox:
            raise IntegrationError("Credenciais ausentes: " + ", ".join(missing))

    @property
    def is_sandbox(self) -> bool:
        return bool(self.context.config.get("sandbox")) and self.supports_sandbox

    def test_connection(self) -> dict:
        raise NotImplementedError

    def sync(self) -> SyncResult:
        raise NotImplementedError

    @classmethod
    def describe(cls) -> dict:
        return {
            "provider": cls.provider,
            "name": cls.display_name,
            "description": cls.description,
            "credentials": [
                {"name": f.name, "label": f.label, "secret": f.secret, "required": f.required}
                for f in cls.credential_fields
            ],
            "config": cls.config_fields,
            "supports_sandbox": cls.supports_sandbox,
        }


def items_from(payload, *keys) -> list:
    """Lista de registros numa resposta (lista pura ou dentro de uma chave)."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys or ("items", "itens", "dados", "data", "results", "resultados", "registros"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def pick(record: dict, *names, default=None):
    """Primeiro campo presente entre nomes alternativos (inclui caminhos a.b)."""
    for name in names:
        value = record
        for part in name.split("."):
            if isinstance(value, dict) and part in value:
                value = value[part]
            else:
                value = None
                break
        if value not in (None, ""):
            return value
    return default
