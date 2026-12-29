"""Helpers dos testes de integracao (fabricas e tokens)."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from sqlalchemy.orm import Session

from app.models import Company, Membership, MembershipCompany, Tenant, User
from app.schemas import calculate_cnpj_digit
from app.security import (
    JWT_ALGORITHM,
    JWT_SECRET_KEY,
    create_access_token,
    hash_password,
)


PASSWORD = "SenhaForte123"

def legal_acceptance():
    from app.services.legal import legal_document
    return {"accept_terms": True, "terms_version": legal_document()["version"]}



def make_cnpj() -> str:
    base = f"{uuid.uuid4().int % 10**8:08d}0001"
    first = calculate_cnpj_digit(base, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    second = calculate_cnpj_digit(
        base + first,
        [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2],
    )
    return base + first + second


class Factory:
    """Cria registros diretamente no banco de teste."""

    def __init__(self, db: Session):
        self.db = db

    def tenant(self, tenant_type="accounting_office", is_active=True):
        tenant = Tenant(
            name=f"Org {uuid.uuid4().hex[:6]}",
            tenant_type=tenant_type,
            is_active=is_active,
        )
        self.db.add(tenant)
        self.db.flush()
        return tenant

    def user(self, is_active=True):
        user = User(
            full_name="Usuario Teste",
            email=f"user-{uuid.uuid4().hex[:10]}@example.com",
            hashed_password=hash_password(PASSWORD),
            is_active=is_active,
        )
        self.db.add(user)
        self.db.flush()
        return user

    def membership(self, tenant, user, role="owner"):
        membership = Membership(
            tenant_id=tenant.id,
            user_id=user.id,
            role=role,
        )
        self.db.add(membership)
        self.db.flush()
        return membership

    def company(self, tenant, is_active=True):
        company = Company(
            tenant_id=tenant.id,
            legal_name=f"Empresa {uuid.uuid4().hex[:6]} LTDA",
            cnpj=make_cnpj(),
            is_active=is_active,
        )
        self.db.add(company)
        self.db.flush()
        return company

    def member(self, tenant, role="accountant", companies=None):
        """
        Novo usuario na organizacao. Com `companies`, o acesso fica
        restrito a essas empresas (all_companies=False).
        """
        user = self.user()
        membership = self.membership(tenant, user, role=role)

        if companies is not None:
            membership.all_companies = False
            for company in companies:
                self.db.add(
                    MembershipCompany(
                        membership_id=membership.id,
                        company_id=company.id,
                    )
                )
            self.db.flush()

        first = companies[0] if companies else None
        return Account(tenant=tenant, user=user, company=first, membership=membership)

    def account(self, role="owner", tenant_type="accounting_office"):
        """Tenant + usuario com perfil + uma empresa."""
        tenant = self.tenant(tenant_type=tenant_type)
        user = self.user()
        membership = self.membership(tenant, user, role=role)
        company = self.company(tenant)
        return Account(
            tenant=tenant, user=user, company=company, membership=membership
        )


class Account:
    def __init__(self, tenant, user, company, membership=None):
        self.tenant = tenant
        self.user = user
        self.company = company
        self.membership = membership

    @property
    def headers(self):
        return auth_headers(self.user)

    def company_headers(self, company=None):
        target = company or self.company
        return {
            **auth_headers(self.user),
            "X-Company-Id": str(target.id),
        }


def auth_headers(user):
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def expired_token(user):
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": str(user.id),
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
            "type": "access",
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )


def csv_bytes(rows: list[tuple[str, str, str]]) -> bytes:
    """Monta um CSV no formato aceito pelo parser (data, descricao, valor)."""
    lines = ["data,descricao,valor"]
    lines += [f"{date},{description},{amount}" for date, description, amount in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def upload(client, account, content, filename="extrato.csv",
           source="bank", company=None):
    return client.post(
        "/documents/upload",
        headers=account.company_headers(company),
        data={"source": source},
        files={"file": (filename, content, "application/octet-stream")},
    )


def upload_and_process(client, account, rows, source="bank", company=None):
    response = upload(
        client,
        account,
        csv_bytes(rows),
        filename=f"{source}-{uuid.uuid4().hex[:6]}.csv",
        source=source,
        company=company,
    )
    assert response.status_code == 201, response.text
    document_id = response.json()["id"]

    processed = client.post(
        f"/documents/{document_id}/process",
        headers=account.company_headers(company),
    )
    assert processed.status_code == 200, processed.text
    return document_id


def create_bank_account(client, account, company=None, **overrides):
    data = {
        "bank_code": "341",
        "bank_name": "Itau",
        "branch": "0001",
        "account_number": f"{uuid.uuid4().int % 10**6:06d}-1",
        "account_type": "checking",
    }
    data.update(overrides)
    response = client.post(
        "/bank-accounts/", headers=account.company_headers(company), json=data
    )
    assert response.status_code == 201, response.text
    return response.json()
