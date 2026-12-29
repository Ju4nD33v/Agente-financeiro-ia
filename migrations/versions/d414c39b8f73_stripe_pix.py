"""Vincula o período pré-pago ao pagamento Pix que o concedeu."""

import sqlalchemy as sa
from alembic import op

revision = "d414c39b8f73"
down_revision = "6b71ee8a9320"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("subscriptions", sa.Column("stripe_pix_payment_id", sa.String(100)))
    op.create_unique_constraint("uq_subscriptions_stripe_pix_payment_id", "subscriptions", ["stripe_pix_payment_id"])


def downgrade():
    op.drop_constraint("uq_subscriptions_stripe_pix_payment_id", "subscriptions", type_="unique")
    op.drop_column("subscriptions", "stripe_pix_payment_id")
