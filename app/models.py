import uuid
from enum import Enum as PyEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
    true
)

from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.database import Base


# Organizacao das tabelas de dados: vem da sessao (app/tenant_context.py).
# Sem organizacao definida o valor e nulo e o insert falha.
TENANT_FROM_SESSION = text(
    "(NULLIF(current_setting('app.tenant_id', true), ''))::uuid"
)


def tenant_column():
    return Column(
        UUID(as_uuid=True),
        nullable=False,
        server_default=TENANT_FROM_SESSION,
        index=True,
    )



class Tenant(Base):

    __tablename__ = "tenants"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    name = Column(
        String(150),
        nullable=False
    )

    tenant_type = Column(
        String(30),
        nullable=False
    )

    is_active = Column(
        Boolean,
        nullable=False,
        default=True
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )



class User(Base):

    __tablename__ = "users"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    full_name = Column(
        String(150),
        nullable=False
    )

    email = Column(
        String(255),
        nullable=False,
        unique=True,
        index=True
    )

    hashed_password = Column(
        String(255),
        nullable=False
    )

    is_active = Column(
        Boolean,
        nullable=False,
        default=True
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )



class MembershipRole(str, PyEnum):
    """Perfis de acesso, do maior para o menor."""

    owner = "owner"
    admin = "admin"
    accountant = "accountant"


class Membership(Base):

    __tablename__ = "memberships"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            name="uq_membership_tenant_user"
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'accountant')",
            name="ck_memberships_role"
        ),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = Column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    role = Column(
        String(30),
        nullable=False
    )

    # Para accountants: True acessa todas as empresas da organizacao;
    # False acessa somente as empresas em membership_companies.
    # Owner e admin sempre acessam todas.
    all_companies = Column(
        Boolean,
        nullable=False,
        default=True,
        server_default=true()
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )


class MembershipCompany(Base):
    """Empresas liberadas para um vinculo com acesso restrito."""

    __tablename__ = "membership_companies"

    __table_args__ = (
        UniqueConstraint(
            "membership_id",
            "company_id",
            name="uq_membership_company"
        ),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    membership_id = Column(
        UUID(as_uuid=True),
        ForeignKey("memberships.id", ondelete="CASCADE"),
        nullable=False
    )

    company_id = Column(
        UUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )



class Company(Base):

    __tablename__ = "companies"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "cnpj",
            name="uq_company_tenant_cnpj"
        ),
        # Alvo das chaves estrangeiras compostas (empresa + organizacao).
        UniqueConstraint(
            "id",
            "tenant_id",
            name="uq_companies_id_tenant"
        ),
    )

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = Column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )

    legal_name = Column(
        String(200),
        nullable=False
    )

    trade_name = Column(
        String(200),
        nullable=True
    )

    cnpj = Column(
        String(14),
        nullable=False
    )

    is_active = Column(
        Boolean,
        nullable=False,
        default=True
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )


class DocumentStatus(str, PyEnum):
    received = "received"
    processing = "processing"
    extracted = "extracted"
    review_required = "review_required"
    error = "error"

class DocumentSource(str, PyEnum):
    bank = "bank"
    accounting = "accounting"


class ReconciliationStatus(str, PyEnum):
    pending = "pending"
    processing = "processing"
    completed = "completed"
    failed = "failed"


class MatchStatus(str, PyEnum):
    exact = "exact"
    probable = "probable"
    divergent = "divergent"
    unmatched = "unmatched"
    duplicate = "duplicate"
    suggested = "suggested"
    approved = "approved"
    rejected = "rejected"

class BankAccountType(str, PyEnum):
    checking = "checking"        # conta corrente
    savings = "savings"          # poupanca
    payment = "payment"          # conta de pagamento
    investment = "investment"    # conta investimento


class BankAccount(Base):
    """Conta bancaria de uma empresa (extratos sao vinculados a ela)."""

    __tablename__ = "bank_accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    # Codigo COMPE de 3 digitos (ex.: 001, 341, 260).
    bank_code = Column(String(3), nullable=False)
    bank_name = Column(String(100), nullable=True)
    branch = Column(String(10), nullable=False)
    account_number = Column(String(20), nullable=False)
    account_type = Column(
        Enum(BankAccountType, name="bank_account_type"),
        nullable=False,
        default=BankAccountType.checking,
    )
    nickname = Column(String(100), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "company_id", "bank_code", "branch", "account_number",
            name="uq_bank_accounts_company_account",
        ),
        UniqueConstraint("id", "tenant_id", name="uq_bank_accounts_id_tenant"),
        ForeignKeyConstraint(
            ["company_id", "tenant_id"],
            ["companies.id", "companies.tenant_id"],
            name="fk_bank_accounts_company_tenant",
            ondelete="CASCADE",
        ),
    )


class ProcessingRunStatus(str, PyEnum):
    succeeded = "succeeded"
    failed = "failed"


class DocumentProcessingRun(Base):
    """Cada tentativa de processar um documento (sucesso ou falha)."""

    __tablename__ = "document_processing_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = tenant_column()
    document_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    triggered_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    parser = Column(String(50), nullable=False)
    status = Column(
        Enum(ProcessingRunStatus, name="processing_run_status"),
        nullable=False,
    )
    # Mensagem segura para o usuario (sem detalhes internos).
    error_message = Column(String(1000), nullable=True)
    transactions_imported = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "tenant_id"],
            ["documents.id", "documents.tenant_id"],
            name="fk_processing_runs_document_tenant",
            ondelete="CASCADE",
        ),
    )


class Document(Base):
    __tablename__ = "documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True),ForeignKey("companies.id",name="fk_documents_company_id_companies",ondelete="CASCADE"),nullable=False,index=True)
    original_name = Column(String(255), nullable=False)
    extension = Column(String(10), nullable=False)
    source = Column(Enum(DocumentSource, name="document_source"),nullable=True)
    mime_type = Column(String(100), nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    file_hash = Column(String(64), nullable=False)
    storage_path = Column(String(500), nullable=False)
    status = Column(
        Enum(DocumentStatus, name="document_status"),
        nullable=False,
        default=DocumentStatus.received,
    )
    # Somente extratos (source=bank).
    bank_account_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    # Informado no envio ou calculado pelas transacoes extraidas.
    period_start = Column(Date, nullable=True)
    period_end = Column(Date, nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    # Ultimo erro de processamento (mensagem segura para o usuario).
    processing_error = Column(String(1000), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        # Impede o mesmo arquivo duas vezes na empresa, inclusive
        # em uploads simultaneos.
        Index(
            "uq_documents_company_hash",
            "company_id",
            "file_hash",
            unique=True,
        ),
        UniqueConstraint("id", "tenant_id", name="uq_documents_id_tenant"),
        # A empresa precisa ser da mesma organizacao do documento.
        ForeignKeyConstraint(
            ["company_id", "tenant_id"],
            ["companies.id", "companies.tenant_id"],
            name="fk_documents_company_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["bank_account_id", "tenant_id"],
            ["bank_accounts.id", "bank_accounts.tenant_id"],
            name="fk_documents_bank_account_tenant",
        ),
        CheckConstraint(
            "period_start IS NULL OR period_end IS NULL OR period_start <= period_end",
            name="ck_documents_period",
        ),
    )

class Transaction(Base):

    __tablename__ = "transactions"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = tenant_column()

    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey(
            "documents.id",
            ondelete="CASCADE"
        ),
        nullable=False
    )

    transaction_date = Column(
        Date,
        nullable=False
    )

    description = Column(
        String(500),
        nullable=False
    )

    amount = Column(
        Numeric(15, 2),
        nullable=False
    )

    row_number = Column(
        Integer,
        nullable=False
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "row_number",
            name="uq_transactions_document_row"
        ),
        Index(
            "ix_transactions_document_date",
            "document_id",
            "transaction_date"
        ),
        UniqueConstraint("id", "tenant_id", name="uq_transactions_id_tenant"),
        ForeignKeyConstraint(
            ["document_id", "tenant_id"],
            ["documents.id", "documents.tenant_id"],
            name="fk_transactions_document_tenant",
            ondelete="CASCADE",
        ),
    )

class Reconciliation(Base):

    __tablename__ = "reconciliations"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = tenant_column()

    company_id = Column(
        UUID(as_uuid=True),
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False
    )

    created_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )

    status = Column(
        Enum(ReconciliationStatus, name="reconciliation_status"),
        nullable=False,
        default=ReconciliationStatus.pending
    )

    started_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    finished_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    # Documentos, conta e periodo conciliados.
    bank_document_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    accounting_document_id = Column(UUID(as_uuid=True), nullable=True)
    bank_account_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    period_start = Column(Date, nullable=True)
    period_end = Column(Date, nullable=True)

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        Index(
            "ix_reconciliations_company_created",
            "company_id",
            "created_at"
        ),
        UniqueConstraint("id", "tenant_id", name="uq_reconciliations_id_tenant"),
        ForeignKeyConstraint(
            ["bank_document_id", "tenant_id"],
            ["documents.id", "documents.tenant_id"],
            name="fk_reconciliations_bank_document_tenant",
        ),
        ForeignKeyConstraint(
            ["accounting_document_id", "tenant_id"],
            ["documents.id", "documents.tenant_id"],
            name="fk_reconciliations_accounting_document_tenant",
        ),
        ForeignKeyConstraint(
            ["bank_account_id", "tenant_id"],
            ["bank_accounts.id", "bank_accounts.tenant_id"],
            name="fk_reconciliations_bank_account_tenant",
        ),
        ForeignKeyConstraint(
            ["company_id", "tenant_id"],
            ["companies.id", "companies.tenant_id"],
            name="fk_reconciliations_company_tenant",
            ondelete="CASCADE",
        ),
    )


class ReconciliationMatch(Base):

    __tablename__ = "reconciliation_matches"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = tenant_column()

    reconciliation_id = Column(
        UUID(as_uuid=True),
        ForeignKey("reconciliations.id", ondelete="CASCADE"),
        nullable=False,
    )

    status = Column(
        Enum(MatchStatus, name="match_status"),
        nullable=False
    )

    confidence = Column(
        Numeric(5, 2),
        nullable=True
    )

    rule = Column(
        String(100),
        nullable=True
    )

    explanation = Column(
        String(1000),
        nullable=True
    )

    # Decisao humana (aprovacao/rejeicao).
    reviewed_by = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True
    )

    reviewed_at = Column(
        DateTime(timezone=True),
        nullable=True
    )

    review_note = Column(
        String(1000),
        nullable=True
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        Index(
            "ix_reconciliation_matches_status",
            "reconciliation_id",
            "status"
        ),
        UniqueConstraint(
            "id", "tenant_id", name="uq_reconciliation_matches_id_tenant"
        ),
        ForeignKeyConstraint(
            ["reconciliation_id", "tenant_id"],
            ["reconciliations.id", "reconciliations.tenant_id"],
            name="fk_matches_reconciliation_tenant",
            ondelete="CASCADE",
        ),
    )


class ReconciliationMatchItem(Base):

    __tablename__ = "reconciliation_match_items"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    tenant_id = tenant_column()

    reconciliation_id = Column(
        UUID(as_uuid=True),
        ForeignKey("reconciliations.id", ondelete="CASCADE"),
        nullable=False
    )

    match_id = Column(
        UUID(as_uuid=True),
        ForeignKey("reconciliation_matches.id", ondelete="CASCADE"),
        nullable=False
    )

    transaction_id = Column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="CASCADE"),
        nullable=False
    )

    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "reconciliation_id",
            "transaction_id",
            name="uq_reconciliation_transaction"
        ),
        Index(
            "ix_reconciliation_match_items_match",
            "match_id"
        ),
        ForeignKeyConstraint(
            ["reconciliation_id", "tenant_id"],
            ["reconciliations.id", "reconciliations.tenant_id"],
            name="fk_match_items_reconciliation_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["match_id", "tenant_id"],
            ["reconciliation_matches.id", "reconciliation_matches.tenant_id"],
            name="fk_match_items_match_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["transaction_id", "tenant_id"],
            ["transactions.id", "transactions.tenant_id"],
            name="fk_match_items_transaction_tenant",
            ondelete="CASCADE",
        ),
    )

class AuditLog(Base):
    """
    Registro de auditoria, somente inclusao.

    Nao possui chaves estrangeiras: o historico precisa sobreviver
    a exclusao de usuarios, empresas e organizacoes. Um gatilho no
    banco impede UPDATE e DELETE.
    """

    __tablename__ = "audit_logs"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4
    )

    # Nulo para eventos sem organizacao (ex.: falha de login).
    tenant_id = Column(UUID(as_uuid=True), nullable=True)

    company_id = Column(UUID(as_uuid=True), nullable=True)

    actor_user_id = Column(UUID(as_uuid=True), nullable=True)

    action = Column(String(100), nullable=False)

    entity_type = Column(String(50), nullable=True)

    entity_id = Column(UUID(as_uuid=True), nullable=True)

    details = Column(JSONB, nullable=True)

    ip_address = Column(String(45), nullable=True)

    user_agent = Column(String(300), nullable=True)

    # clock_timestamp(): horario real de cada insercao (now() repetiria o
    # inicio da transacao e embaralharia eventos da mesma transacao).
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.clock_timestamp(),
        nullable=False
    )

    __table_args__ = (
        Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),
        Index("ix_audit_logs_entity", "entity_type", "entity_id"),
        Index("ix_audit_logs_actor_created", "actor_user_id", "created_at"),
    )
