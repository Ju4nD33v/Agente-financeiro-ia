"""tenant_id nas tabelas de dados com chaves compostas

Revision ID: d7a1f3c95b62
Revises: c4d2e8a71f05
Create Date: 2026-11-30 18:00:00.000000

Cada tabela de dados passa a ter tenant_id preenchido a partir da
sessao (app.tenant_id). Chaves estrangeiras compostas (id, tenant_id)
impedem, no proprio banco, ligar registros de organizacoes diferentes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7a1f3c95b62"
down_revision: Union[str, Sequence[str], None] = "c4d2e8a71f05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TENANT_DEFAULT = "(NULLIF(current_setting('app.tenant_id', true), ''))::uuid"

# (tabela, SQL de preenchimento), na ordem de dependencia.
BACKFILL = [
    (
        "documents",
        "UPDATE documents d SET tenant_id = c.tenant_id "
        "FROM companies c WHERE c.id = d.company_id",
    ),
    (
        "transactions",
        "UPDATE transactions t SET tenant_id = d.tenant_id "
        "FROM documents d WHERE d.id = t.document_id",
    ),
    (
        "reconciliations",
        "UPDATE reconciliations r SET tenant_id = c.tenant_id "
        "FROM companies c WHERE c.id = r.company_id",
    ),
    (
        "reconciliation_matches",
        "UPDATE reconciliation_matches m SET tenant_id = r.tenant_id "
        "FROM reconciliations r WHERE r.id = m.reconciliation_id",
    ),
    (
        "reconciliation_match_items",
        "UPDATE reconciliation_match_items i SET tenant_id = r.tenant_id "
        "FROM reconciliations r WHERE r.id = i.reconciliation_id",
    ),
]

UNIQUE_ID_TENANT = [
    ("companies", "uq_companies_id_tenant"),
    ("documents", "uq_documents_id_tenant"),
    ("transactions", "uq_transactions_id_tenant"),
    ("reconciliations", "uq_reconciliations_id_tenant"),
    ("reconciliation_matches", "uq_reconciliation_matches_id_tenant"),
]

# (nome, tabela, colunas locais, tabela alvo)
COMPOSITE_FKS = [
    ("fk_documents_company_tenant", "documents", ["company_id", "tenant_id"], "companies"),
    ("fk_transactions_document_tenant", "transactions", ["document_id", "tenant_id"], "documents"),
    ("fk_reconciliations_company_tenant", "reconciliations", ["company_id", "tenant_id"], "companies"),
    ("fk_matches_reconciliation_tenant", "reconciliation_matches", ["reconciliation_id", "tenant_id"], "reconciliations"),
    ("fk_match_items_reconciliation_tenant", "reconciliation_match_items", ["reconciliation_id", "tenant_id"], "reconciliations"),
    ("fk_match_items_match_tenant", "reconciliation_match_items", ["match_id", "tenant_id"], "reconciliation_matches"),
    ("fk_match_items_transaction_tenant", "reconciliation_match_items", ["transaction_id", "tenant_id"], "transactions"),
]


def upgrade() -> None:
    for table, backfill in BACKFILL:
        op.add_column(table, sa.Column("tenant_id", sa.UUID(), nullable=True))
        op.execute(backfill)
        op.alter_column(
            table,
            "tenant_id",
            nullable=False,
            server_default=sa.text(TENANT_DEFAULT),
        )
        op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])

    # Itens precisam ser coerentes: match e transacao da mesma organizacao
    # da conciliacao. Falha aqui indica dado inconsistente ja existente.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM reconciliation_match_items i
                JOIN reconciliation_matches m ON m.id = i.match_id
                JOIN transactions t ON t.id = i.transaction_id
                WHERE m.tenant_id <> i.tenant_id OR t.tenant_id <> i.tenant_id
            ) THEN
                RAISE EXCEPTION 'Existem conciliacoes ligando organizacoes diferentes.';
            END IF;
        END
        $$;
    """)

    for table, name in UNIQUE_ID_TENANT:
        op.create_unique_constraint(name, table, ["id", "tenant_id"])

    for name, table, columns, target in COMPOSITE_FKS:
        op.create_foreign_key(
            name,
            table,
            target,
            columns,
            ["id", "tenant_id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    for name, table, _, _ in reversed(COMPOSITE_FKS):
        op.drop_constraint(name, table, type_="foreignkey")

    for table, name in reversed(UNIQUE_ID_TENANT):
        op.drop_constraint(name, table, type_="unique")

    for table, _ in reversed(BACKFILL):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_column(table, "tenant_id")
