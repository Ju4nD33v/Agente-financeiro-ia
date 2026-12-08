"""
Open Finance via agregador (API compativel com Pluggy: POST /auth,
GET /accounts, GET /transactions). O usuario conecta o banco no widget do
agregador (consentimento Open Finance) e informa o itemId aqui.

Importa as transacoes como extrato bancario (documento JSON normalizado),
sem duplicar pelo id externo. Cursor incremental: ultima data importada.
"""

from datetime import date, timedelta

from app.models import DocumentSource
from app.services.integrations.base import (
    Connector, CredentialField, IntegrationError, LoggedClient, SyncResult,
    http_client, items_from, pick,
)
from app.services.integrations.importer import import_transactions


DEFAULT_DAYS_BACK = 90
OVERLAP_DAYS = 3
MAX_PAGES = 50


class OpenFinanceConnector(Connector):
    provider = "open_finance"
    display_name = "Open Finance (agregador)"
    description = "Importa extratos bancários via Open Finance com consentimento do titular."
    credential_fields = [
        CredentialField("client_id", "Client ID", secret=False),
        CredentialField("client_secret", "Client secret"),
        CredentialField("item_id", "Item (conexão do banco)", secret=False),
    ]
    config_fields = ["account_id", "days_back", "base_url"]

    def _base_url(self) -> str:
        return self.context.config.get("base_url") or self.context.settings.open_finance_base_url

    def _auth(self, logged: LoggedClient) -> dict:
        response = logged.post("/auth", operation="auth", json={
            "clientId": self.context.credentials.get("client_id"),
            "clientSecret": self.context.credentials.get("client_secret"),
        })
        if response.status_code in (400, 401, 403):
            raise IntegrationError("Credenciais recusadas pelo agregador Open Finance.")
        if response.status_code >= 400:
            raise IntegrationError(f"Agregador indisponível (HTTP {response.status_code}).")
        key = (response.json() or {}).get("apiKey") or (response.json() or {}).get("accessToken")
        if not key:
            raise IntegrationError("Resposta de autenticação sem chave de acesso.")
        return {"X-API-KEY": key}

    def _accounts(self, logged, headers) -> list[dict]:
        response = logged.get("/accounts", operation="accounts", headers=headers,
                              params={"itemId": self.context.credentials.get("item_id")})
        if response.status_code >= 400:
            raise IntegrationError(f"Não foi possível listar as contas (HTTP {response.status_code}).")
        return items_from(response.json(), "results", "items", "data")

    def _account_id(self, accounts: list[dict]) -> str:
        wanted = self.context.config.get("account_id")
        ids = [str(a.get("id")) for a in accounts]
        if wanted:
            if str(wanted) not in ids:
                raise IntegrationError("Conta configurada não encontrada na conexão Open Finance.")
            return str(wanted)
        if len(ids) != 1:
            raise IntegrationError("Informe config.account_id: a conexão tem mais de uma conta.")
        return ids[0]

    def test_connection(self) -> dict:
        self.validate()
        with http_client(self.context, base_url=self._base_url()) as client:
            logged = LoggedClient(self.context, client, self.provider)
            accounts = self._accounts(logged, self._auth(logged))
        return {
            "ok": True,
            "message": "Conexão Open Finance validada.",
            "accounts": [
                {"id": str(a.get("id")), "name": a.get("name"), "number": a.get("number")}
                for a in accounts
            ],
        }

    def start_date(self) -> date:
        cursor = (self.context.integration.sync_cursor or {}).get("last_date")
        if cursor:
            return date.fromisoformat(cursor) - timedelta(days=OVERLAP_DAYS)
        return date.today() - timedelta(days=int(self.context.config.get("days_back", DEFAULT_DAYS_BACK)))

    def sync(self) -> SyncResult:
        self.validate()
        if not self.context.integration.bank_account_id:
            raise IntegrationError("Vincule a integração a uma conta bancária antes de sincronizar.")

        start = self.start_date()
        raw_items = []
        with http_client(self.context, base_url=self._base_url()) as client:
            logged = LoggedClient(self.context, client, self.provider)
            headers = self._auth(logged)
            account_id = self._account_id(self._accounts(logged, headers))
            page = 1
            for _ in range(MAX_PAGES):
                response = logged.get("/transactions", operation="transactions", headers=headers, params={
                    "accountId": account_id, "from": start.isoformat(),
                    "to": date.today().isoformat(), "page": page, "pageSize": 500,
                })
                if response.status_code >= 400:
                    raise IntegrationError(f"Erro ao consultar transações (HTTP {response.status_code}).")
                payload = response.json() or {}
                raw_items.extend(items_from(payload, "results", "items", "data"))
                if not isinstance(payload, dict) or page >= int(payload.get("totalPages") or 1):
                    break
                page += 1

        transactions = []
        for item in raw_items:
            amount = pick(item, "amount", "valor")
            when = str(pick(item, "date", "data", default=""))[:10]
            if amount is None or not when:
                continue
            transactions.append({
                "date": when,
                "description": pick(item, "description", "descriptionRaw", "descricao", default="Transação"),
                "amount": str(amount),
                "external_id": str(pick(item, "id", default="")) or None,
                "counterparty_name": pick(item, "paymentData.receiver.name", "paymentData.payer.name",
                                          "merchant.name"),
                "counterparty_document": pick(item, "paymentData.receiver.documentNumber.value",
                                              "paymentData.payer.documentNumber.value"),
            })

        result = SyncResult(records=len(transactions))
        document, skipped = import_transactions(
            self.context, transactions, name=f"Open Finance {start.isoformat()} a {date.today().isoformat()}",
            metadata={"provider": self.provider, "from": start.isoformat()},
        )
        result.skipped = skipped
        result.created = len(transactions) - skipped
        if transactions:
            last = max(t["date"] for t in transactions)
            self.context.integration.sync_cursor = {"last_date": last}
        result.details = {"document_id": str(document.id) if document else None}
        return result
