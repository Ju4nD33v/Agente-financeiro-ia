"""contas bancarias, periodos e historico de processamento

Revision ID: f2c8a4e17d39
Revises: e5b9c2d48a13
Create Date: 2026-11-30 21:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "f2c8a4e17d39"
down_revision: Union[str, Sequence[str], None] = "e5b9c2d48a13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TENANT_DEFAULT = "(NULLIF(current_setting('app.tenant_id', true), ''))::uuid"
TENANT_MATCHES = "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def _tenant_column():
    return sa.Column(
        "tenant_id", sa.UUID(), nullable=False, server_default=sa.text(TENANT_DEFAULT)
    )


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON {table}
        USING ({TENANT_MATCHES})
        WITH CHECK ({TENANT_MATCHES})
    """)


def upgrade() -> None:
    # ---------- contas bancarias
    account_type = postgresql.ENUM(
        "checking", "savings", "payment", "investment", name="bank_account_type"
    )
    account_type.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "bank_accounts",
        sa.Column("id", sa.UUID(), nullable=False),
        _tenant_column(),
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("bank_code", sa.String(length=3), nullable=False),
        sa.Column("bank_name", sa.String(length=100), nullable=True),
        sa.Column("branch", sa.String(length=10), nullable=False),
        sa.Column("account_number", sa.String(length=20), nullable=False),
        sa.Column(
            "account_type",
            postgresql.ENUM(name="bank_account_type", create_type=False),
            nullable=False,
        ),
        sa.Column("nickname", sa.String(length=100), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "bank_code", "branch", "account_number",
            name="uq_bank_accounts_company_account",
        ),
        sa.UniqueConstraint("id", "tenant_id", name="uq_bank_accounts_id_tenant"),
        sa.ForeignKeyConstraint(
            ["company_id", "tenant_id"], ["companies.id", "companies.tenant_id"],
            name="fk_bank_accounts_company_tenant", ondelete="CASCADE",
        ),
    )
    op.create_index("ix_bank_accounts_tenant_id", "bank_accounts", ["tenant_id"])
    op.create_index("ix_bank_accounts_company_id", "bank_accounts", ["company_id"])
    _enable_rls("bank_accounts")

    # ---------- historico de processamento
    run_status = postgresql.ENUM("succeeded", "failed", name="processing_run_status")
    run_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "document_processing_runs",
        sa.Column("id", sa.UUID(), nullable=False),
        _tenant_column(),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("triggered_by", sa.UUID(), nullable=True),
        sa.Column("parser", sa.String(length=50), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(name="processing_run_status", create_type=False),
            nullable=False,
        ),
        sa.Column("error_message", sa.String(length=1000), nullable=True),
        sa.Column("transactions_imported", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["triggered_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["document_id", "tenant_id"], ["documents.id", "documents.tenant_id"],
            name="fk_processing_runs_document_tenant", ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_document_processing_runs_tenant_id", "document_processing_runs", ["tenant_id"]
    )
    op.create_index(
        "ix_document_processing_runs_document_id", "document_processing_runs", ["document_id"]
    )
    _enable_rls("document_processing_runs")

    # ---------- documentos
    op.add_column("documents", sa.Column("bank_account_id", sa.UUID(), nullable=True))
    op.add_column("documents", sa.Column("period_start", sa.Date(), nullable=True))
    op.add_column("documents", sa.Column("period_end", sa.Date(), nullable=True))
    op.add_column("documents", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("processing_error", sa.String(length=1000), nullable=True))
    op.create_index("ix_documents_bank_account_id", "documents", ["bank_account_id"])
    op.create_foreign_key(
        "fk_documents_bank_account_tenant", "documents", "bank_accounts",
        ["bank_account_id", "tenant_id"], ["id", "tenant_id"],
    )
    op.create_check_constraint(
        "ck_documents_period", "documents",
        "period_start IS NULL OR period_end IS NULL OR period_start <= period_end",
    )

    # Documentos ja processados: periodo pelas transacoes.
    op.execute("""
        UPDATE documents d
        SET period_start = p.first_date,
            period_end = p.last_date,
            processed_at = d.updated_at
        FROM (
            SELECT document_id, MIN(transaction_date) AS first_date,
                   MAX(transaction_date) AS last_date
            FROM transactions GROUP BY document_id
        ) p
        WHERE p.document_id = d.id AND d.status = 'extracted'
    """)

    # ---------- conciliacoes
    op.add_column("reconciliations", sa.Column("bank_document_id", sa.UUID(), nullable=True))
    op.add_column("reconciliations", sa.Column("accounting_document_id", sa.UUID(), nullable=True))
    op.add_column("reconciliations", sa.Column("bank_account_id", sa.UUID(), nullable=True))
    op.add_column("reconciliations", sa.Column("period_start", sa.Date(), nullable=True))
    op.add_column("reconciliations", sa.Column("period_end", sa.Date(), nullable=True))
    op.create_index("ix_reconciliations_bank_document_id", "reconciliations", ["bank_document_id"])
    op.create_index("ix_reconciliations_bank_account_id", "reconciliations", ["bank_account_id"])

    # Conciliacoes existentes: documentos e periodo deduzidos dos itens.
    op.execute("""
        UPDATE reconciliations r
        SET bank_document_id = x.bank_document_id,
            accounting_document_id = x.accounting_document_id,
            period_start = x.first_date,
            period_end = x.last_date
        FROM (
            SELECT i.reconciliation_id,
                   MAX(CASE WHEN d.source = 'bank' THEN d.id::text END)::uuid AS bank_document_id,
                   MAX(CASE WHEN d.source = 'accounting' THEN d.id::text END)::uuid AS accounting_document_id,
                   MIN(t.transaction_date) AS first_date,
                   MAX(t.transaction_date) AS last_date
            FROM reconciliation_match_items i
            JOIN transactions t ON t.id = i.transaction_id
            JOIN documents d ON d.id = t.document_id
            GROUP BY i.reconciliation_id
        ) x
        WHERE x.reconciliation_id = r.id
    """)

    for name, column, target in [
        ("fk_reconciliations_bank_document_tenant", "bank_document_id", "documents"),
        ("fk_reconciliations_accounting_document_tenant", "accounting_document_id", "documents"),
        ("fk_reconciliations_bank_account_tenant", "bank_account_id", "bank_accounts"),
    ]:
        op.create_foreign_key(
            name, "reconciliations", target, [column, "tenant_id"], ["id", "tenant_id"]
        )


def downgrade() -> None:
    for name in (
        "fk_reconciliations_bank_account_tenant",
        "fk_reconciliations_accounting_document_tenant",
        "fk_reconciliations_bank_document_tenant",
    ):
        op.drop_constraint(name, "reconciliations", type_="foreignkey")
    op.drop_index("ix_reconciliations_bank_account_id", table_name="reconciliations")
    op.drop_index("ix_reconciliations_bank_document_id", table_name="reconciliations")
    for column in ("period_end", "period_start", "bank_account_id",
                   "accounting_document_id", "bank_document_id"):
        op.drop_column("reconciliations", column)

    op.drop_constraint("ck_documents_period", "documents", type_="check")
    op.drop_constraint("fk_documents_bank_account_tenant", "documents", type_="foreignkey")
    op.drop_index("ix_documents_bank_account_id", table_name="documents")
    for column in ("processing_error", "processed_at", "period_end",
                   "period_start", "bank_account_id"):
        op.drop_column("documents", column)

    op.drop_table("document_processing_runs")
    op.execute("DROP TYPE IF EXISTS processing_run_status")
    op.drop_table("bank_accounts")
    op.execute("DROP TYPE IF EXISTS bank_account_type")
