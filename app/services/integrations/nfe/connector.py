"""
NF-e / NFC-e recebidas e emitidas via provedor de XML (API REST generica).

Contrato esperado do provedor (configuravel em config["endpoints"]):
GET {list}?cnpj=&desde=<cursor>  -> {"itens": [{"chave": "...", "xml": "<base64 ou texto>"}],
                                      "cursor": "..."}
GET {xml}/{chave}                -> XML (quando a listagem nao traz o XML)

A consulta direta a SEFAZ (NFeDistribuicaoDFe) exige SOAP com certificado;
por isso o desenho e por provedor plugavel.
"""

import base64

from app.services.integrations.base import (
    Connector, CredentialField, IntegrationError, LoggedClient, SyncResult,
    http_client, items_from, pick,
)
from app.services.integrations.importer import import_fiscal_xml


MAX_PAGES = 50


def decode_xml(value) -> bytes | None:
    if not value:
        return None
    text = str(value).strip()
    if text.startswith("<"):
        return text.encode()
    try:
        decoded = base64.b64decode(text, validate=True)
    except ValueError:
        return None
    return decoded if decoded.lstrip().startswith(b"<") else None


class FiscalXMLConnector(Connector):
    provider = "nfe"
    display_name = "NF-e / NFC-e (provedor de XML)"
    description = "Busca XMLs de notas fiscais eletrônicas emitidas e recebidas."
    credential_fields = [CredentialField("api_token", "Token da API")]
    config_fields = ["base_url", "endpoints"]
    default_endpoints = {"list": "/documentos", "xml": "/documentos"}
    cursor_key = "cursor"
    list_params: dict = {}

    def _base_url(self) -> str:
        base = self.context.config.get("base_url")
        if not base:
            raise IntegrationError("Informe config.base_url do provedor.")
        return base

    def _endpoints(self) -> dict:
        return {**self.default_endpoints, **(self.context.config.get("endpoints") or {})}

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.context.credentials.get('api_token')}"}

    def _list(self, logged, cursor):
        params = {"cnpj": self.context.company.cnpj, **self.list_params}
        if cursor:
            params["desde"] = cursor
        response = logged.get(self._endpoints()["list"], operation="list", params=params, headers=self._headers())
        if response.status_code in (401, 403):
            raise IntegrationError("Credenciais recusadas pelo provedor.")
        if response.status_code >= 400:
            raise IntegrationError(f"Erro ao consultar o provedor (HTTP {response.status_code}).")
        payload = response.json() or {}
        next_cursor = pick(payload, "cursor", "ultimoNSU", "ultNSU", "next_cursor") if isinstance(payload, dict) else None
        return items_from(payload), (str(next_cursor) if next_cursor not in (None, "") else None)

    def _xml(self, logged, item) -> bytes | None:
        xml = decode_xml(pick(item, "xml", "conteudo", "arquivoXml"))
        if xml is not None:
            return xml
        key = pick(item, "chave", "chaveAcesso", "id")
        if not key:
            return None
        response = logged.get(f"{self._endpoints()['xml']}/{key}", operation="xml", headers=self._headers())
        if response.status_code >= 400:
            return None
        return decode_xml(response.text)

    def http(self):
        return http_client(self.context, base_url=self._base_url())

    def test_connection(self) -> dict:
        self.validate()
        with self.http() as client:
            self._list(LoggedClient(self.context, client, self.provider), None)
        return {"ok": True, "message": "Conexão com o provedor validada."}

    def sync(self) -> SyncResult:
        self.validate()
        result = SyncResult()
        cursor = (self.context.integration.sync_cursor or {}).get(self.cursor_key)
        errors = 0
        with self.http() as client:
            logged = LoggedClient(self.context, client, self.provider)
            for _ in range(MAX_PAGES):
                items, next_cursor = self._list(logged, cursor)
                for item in items:
                    result.records += 1
                    xml = self._xml(logged, item)
                    if xml is None:
                        errors += 1
                        continue
                    key = pick(item, "chave", "chaveAcesso", "id", default="documento")
                    status, _ = import_fiscal_xml(self.context, xml, f"{self.provider}-{key}.xml")
                    if status == "created":
                        result.created += 1
                    elif status == "duplicate":
                        result.skipped += 1
                    else:
                        errors += 1
                if not next_cursor or next_cursor == cursor or not items:
                    cursor = next_cursor or cursor
                    break
                cursor = next_cursor
        if cursor:
            self.context.integration.sync_cursor = {self.cursor_key: cursor}
        result.details = {"errors": errors}
        return result


class NFSeNacionalConnector(FiscalXMLConnector):
    """
    NFS-e padrao nacional: Ambiente de Dados Nacional (ADN), distribuicao
    por NSU (GET /contribuintes/DFe/{NSU}) com certificado e-CNPJ em mTLS.
    """

    provider = "nfse_nacional"
    display_name = "NFS-e Nacional (ADN)"
    description = "Distribuição de NFS-e do padrão nacional por NSU, com certificado digital."
    credential_fields = [
        CredentialField("certificate_pfx_base64", "Certificado e-CNPJ A1 (PFX em base64)"),
        CredentialField("certificate_password", "Senha do certificado"),
    ]
    config_fields = ["base_url"]
    cursor_key = "nsu"

    def _base_url(self) -> str:
        return self.context.config.get("base_url") or "https://adn.nfse.gov.br"

    def _headers(self) -> dict:
        return {}

    def _list(self, logged, cursor):
        nsu = int(cursor or 0)
        response = logged.get(f"/contribuintes/DFe/{nsu}", operation="dfe", params={"lote": "true"})
        if response.status_code == 404:
            return [], None
        if response.status_code in (401, 403):
            raise IntegrationError("Certificado recusado pelo Ambiente de Dados Nacional.")
        if response.status_code >= 400:
            raise IntegrationError(f"Erro ao consultar o ADN (HTTP {response.status_code}).")
        payload = response.json() or {}
        items = items_from(payload, "LoteDFe", "loteDFe", "itens")
        nsus = [int(pick(i, "NSU", "nsu", default=0)) for i in items]
        last = max(nsus) if nsus else None
        return (
            [{"chave": pick(i, "ChaveAcesso", "chaveAcesso"), "xml": _gunzip(pick(i, "ArquivoXml", "arquivoXml"))}
             for i in items],
            str(last) if last else None,
        )

    def http(self):
        return http_client(self.context, base_url=self._base_url(), mtls=True)


def _gunzip(value):
    """O ADN entrega o XML compactado (gzip) em base64."""
    import gzip

    if not value:
        return None
    try:
        raw = base64.b64decode(str(value), validate=True)
    except ValueError:
        return value
    if raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw).decode("utf-8", errors="replace")
        except OSError:
            return None
    return value
