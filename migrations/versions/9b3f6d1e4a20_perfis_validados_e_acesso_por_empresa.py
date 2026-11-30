"""perfis validados e acesso por empresa

Revision ID: 9b3f6d1e4a20
Revises: 5c1e9a0d2b47
Create Date: 2026-11-30 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9b3f6d1e4a20"
down_revision: Union[str, Sequence[str], None] = "5c1e9a0d2b47"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Falha com mensagem clara se existir perfil fora do permitido.
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM memberships
                WHERE role NOT IN ('owner', 'admin', 'accountant')
            ) THEN
                RAISE EXCEPTION
                    'Existem vinculos com perfil invalido. Corrija antes de migrar.';
            END IF;
        END
        $$;
    """)

    op.create_check_constraint(
        "ck_memberships_role",
        "memberships",
        "role IN ('owner', 'admin', 'accountant')",
    )

    # Vinculos existentes mantem o comportamento atual (todas as empresas).
    op.add_column(
        "memberships",
        sa.Column(
            "all_companies",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )

    op.create_table(
        "membership_companies",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("membership_id", sa.UUID(), nullable=False),
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"], ["memberships.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["company_id"], ["companies.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "membership_id", "company_id", name="uq_membership_company"
        ),
    )

    op.create_index(
        op.f("ix_membership_companies_company_id"),
        "membership_companies",
        ["company_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_membership_companies_company_id"),
        table_name="membership_companies",
    )
    op.drop_table("membership_companies")
    op.drop_column("memberships", "all_companies")
    op.drop_constraint("ck_memberships_role", "memberships", type_="check")
