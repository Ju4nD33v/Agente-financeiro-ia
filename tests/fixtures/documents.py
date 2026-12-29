"""Arquivos de exemplo (gerados em memoria) para os testes de documentos."""

import io

from tests.integration.helpers import make_cnpj


OFX_SGML = b"""OFXHEADER:100
DATA:OFXSGML
VERSION:102
ENCODING:USASCII

<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20261130</SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS><STMTRS>
<CURDEF>BRL
<BANKACCTFROM><BANKID>0341<BRANCHID>0001<ACCTID>12345-6<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST>
<DTSTART>20261101<DTEND>20261130
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261105120000[-3:BRT]<TRNAMT>-2500.00<FITID>A1<MEMO>PIX ENVIADO ACME LTDA</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261110<TRNAMT>1200.50<FITID>A2<NAME>CLIENTE BETA<MEMO>TED RECEBIDA</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>8700.50<DTASOF>20261130</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""


def nfe_xml(issuer: str, recipient: str, total="2500.00", key=None, with_cbs=True) -> bytes:
    key = key or ("3526" + "11" + issuer + "55" + "001" + "000000123" + "1" + "12345678" + "9")[:44].ljust(44, "0")
    reform = (
        "<IBSCBSTot><vBCIBSCBS>2500.00</vBCIBSCBS><gIBS><vIBS>17.50</vIBS></gIBS>"
        "<gCBS><vCBS>22.50</vCBS></gCBS></IBSCBSTot>" if with_cbs else ""
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
 <NFe><infNFe Id="NFe{key}" versao="4.00">
  <ide><mod>55</mod><serie>1</serie><nNF>123</nNF><dhEmi>2026-11-03T10:00:00-03:00</dhEmi></ide>
  <emit><CNPJ>{issuer}</CNPJ><xNome>ACME LTDA</xNome></emit>
  <dest><CNPJ>{recipient}</CNPJ><xNome>CLIENTE SA</xNome></dest>
  <det nItem="1"><prod><xProd>Servico de manutencao</xProd></prod></det>
  <total><ICMSTot><vICMS>300.00</vICMS><vPIS>16.25</vPIS><vCOFINS>75.00</vCOFINS><vNF>{total}</vNF></ICMSTot>{reform}</total>
  <cobr><dup><nDup>001</nDup><dVenc>2026-12-03</dVenc><vDup>{total}</vDup></dup></cobr>
 </infNFe></NFe>
 <protNFe><infProt><chNFe>{key}</chNFe><cStat>100</cStat></infProt></protNFe>
</nfeProc>""".encode()


NFSE_ABRASF = """<?xml version="1.0"?>
<CompNfse xmlns="http://www.abrasf.org.br/nfse.xsd"><Nfse><InfNfse>
 <Numero>77</Numero><CodigoVerificacao>ABC123</CodigoVerificacao>
 <DataEmissao>2026-11-08T09:00:00</DataEmissao>
 <Servico><Valores><ValorServicos>1000.00</ValorServicos><ValorIss>50.00</ValorIss></Valores>
 <Discriminacao>Consultoria contabil</Discriminacao></Servico>
 <PrestadorServico><IdentificacaoPrestador><CpfCnpj><Cnpj>{issuer}</Cnpj></CpfCnpj></IdentificacaoPrestador>
 <RazaoSocial>CONSULTORIA XYZ</RazaoSocial></PrestadorServico>
 <TomadorServico><IdentificacaoTomador><CpfCnpj><Cnpj>{recipient}</Cnpj></CpfCnpj></IdentificacaoTomador>
 <RazaoSocial>EMPRESA TOMADORA</RazaoSocial></TomadorServico>
</InfNfse></Nfse></CompNfse>"""


def xlsx_bytes(rows: list[list]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Extrato Banco Exemplo"])
    sheet.append([])
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def pdf_bytes(lines: list[str]) -> bytes:
    # Fixture textual independente do layout dos relatórios.
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data("\n".join(
        f"BT /F1 10 Tf 1 0 0 1 40 {800-i*18} Tm <{line.encode('cp1252', 'replace').hex()}> Tj ET"
        for i, line in enumerate(lines)).encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def png_bytes() -> bytes:
    import struct
    import zlib

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 20, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\xff" * 40 * 3) * 20))
            + chunk(b"IEND", b""))


__all__ = ["OFX_SGML", "NFSE_ABRASF", "make_cnpj", "nfe_xml", "pdf_bytes", "png_bytes", "xlsx_bytes"]
