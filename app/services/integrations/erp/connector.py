"""
ERP / sistema contabil generico (API REST).

Importa lancamentos contabeis/financeiros como documento de origem
"accounting" (razao), para conciliar com o extrato bancario.

Contrato esperado (mapeavel por config["fields"]):
GET {endpoint}?desde=<data>&pagina=N -> {"itens": [{"id", "data", "historico", "valor",
                                          "favorecido", "documento"}], "totalPaginas": N}
"""

from datetime import date, timedelta

from app.models import DocumentSource
from app.services.integrations.base import (
    Connector, CredentialField, IntegrationError, LoggedClient, SyncResult,
    http_client, items_from, pick,
)
from app.services.integrations.importer import import_transactions


DEFAULT_FIELDS = {
    "id": ["id", "codigo", "lancamento_id"],
    "date": ["data", "date", "data_lancamento"],
    "description": ["historico", "descricao", "description"],
    "amount": ["valor", "amount"],
    "counterparty_name": ["favorecido", "participante", "cliente_fornecedor"],
    "counterparty_document": ["documento", "cnpj_cpf", "cpf_cnpj"],
}
MAX_PAGES = 50


class ERPConnector(Connector):
    provider = "erp_generic"
    display_name = "ERP / Sistema contábil (API REST)"
    description = "Importa lançamentos do ERP ou do sistema contábil para conciliação."
    credential_fields = [CredentialField("api_token", "Token da API")]
    config_fields = ["base_url", "endpoint", "fields", "days_back"]

    def _base_url(self) -> str:
        base = self.context.config.get("base_url")
        if not base:
            raise IntegrationError("Informe config.base_url do ERP.")
        return base

    def _fields(self) -> dict:
        custom = self.context.config.get("fields") or {}
        return {key: ([custom[key]] if key in custom else names) for key, names in DEFAULT_FIELDS.items()}

    def _fetch(self, logged, since: date, max_pages: int = MAX_PAGES) -> list[dict]:
        items = []
        page = 1
        for _ in range(max_pages):
            response = logged.get(
                self.context.config.get("endpoint") or "/lancamentos", operation="entries",
                params={"desde": since.isoformat(), "pagina": page},
                headers={"Authorization": f"Bearer {self.context.credentials.get('api_token')}"},
            )
            if response.status_code in (401, 403):
                raise IntegrationError("Credenciais recusadas pelo ERP.")
            if response.status_code >= 400:
                raise IntegrationError(f"Erro ao consultar o ERP (HTTP {response.status_code}).")
            payload = response.json()
            items.extend(items_from(payload))
            if not isinstance(payload, dict) or page >= int(payload.get("totalPaginas") or 1):
                break
            page += 1
        return items

    def test_connection(self) -> dict:
        self.validate()
        with http_client(self.context, base_url=self._base_url()) as client:
            self._fetch(LoggedClient(self.context, client, self.provider), date.today(), max_pages=1)
        return {"ok": True, "message": "Conexão com o ERP validada."}

    def sync(self) -> SyncResult:
        self.validate()
        cursor = (self.context.integration.sync_cursor or {}).get("last_date")
        since = (
            date.fromisoformat(cursor) - timedelta(days=3) if cursor
            else date.today() - timedelta(days=int(self.context.config.get("days_back", 90)))
        )
        fields = self._fields()
        with http_client(self.context, base_url=self._base_url()) as client:
            raw = self._fetch(LoggedClient(self.context, client, self.provider), since)

        transactions = []
        for item in raw:
            when = str(pick(item, *fields["date"], default=""))[:10]
            amount = pick(item, *fields["amount"])
            if not when or amount is None:
                continue
            transactions.append({
                "date": when,
                "description": pick(item, *fields["description"], default="Lançamento"),
                "amount": str(amount),
                "external_id": str(pick(item, *fields["id"], default="")) or None,
                "counterparty_name": pick(item, *fields["counterparty_name"]),
                "counterparty_document": pick(item, *fields["counterparty_document"]),
            })

        document, skipped = import_transactions(
            self.context, transactions, source=DocumentSource.accounting,
            name=f"ERP desde {since.isoformat()}", metadata={"provider": self.provider},
        )
        if transactions:
            self.context.integration.sync_cursor = {"last_date": max(t["date"] for t in transactions)}
        return SyncResult(
            records=len(transactions), created=len(transactions) - skipped, skipped=skipped,
            details={"document_id": str(document.id) if document else None},
        )
