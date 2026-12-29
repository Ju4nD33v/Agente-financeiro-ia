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

    # Incrementado na troca de senha e no "sair de todas as sessoes":
    # tokens de acesso emitidos antes deixam de valer.
    token_version = Column(
        Integer,
        nullable=False,
        default=0,
        server_default="0"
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
    # Acesso de consulta as empresas liberadas (ex.: cliente do escritorio).
    user = "user"


class Membership(Base):

    __tablename__ = "memberships"

    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            name="uq_membership_tenant_user"
        ),
        CheckConstraint(
            "role IN ('owner', 'admin', 'accountant', 'user')",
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
    # Notas fiscais, boletos e comprovantes.
    fiscal = "fiscal"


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
    # Conciliacao feita manualmente pelo usuario.
    manual = "manual"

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
    # Tipo identificado (bank_statement, nfe, nfse, boleto, ...).
    document_type = Column(String(30), nullable=True)
    # Dados extraidos (campos, problemas e, em revisao, o que sera gravado).
    extracted_data = Column(JSONB, nullable=True)
    extraction_confidence = Column(Numeric(5, 2), nullable=True)
    # Documentos criados por integracoes (Open Finance, ERP...).
    integration_id = Column(UUID(as_uuid=True), nullable=True, index=True)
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

    # Contraparte e identificadores extraidos do documento.
    counterparty_name = Column(String(200), nullable=True)
    counterparty_document = Column(String(14), nullable=True)
    # Identificador do banco/arquivo (FITID do OFX, id da API).
    external_id = Column(String(100), nullable=True)
    transaction_type = Column(String(30), nullable=True)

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


# =====================================================================
# Helpers das tabelas novas
# =====================================================================

def _uuid_pk():
    return Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created_at():
    return Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _updated_at():
    return Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


def _company_fk(table: str):
    """Empresa da mesma organizacao (chave composta)."""
    return ForeignKeyConstraint(
        ["company_id", "tenant_id"],
        ["companies.id", "companies.tenant_id"],
        name=f"fk_{table}_company_tenant",
        ondelete="CASCADE",
    )


def _tenant_fk(table: str, column: str, target: str, ondelete: str | None = "SET NULL"):
    """Referencia composta (id, tenant_id) para outra tabela de dados."""
    # SET NULL numa chave composta anularia tambem tenant_id (NOT NULL):
    # o PostgreSQL 15+ permite limitar a coluna anulada.
    return ForeignKeyConstraint(
        [column, "tenant_id"],
        [f"{target}.id", f"{target}.tenant_id"],
        name=f"fk_{table}_{column}_tenant",
        ondelete=f"SET NULL ({column})" if ondelete == "SET NULL" else ondelete,
    )


# =====================================================================
# Modulo 1/4 — Documentos fiscais
# =====================================================================

class FiscalDocument(Base):
    """NF-e, NFC-e e NFS-e extraidas de XML (ou PDF/imagem conferidos)."""

    __tablename__ = "fiscal_documents"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    document_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    model = Column(String(10), nullable=False)               # nfe | nfce | nfse
    access_key = Column(String(60), nullable=True)
    number = Column(String(20), nullable=True)
    series = Column(String(10), nullable=True)
    issue_date = Column(Date, nullable=True, index=True)
    issuer_document = Column(String(14), nullable=True)
    issuer_name = Column(String(200), nullable=True)
    recipient_document = Column(String(14), nullable=True)
    recipient_name = Column(String(200), nullable=True)
    # inbound: compra (empresa e destinataria) -> conta a pagar
    # outbound: venda (empresa e emitente) -> conta a receber
    direction = Column(String(10), nullable=False, default="unrelated")
    total_amount = Column(Numeric(15, 2), nullable=False)
    taxes = Column(JSONB, nullable=True)
    installments = Column(JSONB, nullable=True)
    description = Column(String(500), nullable=True)
    status = Column(String(15), nullable=False, default="active")  # active | cancelled
    created_at = _created_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_fiscal_documents_id_tenant"),
        Index(
            "uq_fiscal_documents_company_key", "company_id", "model", "access_key",
            unique=True, postgresql_where=text("access_key IS NOT NULL"),
        ),
        CheckConstraint("direction IN ('inbound', 'outbound', 'unrelated')", name="ck_fiscal_documents_direction"),
        CheckConstraint("status IN ('active', 'cancelled')", name="ck_fiscal_documents_status"),
        _company_fk("fiscal_documents"),
        _tenant_fk("fiscal_documents", "document_id", "documents", ondelete="CASCADE"),
    )


class AIUsageLog(Base):
    """Cada chamada a um modelo de IA: funcionalidade, tokens e resultado."""

    __tablename__ = "ai_usage_logs"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    feature = Column(String(50), nullable=False)    # document_extraction | reconciliation | agent
    model = Column(String(100), nullable=True)
    status = Column(String(15), nullable=False)     # succeeded | failed | skipped
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    entity_id = Column(UUID(as_uuid=True), nullable=True)
    error = Column(String(300), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False)

    __table_args__ = (
        Index("ix_ai_usage_logs_tenant_created", "tenant_id", "created_at"),
    )


# =====================================================================
# Modulo 5 — Contas a pagar e a receber
# =====================================================================

class Counterparty(Base):
    """Fornecedores e clientes da empresa."""

    __tablename__ = "counterparties"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    kind = Column(String(10), nullable=False, default="supplier")  # supplier | customer | both
    name = Column(String(200), nullable=False)
    document = Column(String(14), nullable=True)
    email = Column(String(255), nullable=True)
    phone = Column(String(30), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = _created_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_counterparties_id_tenant"),
        Index(
            "uq_counterparties_company_document", "company_id", "document",
            unique=True, postgresql_where=text("document IS NOT NULL"),
        ),
        CheckConstraint("kind IN ('supplier', 'customer', 'both')", name="ck_counterparties_kind"),
        _company_fk("counterparties"),
    )


class FinancialEntry(Base):
    """Conta a pagar (payable) ou a receber (receivable)."""

    __tablename__ = "financial_entries"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    kind = Column(String(12), nullable=False)          # payable | receivable
    counterparty_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    description = Column(String(300), nullable=False)
    category = Column(String(80), nullable=True)
    amount = Column(Numeric(15, 2), nullable=False)
    paid_amount = Column(Numeric(15, 2), nullable=False, default=0, server_default="0")
    issue_date = Column(Date, nullable=True)
    due_date = Column(Date, nullable=False, index=True)
    paid_at = Column(Date, nullable=True)
    # open | partial | paid | cancelled (vencida = calculado pela data)
    status = Column(String(10), nullable=False, default="open")
    fiscal_document_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    source_document_id = Column(UUID(as_uuid=True), nullable=True)
    installment_number = Column(String(20), nullable=True)
    recurrence = Column(String(10), nullable=False, default="none")  # none | weekly | monthly | yearly
    recurrence_group_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    notes = Column(String(1000), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = _created_at()
    updated_at = _updated_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_financial_entries_id_tenant"),
        CheckConstraint("kind IN ('payable', 'receivable')", name="ck_financial_entries_kind"),
        CheckConstraint("status IN ('open', 'partial', 'paid', 'cancelled')", name="ck_financial_entries_status"),
        CheckConstraint("recurrence IN ('none', 'weekly', 'monthly', 'yearly')", name="ck_financial_entries_recurrence"),
        CheckConstraint("amount > 0", name="ck_financial_entries_amount"),
        CheckConstraint("paid_amount >= 0", name="ck_financial_entries_paid_amount"),
        Index("ix_financial_entries_company_status_due", "company_id", "status", "due_date"),
        _company_fk("financial_entries"),
        _tenant_fk("financial_entries", "counterparty_id", "counterparties"),
        _tenant_fk("financial_entries", "fiscal_document_id", "fiscal_documents"),
        _tenant_fk("financial_entries", "source_document_id", "documents"),
    )


class FinancialSettlement(Base):
    """Baixa (total ou parcial) de uma conta, ligada a uma transacao bancaria."""

    __tablename__ = "financial_settlements"

    id = _uuid_pk()
    tenant_id = tenant_column()
    entry_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    transaction_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    amount = Column(Numeric(15, 2), nullable=False)
    settled_at = Column(Date, nullable=False)
    # suggested (motor) | confirmed (humano ou manual) | rejected
    status = Column(String(10), nullable=False)
    confidence = Column(Numeric(5, 2), nullable=True)
    explanation = Column(String(1000), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _created_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_financial_settlements_id_tenant"),
        CheckConstraint("status IN ('suggested', 'confirmed', 'rejected')", name="ck_financial_settlements_status"),
        CheckConstraint("amount > 0", name="ck_financial_settlements_amount"),
        _tenant_fk("financial_settlements", "entry_id", "financial_entries", ondelete="CASCADE"),
        _tenant_fk("financial_settlements", "transaction_id", "transactions", ondelete="CASCADE"),
    )


# =====================================================================
# Modulos 3 e 8 — Integracoes (Receita Federal, Open Finance, ERP...)
# =====================================================================

class Integration(Base):
    """Conector configurado para uma empresa. Credenciais sempre cifradas."""

    __tablename__ = "integrations"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    provider = Column(String(40), nullable=False)
    name = Column(String(100), nullable=False)
    status = Column(String(10), nullable=False, default="active")  # active | inactive | error
    # Fernet (app/crypto.py). Nunca devolvido pela API.
    encrypted_credentials = Column(String, nullable=True)
    config = Column(JSONB, nullable=True)
    bank_account_id = Column(UUID(as_uuid=True), nullable=True)
    sync_cursor = Column(JSONB, nullable=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_status = Column(String(15), nullable=True)
    last_error = Column(String(500), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = _created_at()
    updated_at = _updated_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_integrations_id_tenant"),
        CheckConstraint("status IN ('active', 'inactive', 'error')", name="ck_integrations_status"),
        _company_fk("integrations"),
        _tenant_fk("integrations", "bank_account_id", "bank_accounts"),
    )


class IntegrationLog(Base):
    """Log de cada chamada a uma API externa (sem segredos nem dados pessoais)."""

    __tablename__ = "integration_logs"

    id = _uuid_pk()
    tenant_id = tenant_column()
    integration_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    operation = Column(String(60), nullable=False)
    method = Column(String(10), nullable=True)
    endpoint = Column(String(300), nullable=True)
    status_code = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    records = Column(Integer, nullable=False, default=0)
    success = Column(Boolean, nullable=False)
    error = Column(String(500), nullable=True)
    triggered_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False)

    __table_args__ = (
        _tenant_fk("integration_logs", "integration_id", "integrations", ondelete="CASCADE"),
    )


class TaxRecord(Base):
    """
    Registros tributarios consultados (CBS hoje; IBS e outros no futuro):
    debitos, creditos, pagamentos, recolhimentos pelo adquirente e guias.
    """

    __tablename__ = "tax_records"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    integration_id = Column(UUID(as_uuid=True), nullable=True)
    tax = Column(String(10), nullable=False, default="cbs")
    # debit | credit | payment | acquirer_collection | guide
    record_type = Column(String(25), nullable=False)
    # Competencia (primeiro dia do mes).
    period = Column(Date, nullable=False, index=True)
    external_id = Column(String(120), nullable=False)
    amount = Column(Numeric(15, 2), nullable=False)
    # Creditos: quanto ja foi utilizado.
    used_amount = Column(Numeric(15, 2), nullable=True)
    due_date = Column(Date, nullable=True)
    payment_date = Column(Date, nullable=True)
    # open | paid | partially_paid | available | used | cancelled | issued
    status = Column(String(20), nullable=False)
    origin_document_key = Column(String(60), nullable=True)
    description = Column(String(500), nullable=True)
    raw = Column(JSONB, nullable=True)
    synced_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _created_at()
    updated_at = _updated_at()

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_tax_records_id_tenant"),
        UniqueConstraint(
            "company_id", "tax", "record_type", "external_id",
            name="uq_tax_records_company_external",
        ),
        CheckConstraint(
            "record_type IN ('debit', 'credit', 'payment', 'acquirer_collection', 'guide')",
            name="ck_tax_records_type",
        ),
        _company_fk("tax_records"),
        _tenant_fk("tax_records", "integration_id", "integrations"),
    )


# =====================================================================
# Modulo 4 — Conciliacao fiscal e tributaria
# =====================================================================

class FiscalReconciliationRun(Base):

    __tablename__ = "fiscal_reconciliation_runs"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    status = Column(String(15), nullable=False)  # completed | failed
    summary = Column(JSONB, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("id", "tenant_id", name="uq_fiscal_runs_id_tenant"),
        _company_fk("fiscal_reconciliation_runs"),
    )


class FiscalFinding(Base):
    """Pendencia/divergencia fiscal para conferencia do contador."""

    __tablename__ = "fiscal_findings"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    run_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    finding_type = Column(String(50), nullable=False)
    severity = Column(String(10), nullable=False)      # low | medium | high
    status = Column(String(10), nullable=False, default="open")  # open | resolved | dismissed
    title = Column(String(200), nullable=False)
    explanation = Column(String(1000), nullable=False)
    amount = Column(Numeric(15, 2), nullable=True)
    difference = Column(Numeric(15, 2), nullable=True)
    reference_date = Column(Date, nullable=True)
    transaction_id = Column(UUID(as_uuid=True), nullable=True)
    fiscal_document_id = Column(UUID(as_uuid=True), nullable=True)
    tax_record_id = Column(UUID(as_uuid=True), nullable=True)
    financial_entry_id = Column(UUID(as_uuid=True), nullable=True)
    evidence = Column(JSONB, nullable=True)
    # Evita repetir a mesma pendencia a cada execucao.
    fingerprint = Column(String(64), nullable=False)
    resolved_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolution_note = Column(String(1000), nullable=True)
    created_at = _created_at()
    updated_at = _updated_at()

    __table_args__ = (
        UniqueConstraint("company_id", "fingerprint", name="uq_fiscal_findings_fingerprint"),
        CheckConstraint("severity IN ('low', 'medium', 'high')", name="ck_fiscal_findings_severity"),
        CheckConstraint("status IN ('open', 'resolved', 'dismissed')", name="ck_fiscal_findings_status"),
        Index("ix_fiscal_findings_company_status", "company_id", "status"),
        _company_fk("fiscal_findings"),
        _tenant_fk("fiscal_findings", "run_id", "fiscal_reconciliation_runs"),
        _tenant_fk("fiscal_findings", "transaction_id", "transactions"),
        _tenant_fk("fiscal_findings", "fiscal_document_id", "fiscal_documents"),
        _tenant_fk("fiscal_findings", "tax_record_id", "tax_records"),
        _tenant_fk("fiscal_findings", "financial_entry_id", "financial_entries"),
    )


# =====================================================================
# Modulo 6 — Agente de IA
# =====================================================================

class AgentMessage(Base):
    """Historico das conversas com o assistente (por empresa e usuario)."""

    __tablename__ = "agent_messages"

    id = _uuid_pk()
    tenant_id = tenant_column()
    company_id = Column(UUID(as_uuid=True), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    conversation_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    role = Column(String(10), nullable=False)          # user | assistant
    content = Column(String, nullable=False)
    # Ferramentas (consultas) usadas para fundamentar a resposta.
    tools_used = Column(JSONB, nullable=True)
    engine = Column(String(20), nullable=True)         # llm | rules
    created_at = Column(DateTime(timezone=True), server_default=func.clock_timestamp(), nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_agent_messages_role"),
        _company_fk("agent_messages"),
    )


# =====================================================================
# Modulos 9 e 10 — Usuarios, sessoes e convites
# =====================================================================

class RefreshToken(Base):
    """Sessao do usuario. Guardamos so o hash do token."""

    __tablename__ = "refresh_tokens"

    id = _uuid_pk()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    replaced_by = Column(UUID(as_uuid=True), nullable=True)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(300), nullable=True)
    created_at = _created_at()


class PasswordResetToken(Base):

    __tablename__ = "password_reset_tokens"

    id = _uuid_pk()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _created_at()


class Invitation(Base):
    """Convite para entrar numa organizacao."""

    __tablename__ = "invitations"

    id = _uuid_pk()
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False)
    all_companies = Column(Boolean, nullable=False, default=True)
    company_ids = Column(JSONB, nullable=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    invited_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    accepted_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _created_at()

    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'admin', 'accountant', 'user')", name="ck_invitations_role"
        ),
    )


# =====================================================================
# Comercializacao — planos, assinaturas e cobranca
# =====================================================================

class Plan(Base):

    __tablename__ = "plans"

    id = _uuid_pk()
    code = Column(String(30), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    price_cents = Column(Integer, nullable=False)
    # {"companies": 5, "users": 3, "documents_per_month": 300, ...}; null = ilimitado
    limits = Column(JSONB, nullable=False)
    features = Column(JSONB, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = _created_at()


class Subscription(Base):

    __tablename__ = "subscriptions"

    id = _uuid_pk()
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, unique=True)
    plan_id = Column(UUID(as_uuid=True), ForeignKey("plans.id"), nullable=False)
    # trialing | active | past_due | cancelled
    status = Column(String(15), nullable=False)
    trial_ends_at = Column(DateTime(timezone=True), nullable=True)
    current_period_start = Column(DateTime(timezone=True), nullable=True)
    current_period_end = Column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end = Column(Boolean, nullable=False, default=False)
    provider = Column(String(30), nullable=True)
    external_customer_id = Column(String(100), nullable=True)
    external_subscription_id = Column(String(100), nullable=True)
    stripe_checkout = Column(JSONB, nullable=True)
    stripe_pix_payment_id = Column(String(100), nullable=True, unique=True)
    created_at = _created_at()
    updated_at = _updated_at()

    __table_args__ = (
        CheckConstraint(
            "status IN ('trialing', 'active', 'past_due', 'cancelled')",
            name="ck_subscriptions_status",
        ),
    )


class BillingEvent(Base):
    """Webhooks do gateway de pagamento (idempotentes pelo id externo)."""

    __tablename__ = "billing_events"

    id = _uuid_pk()
    provider = Column(String(30), nullable=False)
    external_event_id = Column(String(120), nullable=False)
    event_type = Column(String(60), nullable=False)
    subscription_id = Column(UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="SET NULL"), nullable=True)
    payload = Column(JSONB, nullable=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _created_at()

    __table_args__ = (
        UniqueConstraint("provider", "external_event_id", name="uq_billing_events_external"),
    )


class JobRun(Base):
    """Execucoes das automacoes agendadas (worker)."""

    __tablename__ = "job_runs"

    id = _uuid_pk()
    job = Column(String(60), nullable=False)
    status = Column(String(15), nullable=False)   # succeeded | failed
    details = Column(JSONB, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_job_runs_job_started", "job", "started_at"),)
