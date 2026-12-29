"""PDF textual A4 com pypdf, sem decodificadores de imagem.

Usa fontes PDF standard (WinAnsi), streams de texto com escape hexadecimal,
tabelas com quebra de linha, cabeçalhos repetidos e paginação.
"""
from io import BytesIO
import textwrap

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

MARGIN = 28.35


def _hex(text: str) -> str:
    # Dados do cliente nunca são interpolados como operadores PDF.
    text = "".join(c if c >= " " and c != "\x7f" else " " for c in text)
    return text.encode("cp1252", "replace").hex()


def wrap(text: str, width: float, size: float) -> list[str]:
    # 1 em é uma largura conservadora para os glifos WinAnsi em Helvetica:
    # evita que nomes extensos, valores ou texto não confiável ultrapassem colunas.
    chars = max(1, int(width / size))
    return [line for paragraph in str(text).splitlines() or [""]
            for line in textwrap.wrap(paragraph, width=chars, replace_whitespace=True,
                                      break_long_words=True, break_on_hyphens=False) or [""]]


class PdfLayout:
    def __init__(self, title: str, *, landscape: bool = True):
        self.writer = PdfWriter()
        self.writer.add_metadata({"/Title": title})
        self.width, self.height = (841.89, 595.28) if landscape else (595.28, 841.89)
        self.body = self.width - 2 * MARGIN
        self.pages: list[list[str]] = []
        self.fonts = DictionaryObject()
        for alias, font in (("F1", "Helvetica"), ("F2", "Helvetica-Bold"), ("F3", "Helvetica-Oblique")):
            self.fonts[NameObject("/" + alias)] = self.writer._add_object(DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/" + font),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            }))
        self.new_page()

    def new_page(self):
        self.pages.append([])
        self.y = self.height - MARGIN

    @property
    def commands(self):
        return self.pages[-1]

    def text(self, x: float, y: float, value: str, size: float = 10, font: str = "F1"):
        self.commands.append(f"BT /{font} {size:g} Tf 0 g 1 0 0 1 {x:.2f} {y:.2f} Tm <{_hex(value)}> Tj ET")

    def line(self, value: str, size: float = 10, font: str = "F1", *, leading: float = 15):
        for part in wrap(value, self.body, size):
            self.ensure(leading)
            self.text(MARGIN, self.y - size, part, size, font)
            self.y -= leading

    def ensure(self, amount: float):
        if self.y - amount < MARGIN + 10:
            self.new_page()

    def space(self, amount: float = 8):
        self.y -= amount

    def table(self, title: str, columns: list[str], rows: list[list[str]]):
        if not columns:
            return
        colwidth = self.body / len(columns)
        size, leading, pad = 8, 11, 4

        def row_lines(values):
            return [wrap(value, colwidth - 2 * pad, size) for value in values]

        def draw(lines, *, header=False):
            rowheight = max(map(len, lines), default=1) * leading + 2 * pad
            bottom = self.y - rowheight
            if header:
                self.commands.append(f"q 0.90 g {MARGIN:.2f} {bottom:.2f} {self.body:.2f} {rowheight:.2f} re f Q")
            for i, parts in enumerate(lines):
                x = MARGIN + i * colwidth
                self.commands.append(f"q 0.77 G 0.45 w {x:.2f} {bottom:.2f} {colwidth:.2f} {rowheight:.2f} re S Q")
                for j, value in enumerate(parts):
                    self.text(x + pad, self.y - pad - size - j * leading, value, size, "F2" if header else "F1")
            self.y = bottom

        # Título e cabeçalho inseparáveis; cabeçalho repetido em cada página.
        header = row_lines(columns)
        header_height = max(map(len, header)) * leading + 2 * pad
        self.ensure(36 + header_height)
        self.line(title, 11, "F2", leading=17)
        if not rows:
            self.line("Nenhum registro no período.", 9, "F3", leading=14)
            self.space()
            return
        draw(header, header=True)
        for values in rows:
            lines = row_lines(values)
            remaining = max(map(len, lines), default=1)
            offset = 0
            while remaining:
                available = int((self.y - MARGIN - 10 - 2 * pad) / leading)
                if available < 1 or (offset == 0 and available < remaining and
                                     remaining * leading + 2 * pad <= self.height - 2 * MARGIN - header_height - 55):
                    self.new_page()
                    self.line(title + " (continuação)", 11, "F2", leading=17)
                    draw(header, header=True)
                    available = int((self.y - MARGIN - 10 - 2 * pad) / leading)
                count = min(remaining, available)
                draw([parts[offset:offset + count] or [""] for parts in lines])
                offset += count
                remaining -= count
        self.space()

    def finish(self) -> bytes:
        total = len(self.pages)
        for number, commands in enumerate(self.pages, 1):
            page = self.writer.add_blank_page(width=self.width, height=self.height)
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): self.fonts})
            footer = _hex(f"Concilia IA  |  Página {number} de {total}")
            commands = [*commands, f"BT /F1 8 Tf 0.35 g 1 0 0 1 {MARGIN:.2f} 18 Tm <{footer}> Tj ET"]
            stream = DecodedStreamObject()
            stream.set_data(("\n".join(commands) + "\n").encode("ascii"))
            page[NameObject("/Contents")] = self.writer._add_object(stream)
        buffer = BytesIO()
        self.writer.write(buffer)
        return buffer.getvalue()
