import pytest
from pydantic import ValidationError

from tests.settings_factory import make_settings as make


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


def test_production_requires_credentials_key():
    with pytest.raises(ValidationError, match="CREDENTIALS_ENCRYPTION_KEY"):
        make(environment="production", credentials_encryption_key=None)


def test_invalid_credentials_key_is_rejected():
    with pytest.raises(ValidationError, match="Fernet"):
        make(credentials_encryption_key="curta")


def test_every_ai_feature_requires_key_and_model():
    for flag in ("ai_document_extraction_enabled", "ai_agent_enabled"):
        with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
            make(**{flag: True})


def test_legal_publication_requires_real_provider_identity():
    with pytest.raises(ValidationError, match="identificação completa"):
        make(legal_terms_approved=True)
    with pytest.raises(ValidationError, match="CNPJ"):
        make(legal_terms_approved=True, legal_provider_name="Fornecedor",
             legal_provider_cnpj="00000000000000", legal_provider_address="Endereço",
             legal_support_email="suporte@example.com", legal_privacy_email="privacidade@example.com")
    assert make(legal_terms_approved=True, legal_provider_name="Fornecedor Teste",
                legal_provider_cnpj="98765042000118", legal_provider_address="Endereço de teste",
                legal_support_email="suporte@example.com",
                legal_privacy_email="privacidade@example.com").legal_terms_approved
