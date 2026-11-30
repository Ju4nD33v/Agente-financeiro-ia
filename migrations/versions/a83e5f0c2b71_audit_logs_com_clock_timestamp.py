"""audit_logs.created_at com clock_timestamp

Revision ID: a83e5f0c2b71
Revises: f2c8a4e17d39
Create Date: 2026-11-30 21:30:00.000000

now() devolve o inicio da transacao: eventos gravados na mesma
transacao ficavam com o mesmo horario e sem ordem confiavel.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a83e5f0c2b71"
down_revision: Union[str, Sequence[str], None] = "f2c8a4e17d39"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "audit_logs", "created_at", server_default=sa.text("clock_timestamp()")
    )


def downgrade() -> None:
    op.alter_column("audit_logs", "created_at", server_default=sa.text("now()"))
