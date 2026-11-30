from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.database import get_db
from app.main import app
from app.observability import _scrub_event, init_sentry


def settings(**overrides):
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg2://app:x@localhost/db",
        jwt_secret_key="x" * 48,
        **overrides,
    )


# ---------- prontidao ----------

def test_ready_when_database_answers():
    db = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).get("/health/ready")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_not_ready_when_database_fails_without_leaking_details():
    db = MagicMock()
    db.execute.side_effect = OperationalError("SELECT 1", {}, Exception("senha=abc"))
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).get("/health/ready")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "error"}
    assert "senha" not in response.text


def test_liveness_does_not_touch_database():
    def no_db():
        raise AssertionError("liveness nao deve usar o banco")

    app.dependency_overrides[get_db] = no_db
    try:
        assert TestClient(app).get("/health").status_code == 200
    finally:
        app.dependency_overrides.pop(get_db, None)


# ---------- Sentry ----------

def test_sentry_is_off_without_dsn():
    with patch("sentry_sdk.init") as init:
        assert init_sentry(settings()) is False

    init.assert_not_called()


def test_sentry_uses_privacy_safe_options():
    with patch("sentry_sdk.init") as init:
        assert init_sentry(settings(
            sentry_dsn=SecretStr("https://chave@o0.ingest.sentry.io/1"),
            environment="production",
            cors_origins=["https://app.exemplo.com.br"],
        )) is True

    options = init.call_args.kwargs
    assert options["environment"] == "production"
    assert options["send_default_pii"] is False
    assert options["max_request_body_size"] == "never"
    assert options["include_local_variables"] is False
    assert options["before_send"] is _scrub_event


def test_scrub_removes_sensitive_request_data():
    event = {
        "request": {
            "headers": {"Authorization": "Bearer abc", "X-Company-Id": "1", "Accept": "x"},
            "data": {"password": "segredo"},
            "cookies": {"s": "1"},
            "query_string": "token=abc",
        }
    }

    scrubbed = _scrub_event(event, None)["request"]

    assert scrubbed["headers"] == {
        "Authorization": "[removido]",
        "X-Company-Id": "[removido]",
        "Accept": "x",
    }
    assert "data" not in scrubbed
    assert "cookies" not in scrubbed
    assert "query_string" not in scrubbed
