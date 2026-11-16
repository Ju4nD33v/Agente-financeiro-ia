
"""adiciona status approved e rejected

Revision ID: 21eec073e708
Revises: 1a810cce778b
"""

from typing import Sequence, Union

from alembic import op


revision: str = "21eec073e708"
down_revision: Union[str, Sequence[str], None] = "1a810cce778b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE match_status ADD VALUE IF NOT EXISTS 'approved'"
    )
    op.execute(
        "ALTER TYPE match_status ADD VALUE IF NOT EXISTS 'rejected'"
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM reconciliation_matches
                WHERE status::text IN ('approved', 'rejected')
            ) THEN
                RAISE EXCEPTION
                    'Não é possível remover approved/rejected: existem registros.';
            END IF;
        END
        $$;
    """)

    op.execute("""
        CREATE TYPE match_status_old AS ENUM (
            'exact',
            'probable',
            'divergent',
            'unmatched',
            'duplicate',
            'suggested'
        )
    """)

    op.execute("""
        ALTER TABLE reconciliation_matches
        ALTER COLUMN status
        TYPE match_status_old
        USING status::text::match_status_old
    """)

    op.execute("DROP TYPE match_status")
    op.execute("ALTER TYPE match_status_old RENAME TO match_status")

