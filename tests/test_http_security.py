import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def build(**overrides):
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg2://app:x@localhost/db",
        jwt_secret_key="x" * 48,
        log_format="text",
        **overrides,
    )
    return TestClient(create_app(settings))


def test_security_headers_on_api_responses():
    response = build().get("/health")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["content-security-policy"] == (
        "default-src 'none'; frame-ancestors 'none'"
    )
    assert response.headers["cache-control"] == "no-store"
    assert "strict-transport-security" not in response.headers


def test_error_responses_also_have_security_headers():
    response = build().get("/rota-inexistente")

    assert response.status_code == 404
    assert response.headers["x-content-type-options"] == "nosniff"


def test_hsts_only_in_production():
    response = build(environment="production").get("/health")

    assert response.headers["strict-transport-security"].startswith("max-age=")


def test_docs_page_is_not_blocked_by_csp():
    response = build().get("/docs")

    assert response.status_code == 200
    assert "content-security-policy" not in response.headers


def test_docs_disabled_in_production():
    client = build(environment="production")

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_cors_allows_only_configured_origin():
    client = build(cors_origins=["https://app.exemplo.com.br"])

    allowed = client.options(
        "/auth/login",
        headers={
            "Origin": "https://app.exemplo.com.br",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    denied = client.options(
        "/auth/login",
        headers={
            "Origin": "https://malicioso.example",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == "https://app.exemplo.com.br"
    assert "access-control-allow-credentials" not in allowed.headers
    assert "access-control-allow-origin" not in denied.headers


def test_no_cors_headers_without_configured_origins():
    response = build().get("/health", headers={"Origin": "https://qualquer.example"})

    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("header", ["X-Request-ID", "Content-Disposition"])
def test_cors_exposes_useful_headers(header):
    client = build(cors_origins=["https://app.exemplo.com.br"])

    response = client.get("/health", headers={"Origin": "https://app.exemplo.com.br"})

    assert header in response.headers["access-control-expose-headers"]
