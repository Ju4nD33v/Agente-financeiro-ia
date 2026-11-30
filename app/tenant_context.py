"""
Organizacao (tenant) ativa na sessao do banco.

Depois que o acesso a uma empresa e validado (app/permissions.py),
a organizacao fica gravada na variavel `app.tenant_id` do PostgreSQL,
local a transacao. O banco usa essa variavel para:

- preencher `tenant_id` nas tabelas de dados (valor padrao);
- filtrar linhas pelas politicas de Row-Level Security.

Sem organizacao definida, inserts falham (tenant_id nulo) e as
consultas nas tabelas protegidas nao retornam nada.
"""

import uuid

from sqlalchemy import event, text
from sqlalchemy.orm import Session


_SESSION_KEY = "tenant_id"

_SET_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")


def set_tenant(db: Session, tenant_id: uuid.UUID) -> None:
    value = str(tenant_id)
    db.info[_SESSION_KEY] = value
    db.execute(_SET_TENANT, {"tenant_id": value})


def current_tenant(db: Session) -> str | None:
    return db.info.get(_SESSION_KEY)


@event.listens_for(Session, "after_begin")
def _reapply_tenant(session, transaction, connection):
    # set_config(..., true) vale so ate o fim da transacao; cada nova
    # transacao da mesma requisicao (apos um commit) recebe o valor de novo.
    value = session.info.get(_SESSION_KEY)

    if value:
        connection.execute(_SET_TENANT, {"tenant_id": value})
