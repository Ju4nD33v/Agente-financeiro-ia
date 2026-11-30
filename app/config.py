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

    # ---- inteligencia artificial
    ai_reconciliation_enabled: bool = False
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None
    ai_request_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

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

        if self.ai_reconciliation_enabled and not (
            self.openai_api_key and self.openai_model
        ):
            raise ValueError(
                "AI_RECONCILIATION_ENABLED=true exige OPENAI_API_KEY e OPENAI_MODEL."
            )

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
