import re

from typing import Literal

from uuid import UUID
from datetime import date, datetime
from decimal import Decimal
from pydantic import ConfigDict

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    StrictBool,
    field_validator,
    model_validator
)


def calculate_cnpj_digit(base: str, weights: list[int]) -> str:

    total = sum(
        (ord(character) - 48) * weight
        for character, weight in zip(base, weights)
    )

    remainder = total % 11

    if remainder < 2:
        return "0"

    return str(11 - remainder)


def validate_cnpj(cnpj: str) -> bool:

    if not re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", cnpj):
        return False

    first_weights = [
        5, 4, 3, 2, 9, 8,
        7, 6, 5, 4, 3, 2
    ]

    second_weights = [
        6, 5, 4, 3, 2, 9, 8,
        7, 6, 5, 4, 3, 2
    ]

    first_digit = calculate_cnpj_digit(
        cnpj[:12],
        first_weights
    )

    second_digit = calculate_cnpj_digit(
        cnpj[:12] + first_digit,
        second_weights
    )

    return cnpj[-2:] == first_digit + second_digit


class TenantRegistrationIn(BaseModel):

    full_name: str = Field(
        min_length=2,
        max_length=150
    )

    email: EmailStr

    password: str = Field(
        min_length=8,
        max_length=128
    )

    tenant_name: str = Field(
        min_length=2,
        max_length=150
    )

    tenant_type: Literal[
        "accounting_office",
        "direct_company"
    ]

    # Aceite explícito e versão exata retornada por GET /legal/terms.
    accept_terms: StrictBool
    terms_version: str = Field(min_length=1, max_length=100)

    company_legal_name: str | None = None

    company_cnpj: str | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):

        return str(value).strip().lower()

    @field_validator("company_cnpj", mode="before")
    @classmethod
    def normalize_cnpj(cls, value):

        if value is None:
            return None

        value = re.sub(r"[./\-\s]", "", str(value))
        value = value.upper()

        if not validate_cnpj(value):
            raise ValueError("CNPJ inválido.")

        return value

    @model_validator(mode="after")
    def validate_registration(self):

        if self.tenant_type == "direct_company":

            if not self.company_legal_name:
                raise ValueError(
                    "Informe a razão social da empresa."
                )

            if not self.company_cnpj:
                raise ValueError(
                    "Informe o CNPJ da empresa."
                )

        return self

class UserPublic(BaseModel):

    id: str
    full_name: str
    email: EmailStr


class TenantPublic(BaseModel):

    id: str
    name: str
    tenant_type: str


class RegistrationOut(BaseModel):

    user: UserPublic
    tenant: TenantPublic
    company: dict | None = None


class LoginIn(BaseModel):

    email: EmailStr

    password: str = Field(
        min_length=1,
        max_length=128
    )


class TokenOut(BaseModel):

    access_token: str

    token_type: str = "bearer"

    expires_in: int

    # Opaco, de longa duracao; use em POST /auth/refresh.
    refresh_token: str | None = None

from uuid import UUID
from datetime import datetime
from pydantic import ConfigDict


class CompanyCreateIn(BaseModel):

    tenant_id: UUID

    legal_name: str = Field(
        min_length=2,
        max_length=200
    )

    trade_name: str | None = Field(
        default=None,
        max_length=200
    )

    cnpj: str

    @field_validator("legal_name")
    @classmethod
    def normalize_legal_name(cls, value):
        return value.strip()

    @field_validator("trade_name")
    @classmethod
    def normalize_trade_name(cls, value):
        if value is None:
            return None
        return value.strip() or None

    @field_validator("cnpj")
    @classmethod
    def normalize_company_cnpj(cls, value):

        value = re.sub(r"[./\-\s]", "", value).upper()

        if not validate_cnpj(value):
            raise ValueError("CNPJ inválido.")

        return value


class CompanyUpdateIn(BaseModel):

    legal_name: str | None = Field(
        default=None,
        min_length=2,
        max_length=200
    )

    trade_name: str | None = Field(
        default=None,
        max_length=200
    )

    cnpj: str | None = None

    @field_validator("legal_name")
    @classmethod
    def normalize_update_legal_name(cls, value):
        if value is None:
            return None
        return value.strip()

    @field_validator("trade_name")
    @classmethod
    def normalize_update_trade_name(cls, value):
        if value is None:
            return None
        return value.strip() or None

    @field_validator("cnpj")
    @classmethod
    def normalize_update_cnpj(cls, value):

        if value is None:
            return None

        value = re.sub(r"[./\-\s]", "", value).upper()

        if not validate_cnpj(value):
            raise ValueError("CNPJ inválido.")

        return value

    @model_validator(mode="after")
    def validate_update(self):

        if not self.model_fields_set:
            raise ValueError(
                "Informe pelo menos um campo para atualizar."
            )

        if (
            "legal_name" in self.model_fields_set
            and not self.legal_name
        ):
            raise ValueError(
                "A razao social nao pode ficar vazia."
            )

        if (
            "cnpj" in self.model_fields_set
            and not self.cnpj
        ):
            raise ValueError(
                "O CNPJ nao pode ficar vazio."
            )

        return self


class CompanyOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    legal_name: str
    trade_name: str | None
    cnpj: str
    is_active: bool
    created_at: datetime


class MemberOut(BaseModel):

    membership_id: UUID
    user_id: UUID
    full_name: str
    email: EmailStr
    role: str
    all_companies: bool
    company_ids: list[UUID]
    created_at: datetime


class MemberUpdateIn(BaseModel):
    """
    Altera perfil e acesso de um membro.

    - all_companies: so tem efeito para accountant (owner/admin
      sempre acessam todas as empresas).
    - company_ids: substitui a lista de empresas liberadas quando
      all_companies for False.
    """

    role: Literal["owner", "admin", "accountant", "user"] | None = None
    all_companies: bool | None = None
    company_ids: list[UUID] | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_member_update(self):

        if not self.model_fields_set:
            raise ValueError("Informe pelo menos um campo para atualizar.")

        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"O campo {field} não pode ser nulo.")

        return self


class MeCompanyOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    legal_name: str
    trade_name: str | None
    cnpj: str
    is_active: bool


class MeMembershipOut(BaseModel):

    tenant_id: UUID
    tenant_name: str
    tenant_type: str
    role: str
    companies: list[MeCompanyOut]


class MeOut(BaseModel):

    id: UUID
    full_name: str
    email: EmailStr
    is_active: bool
    memberships: list[MeMembershipOut]


class TransactionOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    transaction_date: date
    description: str
    amount: Decimal
    row_number: int
    counterparty_name: str | None = None
    counterparty_document: str | None = None
    external_id: str | None = None
    transaction_type: str | None = None
    created_at: datetime
    # Preenchido na listagem de movimentacoes.
    reconciled: bool | None = None
    source: str | None = None

class ReconciliationCreateIn(BaseModel):

    bank_document_id: UUID

    accounting_document_id: UUID

    # Reprocessa somente as pendencias de documentos ja conciliados.
    rerun: bool = False

    # Convencao de sinais do arquivo contabil (P12).
    accounting_sign: Literal["auto", "same", "inverted"] = "auto"


class ManualMatchIn(BaseModel):
    """Conciliacao manual: 1:1, 1:N ou N:1 (soma dos valores deve bater)."""

    bank_transaction_ids: list[UUID] = Field(min_length=1, max_length=100)
    accounting_transaction_ids: list[UUID] = Field(min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=1000)
    # Permite diferenca de valor (ex.: juros, tarifa) desde que justificada.
    allow_difference: bool = False

    @model_validator(mode="after")
    def check_note(self):
        if self.allow_difference and not (self.note and self.note.strip()):
            raise ValueError("Justifique a diferença de valor em 'note'.")
        return self


class OpenItemOut(BaseModel):
    id: UUID
    document_id: UUID
    source: str
    transaction_date: date
    description: str
    amount: Decimal
    counterparty_name: str | None
    counterparty_document: str | None
    last_status: str | None


class ReviewDecisionIn(BaseModel):

    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value):
        if value is None:
            return None
        return value.strip() or None


class ReconciliationMatchOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: str
    confidence: Decimal | None
    rule: str | None
    explanation: str | None
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None


class ReconciliationMatchReviewOut(BaseModel):

    id: UUID
    status: str
    confidence: Decimal | None
    rule: str | None
    explanation: str | None
    reviewed_by: UUID | None = None
    reviewed_at: datetime | None = None
    review_note: str | None = None

    bank_transactions: list[TransactionOut]
    accounting_transactions: list[TransactionOut]



class ReconciliationOut(BaseModel):

    id: UUID
    company_id: UUID
    status: str
    accounting_sign: str | None = None
    skipped_already_reconciled: int = 0
    bank_account_id: UUID | None = None
    bank_document_id: UUID | None = None
    accounting_document_id: UUID | None = None
    period_start: date | None = None
    period_end: date | None = None

    total_bank_transactions: int
    total_accounting_transactions: int

    exact_matches: int
    probable_matches: int
    divergent_matches: int
    duplicate_matches: int
    suggested_matches: int
    unmatched_transactions: int

class AuditLogOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID | None
    company_id: UUID | None
    actor_user_id: UUID | None
    action: str
    entity_type: str | None
    entity_id: UUID | None
    details: dict | None
    ip_address: str | None
    user_agent: str | None
    created_at: datetime


# ---------- contas bancarias

def _digits_with_check(value: str, max_digits: int, label: str) -> str:
    """Aceita '1234', '1234-5', '12.345-X'; guarda sem pontos/espacos."""

    normalized = re.sub(r"[.\s]", "", value).upper()

    if not re.fullmatch(rf"\d{{1,{max_digits}}}(-?[0-9X])?", normalized):
        raise ValueError(f"{label} inválido.")

    return normalized


class BankAccountCreateIn(BaseModel):

    bank_code: str = Field(description="Código COMPE com 3 dígitos (ex.: 001, 341).")
    bank_name: str | None = Field(default=None, max_length=100)
    branch: str
    account_number: str
    account_type: Literal["checking", "savings", "payment", "investment"] = "checking"
    nickname: str | None = Field(default=None, max_length=100)

    @field_validator("bank_code")
    @classmethod
    def validate_bank_code(cls, value):
        value = value.strip()
        if not re.fullmatch(r"\d{3}", value):
            raise ValueError("Código do banco deve ter 3 dígitos.")
        return value

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value):
        return _digits_with_check(value, 6, "Agência")

    @field_validator("account_number")
    @classmethod
    def validate_account_number(cls, value):
        return _digits_with_check(value, 15, "Número da conta")

    @field_validator("bank_name", "nickname")
    @classmethod
    def strip_optional(cls, value):
        if value is None:
            return None
        return value.strip() or None


class BankAccountUpdateIn(BaseModel):
    """Banco, agencia e numero nao mudam: crie outra conta."""

    bank_name: str | None = Field(default=None, max_length=100)
    nickname: str | None = Field(default=None, max_length=100)
    account_type: Literal["checking", "savings", "payment", "investment"] | None = None

    @field_validator("bank_name", "nickname")
    @classmethod
    def strip_optional(cls, value):
        if value is None:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def require_field(self):
        if not self.model_fields_set:
            raise ValueError("Informe pelo menos um campo para atualizar.")
        if "account_type" in self.model_fields_set and self.account_type is None:
            raise ValueError("O tipo de conta não pode ser nulo.")
        return self


class BankAccountOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    bank_code: str
    bank_name: str | None
    branch: str
    account_number: str
    account_type: str
    nickname: str | None
    is_active: bool
    created_at: datetime


class ProcessingRunOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    triggered_by: UUID | None
    parser: str
    status: str
    error_message: str | None
    transactions_imported: int
    started_at: datetime
    finished_at: datetime


class ReconciliationSummaryOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    status: str
    bank_account_id: UUID | None
    bank_document_id: UUID | None
    accounting_document_id: UUID | None
    period_start: date | None
    period_end: date | None
    created_by: UUID | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    # Quantidade de resultados por situacao (exact, probable, ...).
    match_counts: dict[str, int]


# ---------- extracao de documentos

class PendingTransactionIn(BaseModel):
    transaction_date: date
    description: str = Field(min_length=1, max_length=500)
    amount: Decimal = Field(max_digits=15, decimal_places=2)
    row_number: int | None = Field(default=None, ge=1)
    counterparty_name: str | None = Field(default=None, max_length=200)
    counterparty_document: str | None = Field(default=None, max_length=14)
    external_id: str | None = Field(default=None, max_length=100)
    transaction_type: str | None = Field(default=None, max_length=30)


class PendingFiscalDocumentIn(BaseModel):
    model: Literal["nfe", "nfce", "nfse"]
    access_key: str | None = Field(default=None, max_length=60)
    number: str | None = Field(default=None, max_length=20)
    series: str | None = Field(default=None, max_length=10)
    issue_date: date | None = None
    issuer_document: str | None = Field(default=None, max_length=14)
    issuer_name: str | None = Field(default=None, max_length=200)
    recipient_document: str | None = Field(default=None, max_length=14)
    recipient_name: str | None = Field(default=None, max_length=200)
    total_amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    taxes: dict[str, Decimal] | None = None
    installments: list[dict] | None = None
    description: str | None = Field(default=None, max_length=500)


class ExtractionConfirmIn(BaseModel):
    """Correcoes do usuario. Listas enviadas substituem as extraidas."""

    document_type: str | None = Field(default=None, max_length=30)
    transactions: list[PendingTransactionIn] | None = Field(default=None, max_length=20000)
    fiscal_documents: list[PendingFiscalDocumentIn] | None = Field(default=None, max_length=10)
    fields: dict | None = None


class ExtractionOut(BaseModel):
    document_id: UUID
    status: str
    document_type: str | None
    confidence: Decimal | None
    parser: str | None
    fields: dict
    issues: list[str]
    account_info: dict
    pending_transactions: list[dict]
    pending_fiscal_documents: list[dict]


class FiscalDocumentOut(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    company_id: UUID
    document_id: UUID | None
    model: str
    access_key: str | None
    number: str | None
    series: str | None
    issue_date: date | None
    issuer_document: str | None
    issuer_name: str | None
    recipient_document: str | None
    recipient_name: str | None
    direction: str
    total_amount: Decimal
    taxes: dict | None
    installments: list | None
    description: str | None
    status: str
    created_at: datetime


# ---------- contas a pagar e a receber

def _normalize_party_document(value):
    if value is None:
        return None
    value = re.sub(r"[./\-\s]", "", str(value)).upper()
    if not value:
        return None
    from app.services.document_processor.common import normalize_document_number

    normalized = normalize_document_number(value)
    if normalized is None:
        raise ValueError("CPF/CNPJ inválido.")
    return normalized


class CounterpartyIn(BaseModel):
    kind: Literal["supplier", "customer", "both"] = "supplier"
    name: str = Field(min_length=2, max_length=200)
    document: str | None = None
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)

    @field_validator("document")
    @classmethod
    def validate_document(cls, value):
        return _normalize_party_document(value)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value):
        return value.strip()


class CounterpartyUpdateIn(BaseModel):
    kind: Literal["supplier", "customer", "both"] | None = None
    name: str | None = Field(default=None, min_length=2, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=30)
    is_active: bool | None = None


class CounterpartyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: str
    name: str
    document: str | None
    email: str | None
    phone: str | None
    is_active: bool
    created_at: datetime


class FinancialEntryIn(BaseModel):
    kind: Literal["payable", "receivable"]
    description: str = Field(min_length=2, max_length=300)
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    due_date: date
    issue_date: date | None = None
    counterparty_id: UUID | None = None
    category: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1000)
    recurrence: Literal["none", "weekly", "monthly", "yearly"] = "none"
    # Quantas ocorrencias gerar quando recorrente (inclui a primeira).
    occurrences: int = Field(default=1, ge=1, le=60)

    @model_validator(mode="after")
    def check_recurrence(self):
        if self.recurrence == "none" and self.occurrences != 1:
            raise ValueError("Ocorrências só se aplicam a contas recorrentes.")
        return self


class FinancialEntryUpdateIn(BaseModel):
    description: str | None = Field(default=None, min_length=2, max_length=300)
    amount: Decimal | None = Field(default=None, gt=0, max_digits=15, decimal_places=2)
    due_date: date | None = None
    counterparty_id: UUID | None = None
    category: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("description", "amount", "due_date")
    @classmethod
    def required_when_sent(cls, value):
        if value is None:
            raise ValueError("Este campo não pode ser nulo.")
        if isinstance(value, str) and len(value.strip()) < 2:
            raise ValueError("Informe uma descrição com pelo menos dois caracteres.")
        return value


class FinancialEntryOut(BaseModel):
    id: UUID
    company_id: UUID
    kind: str
    counterparty_id: UUID | None
    counterparty_name: str | None
    description: str
    category: str | None
    amount: Decimal
    paid_amount: Decimal
    open_balance: Decimal
    issue_date: date | None
    due_date: date
    paid_at: date | None
    status: str
    overdue: bool
    days_late: int | None
    paid_late: bool
    fiscal_document_id: UUID | None
    source_document_id: UUID | None
    installment_number: str | None
    recurrence: str
    recurrence_group_id: UUID | None
    notes: str | None
    created_at: datetime


class EntryFromDocumentIn(BaseModel):
    kind: Literal["payable", "receivable"] = "payable"


class ManualSettlementIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=15, decimal_places=2)
    settled_at: date
    transaction_id: UUID | None = None
    note: str | None = Field(default=None, max_length=1000)


class SettlementSuggestIn(BaseModel):
    entry_ids: list[UUID] | None = Field(default=None, max_length=1000)


class SettlementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entry_id: UUID
    transaction_id: UUID | None
    amount: Decimal
    settled_at: date
    status: str
    confidence: Decimal | None
    explanation: str | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    created_at: datetime


# ---------- integracoes (modulos 3 e 8)

class IntegrationIn(BaseModel):
    provider: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=2, max_length=100)
    credentials: dict[str, str] = Field(default_factory=dict)
    config: dict = Field(default_factory=dict)
    bank_account_id: UUID | None = None


class IntegrationUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    # Substitui apenas as chaves informadas; as demais sao mantidas.
    credentials: dict[str, str] | None = None
    config: dict | None = None
    bank_account_id: UUID | None = None
    status: Literal["active", "inactive"] | None = None


class IntegrationOut(BaseModel):
    id: UUID
    company_id: UUID
    provider: str
    name: str
    status: str
    config: dict | None
    bank_account_id: UUID | None
    credentials: dict[str, str | None]
    sync_cursor: dict | None
    last_sync_at: datetime | None
    last_sync_status: str | None
    last_error: str | None
    created_at: datetime


class IntegrationLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    operation: str
    method: str | None
    endpoint: str | None
    status_code: int | None
    duration_ms: int | None
    success: bool
    error: str | None
    created_at: datetime


class SyncResultOut(BaseModel):
    integration_id: UUID
    status: str
    records: int
    created: int
    updated: int
    skipped: int
    details: dict


class TaxRecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    integration_id: UUID | None
    tax: str
    record_type: str
    period: date
    external_id: str
    amount: Decimal
    used_amount: Decimal | None
    due_date: date | None
    payment_date: date | None
    status: str
    origin_document_key: str | None
    description: str | None
    synced_at: datetime | None


class GuideIn(BaseModel):
    debit_ids: list[UUID] = Field(min_length=1, max_length=100)
    payment_date: date | None = None


# ---------- conciliacao fiscal (modulo 4)

class FiscalReconciliationIn(BaseModel):
    period_start: date
    period_end: date

    @model_validator(mode="after")
    def check_period(self):
        if self.period_end < self.period_start:
            raise ValueError("period_end deve ser posterior a period_start.")
        if (self.period_end - self.period_start).days > 366:
            raise ValueError("O período máximo é de um ano.")
        return self


class FiscalReconciliationRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    period_start: date
    period_end: date
    status: str
    summary: dict | None
    started_at: datetime
    finished_at: datetime | None


class FiscalFindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID | None
    finding_type: str
    severity: str
    status: str
    title: str
    explanation: str
    amount: Decimal | None
    difference: Decimal | None
    reference_date: date | None
    transaction_id: UUID | None
    fiscal_document_id: UUID | None
    tax_record_id: UUID | None
    financial_entry_id: UUID | None
    evidence: dict | None
    resolved_at: datetime | None
    resolution_note: str | None
    created_at: datetime


class FindingDecisionIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


# ---------- agente de IA (modulo 6)

class AgentQuestionIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    conversation_id: UUID | None = None


class AgentAnswerOut(BaseModel):
    conversation_id: UUID
    message_id: UUID
    answer: str
    engine: str
    tools_used: list[dict]
    data: dict


class AgentMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: str
    content: str
    tools_used: list | None
    engine: str | None
    created_at: datetime


# ---------- sessoes, senha e convites (modulos 9 e 10)

class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=20, max_length=200)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetRequestIn(BaseModel):
    email: EmailStr


class PasswordResetConfirmIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str = Field(min_length=8, max_length=128)


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    expires_at: datetime
    ip_address: str | None
    user_agent: str | None


class InvitationIn(BaseModel):
    email: EmailStr
    role: Literal["owner", "admin", "accountant", "user"] = "accountant"
    all_companies: bool = True
    company_ids: list[UUID] = Field(default_factory=list, max_length=1000)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        return str(value).strip().lower()


class InvitationOut(BaseModel):
    id: UUID
    tenant_id: UUID
    email: str
    role: str
    all_companies: bool
    company_ids: list[UUID]
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    # So quando o envio de e-mail nao esta configurado (para repassar o link).
    accept_url: str | None = None


class InvitationAcceptIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    accept_terms: StrictBool | None = None
    terms_version: str | None = Field(default=None, min_length=1, max_length=100)
    # Obrigatorios quando o e-mail ainda nao tem conta.
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    password: str | None = Field(default=None, min_length=8, max_length=128)
