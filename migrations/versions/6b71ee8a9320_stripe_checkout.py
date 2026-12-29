"""Persiste a sessão Stripe pendente de cada organização."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "6b71ee8a9320"
down_revision = "b71d4e9a3c20"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("subscriptions", sa.Column("stripe_checkout", JSONB(), nullable=True))


def downgrade():
    op.drop_column("subscriptions", "stripe_checkout")
