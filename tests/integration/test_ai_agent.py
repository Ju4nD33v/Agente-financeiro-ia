"""Agente conversacional (Modulo 6)."""

import json
from datetime import date

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.models import AIUsageLog, AgentMessage
from app.routes import ai_agent as agent_routes
from app.services.agent.engine import detect_intents
from app.services.financial import service as financial
from tests.integration.helpers import upload_and_process


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(financial, "today", lambda: date(2026, 11, 20))


def ask(client, account, question, **extra):
    response = client.post("/ai-agent/ask", headers=account.company_headers(), json={"question": question, **extra})
    assert response.status_code == 200, response.text
    return response.json()


def entry(client, account, **data):
    payload = {"kind": "payable", "description": "Aluguel", "amount": "2500.00", "due_date": "2026-11-25"}
    payload.update(data)
    assert client.post("/financial/entries", headers=account.company_headers(), json=payload).status_code == 201


@pytest.mark.parametrize("question, expected", [
    ("Quais contas vencem nos próximos 7 dias?", [("entries_due", {"days": 7})]),
    ("Quais contas a pagar estão vencidas?", [("overdue_entries", {"kind": "payable"})]),
    ("Existem pagamentos sem nota fiscal?", [("payments_without_invoice", {})]),
    ("Quais débitos da CBS precisam ser conferidos?", [("cbs_status", {})]),
    ("Compare este mês com o mês anterior", [("month_comparison", {})]),
    ("Existem lançamentos duplicados?", [("duplicate_transactions", {})]),
    ("Mostre as transações não conciliadas", [("unreconciled_transactions", {})]),
])
def test_intent_detection(question, expected):
    assert detect_intents(question) == expected


def test_rules_engine_answers_from_data(client, factory):
    account = factory.account()
    entry(client, account, description="Aluguel novembro", due_date="2026-11-25")
    entry(client, account, description="Energia", amount="300.00", due_date="2026-11-10")

    due = ask(client, account, "Quais contas vencem nos próximos 7 dias?")
    assert due["engine"] == "rules"
    assert "Aluguel novembro" in due["answer"] and "R$ 2.500,00" in due["answer"]
    assert "Energia" not in due["answer"]
    assert due["tools_used"] == [{"tool": "entries_due", "arguments": {"days": 7}}]

    overdue = ask(client, account, "Tenho contas atrasadas?", conversation_id=due["conversation_id"])
    assert "Energia" in overdue["answer"] and "10 dia(s)" in overdue["answer"]

    history = client.get(f"/ai-agent/conversations/{due['conversation_id']}", headers=account.company_headers()).json()
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]


def test_rules_engine_reports_missing_data(client, factory):
    account = factory.account()
    answer = ask(client, account, "Quais débitos da CBS precisam ser conferidos?")
    assert "sincronize a integração" in answer["answer"]

    unknown = ask(client, account, "Qual a capital da França?")
    assert unknown["tools_used"] == [] and "Posso responder" in unknown["answer"]


def test_month_comparison_and_unreconciled(client, factory):
    account = factory.account()
    upload_and_process(client, account, [("2026-10-05", "VENDA", "1000.00"), ("2026-11-05", "VENDA", "1500.00"),
                                         ("2026-11-06", "FORNECEDOR", "-200.00")])
    answer = ask(client, account, "Compare as entradas de 2026-11 com o mês anterior")
    assert "entradas R$ 1.500,00" in answer["answer"] and "50,00%" in answer["answer"]

    pending = ask(client, account, "Mostre as transações não conciliadas")
    assert "Há 3 transação(ões)" in pending["answer"]


def test_conversation_belongs_to_user(client, factory):
    account = factory.account()
    other = factory.member(account.tenant, role="accountant")
    first = ask(client, account, "resumo")
    response = client.post("/ai-agent/ask", headers=other.company_headers(account.company),
                           json={"question": "resumo", "conversation_id": first["conversation_id"]})
    assert response.status_code == 404
    assert client.get(f"/ai-agent/conversations/{first['conversation_id']}",
                      headers=other.company_headers(account.company)).status_code == 404


@pytest.fixture
def llm(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "ai_agent_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-test"))
    monkeypatch.setattr(settings, "openai_model", "modelo-teste")
    calls = []

    def install(handler):
        def wrapped(request):
            calls.append(json.loads(request.content))
            return handler(request, len(calls))
        monkeypatch.setattr(agent_routes, "ai_http_client", httpx.Client(transport=httpx.MockTransport(wrapped)))
        return calls

    return install


def test_llm_uses_tools_and_records_usage(client, factory, db, llm):
    account = factory.account()
    entry(client, account, description="Aluguel novembro")

    def handler(request, number):
        if number == 1:
            return httpx.Response(200, json={"status": "completed", "usage": {"input_tokens": 100, "output_tokens": 10},
                                             "output": [{"type": "function_call", "call_id": "c1", "name": "entries_due",
                                                         "arguments": json.dumps({"days": 7, "kind": None})}]})
        return httpx.Response(200, json={"status": "completed", "usage": {"input_tokens": 200, "output_tokens": 30},
                                         "output": [{"type": "message", "content": [
                                             {"type": "output_text", "text": "Vence o Aluguel novembro (R$ 2.500,00) em 25/11."}]}]})

    calls = llm(handler)
    answer = ask(client, account, "O que vence esta semana?")
    assert answer["engine"] == "llm"
    assert answer["tools_used"] == [{"tool": "entries_due", "arguments": {"days": 7, "kind": None}}]

    # A segunda chamada leva o resultado real da consulta.
    tool_output = next(i for i in calls[1]["input"] if i.get("type") == "function_call_output")
    assert "Aluguel novembro" in tool_output["output"]
    assert calls[0]["store"] is False

    usage = db.scalars(select(AIUsageLog).where(AIUsageLog.feature == "agent")).all()
    assert len(usage) == 1 and usage[0].input_tokens == 300 and usage[0].status == "succeeded"


def test_llm_failure_falls_back_to_rules(client, factory, db, llm):
    account = factory.account()
    llm(lambda request, number: httpx.Response(400, json={"error": "bad"}))
    answer = ask(client, account, "Tenho contas atrasadas?")
    assert answer["engine"] == "rules"
    usage = db.scalars(select(AIUsageLog).where(AIUsageLog.feature == "agent")).all()
    assert usage[0].status == "failed"
    stored = db.scalars(select(AgentMessage).where(AgentMessage.role == "assistant")).all()
    assert stored[-1].engine == "rules"

def test_agent_uses_same_monthly_rate_as_dashboard(client, factory):
    account = factory.account()
    assert "Não há transações" in ask(client, account, "Qual é a taxa de conciliação deste mês?")["answer"]
    bank = upload_and_process(client, account, [("2026-11-03", "PIX venda", "100.00"),
                                               ("2026-11-05", "Tarifa", "-20.00")])
    accounting = upload_and_process(client, account, [("2026-11-03", "PIX venda", "100.00")], source="accounting")
    response = client.post("/reconciliations/", headers=account.company_headers(),
                           json={"bank_document_id": bank, "accounting_document_id": accounting})
    assert response.status_code == 201
    dashboard = client.get("/dashboard", headers=account.company_headers()).json()["reconciliation"]
    answer = ask(client, account, "Qual é a taxa de conciliação deste mês?")
    assert dashboard["reconciliation_rate"] == "50.00"
    assert "50,00%" in answer["answer"] and "1 de 2" in answer["answer"]
    assert answer["tools_used"] == [{"tool": "monthly_reconciliation_rate", "arguments": {}}]


def test_list_conversations_is_scoped_to_signed_in_user(client, factory):
    account = factory.account()
    result = ask(client, account, "resumo")
    response = client.get("/ai-agent/conversations", headers=account.company_headers())
    assert response.status_code == 200
    assert response.json()[0]["conversation_id"] == result["conversation_id"]
    other = factory.member(account.tenant, role="accountant")
    assert client.get("/ai-agent/conversations", headers=other.company_headers(account.company)).json() == []
