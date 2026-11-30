"""auditoria e revisao humana

Revision ID: c4d2e8a71f05
Revises: 9b3f6d1e4a20
Create Date: 2026-11-30 17:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c4d2e8a71f05"
down_revision: Union[str, Sequence[str], None] = "9b3f6d1e4a20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- revisao humana nos matches
    op.add_column(
        "reconciliation_matches",
        sa.Column("reviewed_by", sa.UUID(), nullable=True),
    )
    op.add_column(
        "reconciliation_matches",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "reconciliation_matches",
        sa.Column("review_note", sa.String(length=1000), nullable=True),
    )
    op.create_foreign_key(
        "reconciliation_matches_reviewed_by_fkey",
        "reconciliation_matches",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )

    # ---- auditoria
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("company_id", sa.UUID(), nullable=True),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("entity_type", sa.String(length=50), nullable=True),
        sa.Column("entity_id", sa.UUID(), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_logs_tenant_created",
        "audit_logs",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_audit_logs_entity",
        "audit_logs",
        ["entity_type", "entity_id"],
    )
    op.create_index(
        "ix_audit_logs_actor_created",
        "audit_logs",
        ["actor_user_id", "created_at"],
    )

    # Somente inclusao: bloqueia UPDATE e DELETE para qualquer usuario.
    op.execute("""
        CREATE FUNCTION audit_logs_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs e somente inclusao (% bloqueado).', TG_OP;
        END
        $$;
    """)
    op.execute("""
        CREATE TRIGGER audit_logs_append_only
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS audit_logs_append_only ON audit_logs")
    op.execute("DROP FUNCTION IF EXISTS audit_logs_append_only()")
    op.drop_index("ix_audit_logs_actor_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_entity", table_name="audit_logs")
    op.drop_index("ix_audit_logs_tenant_created", table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_constraint(
        "reconciliation_matches_reviewed_by_fkey",
        "reconciliation_matches",
        type_="foreignkey",
    )
    op.drop_column("reconciliation_matches", "review_note")
    op.drop_column("reconciliation_matches", "reviewed_at")
    op.drop_column("reconciliation_matches", "reviewed_by")
