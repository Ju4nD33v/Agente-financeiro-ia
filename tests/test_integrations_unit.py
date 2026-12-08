"""Funcoes puras dos conectores."""

import base64
import gzip
from datetime import date
from decimal import Decimal

from app.services.document_processor import integration_json
from app.services.integrations.base import items_from, pick, safe_endpoint
from app.services.integrations.nfe.connector import _gunzip, decode_xml
from app.services.integrations.receita_federal.client import _parse_period, add_months, normalize_record


def test_parse_period_formats():
    fallback = date(2000, 1, 1)
    assert _parse_period("2026-11", fallback) == date(2026, 11, 1)
    assert _parse_period("202611", fallback) == date(2026, 11, 1)
    assert _parse_period("11/2026", fallback) == date(2026, 11, 1)
    assert _parse_period("2026-11-15", fallback) == date(2026, 11, 1)
    assert _parse_period("2026-13", fallback) == fallback
    assert _parse_period(None, fallback) == fallback


def test_add_months_crosses_year():
    assert add_months(date(2026, 12, 1), 1) == date(2027, 1, 1)
    assert add_months(date(2026, 1, 1), -1) == date(2025, 12, 1)


def test_normalize_debit_record():
    data = normalize_record("debit", {
        "id": "D1", "valor": "1.234,56", "situacao": "Em aberto", "dataVencimento": "2026-12-20",
        "periodoApuracao": "2026-11",
    }, date(2026, 11, 1))
    assert data["external_id"] == "D1"
    assert data["amount"] == Decimal("1234.56")
    assert data["status"] == "open"
    assert data["period"] == date(2026, 11, 1)


def test_helpers():
    assert items_from({"itens": [1]}) == [1]
    assert items_from([2]) == [2]
    assert pick({"a": {"b": 3}}, "x", "a.b") == 3
    assert safe_endpoint("https://h.test/x/1?cnpj=123") == "h.test/x/1"


def test_xml_decoding():
    xml = b"<a/>"
    assert decode_xml("<a/>") == xml
    assert decode_xml(base64.b64encode(xml).decode()) == xml
    assert decode_xml("nao e xml") is None
    assert _gunzip(base64.b64encode(gzip.compress(xml)).decode()) == "<a/>"


def test_integration_json_roundtrip():
    content = integration_json.build([{"date": "2026-11-05", "description": "X", "amount": "-1.50",
                                       "external_id": "e1"}])
    result = integration_json.parse(content, "bank")
    assert result.document_type == "bank_statement"
    assert result.transactions[0].amount == Decimal("-1.50")
    assert result.transactions[0].external_id == "e1"
