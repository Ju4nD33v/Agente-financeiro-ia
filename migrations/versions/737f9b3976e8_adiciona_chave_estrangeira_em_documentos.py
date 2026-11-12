"""adiciona chave estrangeira em documentos

Revision ID: 737f9b3976e8
Revises: 7dd723d2c07b
Create Date: 2026-11-12 18:53:08.086478

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '737f9b3976e8'
down_revision: Union[str, Sequence[str], None] = '7dd723d2c07b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def upgrade() -> None:
    op.create_foreign_key(
        "fk_documents_company_id_companies",
        "documents",
        "companies",
        ["company_id"],
        ["id"],
        ondelete="CASCADE"
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_documents_company_id_companies",
        "documents",
        type_="foreignkey"
    )
