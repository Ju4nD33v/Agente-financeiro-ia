"""
Infraestrutura dos testes de integracao.

Os testes usam um PostgreSQL real, em um banco separado
(por padrao `<banco_do_.env>_test`, ou TEST_DATABASE_URL).

- O schema do banco de teste e recriado a cada execucao
  aplicando todas as migrations do Alembic (testa as migrations).
- Cada teste roda dentro de uma transacao que e desfeita no
  final; os commits das rotas viram SAVEPOINTs.
- Arquivos enviados vao para um diretorio temporario.
"""

import os
import re
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.database import DATABASE_URL, get_db
from app.main import app
from app.routes import documents as documents_routes
from app.storage import LocalStorage
from tests.integration.helpers import Factory, upload_and_process


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _test_database_url():
    explicit = os.getenv("TEST_DATABASE_URL")

    if explicit:
        url = make_url(explicit)
    else:
        base = make_url(DATABASE_URL)
        url = base.set(database=f"{base.database}_test")

    # Protecao: nunca recriar o schema de um banco que nao seja de teste.
    if not url.database or not url.database.endswith("_test"):
        raise RuntimeError(
            "O banco de testes precisa terminar com '_test'. "
            f"Recebido: {url.database!r}"
        )

    return url


def pytest_collection_modifyitems(config, items):
    integration_dir = Path(__file__).parent

    for item in items:
        if integration_dir in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def engine():
    url = _test_database_url()

    # Cria o banco de teste se ainda nao existir.
    admin_engine = create_engine(
        url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )

    with admin_engine.connect() as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": url.database},
        )

        if not exists:
            if not re.fullmatch(r"[A-Za-z0-9_]+", url.database):
                raise RuntimeError("Nome do banco de teste invalido.")

            connection.execute(text(f'CREATE DATABASE "{url.database}"'))

    admin_engine.dispose()

    test_engine = create_engine(url, pool_pre_ping=True)

    # Recria o schema do zero e aplica todas as migrations.
    with test_engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option(
        "script_location",
        str(PROJECT_ROOT / "migrations"),
    )

    with test_engine.begin() as connection:
        alembic_config.attributes["connection"] = connection
        command.upgrade(alembic_config, "head")

    yield test_engine

    test_engine.dispose()


@pytest.fixture
def db(engine):
    connection = engine.connect()
    transaction = connection.begin()

    session = Session(
        bind=connection,
        autoflush=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch, tmp_path):
    # Nenhum teste de integracao chama a OpenAI.
    monkeypatch.setenv("AI_RECONCILIATION_ENABLED", "false")

    # Arquivos enviados ficam em diretorio temporario.
    monkeypatch.setattr(
        documents_routes,
        "storage",
        LocalStorage(base_dir=str(tmp_path / "storage")),
    )


@pytest.fixture
def client(db):
    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def factory(db):
    return Factory(db)


# ---------- conciliacao com sugestoes da IA ----------

# Pares que as regras deterministicas nao conciliam (datas distantes
# e descricoes diferentes) e que a IA sugere.
SUGGESTION_BANK = [
    ("2026-11-10", "PIX ENVIADO JOAO", "-800.00"),
    ("2026-11-14", "TED ACME", "-300.00"),
]

SUGGESTION_ACCOUNTING = [
    ("2026-11-13", "Pagamento Joao servicos", "-800.00"),
    ("2026-11-17", "NF 99 fornecedor ACME", "-300.00"),
]


def fake_openai(**kwargs):
    """Substitui somente a chamada HTTP: pareia pelo mesmo valor."""
    suggestions = []
    for bank in kwargs["bank_transactions"]:
        for accounting in kwargs["accounting_transactions"]:
            if bank.amount == accounting.amount:
                suggestions.append({
                    "bank_transaction_id": bank.id,
                    "accounting_transaction_id": accounting.id,
                    "confidence": Decimal("85.00"),
                    "explanation": "Mesmo valor e favorecido compativel.",
                })
    return suggestions


@pytest.fixture
def suggested_run(client, monkeypatch):
    """Executa uma conciliacao real cujo resultado tem 2 sugestoes da IA."""

    def _run(account):
        monkeypatch.setenv("AI_RECONCILIATION_ENABLED", "true")
        monkeypatch.setenv("OPENAI_API_KEY", "nao-usada-no-teste")
        monkeypatch.setenv("OPENAI_MODEL", "nao-usado-no-teste")
        monkeypatch.setattr(
            "app.services.reconciliation_engine.request_ai_suggestions",
            fake_openai,
        )

        bank = upload_and_process(client, account, SUGGESTION_BANK)
        accounting = upload_and_process(
            client, account, SUGGESTION_ACCOUNTING, source="accounting"
        )
        body = client.post(
            "/reconciliations/",
            headers=account.company_headers(),
            json={"bank_document_id": bank, "accounting_document_id": accounting},
        ).json()
        assert body["suggested_matches"] == 2

        matches = client.get(
            f"/reconciliations/{body['id']}/matches",
            headers=account.company_headers(),
        ).json()
        suggested = [m["id"] for m in matches if m["status"] == "suggested"]
        return body["id"], suggested

    return _run
