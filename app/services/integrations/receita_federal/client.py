"""
Conector da API de Apuracao Assistida da CBS (Receita Federal).

Documentacao oficial: https://docs.receitafederal.gov.br/apuracao-cbs/

IMPORTANTE: as rotas e nomes de campos abaixo seguem o modelo de
servicos descrito pela Receita (debitos, creditos, pagamentos,
recolhimento pelo adquirente, apuracao e guias), mas devem ser
CONFERIDOS com a documentacao oficial vigente antes do uso em producao.
Por isso:
- todas as rotas podem ser sobrescritas em `integration.config["endpoints"]`;
- a leitura das respostas aceita nomes de campo alternativos;
- a URL base e a de token vem da configuracao (RECEITA_CBS_BASE_URL,
  RECEITA_CBS_TOKEN_URL) ou de `config["base_url"]`/`config["token_url"]`.

Autenticacao: OAuth2 client credentials (client_id/client_secret) e,
quando exigido, certificado digital ICP-Brasil (e-CNPJ A1) em mTLS. O
contribuinte (ou procurador) autoriza o acesso; o sistema so consulta.

A integracao NAO substitui a apuracao oficial: os dados sao lidos para
acompanhamento e cruzamento com pagamentos.
"""

import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from app.models import TaxRecord
from app.services.document_processor.common import parse_amount
from app.services.integrations.base import (
    Connector,
    CredentialField,
    IntegrationError,
    LoggedClient,
    SyncResult,
    http_client,
    items_from,
    pick,
)


DEFAULT_ENDPOINTS = {
    "debit": "/contribuintes/{cnpj}/debitos",
    "credit": "/contribuintes/{cnpj}/creditos",
    "payment": "/contribuintes/{cnpj}/pagamentos",
    "acquirer_collection": "/contribuintes/{cnpj}/recolhimentos-adquirente",
    "assessment": "/contribuintes/{cnpj}/apuracoes/{periodo}",
    "guide": "/contribuintes/{cnpj}/guias",
}

RECORD_TYPES = ("debit", "credit", "payment", "acquirer_collection")
DEFAULT_MONTHS_BACK = 6
MAX_PAGES = 50

STATUS_MAP = {
    "aberto": "open", "em aberto": "open", "pendente": "open", "a pagar": "open",
    "pago": "paid", "quitado": "paid", "liquidado": "paid",
    "parcialmente pago": "partially_paid", "parcial": "partially_paid",
    "disponivel": "available", "disponível": "available", "apropriado": "available",
    "utilizado": "used", "compensado": "used",
    "cancelado": "cancelled", "extinto": "cancelled",
    "emitida": "issued", "emitido": "issued",
}

DEFAULT_STATUS = {
    "debit": "open", "credit": "available", "payment": "paid",
    "acquirer_collection": "paid", "guide": "issued",
}


def month_start(value: date) -> date:
    return value.replace(day=1)


def add_months(value: date, months: int) -> date:
    index = value.year * 12 + value.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def period_label(value: date) -> str:
    return value.strftime("%Y-%m")


def _parse_period(raw, fallback: date) -> date:
    """Aceita 2026-11, 202611, 11/2026 e 2026-11-01."""
    if not raw:
        return fallback
    text = str(raw).strip()
    match = re.match(r"^(\d{4})-?(\d{2})", text)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
    else:
        match = re.match(r"^(\d{2})/(\d{4})", text)
        if not match:
            return fallback
        month, year = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return fallback
    return date(year, month, 1)


def _parse_date(raw):
    if not raw:
        return None
    text = str(raw)[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _amount(raw) -> Decimal:
    if raw is None:
        return Decimal("0.00")
    if isinstance(raw, (int, float)):
        raw = repr(raw)
    try:
        value = parse_amount(raw)
    except (ValueError, InvalidOperation):
        raise IntegrationError("Valor inválido na resposta da Receita Federal.")
    return value.quantize(Decimal("0.01"))


def normalize_record(record_type: str, record: dict, period: date) -> dict:
    """Converte um registro da API num TaxRecord (campos alternativos aceitos)."""

    external_id = pick(record, "id", "identificador", "idDebito", "idCredito", "idPagamento",
                       "numero", "numeroDocumento", "codigo")
    amount = pick(record, "valor", "valorTotal", "valorDebito", "valorCredito", "valorPago",
                  "valorRecolhido", "valorPrincipal", "montante")
    if external_id is None or amount is None:
        raise IntegrationError("Registro da Receita Federal sem identificador ou valor.")

    raw_status = str(pick(record, "situacao", "status", "estado", default="") or "").strip().lower()

    return {
        "record_type": record_type,
        "external_id": str(external_id)[:120],
        "period": _parse_period(pick(record, "periodoApuracao", "periodo", "competencia"), period),
        "amount": _amount(amount),
        "used_amount": _amount(pick(record, "valorUtilizado", "valorCompensado")) if pick(record, "valorUtilizado", "valorCompensado") is not None else None,
        "due_date": _parse_date(pick(record, "dataVencimento", "vencimento")),
        "payment_date": _parse_date(pick(record, "dataPagamento", "dataArrecadacao", "dataRecolhimento")),
        "status": STATUS_MAP.get(raw_status, DEFAULT_STATUS[record_type]),
        "origin_document_key": pick(record, "chaveAcesso", "chaveDocumento", "documentoFiscal.chave", "chaveDfe"),
        "description": str(pick(record, "descricao", "origem", "tipo", default="") or "")[:500] or None,
    }


class ReceitaFederalCBSConnector(Connector):

    provider = "receita_federal_cbs"
    display_name = "Receita Federal — Apuração Assistida da CBS"
    description = (
        "Consulta débitos, créditos, pagamentos e recolhimentos pelo adquirente da CBS "
        "e apoia a emissão de guias. Não substitui a apuração oficial."
    )
    credential_fields = [
        CredentialField("client_id", "Client ID", secret=False),
        CredentialField("client_secret", "Client secret"),
        CredentialField("certificate_pfx_base64", "Certificado e-CNPJ A1 (PFX em base64)", required=False),
        CredentialField("certificate_password", "Senha do certificado", required=False),
    ]
    config_fields = ["months_back", "base_url", "token_url", "endpoints", "sandbox"]
    supports_sandbox = True

    @property
    def cnpj(self) -> str:
        return self.context.config.get("cnpj") or self.context.company.cnpj

    def _endpoints(self) -> dict:
        return {**DEFAULT_ENDPOINTS, **(self.context.config.get("endpoints") or {})}

    def _base_url(self) -> str:
        return self.context.config.get("base_url") or self.context.settings.receita_cbs_base_url

    def _token(self, logged: LoggedClient) -> str:
        if self.is_sandbox:
            return "sandbox"
        response = logged.post(
            self.context.config.get("token_url") or self.context.settings.receita_cbs_token_url,
            operation="token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.context.credentials.get("client_id"),
                "client_secret": self.context.credentials.get("client_secret"),
            },
        )
        if response.status_code in (400, 401, 403):
            raise IntegrationError("Credenciais recusadas pela Receita Federal.")
        if response.status_code >= 400:
            raise IntegrationError(f"Receita Federal indisponível (HTTP {response.status_code}).")
        token = (response.json() or {}).get("access_token")
        if not token:
            raise IntegrationError("Resposta de autenticação sem access_token.")
        return token

    def _session(self):
        transport = self.context.transport
        if self.is_sandbox and transport is None:
            from app.services.integrations.receita_federal.sandbox import sandbox_transport

            self.context.transport = sandbox_transport(self.cnpj)
        return http_client(self.context, base_url=self._base_url(), mtls=True)

    def _fetch(self, logged: LoggedClient, token: str, record_type: str, period: date) -> list[dict]:
        path = self._endpoints()[record_type].format(cnpj=self.cnpj, periodo=period_label(period))
        params = {"periodoApuracao": period_label(period), "pagina": 1}
        records = []
        for _ in range(MAX_PAGES):
            response = logged.get(
                path, operation=f"list_{record_type}", params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 404:
                return records
            if response.status_code == 429:
                raise IntegrationError("Limite de consultas da Receita Federal atingido. Tente mais tarde.")
            if response.status_code >= 400:
                raise IntegrationError(f"Erro ao consultar a Receita Federal (HTTP {response.status_code}).")
            payload = response.json()
            records.extend(items_from(payload))
            next_page = isinstance(payload, dict) and (
                payload.get("proximaPagina") or payload.get("next") or
                (payload.get("paginaAtual", 0) < payload.get("totalPaginas", 0))
            )
            if not next_page:
                break
            params["pagina"] += 1
        return records

    def test_connection(self) -> dict:
        self.validate()
        with self._session() as client:
            logged = LoggedClient(self.context, client, self.provider)
            token = self._token(logged)
            period = month_start(date.today())
            self._fetch(logged, token, "debit", period)
        return {"ok": True, "message": "Conexão com a Receita Federal validada.", "sandbox": self.is_sandbox}

    def periods_to_sync(self) -> list[date]:
        """
        Sincronizacao incremental: a partir do ultimo periodo sincronizado
        (menos 1 mes, pois a apuracao do mes anterior ainda muda) ate o atual.
        """
        current = month_start(date.today())
        cursor = (self.context.integration.sync_cursor or {}).get("last_period")
        if cursor:
            start = add_months(date.fromisoformat(cursor + "-01"), -1)
        else:
            start = add_months(current, -int(self.context.config.get("months_back", DEFAULT_MONTHS_BACK)) + 1)
        periods = []
        while start <= current:
            periods.append(start)
            start = add_months(start, 1)
        return periods

    def sync(self) -> SyncResult:
        self.validate()
        result = SyncResult()
        db = self.context.db
        company_id = self.context.company.id
        now = datetime.now(timezone.utc)
        periods = self.periods_to_sync()

        with self._session() as client:
            logged = LoggedClient(self.context, client, self.provider)
            token = self._token(logged)
            for period in periods:
                for record_type in RECORD_TYPES:
                    for raw in self._fetch(logged, token, record_type, period):
                        data = normalize_record(record_type, raw, period)
                        result.records += 1
                        existing = db.scalar(
                            select(TaxRecord).where(
                                TaxRecord.company_id == company_id,
                                TaxRecord.tax == "cbs",
                                TaxRecord.record_type == record_type,
                                TaxRecord.external_id == data["external_id"],
                            )
                        )
                        if existing is None:
                            db.add(TaxRecord(
                                company_id=company_id,
                                integration_id=self.context.integration.id,
                                tax="cbs",
                                raw=raw,
                                synced_at=now,
                                **data,
                            ))
                            result.created += 1
                        else:
                            changed = False
                            for key, value in data.items():
                                if getattr(existing, key) != value:
                                    setattr(existing, key, value)
                                    changed = True
                            existing.raw = raw
                            existing.synced_at = now
                            result.updated += int(changed)

        db.flush()
        self.context.integration.sync_cursor = {"last_period": period_label(periods[-1])}
        result.details = {"periods": [period_label(p) for p in periods]}
        return result

    def generate_guide(self, debit_records: list[TaxRecord], due_date: date | None = None) -> dict:
        """Solicita a emissao de guia (DARF) para debitos, conforme o servico oficial."""

        self.validate()
        with self._session() as client:
            logged = LoggedClient(self.context, client, self.provider)
            token = self._token(logged)
            response = logged.post(
                self._endpoints()["guide"].format(cnpj=self.cnpj, periodo=""),
                operation="generate_guide",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "debitos": [record.external_id for record in debit_records],
                    "dataPagamento": (due_date or date.today()).isoformat(),
                },
            )
            if response.status_code >= 400:
                raise IntegrationError(f"A Receita Federal não emitiu a guia (HTTP {response.status_code}).")
            payload = response.json() or {}

        return {
            "external_id": str(pick(payload, "numeroDocumento", "numero", "id", default="")),
            "amount": _amount(pick(payload, "valorTotal", "valor", default="0")),
            "due_date": _parse_date(pick(payload, "dataVencimento", "vencimento")) or due_date,
            "barcode": pick(payload, "codigoBarras", "linhaDigitavel"),
            "pdf_base64": pick(payload, "pdf", "pdfBase64"),
            "raw": {k: v for k, v in payload.items() if k not in ("pdf", "pdfBase64")},
        }
