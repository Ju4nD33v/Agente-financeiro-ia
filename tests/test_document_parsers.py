"""Parsers de documentos (sem banco)."""

from datetime import date
from decimal import Decimal

import pytest

from app.services.document_processor import (
    boleto,
    csv_parser,
    fiscal_xml_parser,
    ofx_parser,
    pdf_parser,
    spreadsheet_parser,
)
from app.services.document_processor.ai_extraction import interpret
from app.services.document_processor.common import (
    ExtractionError,
    find_documents,
    is_valid_cpf,
    parse_amount,
    parse_date,
)
from tests.fixtures.documents import (
    NFSE_ABRASF, OFX_SGML, make_cnpj, nfe_xml, pdf_bytes, xlsx_bytes,
)


@pytest.mark.parametrize("raw,expected", [
    ("1234.56", "1234.56"), ("-1234,56", "-1234.56"), ("1.234,56", "1234.56"),
    ("1,234.56", "1234.56"), ("R$ 1.234,56", "1234.56"), ("(123,45)", "-123.45"),
    ("123,45 D", "-123.45"), ("123,45 C", "123.45"), ("123,45-", "-123.45"),
    ("1.234.567", "1234567.00"), (10, "10.00"),
])
def test_parse_amount_formats(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


@pytest.mark.parametrize("raw", ["abc", "1,234", "1.001,234", "", "1e5"])
def test_parse_amount_rejects_invalid(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


@pytest.mark.parametrize("raw", ["2026-11-05", "05/11/2026", "05/11/26", "05-11-2026", "20261105", "2026-11-05T10:00:00-03:00"])
def test_parse_date_formats(raw):
    assert parse_date(raw) == date(2026, 11, 5)


def test_find_documents_only_valid_numbers():
    cnpj = make_cnpj()
    text = f"Favorecido {cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]} CPF 529.982.247-25 e 111.111.111-11"
    found = find_documents(text)
    assert found["cnpjs"] == [cnpj]
    assert found["cpfs"] == ["52998224725"]
    assert not is_valid_cpf("11111111111")


def test_csv_brazilian_bank_layout():
    content = (
        "Data;Histórico;Débito;Crédito;Favorecido\n"
        "05/11/2026;PIX ENVIADO;2.500,00;;ACME LTDA\n"
        "06/11/2026;TED RECEBIDA;;1.200,50;Cliente\n"
        "06/11/2026;SALDO DO DIA;;;\n"
    ).encode("cp1252")
    result = csv_parser.parse(content, "bank")
    assert [(t.amount, t.counterparty_name) for t in result.transactions] == [
        (Decimal("-2500.00"), "ACME LTDA"), (Decimal("1200.50"), "Cliente"),
    ]
    assert result.document_type == "bank_statement"


def test_csv_value_with_dc_column():
    content = b"data,descricao,valor,tipo\n2026-11-05,Tarifa,12.90,D\n"
    [tx] = csv_parser.parse(content).transactions
    assert tx.amount == Decimal("-12.90")


def test_ofx_sgml_statement():
    result = ofx_parser.parse(OFX_SGML)
    assert [(t.transaction_date, t.amount, t.external_id) for t in result.transactions] == [
        (date(2026, 11, 5), Decimal("-2500.00"), "A1"),
        (date(2026, 11, 10), Decimal("1200.50"), "A2"),
    ]
    assert result.account_info["account_number"] == "12345-6"
    assert result.account_info["bank_code"] == "341"
    assert result.fields["ledger_balance"] == "8700.50"
    assert result.transactions[1].counterparty_name == "CLIENTE BETA"


def test_ofx_without_transactions_fails():
    with pytest.raises(ExtractionError):
        ofx_parser.parse(b"OFXHEADER:100\n<OFX></OFX>")


def test_nfe_with_reform_taxes():
    issuer, recipient = make_cnpj(), make_cnpj()
    result = fiscal_xml_parser.parse(nfe_xml(issuer, recipient))
    [nfe] = result.fiscal_documents
    assert result.document_type == "nfe"
    assert len(nfe.access_key) == 44
    assert nfe.issuer_document == issuer and nfe.recipient_document == recipient
    assert nfe.total_amount == Decimal("2500.00")
    assert nfe.taxes["cbs"] == Decimal("22.50") and nfe.taxes["ibs"] == Decimal("17.50")
    assert nfe.taxes["icms"] == Decimal("300.00")
    assert nfe.installments[0].due_date == date(2026, 12, 3)
    assert not result.needs_review


def test_nfse_abrasf():
    issuer, recipient = make_cnpj(), make_cnpj()
    result = fiscal_xml_parser.parse(NFSE_ABRASF.format(issuer=issuer, recipient=recipient).encode())
    [nfse] = result.fiscal_documents
    assert nfse.model == "nfse" and nfse.number == "77"
    assert nfse.total_amount == Decimal("1000.00")
    assert nfse.taxes == {"iss": Decimal("50.00")}
    assert nfse.recipient_document == recipient


def test_unknown_xml_is_rejected():
    with pytest.raises(ExtractionError, match="não reconhecido"):
        fiscal_xml_parser.parse(b"<root><x>1</x></root>")


def test_xlsx_with_title_rows():
    content = xlsx_bytes([
        ["Data", "Descrição", "Valor"],
        [date(2026, 11, 5), "Pagamento fornecedor", -150.5],
        ["06/11/2026", "Recebimento", "1.000,00"],
    ])
    result = spreadsheet_parser.parse(content, ".xlsx", "accounting")
    assert [t.amount for t in result.transactions] == [Decimal("-150.50"), Decimal("1000.00")]
    assert result.transactions[0].row_number == 4
    assert result.document_type == "accounting_ledger"


def test_boleto_decoding():
    # Banco 341, fator 1500 (ciclo novo: 2026-07-07) e valor R$ 1.234,56.
    line = "34191790010104351004791020150008" + "1" + "1500" + "0000123456"
    data = boleto.decode(line, reference=date(2026, 7, 1))
    assert data["bank_code"] == "341"
    assert data["amount"] == "1234.56"
    assert data["due_date"] == "2026-07-07"


def test_pdf_statement_text_needs_review():
    content = pdf_bytes([
        "EXTRATO DE CONTA CORRENTE - NOVEMBRO 2026",
        "05/11/2026 PIX ENVIADO ACME LTDA -2.500,00",
        "06/11/2026 TED RECEBIDA CLIENTE 1.200,50",
        "30/11/2026 SALDO FINAL 8.700,50",
    ])
    result = pdf_parser.parse_text(pdf_parser.extract_text(content), "bank")
    assert result.document_type == "bank_statement"
    assert result.needs_review
    assert [t.amount for t in result.transactions] == [Decimal("-2500.00"), Decimal("1200.50")]


def test_pdf_boleto_text():
    line = "34191.79001 01043.510047 91020.150008 1 15000000123456"
    text = f"Recibo do pagador\nVencimento 07/07/2026\nValor do documento R$ 1.234,56\n{line}\n"
    result = pdf_parser.parse_text(text + "x" * 50)
    assert result.document_type == "boleto"
    assert result.fields["amount"] == "1234.56"
    assert result.fields["due_date"] == "2026-07-07"
    assert not result.needs_review


def test_ai_interpretation_is_validated_and_always_reviewed():
    result = interpret({
        "document_type": "payment_receipt", "legible": True, "confidence": 92,
        "issuer_name": "Banco", "issuer_document": "11111111111111",
        "recipient_name": None, "recipient_document": "529.982.247-25",
        "total_amount": "350.00", "issue_date": None, "due_date": None,
        "payment_date": "2026-11-05", "digitable_line": None, "access_key": None,
        "document_number": None, "transactions": [], "missing_fields": [],
    })
    assert result.needs_review
    assert result.fields["amount"] == "350.00"
    assert result.fields["recipient_document"] == "52998224725"
    assert "issuer_document" not in result.fields
    assert any("dígito verificador" in issue for issue in result.issues)
