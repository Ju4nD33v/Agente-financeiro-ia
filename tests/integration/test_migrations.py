from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.database import Base
import app.models  # noqa: F401  (registra as tabelas no metadata)


def test_database_built_from_migrations_matches_models(engine):
    """O banco de teste e criado do zero so com as migrations."""

    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection,
            opts={"compare_type": True},
        )
        differences = compare_metadata(context, Base.metadata)

    assert differences == []
