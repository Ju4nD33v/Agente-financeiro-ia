"""
Ambiente de demonstracao (homologacao simulada) da API da CBS.

Gera dados FICTICIOS e deterministicos por CNPJ e periodo, para
demonstracao e testes sem credenciais reais. Ativado com
`config["sandbox"] = true` na integracao. Nunca use em producao para
decisoes: os registros simulados ficam marcados em `raw.simulado`.
"""

import hashlib
import json
from datetime import date

import httpx


def _seed(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def _records(cnpj: str, kind: str, period: str) -> list[dict]:
    year, month = map(int, period.split("-"))
    seed = _seed(cnpj, kind, period)
    base = 1000 + seed % 9000
    due = date(year + (month // 12), month % 12 + 1, 20).isoformat()

    if kind == "debitos":
        return [{
            "id": f"DEB-{period}-{i}", "periodoApuracao": period,
            "valor": f"{(base * (i + 1)) / 10:.2f}", "dataVencimento": due,
            "situacao": "Em aberto" if i == 0 else "Pago",
            "chaveAcesso": f"{seed:012d}{i:032d}"[:44], "descricao": "CBS sobre operações de venda",
            "simulado": True,
        } for i in range(2)]
    if kind == "creditos":
        return [{
            "id": f"CRED-{period}-0", "periodoApuracao": period,
            "valor": f"{base / 20:.2f}", "valorUtilizado": f"{base / 40:.2f}",
            "situacao": "Disponível", "descricao": "Crédito de CBS sobre aquisições", "simulado": True,
        }]
    if kind == "pagamentos":
        return [{
            "id": f"PAG-{period}-1", "periodoApuracao": period,
            "valor": f"{(base * 2) / 10:.2f}", "dataPagamento": due,
            "situacao": "Pago", "descricao": "DARF CBS", "simulado": True,
        }]
    if kind == "recolhimentos-adquirente":
        return [{
            "id": f"RAD-{period}-0", "periodoApuracao": period,
            "valor": f"{base / 50:.2f}", "situacao": "Pago",
            "descricao": "Recolhimento pelo adquirente (split payment)", "simulado": True,
        }]
    return []


def sandbox_transport(cnpj: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/guias"):
            body = json.loads(request.content or b"{}")
            return httpx.Response(201, json={
                "numeroDocumento": f"SIMULADO-{_seed(cnpj, body) % 10**8:08d}",
                "valorTotal": "0.00", "dataVencimento": body.get("dataPagamento"),
                "codigoBarras": "8" * 48, "simulado": True,
            })
        kind = path.rstrip("/").rsplit("/", 1)[-1]
        period = request.url.params.get("periodoApuracao") or date.today().strftime("%Y-%m")
        return httpx.Response(200, json={"itens": _records(cnpj, kind, period), "paginaAtual": 1, "totalPaginas": 1})

    return httpx.MockTransport(handler)
