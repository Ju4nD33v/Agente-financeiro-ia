import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.database import get_db
from app.main import app
from app.observability import JsonFormatter, RequestIdFilter, request_id_var


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_every_response_has_request_id(client):
    response = client.get("/health")

    assert len(response.headers["x-request-id"]) == 32


def test_valid_incoming_request_id_is_kept(client):
    response = client.get("/health", headers={"X-Request-ID": "proxy-abc-12345"})

    assert response.headers["x-request-id"] == "proxy-abc-12345"


@pytest.mark.parametrize("value", ["curto", "tem espaco 123", "x" * 65, "<script>1234"])
def test_invalid_incoming_request_id_is_replaced(client, value):
    response = client.get("/health", headers={"X-Request-ID": value})

    assert response.headers["x-request-id"] != value


def test_unhandled_error_returns_generic_500_with_request_id(client, caplog):
    def broken_db():
        raise RuntimeError("detalhe interno sensivel")
        yield  # pragma: no cover

    app.dependency_overrides[get_db] = broken_db
    try:
        with caplog.at_level(logging.ERROR, logger="app.errors"):
            response = client.post(
                "/auth/login",
                json={"email": "a@example.com", "password": "qualquer"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 500
    body = response.json()
    assert body["request_id"] == response.headers["x-request-id"]
    assert "detalhe interno" not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"

    [record] = [r for r in caplog.records if r.name == "app.errors"]
    assert record.exc_info is not None
    assert record.path == "/auth/login"


def test_access_log_has_no_query_string(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        client.get("/health?token=segredo")

    [record] = [r for r in caplog.records if r.name == "app.access"]
    assert record.path == "/health"
    assert record.status == 200
    assert "segredo" not in json.dumps(record.__dict__, default=str)


def test_json_formatter_includes_request_id_and_extras():
    record = logging.LogRecord("app.teste", logging.INFO, __file__, 1, "ola %s", ("mundo",), None)
    record.status = 201

    token = request_id_var.set("req-123456")
    try:
        RequestIdFilter().filter(record)
    finally:
        request_id_var.reset(token)

    entry = json.loads(JsonFormatter().format(record))

    assert entry["message"] == "ola mundo"
    assert entry["level"] == "INFO"
    assert entry["request_id"] == "req-123456"
    assert entry["status"] == 201
