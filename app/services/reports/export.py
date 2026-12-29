"""Exportacao dos relatorios para PDF (pypdf) e Excel (openpyxl)."""

import io
from datetime import date, datetime, timezone
from decimal import Decimal

from app.services.reports.builders import Report


def _brl(value: Decimal) -> str:
    text = f"{abs(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if value < 0 else "") + "R$ " + text


def _text(value, is_money=False) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return _brl(value) if is_money else f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return str(value)


def _latin1(text: str) -> str:
    """As fontes padrao do PDF usam Latin-1."""
    replacements = {"—": "-", "–": "-", "•": "-", "…": "...", "“": '"', "”": '"', "’": "'", "‘": "'"}
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _summary_value(label: str, value) -> str:
    money_like = isinstance(value, Decimal) and "(%)" not in label
    return _text(value, is_money=money_like)


def to_pdf(report: Report) -> bytes:
    from app.services.reports.pdf_layout import PdfLayout

    pdf = PdfLayout(_latin1(report.title))
    pdf.line(_latin1(report.title), 15, "F2", leading=24)
    pdf.line(_latin1(f"{report.company_name}  -  CNPJ {report.company_cnpj}"))
    pdf.line(_latin1(
        f"Período: {report.period_start:%d/%m/%Y} a {report.period_end:%d/%m/%Y}  -  "
        f"gerado em {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC"
    ))
    pdf.space()
    if report.summary:
        pdf.table("Resumo", ["Indicador", "Valor"],
                  [[_latin1(label), _latin1(_summary_value(label, value))] for label, value in report.summary])
    for table in report.tables:
        pdf.table(_latin1(table.title), [_latin1(c) for c in table.columns],
                  [[_latin1(_text(value, i in table.money_columns))[:300]
                    for i, value in enumerate(row)] for row in table.rows])
    for note in report.notes:
        pdf.line(_latin1(note), 8, "F3", leading=12)
    return pdf.finish()


def to_xlsx(report: Report) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Resumo"
    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="DDDDDD")
    money_format = '"R$" #,##0.00;[Red]-"R$" #,##0.00'

    sheet.append([report.title])
    sheet["A1"].font = Font(bold=True, size=14)
    sheet.append([report.company_name, f"CNPJ {report.company_cnpj}"])
    sheet.append(["Período", report.period_start, report.period_end])
    sheet.append([])
    for label, value in report.summary:
        sheet.append([label, _cell(value)])
        if isinstance(value, Decimal) and "(%)" not in label:
            sheet.cell(row=sheet.max_row, column=2).number_format = money_format
    for note in report.notes:
        sheet.append([])
        sheet.append([note])
    sheet.column_dimensions["A"].width = 38
    sheet.column_dimensions["B"].width = 22

    used = set()
    for table in report.tables:
        name = _sheet_name(table.title, used)
        ws = workbook.create_sheet(name)
        ws.append(table.columns)
        for cell in ws[1]:
            cell.font = bold
            cell.fill = header_fill
        for row in table.rows:
            ws.append([_cell(value) for value in row])
        for index in table.money_columns:
            for row_cells in ws.iter_rows(min_row=2, min_col=index + 1, max_col=index + 1):
                row_cells[0].number_format = money_format
        for index, column in enumerate(table.columns, start=1):
            values = [len(str(column))] + [len(_text(r[index - 1])) for r in table.rows[:200]]
            ws.column_dimensions[get_column_letter(index)].width = min(max(values) + 2, 60)
        ws.freeze_panes = "A2"

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell(value):
    # Evita formulas: texto que comeca com = + - @ vira texto literal.
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _sheet_name(title: str, used: set) -> str:
    base = "".join(c for c in title if c not in "[]:*?/\\")[:28] or "Dados"
    name, counter = base, 2
    while name in used:
        name = f"{base[:25]} {counter}"
        counter += 1
    used.add(name)
    return name
