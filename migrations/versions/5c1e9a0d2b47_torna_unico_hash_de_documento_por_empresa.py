"""torna unico o hash de documento por empresa

Revision ID: 5c1e9a0d2b47
Revises: 21eec073e708
Create Date: 2026-11-30 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = "5c1e9a0d2b47"
down_revision: Union[str, Sequence[str], None] = "21eec073e708"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Substitui o indice comum por um indice unico."""

    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM documents
                GROUP BY company_id, file_hash
                HAVING COUNT(*) > 1
            ) THEN
                RAISE EXCEPTION
                    'Existem documentos duplicados na mesma empresa. Resolva antes de migrar.';
            END IF;
        END
        $$;
    """)

    op.create_index(
        "uq_documents_company_hash",
        "documents",
        ["company_id", "file_hash"],
        unique=True,
    )

    op.drop_index(
        "ix_documents_company_hash",
        table_name="documents",
    )


def downgrade() -> None:
    op.create_index(
        "ix_documents_company_hash",
        "documents",
        ["company_id", "file_hash"],
        unique=False,
    )

    op.drop_index(
        "uq_documents_company_hash",
        table_name="documents",
    )
