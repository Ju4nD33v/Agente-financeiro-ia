"""
Cria ou atualiza o usuario de banco usado pela aplicacao.

A aplicacao precisa de um usuario SEM superusuario, SEM BYPASSRLS e
que NAO seja dono das tabelas, para que o Row-Level Security valha.
As migrations continuam com o usuario dono (MIGRATION_DATABASE_URL).

Uso (a senha nunca e exibida):

    APP_DB_USER=conciliacao_app APP_DB_PASSWORD=... \\
    MIGRATION_DATABASE_URL=postgresql+psycopg2://dono:...@host/banco \\
    python scripts/create_app_db_user.py

Requer que as migrations ja tenham criado o papel conciliacao_app_role.
"""

import os
import re
import sys

import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import make_url


APP_ROLE = "conciliacao_app_role"


def ensure_app_user(owner_url: str, username: str, password: str) -> None:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", username):
        raise ValueError("Nome de usuario invalido.")

    if len(password) < 24:
        raise ValueError("Use uma senha com pelo menos 24 caracteres.")

    url = make_url(owner_url)

    connection = psycopg2.connect(
        host=url.host,
        port=url.port,
        dbname=url.database,
        user=url.username,
        password=url.password,
    )
    connection.autocommit = True

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,))
            exists = cursor.fetchone() is not None

            statement = "ALTER ROLE {} WITH" if exists else "CREATE ROLE {} WITH"
            cursor.execute(
                sql.SQL(
                    statement
                    + " LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
                    + " NOBYPASSRLS PASSWORD {}"
                ).format(sql.Identifier(username), sql.Literal(password))
            )
            cursor.execute(
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(APP_ROLE), sql.Identifier(username)
                )
            )
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        ensure_app_user(
            owner_url=os.environ["MIGRATION_DATABASE_URL"],
            username=os.environ.get("APP_DB_USER", "conciliacao_app"),
            password=os.environ["APP_DB_PASSWORD"],
        )
    except KeyError as missing:
        sys.exit(f"Variavel de ambiente ausente: {missing}")

    print("Usuario da aplicacao pronto.")
