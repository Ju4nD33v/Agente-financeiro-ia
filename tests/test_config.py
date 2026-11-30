import pytest
from pydantic import ValidationError

from app.config import Settings


BASE = {
    "database_url": "postgresql+psycopg2://app:x@localhost/db",
    "jwt_secret_key": "x" * 48,
}


def make(**overrides):
    # _env_file=None: nao le o .env local; so os valores informados.
    return Settings(_env_file=None, **{**BASE, **overrides})


def test_minimal_valid_settings():
    settings = make()

    assert settings.environment == "development"
    assert settings.ai_reconciliation_enabled is False
    assert settings.show_docs is True


def test_secret_is_not_exposed_in_repr():
    settings = make(jwt_secret_key="segredo-" + "y" * 40)

    assert "segredo" not in repr(settings)


def test_short_jwt_secret_is_rejected():
    with pytest.raises(ValidationError):
        make(jwt_secret_key="curto")


def test_only_hs256_is_allowed():
    with pytest.raises(ValidationError):
        make(jwt_algorithm="none")


def test_ai_requires_key_and_model():
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        make(ai_reconciliation_enabled=True)

    assert make(
        ai_reconciliation_enabled=True,
        openai_api_key="sk-teste",
        openai_model="modelo",
    ).ai_reconciliation_enabled


def test_cors_wildcard_is_rejected():
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        make(cors_origins=["*"])


def test_production_requires_https_origins():
    with pytest.raises(ValidationError, match="https"):
        make(environment="production", cors_origins=["http://app.exemplo.com.br"])

    assert make(
        environment="production", cors_origins=["https://app.exemplo.com.br"]
    ).cors_origins == ["https://app.exemplo.com.br"]


def test_docs_hidden_in_production_by_default():
    assert make(environment="production").show_docs is False
    assert make(environment="production", docs_enabled=True).show_docs is True


def test_token_expiration_limits():
    with pytest.raises(ValidationError):
        make(access_token_expire_minutes=0)
