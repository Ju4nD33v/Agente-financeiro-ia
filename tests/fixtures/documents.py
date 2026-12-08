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
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    for line in lines:
        pdf.cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buffer, format="PNG")
    return buffer.getvalue()


__all__ = ["OFX_SGML", "NFSE_ABRASF", "make_cnpj", "nfe_xml", "pdf_bytes", "png_bytes", "xlsx_bytes"]
