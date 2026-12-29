from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from app.services.reports.builders import Report, Table
from app.services.reports.export import to_pdf


def test_pdf_all_rows_pagination_portuguese_and_safe_text():
    # Cada linha inclui um identificador único para verificar que não há perda
    # nem duplicação entre páginas.
    rows = [[f"Ref-{i:04d}", "Conciliação Café (cliente) <não é operador> \\ 100%",
             Decimal("1234.56")] for i in range(150)]
    report = Report("audit", "Relatório de pagamentos", "Empresa São João", "11222333000181",
                    date(2026, 11, 1), date(2026, 11, 30),
                    summary=[("Total", Decimal("185184.00"))],
                    tables=[Table("Itens", ["ID", "Descrição", "Valor"], rows, [2])],
                    notes=["Observação: confira os documentos originais."])
    data = to_pdf(report)
    assert data.startswith(b"%PDF")
    reader = PdfReader(BytesIO(data))
    assert len(reader.pages) > 2
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert "Relatório de pagamentos" in text and "Empresa São João" in text
    assert "R$ 1.234,56" in text and "Observação:" in text
    for i in range(150):
        assert text.count(f"Ref-{i:04d}") == 1
    assert all("Concilia IA" in p.extract_text() for p in reader.pages)
