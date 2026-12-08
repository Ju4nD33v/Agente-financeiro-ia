"""Exportacao dos relatorios para PDF (fpdf2) e Excel (openpyxl)."""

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
    from fpdf import FPDF, FontFace

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.set_title(_latin1(report.title))
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(width, 8, _latin1(report.title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(width, 6, _latin1(f"{report.company_name}  -  CNPJ {report.company_cnpj}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(width, 6, _latin1(
        f"Período: {report.period_start:%d/%m/%Y} a {report.period_end:%d/%m/%Y}  -  "
        f"gerado em {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC"
    ), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    if report.summary:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(width, 7, "Resumo", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for label, value in report.summary:
            pdf.cell(90, 6, _latin1(label))
            pdf.cell(width - 90, 6, _latin1(_summary_value(label, value)), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    for table in report.tables:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(width, 7, _latin1(table.title), new_x="LMARGIN", new_y="NEXT")
        if not table.rows:
            pdf.set_font("Helvetica", "I", 9)
            pdf.cell(width, 6, "Nenhum registro no período.", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
            continue
        pdf.set_font("Helvetica", "", 8)
        with pdf.table(
            width=width, text_align="LEFT", line_height=5, first_row_as_headings=True,
            headings_style=FontFace(emphasis="BOLD", fill_color=(230, 230, 230)),
        ) as grid:
            header = grid.row()
            for column in table.columns:
                header.cell(_latin1(column))
            for row in table.rows:
                line = grid.row()
                for index, value in enumerate(row):
                    line.cell(_latin1(_text(value, index in table.money_columns))[:300])
        pdf.ln(3)

    for note in report.notes:
        pdf.set_font("Helvetica", "I", 8)
        pdf.multi_cell(width, 5, _latin1(note), new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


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
