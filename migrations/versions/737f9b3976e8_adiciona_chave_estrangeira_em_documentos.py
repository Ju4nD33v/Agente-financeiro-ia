"""adiciona chave estrangeira em documentos

Revision ID: 737f9b3976e8
Revises: 7dd723d2c07b
Create Date: 2026-11-12 18:53:08.086478

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '737f9b3976e8'
down_revision: Union[str, Sequence[str], None] = '7dd723d2c07b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

def _create_documents_table_if_missing() -> None:
    """
    A tabela documents foi criada fora do Alembic no primeiro
    ambiente de desenvolvimento. Sem este bloco, um banco novo
    (producao, CI, testes) nao consegue aplicar as migrations.
    Bancos que ja possuem a tabela nao sao alterados.
    """

    bind = op.get_bind()

    if sa.inspect(bind).has_table("documents"):
        return

    document_status = postgresql.ENUM(
        "received",
        "processing",
        "extracted",
        "review_required",
        "error",
        name="document_status",
    )
    document_status.create(bind, checkfirst=True)

    op.create_table(
        "documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("extension", sa.String(length=10), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(name="document_status", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(
        "ix_documents_company_id",
        "documents",
        ["company_id"],
        unique=False,
    )

    op.create_index(
        "ix_documents_company_hash",
        "documents",
        ["company_id", "file_hash"],
        unique=False,
    )


def upgrade() -> None:
    _create_documents_table_if_missing()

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
