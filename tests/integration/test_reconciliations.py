import uuid
from collections import Counter
from decimal import Decimal

import pytest

from app.models import (
    MatchStatus,
    ReconciliationMatch,
    ReconciliationMatchItem,
    Transaction,
)
from tests.integration.helpers import upload, csv_bytes, upload_and_process


BANK = [
    ("2026-11-03", "PAGAMENTO FORNECEDOR ACME LTDA", "-500.00"),   # exato
    ("2026-11-04", "ALUGUEL ESCRITORIO NOVEMBRO", "-2000.00"),     # provavel
    ("2026-11-06", "ENERGIA ELETRICA CEMIG", "-350.00"),           # divergente
    ("2026-11-07", "TARIFA PACOTE SERVICOS", "-10.00"),            # duplicidade
    ("2026-11-07", "TARIFA PACOTE SERVICOS", "-10.00"),            # duplicidade
    ("2026-11-08", "PIX RECEBIDO SEM IDENTIFICACAO", "77.00"),     # sem par
]

ACCOUNTING = [
    ("2026-11-03", "Pagamento fornecedor ACME", "-500.00"),
    ("2026-11-05", "Aluguel escritorio novembro", "-2000.00"),
    ("2026-11-06", "Energia eletrica Cemig", "-340.00"),
    ("2026-11-07", "Tarifa pacote servicos", "-10.00"),
    ("2026-11-20", "Receita prevista cliente", "999.00"),          # sem par
]


def prepare(client, account, bank=BANK, accounting=ACCOUNTING):
    bank_id = upload_and_process(client, account, bank, source="bank")
    accounting_id = upload_and_process(
        client, account, accounting, source="accounting"
    )
    return bank_id, accounting_id


def run(client, account, bank_id, accounting_id, company=None):
    return client.post(
        "/reconciliations/",
        headers=account.company_headers(company),
        json={
            "bank_document_id": bank_id,
            "accounting_document_id": accounting_id,
        },
    )


# Pares que as regras deterministicas nao conciliam (datas distantes
# e descricoes diferentes) e que a IA sugere.
SUGGESTION_BANK = [
    ("2026-11-10", "PIX ENVIADO JOAO", "-800.00"),
    ("2026-11-14", "TED ACME", "-300.00"),
]

SUGGESTION_ACCOUNTING = [
    ("2026-11-13", "Pagamento Joao servicos", "-800.00"),
    ("2026-11-17", "NF 99 fornecedor ACME", "-300.00"),
]


def fake_openai(**kwargs):
    """Substitui somente a chamada HTTP: pareia pelo mesmo valor."""
    suggestions = []
    for bank in kwargs["bank_transactions"]:
        for accounting in kwargs["accounting_transactions"]:
            if bank.amount == accounting.amount:
                suggestions.append({
                    "bank_transaction_id": bank.id,
                    "accounting_transaction_id": accounting.id,
                    "confidence": Decimal("85.00"),
                    "explanation": "Mesmo valor e favorecido compativel.",
                })
    return suggestions


@pytest.fixture
def suggested_run(client, monkeypatch):
    """Executa uma conciliacao real cujo resultado tem 2 sugestoes da IA."""

    def _run(account):
        monkeypatch.setenv("AI_RECONCILIATION_ENABLED", "true")
        monkeypatch.setenv("OPENAI_API_KEY", "nao-usada-no-teste")
        monkeypatch.setenv("OPENAI_MODEL", "nao-usado-no-teste")
        monkeypatch.setattr(
            "app.services.reconciliation_engine.request_ai_suggestions",
            fake_openai,
        )

        documents = prepare(
            client,
            account,
            bank=SUGGESTION_BANK,
            accounting=SUGGESTION_ACCOUNTING,
        )
        body = run(client, account, *documents).json()
        assert body["suggested_matches"] == 2

        matches = client.get(
            f"/reconciliations/{body['id']}/matches",
            headers=account.company_headers(),
        ).json()
        suggested = [m["id"] for m in matches if m["status"] == "suggested"]
        return body["id"], suggested

    return _run


# ---------- execucao ----------

def test_full_reconciliation_classifies_every_case(client, factory, db):
    account = factory.account()
    bank_id, accounting_id = prepare(client, account)

    response = run(client, account, bank_id, accounting_id)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["total_bank_transactions"] == 6
    assert body["total_accounting_transactions"] == 5
    assert {
        key: body[key]
        for key in (
            "exact_matches",
            "probable_matches",
            "divergent_matches",
            "duplicate_matches",
            "suggested_matches",
            "unmatched_transactions",
        )
    } == {
        "exact_matches": 1,
        "probable_matches": 1,
        "divergent_matches": 1,
        "duplicate_matches": 1,
        "suggested_matches": 0,
        "unmatched_transactions": 2,
    }

    # Toda transacao aparece exatamente uma vez na execucao.
    items = db.query(ReconciliationMatchItem).filter(
        ReconciliationMatchItem.reconciliation_id == uuid.UUID(body["id"])
    ).all()
    assert len(items) == 11
    assert len({item.transaction_id for item in items}) == 11


def test_list_matches_groups_transactions_by_side(client, factory):
    account = factory.account()
    bank_id, accounting_id = prepare(client, account)
    reconciliation_id = run(client, account, bank_id, accounting_id).json()["id"]

    response = client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=account.company_headers(),
    )

    assert response.status_code == 200
    matches = response.json()
    assert Counter(m["status"] for m in matches) == Counter(
        {"exact": 1, "probable": 1, "divergent": 1, "duplicate": 1, "unmatched": 2}
    )

    by_status = {m["status"]: m for m in matches if m["status"] != "unmatched"}

    exact = by_status["exact"]
    assert exact["confidence"] == "100.00"
    assert [t["description"] for t in exact["bank_transactions"]] == [
        "PAGAMENTO FORNECEDOR ACME LTDA"
    ]
    assert [t["description"] for t in exact["accounting_transactions"]] == [
        "Pagamento fornecedor ACME"
    ]

    duplicate = by_status["duplicate"]
    assert len(duplicate["bank_transactions"]) == 2
    assert len(duplicate["accounting_transactions"]) == 1

    for match in matches:
        assert match["explanation"]


@pytest.mark.parametrize(
    "case,expected",
    [
        ("same_document", 422),
        ("swapped_sources", 422),
        ("unprocessed", 409),
        ("unknown_document", 404),
    ],
)
def test_reconciliation_input_validation(client, factory, case, expected):
    account = factory.account()
    bank_id, accounting_id = prepare(client, account)

    if case == "same_document":
        response = run(client, account, bank_id, bank_id)
    elif case == "swapped_sources":
        response = run(client, account, accounting_id, bank_id)
    elif case == "unprocessed":
        raw = upload(
            client, account, csv_bytes(BANK[:1]), filename="novo.csv"
        ).json()["id"]
        response = run(client, account, raw, accounting_id)
    else:
        response = run(client, account, str(uuid.uuid4()), accounting_id)

    assert response.status_code == expected


def test_cannot_reconcile_documents_of_another_company(client, factory):
    mine = factory.account()
    other = factory.account()
    other_bank, other_accounting = prepare(client, other)

    # Documentos alheios com a propria empresa no cabecalho.
    assert run(client, mine, other_bank, other_accounting).status_code == 404
    # Empresa alheia no cabecalho.
    assert run(
        client, mine, other_bank, other_accounting, company=other.company
    ).status_code == 404


def test_cannot_read_matches_of_another_company(client, factory):
    mine = factory.account()
    other = factory.account()
    bank_id, accounting_id = prepare(client, other)
    reconciliation_id = run(client, other, bank_id, accounting_id).json()["id"]

    response = client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=mine.company_headers(),
    )

    assert response.status_code == 404


# ---------- revisao humana ----------

def test_ai_suggestions_are_saved_as_suggested(client, factory, suggested_run):
    account = factory.account()

    reconciliation_id, suggested = suggested_run(account)

    matches = client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=account.company_headers(),
    ).json()
    for match in matches:
        assert match["status"] == "suggested"
        assert match["rule"] == "ai_suggestion"
        assert match["confidence"] == "85.00"
        assert len(match["bank_transactions"]) == 1
        assert len(match["accounting_transactions"]) == 1


def test_approve_and_reject_suggestions(client, factory, db, suggested_run):
    account = factory.account()
    reconciliation_id, (first, second) = suggested_run(account)
    base = f"/reconciliations/{reconciliation_id}/matches"

    approved = client.post(
        f"{base}/{first}/approve", headers=account.company_headers()
    )
    rejected = client.post(
        f"{base}/{second}/reject", headers=account.company_headers()
    )

    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"

    db.expire_all()
    assert db.get(ReconciliationMatch, uuid.UUID(first)).status == MatchStatus.approved
    assert db.get(ReconciliationMatch, uuid.UUID(second)).status == MatchStatus.rejected


def test_suggestion_cannot_be_reviewed_twice(client, factory, suggested_run):
    account = factory.account()
    reconciliation_id, (match_id, _) = suggested_run(account)
    url = f"/reconciliations/{reconciliation_id}/matches/{match_id}"

    assert client.post(
        f"{url}/approve", headers=account.company_headers()
    ).status_code == 200
    assert client.post(
        f"{url}/reject", headers=account.company_headers()
    ).status_code == 409


def test_only_suggestions_can_be_reviewed(client, factory):
    account = factory.account()
    documents = prepare(client, account)
    reconciliation_id = run(client, account, *documents).json()["id"]
    matches = client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=account.company_headers(),
    ).json()
    exact = next(m for m in matches if m["status"] == "exact")

    response = client.post(
        f"/reconciliations/{reconciliation_id}/matches/{exact['id']}/reject",
        headers=account.company_headers(),
    )

    assert response.status_code == 409


def test_cannot_review_suggestion_of_another_company(
    client, factory, db, suggested_run
):
    mine = factory.account()
    other = factory.account()
    reconciliation_id, (match_id, _) = suggested_run(other)
    url = f"/reconciliations/{reconciliation_id}/matches/{match_id}/approve"

    assert client.post(url, headers=mine.company_headers()).status_code == 404
    assert client.post(
        url, headers=mine.company_headers(other.company)
    ).status_code == 404

    db.expire_all()
    assert db.get(ReconciliationMatch, uuid.UUID(match_id)).status == MatchStatus.suggested


def test_cannot_review_match_using_another_reconciliation_id(
    client, factory, suggested_run
):
    account = factory.account()
    _, (match_id, _) = suggested_run(account)

    other_documents = prepare(
        client,
        account,
        bank=[("2026-12-01", "Outro banco", "1.00")],
        accounting=[("2026-12-01", "Outro contabil", "1.00")],
    )
    second_run = run(client, account, *other_documents).json()["id"]

    response = client.post(
        f"/reconciliations/{second_run}/matches/{match_id}/approve",
        headers=account.company_headers(),
    )

    assert response.status_code == 404


# ---------- bugs conhecidos (ver docs/AUDITORIA_E_ROADMAP.md) ----------

@pytest.mark.xfail(
    strict=True,
    reason="P2: a mesma transacao pode ser conciliada em varias execucoes",
)
def test_rerun_does_not_reconcile_same_transactions_again(client, factory):
    account = factory.account()
    documents = prepare(client, account)
    assert run(client, account, *documents).status_code == 201

    second = run(client, account, *documents)

    assert second.status_code == 409


@pytest.mark.xfail(
    strict=True,
    reason="P6: so sugestoes da IA podem ser revisadas; provaveis nao",
)
def test_probable_match_can_be_approved(client, factory):
    account = factory.account()
    documents = prepare(client, account)
    reconciliation_id = run(client, account, *documents).json()["id"]
    matches = client.get(
        f"/reconciliations/{reconciliation_id}/matches",
        headers=account.company_headers(),
    ).json()
    probable = next(m for m in matches if m["status"] == "probable")

    response = client.post(
        f"/reconciliations/{reconciliation_id}/matches/{probable['id']}/approve",
        headers=account.company_headers(),
    )

    assert response.status_code == 200


@pytest.mark.xfail(
    strict=True,
    reason="P7: a decisao humana nao registra quem revisou",
)
def test_review_records_reviewer(client, factory, db, suggested_run):
    account = factory.account()
    reconciliation_id, (match_id, _) = suggested_run(account)

    client.post(
        f"/reconciliations/{reconciliation_id}/matches/{match_id}/approve",
        headers=account.company_headers(),
    )

    db.expire_all()
    stored = db.get(ReconciliationMatch, uuid.UUID(match_id))
    assert getattr(stored, "reviewed_by", None) == account.user.id


@pytest.mark.xfail(
    strict=True,
    reason="P8: descricoes reais de banco x contabilidade ficam abaixo do limiar",
)
def test_realistic_descriptions_are_probable(client, factory):
    account = factory.account()
    documents = prepare(
        client,
        account,
        bank=[("2026-11-10", "PIX ENVIADO JOAO DA SILVA", "-800.00")],
        accounting=[("2026-11-11", "Pagamento fornecedor Joao da Silva", "-800.00")],
    )

    body = run(client, account, *documents).json()

    assert body["probable_matches"] == 1


@pytest.mark.xfail(
    strict=True,
    reason="P9: duplicidade dentro do mesmo extrato sem par contabil nao e detectada",
)
def test_duplicate_inside_bank_statement_is_detected(client, factory):
    account = factory.account()
    documents = prepare(
        client,
        account,
        bank=[
            ("2026-11-12", "DEBITO AUTOMATICO SEGURO", "-150.00"),
            ("2026-11-12", "DEBITO AUTOMATICO SEGURO", "-150.00"),
        ],
        accounting=[("2026-11-30", "Outro lancamento", "1.00")],
    )

    body = run(client, account, *documents).json()

    assert body["duplicate_matches"] == 1
