"""
Isolamento entre organizacoes garantido pelo PostgreSQL.

Estes testes usam SQL direto, sem os filtros da aplicacao, para provar
que o banco bloqueia o acesso mesmo que uma rota esqueca um filtro.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.tenant_context import set_tenant
from tests.integration.helpers import create_bank_account, make_cnpj, upload_and_process


RLS_TABLES = [
    "documents",
    "transactions",
    "reconciliations",
    "reconciliation_matches",
    "reconciliation_match_items",
    "bank_accounts",
    "document_processing_runs",
    "fiscal_documents",
    "ai_usage_logs",
    "counterparties",
    "financial_entries",
    "financial_settlements",
    "integrations",
    "integration_logs",
    "tax_records",
    "fiscal_reconciliation_runs",
    "fiscal_findings",
    "agent_messages",
]

# Tabelas que o cenario two_tenants preenche.
POPULATED_BY_SCENARIO = [
    "documents",
    "transactions",
    "reconciliations",
    "reconciliation_matches",
    "reconciliation_match_items",
    "bank_accounts",
    "document_processing_runs",
]

# Tabelas com tenant_id que, de proposito, nao usam RLS.
# audit_logs: eventos sem organizacao (login) e leitura so pela rota
# de auditoria, que exige owner/admin da organizacao.
# Tabelas da organizacao (nao de dados de empresas): acesso controlado
# pelas rotas, como memberships.
RLS_EXCEPTIONS = {
    "audit_logs", "companies", "memberships", "invitations", "subscriptions",
}


def count(db, table):
    return db.execute(text(f"SELECT count(*) FROM {table}")).scalar()


@pytest.fixture
def two_tenants(client, factory):
    """Duas organizacoes com documentos, transacoes e conciliacao."""

    accounts = []
    for _ in range(2):
        account = factory.account()
        create_bank_account(client, account)
        bank = upload_and_process(
            client, account, [("2026-11-01", f"Pix {uuid.uuid4()}", "10.00")]
        )
        accounting = upload_and_process(
            client, account, [("2026-11-01", f"Receb {uuid.uuid4()}", "10.00")],
            source="accounting",
        )
        response = client.post(
            "/reconciliations/",
            headers=account.company_headers(),
            json={"bank_document_id": bank, "accounting_document_id": accounting},
        )
        assert response.status_code == 201
        accounts.append(account)
    return accounts


# ---------- configuracao ----------

def test_app_user_cannot_bypass_rls(db):
    row = db.execute(text("""
        SELECT r.rolsuper, r.rolbypassrls,
               EXISTS (
                   SELECT 1 FROM pg_tables
                   WHERE schemaname = 'public' AND tableowner = current_user
               ) AS owns_tables
        FROM pg_roles r WHERE r.rolname = current_user
    """)).one()

    assert row == (False, False, False)


def test_every_tenant_table_has_rls(db):
    """Protege contra tabelas novas com tenant_id esquecidas sem RLS."""

    tables = db.execute(text("""
        SELECT c.table_name, t.relrowsecurity,
               EXISTS (
                   SELECT 1 FROM pg_policies p
                   WHERE p.tablename = c.table_name
                     AND p.policyname = 'tenant_isolation'
               ) AS has_policy
        FROM information_schema.columns c
        JOIN pg_class t ON t.relname = c.table_name
        WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id'
    """)).all()

    protected = {
        name for name, enabled, has_policy in tables if enabled and has_policy
    }
    unprotected = {name for name, *_ in tables} - protected - RLS_EXCEPTIONS

    assert unprotected == set()
    assert protected == set(RLS_TABLES)


# ---------- leitura ----------

def test_without_tenant_nothing_is_visible(db, two_tenants):
    db.info.pop("tenant_id", None)
    db.execute(text("SELECT set_config('app.tenant_id', '', true)"))

    assert {table: count(db, table) for table in RLS_TABLES} == {
        table: 0 for table in RLS_TABLES
    }


def test_each_tenant_sees_only_own_rows(db, two_tenants):
    first, second = two_tenants

    set_tenant(db, first.tenant.id)
    tenant_ids = {
        table: set(db.execute(text(f"SELECT DISTINCT tenant_id FROM {table}")).scalars())
        for table in RLS_TABLES
    }

    # Nenhuma tabela mostra linhas de outra organizacao...
    assert all(ids <= {first.tenant.id} for ids in tenant_ids.values()), tenant_ids
    # ...e as que o cenario preenche mostram as da propria.
    populated = {table for table, ids in tenant_ids.items() if ids}
    assert populated >= set(POPULATED_BY_SCENARIO), tenant_ids
    assert count(db, "documents") == 2
    assert count(db, "transactions") == 2


# ---------- escrita ----------

def test_update_and_delete_only_reach_own_rows(db, two_tenants):
    first, second = two_tenants

    set_tenant(db, first.tenant.id)
    updated = db.execute(text("UPDATE documents SET original_name = 'alterado'"))
    deleted = db.execute(text("DELETE FROM reconciliation_match_items"))

    assert updated.rowcount == 2
    assert deleted.rowcount == 2

    set_tenant(db, second.tenant.id)
    names = set(db.execute(text("SELECT original_name FROM documents")).scalars())
    assert "alterado" not in names
    assert count(db, "reconciliation_match_items") == 2


def test_cannot_insert_row_for_another_tenant(db, two_tenants):
    first, second = two_tenants
    set_tenant(db, first.tenant.id)

    with pytest.raises(DBAPIError) as error:
        with db.begin_nested():
            db.execute(
                text("""
                    INSERT INTO documents (id, tenant_id, company_id, original_name,
                        extension, mime_type, size_bytes, file_hash, storage_path, status)
                    VALUES (gen_random_uuid(), :tenant, :company, 'x.csv', '.csv',
                        'text/csv', 1, :hash, 'x', 'received')
                """),
                {
                    "tenant": second.tenant.id,
                    "company": second.company.id,
                    "hash": uuid.uuid4().hex,
                },
            )

    assert "row-level security" in str(error.value)


def test_insert_without_tenant_fails(db, factory):
    account = factory.account()
    db.info.pop("tenant_id", None)
    db.execute(text("SELECT set_config('app.tenant_id', '', true)"))

    # tenant_id fica nulo e a politica de RLS recusa a linha
    # (antes mesmo da restricao NOT NULL).
    with pytest.raises(DBAPIError) as error:
        with db.begin_nested():
            db.execute(
                text("""
                    INSERT INTO documents (id, company_id, original_name,
                        extension, mime_type, size_bytes, file_hash, storage_path, status)
                    VALUES (gen_random_uuid(), :company, 'x.csv', '.csv',
                        'text/csv', 1, :hash, 'x', 'received')
                """),
                {"company": account.company.id, "hash": uuid.uuid4().hex},
            )

    assert "row-level security" in str(error.value)


def test_composite_keys_block_cross_tenant_links_even_for_owner(owner_engine):
    """Mesmo sem RLS (usuario dono), o banco recusa misturar organizacoes."""

    first_tenant, second_tenant = uuid.uuid4(), uuid.uuid4()
    second_company, second_document = uuid.uuid4(), uuid.uuid4()

    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            for tenant in (first_tenant, second_tenant):
                connection.execute(
                    text("INSERT INTO tenants (id, name, tenant_type, is_active) "
                         "VALUES (:t, 'Org', 'accounting_office', true)"),
                    {"t": tenant},
                )
            connection.execute(
                text("INSERT INTO companies (id, tenant_id, legal_name, cnpj, is_active) "
                     "VALUES (:c, :t, 'Empresa', :cnpj, true)"),
                {"c": second_company, "t": second_tenant, "cnpj": make_cnpj()},
            )
            connection.execute(
                text("INSERT INTO documents (id, tenant_id, company_id, original_name, "
                     "extension, mime_type, size_bytes, file_hash, storage_path, status) "
                     "VALUES (:d, :t, :c, 'x.csv', '.csv', 'text/csv', 1, :h, 'x', 'received')"),
                {"d": second_document, "t": second_tenant, "c": second_company,
                 "h": uuid.uuid4().hex},
            )

            # Transacao da organizacao 1 apontando para documento da 2.
            with pytest.raises(IntegrityError) as error:
                with connection.begin_nested():
                    connection.execute(
                        text("INSERT INTO transactions (id, tenant_id, document_id, "
                             "transaction_date, description, amount, row_number) "
                             "VALUES (gen_random_uuid(), :t, :d, '2026-11-01', 'x', 1, 2)"),
                        {"t": first_tenant, "d": second_document},
                    )
        finally:
            transaction.rollback()

    assert "fk_transactions_document_tenant" in str(error.value)


def test_document_cannot_point_to_company_of_another_tenant(db, factory):
    first = factory.account()
    second = factory.account()
    # Contexto da organizacao 1, empresa da organizacao 2.
    set_tenant(db, first.tenant.id)

    with pytest.raises(IntegrityError) as error:
        with db.begin_nested():
            db.execute(
                text("""
                    INSERT INTO documents (id, company_id, original_name,
                        extension, mime_type, size_bytes, file_hash, storage_path, status)
                    VALUES (gen_random_uuid(), :company, 'x.csv', '.csv',
                        'text/csv', 1, :hash, 'x', 'received')
                """),
                {"company": second.company.id, "hash": uuid.uuid4().hex},
            )

    assert "fk_documents_company_tenant" in str(error.value)


# ---------- contexto por transacao ----------

def test_tenant_context_survives_commit_and_does_not_leak(engine, owner_engine):
    """
    Usa dados realmente gravados (fora da transacao do teste):
    - o contexto e reaplicado na nova transacao apos um commit;
    - uma sessao nova da mesma conexao do pool nao herda o contexto.
    """

    tenant_id = uuid.uuid4()
    company_id = uuid.uuid4()

    with owner_engine.begin() as connection:
        connection.execute(
            text("INSERT INTO tenants (id, name, tenant_type, is_active) "
                 "VALUES (:t, 'Org RLS', 'accounting_office', true)"),
            {"t": tenant_id},
        )
        connection.execute(
            text("INSERT INTO companies (id, tenant_id, legal_name, cnpj, is_active) "
                 "VALUES (:c, :t, 'Empresa RLS', :cnpj, true)"),
            {"c": company_id, "t": tenant_id, "cnpj": make_cnpj()},
        )
        connection.execute(
            text("INSERT INTO documents (id, tenant_id, company_id, original_name, "
                 "extension, mime_type, size_bytes, file_hash, storage_path, status) "
                 "VALUES (gen_random_uuid(), :t, :c, 'x.csv', '.csv', 'text/csv', "
                 "1, :h, 'x', 'received')"),
            {"t": tenant_id, "c": company_id, "h": uuid.uuid4().hex},
        )

    try:
        with Session(engine) as session:
            set_tenant(session, tenant_id)
            assert count(session, "documents") == 1
            session.commit()
            # Nova transacao: o hook reaplica a organizacao.
            assert count(session, "documents") == 1

        with Session(engine) as session:
            # Sessao nova (possivelmente a mesma conexao do pool).
            assert count(session, "documents") == 0
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id}
            )
