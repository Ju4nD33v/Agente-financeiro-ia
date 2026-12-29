"""
Configuracao da aplicacao, lida de variaveis de ambiente (ou do .env).

Unico lugar que le o ambiente. Valores invalidos impedem a aplicacao
de iniciar, com mensagem clara, em vez de falhar no meio de uma
requisicao.
"""

import logging
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


logger = logging.getLogger(__name__)


class Settings(BaseSettings):

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"

    # ---- banco
    database_url: str
    migration_database_url: str | None = None

    # ---- autenticacao
    jwt_secret_key: SecretStr = Field(min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=1, le=1440)
    refresh_token_expire_days: int = Field(default=14, ge=1, le=90)
    password_reset_expire_minutes: int = Field(default=30, ge=5, le=1440)
    invitation_expire_days: int = Field(default=7, ge=1, le=30)

    # ---- documentos legais: nunca habilitar publicação sem revisão jurídica
    legal_terms_approved: bool = False
    legal_provider_name: str = ""
    legal_provider_cnpj: str = ""
    legal_provider_address: str = ""
    legal_support_email: str = ""
    legal_privacy_email: str = ""

    # ---- inteligencia artificial
    ai_reconciliation_enabled: bool = False
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None
    ai_request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    # Extracao de imagens/PDF digitalizados por modelo multimodal.
    ai_document_extraction_enabled: bool = False
    # Assistente conversacional com LLM (sem ele, usa o motor de regras).
    ai_agent_enabled: bool = False

    # ---- integracoes
    # Chave Fernet para cifrar credenciais de integracoes (obrigatoria em
    # producao). Gere com:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    credentials_encryption_key: SecretStr | None = None
    integration_request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    # API de Apuracao Assistida da CBS (Receita Federal). As rotas ficam em
    # app/services/integrations/receita_federal/client.py e podem ser
    # sobrescritas na configuracao de cada integracao.
    receita_cbs_base_url: str = "https://apuracao-cbs.receitafederal.gov.br/api/v1"
    receita_cbs_token_url: str = "https://apuracao-cbs.receitafederal.gov.br/oauth/token"
    # Open Finance via agregador (API compativel com Pluggy).
    open_finance_base_url: str = "https://api.pluggy.ai"

    # ---- e-mail (convites e recuperacao de senha)
    app_base_url: str = "http://localhost:8000"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "nao-responda@localhost"
    smtp_starttls: bool = True

    # ---- assinaturas
    # Segredo HMAC dos webhooks do gateway de pagamento.
    billing_webhook_secret: SecretStr | None = None
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_ids: dict[str, str] = Field(default_factory=dict)
    stripe_pix_enabled: bool = False
    # Desliga a checagem de limites dos planos (ex.: instalacao propria).
    billing_enforce_limits: bool = True
    trial_days: int = Field(default=14, ge=0, le=90)

    # ---- documentos
    storage_dir: str = "private_storage"
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)

    # ---- HTTP
    # JSON no ambiente: CORS_ORIGINS='["https://app.exemplo.com.br"]'
    cors_origins: list[str] = Field(default_factory=list)
    # Nulo = habilitado fora de producao.
    docs_enabled: bool | None = None

    # ---- rate limiting (sintaxe da biblioteca limits)
    rate_limit_enabled: bool = True
    rate_limit_storage_uri: str = "memory://"
    login_rate_limit: str = "10/minute;100/hour"
    register_rate_limit: str = "5/hour"

    # ---- observabilidade
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "text"] = "json"
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0, le=1)

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def show_docs(self) -> bool:
        if self.docs_enabled is None:
            return not self.is_production
        return self.docs_enabled

    @model_validator(mode="after")
    def validate_settings(self):
        if self.legal_terms_approved:
            from pydantic import TypeAdapter, EmailStr
            import re
            from app.schemas import validate_cnpj

            identity = (self.legal_provider_name, self.legal_provider_cnpj, self.legal_provider_address,
                        self.legal_support_email, self.legal_privacy_email)
            if any(not value.strip() for value in identity):
                raise ValueError("LEGAL_TERMS_APPROVED exige identificação completa do fornecedor e contatos.")
            cnpj = re.sub(r"[./\-\s]", "", self.legal_provider_cnpj).upper()
            if len(set(cnpj)) == 1 or not validate_cnpj(cnpj):
                raise ValueError("LEGAL_PROVIDER_CNPJ inválido.")
            TypeAdapter(EmailStr).validate_python(self.legal_support_email)
            TypeAdapter(EmailStr).validate_python(self.legal_privacy_email)

        if self.stripe_secret_key or self.stripe_webhook_secret or self.stripe_price_ids or self.stripe_pix_enabled:
            ids = list(self.stripe_price_ids.values())
            if not (self.stripe_secret_key and self.stripe_webhook_secret and ids):
                raise ValueError("Configure STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET e STRIPE_PRICE_IDS juntos.")
            if len(set(ids)) != len(ids) or any(not value.startswith("price_") for value in ids):
                raise ValueError("STRIPE_PRICE_IDS exige identificadores price_ distintos.")

        for flag in ("ai_reconciliation_enabled", "ai_document_extraction_enabled", "ai_agent_enabled"):
            if getattr(self, flag) and not (self.openai_api_key and self.openai_model):
                raise ValueError(
                    f"{flag.upper()}=true exige OPENAI_API_KEY e OPENAI_MODEL."
                )

        if self.credentials_encryption_key is not None:
            from cryptography.fernet import Fernet

            try:
                Fernet(self.credentials_encryption_key.get_secret_value().encode())
            except Exception:
                raise ValueError(
                    "CREDENTIALS_ENCRYPTION_KEY invalida: use uma chave Fernet (32 bytes em base64)."
                )

        if self.is_production and self.credentials_encryption_key is None:
            raise ValueError("Em producao, defina CREDENTIALS_ENCRYPTION_KEY.")

        if "*" in self.cors_origins:
            raise ValueError(
                "CORS_ORIGINS nao pode conter '*': liste as origens permitidas."
            )

        if self.is_production:
            insecure = [o for o in self.cors_origins if o.startswith("http://")]
            if insecure:
                raise ValueError(
                    f"Em producao, CORS_ORIGINS deve usar https: {insecure}"
                )

        return self


@lru_cache
def get_settings() -> Settings:
    settings = Settings()

    if settings.is_production and settings.rate_limit_storage_uri.startswith(
        "memory://"
    ):
        logger.warning(
            "Rate limiting em memoria: cada processo conta separadamente. "
            "Use RATE_LIMIT_STORAGE_URI=redis://... com mais de um processo."
        )

    return settings
