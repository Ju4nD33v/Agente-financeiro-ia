"""row level security nas tabelas de dados

Revision ID: e5b9c2d48a13
Revises: d7a1f3c95b62
Create Date: 2026-11-30 19:00:00.000000

- Cria o papel de grupo `conciliacao_app_role` (sem login), com
  privilegios de leitura/escrita. O usuario de login da aplicacao
  (scripts/create_app_db_user.py) e membro desse papel.
- Ativa RLS nas tabelas de dados: cada linha so e visivel/gravavel
  quando tenant_id = app.tenant_id da transacao.
- O dono das tabelas (usuario das migrations) nao e afetado, para que
  migrations de dados continuem funcionando. Por isso a aplicacao NAO
  pode usar o usuario dono nem um superusuario.
"""
from typing import Sequence, Union

from alembic import op


revision: str = "e5b9c2d48a13"
down_revision: Union[str, Sequence[str], None] = "d7a1f3c95b62"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


APP_ROLE = "conciliacao_app_role"

RLS_TABLES = [
    "documents",
    "transactions",
    "reconciliations",
    "reconciliation_matches",
    "reconciliation_match_items",
]

TENANT_MATCHES = (
    "tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid"
)


def upgrade() -> None:
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
        END
        $$;
    """)

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
    )
    # A aplicacao nao altera o controle de versoes do banco
    # nem modifica a auditoria (somente inclusao).
    op.execute(f"REVOKE ALL ON alembic_version FROM {APP_ROLE}")
    op.execute(f"REVOKE UPDATE, DELETE ON audit_logs FROM {APP_ROLE}")

    # Tabelas criadas por migrations futuras ja nascem com acesso.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )

    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
            USING ({TENANT_MATCHES})
            WITH CHECK ({TENANT_MATCHES})
        """)


def downgrade() -> None:
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}"
    )
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    # O papel e global ao servidor e pode estar em uso por outros
    # bancos (ex.: banco de testes); nao e removido aqui.
