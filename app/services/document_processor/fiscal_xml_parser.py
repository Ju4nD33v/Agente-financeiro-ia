"""
Documentos fiscais eletronicos em XML.

- NF-e / NFC-e (modelos 55/65): nfeProc/NFe/infNFe.
- NFS-e padrao nacional (NFSe/infNFSe) e leiaute ABRASF (CompNfse/Nfse).

Os namespaces sao ignorados (busca pelo nome local da tag), pois cada
prefeitura e versao de leiaute usa namespaces diferentes. O XML e lido
com defusedxml (sem entidades externas).

Campos da Reforma Tributaria (IBS e CBS) sao lidos quando presentes
(grupo IBSCBSTot / gIBS / gCBS do leiaute RTC).
"""

from decimal import Decimal

import defusedxml.ElementTree as ET

from app.services.document_processor.common import (
    ExtractionError,
    ExtractionResult,
    FiscalInstallment,
    ParsedFiscalDocument,
    clean_text,
    normalize_document_number,
    parse_amount,
    parse_date,
)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find(element, *path):
    """Primeiro descendente que segue o caminho de nomes locais."""

    current = [element]
    for name in path:
        found = []
        for node in current:
            for child in node.iter():
                if child is not node and _local(child.tag) == name:
                    found.append(child)
                    break
        if not found:
            return None
        current = found
    return current[0]


def _first(*elements):
    """Primeiro elemento nao nulo (Element vazio e 'falso' no Python)."""
    for element in elements:
        if element is not None:
            return element
    return None


def _text(element, *path) -> str | None:
    node = _find(element, *path) if path else element
    if node is None or node.text is None:
        return None
    value = node.text.strip()
    return value or None


def _amount(element, *path) -> Decimal | None:
    raw = _text(element, *path)
    if raw is None:
        return None
    try:
        return parse_amount(raw)
    except ValueError:
        return None


def _date(element, *path):
    raw = _text(element, *path)
    if raw is None:
        return None
    try:
        return parse_date(raw)
    except ValueError:
        return None


def _party_document(element) -> str | None:
    if element is None:
        return None
    for tag in ("CNPJ", "Cnpj", "CPF", "Cpf"):
        value = _text(element, tag)
        if value:
            return normalize_document_number(value) or value
    return None


def _taxes(total) -> dict[str, Decimal]:
    taxes = {}
    if total is None:
        return taxes
    for key, tag in (
        ("icms", "vICMS"), ("icms_st", "vST"), ("ipi", "vIPI"),
        ("pis", "vPIS"), ("cofins", "vCOFINS"), ("iss", "vISS"),
    ):
        value = _amount(total, tag)
        if value:
            taxes[key] = value
    return taxes


def _reform_taxes(root) -> dict[str, Decimal]:
    """IBS e CBS (leiaute da Reforma Tributaria), se existirem."""

    taxes = {}
    group = _find(root, "IBSCBSTot")
    scope = group if group is not None else root

    for key, tags in (("cbs", ("vCBS",)), ("ibs", ("vIBS", "vIBSTot"))):
        for tag in tags:
            value = _amount(scope, tag)
            if value:
                taxes[key] = value
                break

    base = _amount(scope, "vBCIBSCBS")
    if base:
        taxes["ibs_cbs_base"] = base
    return taxes


def _parse_nfe(root) -> ParsedFiscalDocument:
    inf = _find(root, "infNFe")
    if inf is None:
        raise ExtractionError("XML de NF-e sem o grupo infNFe.")

    access_key = (inf.get("Id") or "").removeprefix("NFe") or None
    if access_key is None:
        access_key = _text(root, "chNFe")

    ide = _find(inf, "ide")
    model = _text(ide, "mod") if ide is not None else None

    emit = _find(inf, "emit")
    dest = _find(inf, "dest")
    total = _find(inf, "ICMSTot")

    amount = _amount(total, "vNF") if total is not None else None
    if amount is None:
        raise ExtractionError("NF-e sem valor total (vNF).")

    installments = []
    cobr = _find(inf, "cobr")
    if cobr is not None:
        for dup in cobr.iter():
            if _local(dup.tag) != "dup":
                continue
            value = _amount(dup, "vDup")
            if value is None:
                continue
            installments.append(
                FiscalInstallment(
                    number=_text(dup, "nDup"),
                    due_date=_date(dup, "dVenc"),
                    amount=value,
                )
            )

    items = []
    for det in inf.iter():
        if _local(det.tag) == "det":
            name = _text(det, "xProd")
            if name:
                items.append(name)
        if len(items) >= 3:
            break

    taxes = _taxes(total)
    taxes.update(_reform_taxes(inf))

    cancelled = _text(root, "cStat") in {"101", "135", "151", "155"} and "canc" in (
        (_text(root, "xMotivo") or "").lower() + (_text(root, "xEvento") or "").lower()
    )

    parsed = ParsedFiscalDocument(
        model="nfce" if model == "65" else "nfe",
        access_key=access_key if access_key and len(access_key) == 44 else access_key,
        number=_text(ide, "nNF") if ide is not None else None,
        series=_text(ide, "serie") if ide is not None else None,
        issue_date=(_date(ide, "dhEmi") or _date(ide, "dEmi")) if ide is not None else None,
        issuer_document=_party_document(emit),
        issuer_name=clean_text(_text(emit, "xNome"), 200) if emit is not None else None,
        recipient_document=_party_document(dest),
        recipient_name=clean_text(_text(dest, "xNome"), 200) if dest is not None else None,
        total_amount=amount,
        taxes=taxes,
        installments=installments,
        description=clean_text("; ".join(items), 500) or None,
    )
    parsed.cancelled = cancelled  # type: ignore[attr-defined]
    return parsed


def _parse_nfse_national(root) -> ParsedFiscalDocument:
    inf = _find(root, "infNFSe")
    emit = _find(inf, "emit")
    dps = _find(inf, "infDPS")
    toma = _find(dps, "toma") if dps is not None else None

    amount = _amount(inf, "vLiq")
    if amount is None and dps is not None:
        amount = _amount(dps, "vServ")
    if amount is None:
        raise ExtractionError("NFS-e sem valor do serviço.")

    taxes = {}
    for key, tag in (("iss", "vISSQN"), ("pis", "vPis"), ("cofins", "vCofins"), ("irrf", "vRetIRRF")):
        value = _amount(inf, tag)
        if value:
            taxes[key] = value
    taxes.update(_reform_taxes(inf))

    return ParsedFiscalDocument(
        model="nfse",
        access_key=(inf.get("Id") or "").removeprefix("NFS") or None,
        number=_text(inf, "nNFSe"),
        series=_text(dps, "serie") if dps is not None else None,
        issue_date=_date(inf, "dhProc") or (_date(dps, "dhEmi") if dps is not None else None),
        issuer_document=_party_document(emit),
        issuer_name=clean_text(_text(emit, "xNome"), 200) if emit is not None else None,
        recipient_document=_party_document(toma),
        recipient_name=clean_text(_text(toma, "xNome"), 200) if toma is not None else None,
        total_amount=amount,
        taxes=taxes,
        description=clean_text(_text(dps, "xDescServ"), 500) if dps is not None else None,
    )


def _parse_nfse_abrasf(root) -> ParsedFiscalDocument:
    inf = _find(root, "InfNfse")
    if inf is None:
        raise ExtractionError("XML de NFS-e sem o grupo InfNfse.")

    provider = _first(_find(inf, "PrestadorServico"), _find(inf, "IdentificacaoPrestador"))
    taker = _first(_find(inf, "TomadorServico"), _find(inf, "Tomador"))

    amount = _amount(inf, "ValorLiquidoNfse")
    if amount is None:
        amount = _amount(inf, "ValorServicos")
    if amount is None:
        raise ExtractionError("NFS-e sem valor do serviço.")

    taxes = {}
    for key, tag in (("iss", "ValorIss"), ("pis", "ValorPis"), ("cofins", "ValorCofins"), ("irrf", "ValorIr"), ("csll", "ValorCsll"), ("inss", "ValorInss")):
        value = _amount(inf, tag)
        if value:
            taxes[key] = value

    provider_name = None
    if provider is not None:
        provider_name = _text(provider, "RazaoSocial")

    return ParsedFiscalDocument(
        model="nfse",
        access_key=_text(inf, "CodigoVerificacao"),
        number=_text(inf, "Numero"),
        series=None,
        issue_date=_date(inf, "DataEmissao"),
        issuer_document=_party_document(_first(_find(inf, "IdentificacaoPrestador"), provider)),
        issuer_name=clean_text(provider_name, 200) if provider_name else None,
        recipient_document=_party_document(_find(taker, "CpfCnpj")) if taker is not None else None,
        recipient_name=clean_text(_text(taker, "RazaoSocial"), 200) if taker is not None else None,
        total_amount=amount,
        taxes=taxes,
        description=clean_text(_text(inf, "Discriminacao"), 500) or None,
    )


def detect_model(root) -> str | None:
    tags = {_local(node.tag) for node in root.iter()}
    if "infNFe" in tags:
        return "nfe"
    if "infNFSe" in tags:
        return "nfse_national"
    if "InfNfse" in tags:
        return "nfse_abrasf"
    return None


def parse(content: bytes) -> ExtractionResult:
    try:
        root = ET.fromstring(content)
    except Exception:
        raise ExtractionError("Arquivo XML malformado.")

    model = detect_model(root)

    if model == "nfe":
        fiscal = _parse_nfe(root)
        parser, doc_type = "nfe_v1", "nfe"
    elif model == "nfse_national":
        fiscal = _parse_nfse_national(root)
        parser, doc_type = "nfse_v1", "nfse"
    elif model == "nfse_abrasf":
        fiscal = _parse_nfse_abrasf(root)
        parser, doc_type = "nfse_abrasf_v1", "nfse"
    else:
        raise ExtractionError(
            "XML não reconhecido. São aceitos NF-e, NFC-e e NFS-e (padrão nacional ou ABRASF)."
        )

    issues = []
    if not fiscal.issuer_document:
        issues.append("CNPJ/CPF do emitente não identificado.")
    if not fiscal.issue_date:
        issues.append("Data de emissão não identificada.")
    if getattr(fiscal, "cancelled", False):
        issues.append("Documento consta como cancelado.")

    return ExtractionResult(
        parser=parser,
        document_type=doc_type,
        fiscal_documents=[fiscal],
        issues=issues,
        needs_review=bool(issues),
        fields={"model": fiscal.model, "access_key": fiscal.access_key},
    )
