
"""adiciona status suggested nas conciliacoes

Revision ID: 1a810cce778b
Revises: eb79dd167a1b
Create Date: 2026-11-16 14:44:34.498801

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1a810cce778b'
down_revision: Union[str, Sequence[str], None] = 'eb79dd167a1b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Adiciona o status de sugestão da IA."""
    op.execute(
        "ALTER TYPE match_status ADD VALUE IF NOT EXISTS 'suggested'"
    )


def downgrade() -> None:
    """Remove suggested sem descartar registros existentes."""

    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM reconciliation_matches
                WHERE status::text = 'suggested'
            ) THEN
                RAISE EXCEPTION
                    'Não é possível remover suggested: existem sugestões registradas.';
            END IF;
        END
        $$;
    """)

    op.execute("""
        CREATE TYPE match_status_new AS ENUM (
            'exact',
            'probable',
            'divergent',
            'unmatched',
            'duplicate'
        )
    """)

    op.execute("""
        ALTER TABLE reconciliation_matches
        ALTER COLUMN status
        TYPE match_status_new
        USING status::text::match_status_new
    """)

    op.execute("DROP TYPE match_status")

    op.execute(
        "ALTER TYPE match_status_new RENAME TO match_status"
    )

