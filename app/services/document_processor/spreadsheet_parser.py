"""Planilhas Excel: XLSX (openpyxl) e XLS legado (xlrd)."""

import io
import zipfile

from app.services.document_processor.common import ExtractionError, ExtractionResult
from app.services.document_processor.tabular import find_header_and_parse


MAX_ROWS = 50_000
MAX_COLUMNS = 60
# Protecao contra "zip bomb": tamanho descompactado maximo.
MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


def _xlsx_rows(content: bytes) -> list[list]:
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile:
        raise ExtractionError("Planilha XLSX inválida ou corrompida.")

    if total > MAX_UNCOMPRESSED_BYTES:
        raise ExtractionError("Planilha excede o tamanho máximo permitido.")

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ExtractionError("Planilha XLSX inválida ou corrompida.")

    try:
        # Usa a primeira aba que tenha um cabecalho reconhecivel.
        sheets = []
        for sheet in workbook.worksheets:
            rows = []
            for index, row in enumerate(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS)):
                if index >= MAX_ROWS:
                    raise ExtractionError(f"Planilha excede {MAX_ROWS} linhas.")
                rows.append(list(row))
            sheets.append(rows)
        return sheets
    finally:
        workbook.close()


def _xls_rows(content: bytes) -> list[list]:
    try:
        import xlrd
    except ImportError:  # pragma: no cover - dependencia instalada
        raise ExtractionError("Leitura de XLS indisponível. Converta para XLSX.")

    try:
        book = xlrd.open_workbook(file_contents=content, on_demand=True)
    except Exception:
        raise ExtractionError("Planilha XLS inválida ou corrompida.")

    sheets = []
    for sheet in book.sheets():
        if sheet.nrows > MAX_ROWS:
            raise ExtractionError(f"Planilha excede {MAX_ROWS} linhas.")
        rows = []
        for r in range(sheet.nrows):
            row = []
            for c in range(min(sheet.ncols, MAX_COLUMNS)):
                cell = sheet.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            rows.append(row)
        sheets.append(rows)
    return sheets


def parse(content: bytes, extension: str, source: str | None = None) -> ExtractionResult:
    sheets = _xls_rows(content) if extension == ".xls" else _xlsx_rows(content)

    last_error: ExtractionError | None = None
    for rows in sheets:
        try:
            transactions = find_header_and_parse(rows)
        except ExtractionError as error:
            last_error = error
            continue

        return ExtractionResult(
            parser="xls_v1" if extension == ".xls" else "xlsx_v1",
            document_type="bank_statement" if source == "bank" else "accounting_ledger",
            transactions=transactions,
        )

    raise last_error or ExtractionError("Planilha sem dados.")
