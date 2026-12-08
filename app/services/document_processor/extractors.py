"""Escolhe o extrator pelo formato do arquivo."""

from app.config import Settings
from app.services.ai.openai_client import AIServiceError
from app.services.document_processor import (
    csv_parser,
    integration_json,
    fiscal_xml_parser,
    ofx_parser,
    pdf_parser,
    spreadsheet_parser,
)
from app.services.document_processor.common import ExtractionError, ExtractionResult
from app.services.document_processor.image_checks import check_image


SCANNED_MESSAGE = (
    "Documento digitalizado: a extração automática por IA está desativada "
    "(AI_DOCUMENT_EXTRACTION_ENABLED). Informe os dados manualmente na confirmação."
)


def _manual_review(parser: str, message: str) -> ExtractionResult:
    return ExtractionResult(
        parser=parser, document_type="unknown", needs_review=True, issues=[message],
    )


def extract(
    *,
    content: bytes,
    extension: str,
    mime_type: str,
    filename: str,
    source: str | None,
    settings: Settings,
    ai_client=None,
):
    """
    Devolve (ExtractionResult, ai_response | None).
    `ai_response` existe quando um modelo foi consultado (para registro de uso).
    """

    extension = extension.lower()

    if extension == ".csv":
        return csv_parser.parse(content, source), None

    if extension == ".json":
        return integration_json.parse(content, source), None

    if extension in (".xlsx", ".xls"):
        return spreadsheet_parser.parse(content, extension, source), None

    if extension == ".ofx":
        return ofx_parser.parse(content), None

    if extension == ".xml":
        return fiscal_xml_parser.parse(content), None

    if extension == ".pdf":
        text = pdf_parser.extract_text(content)
        if pdf_parser.has_text(text):
            result = pdf_parser.parse_text(text, source)
            # Texto sem estrutura reconhecida: tenta a IA, se disponivel.
            if result.document_type != "unknown" or not settings.ai_document_extraction_enabled:
                return result, None
        return _with_ai(content, "application/pdf", filename, source, settings, ai_client)

    if extension in (".jpg", ".jpeg", ".png"):
        check_image(content)
        return _with_ai(content, mime_type, filename, source, settings, ai_client)

    raise ExtractionError("Formato sem extrator disponível.")


def _with_ai(content, mime_type, filename, source, settings: Settings, ai_client):
    if not settings.ai_document_extraction_enabled:
        return _manual_review("manual_v1", SCANNED_MESSAGE), None

    from app.services.document_processor.ai_extraction import extract_with_ai

    try:
        return extract_with_ai(
            content=content,
            mime_type=mime_type,
            filename=filename,
            source=source,
            api_key=settings.openai_api_key.get_secret_value(),
            model=settings.openai_model,
            timeout=settings.ai_request_timeout_seconds,
            client=ai_client,
        )
    except AIServiceError as error:
        result = _manual_review(
            "manual_v1",
            "A extração por IA não está disponível no momento. "
            "Informe os dados manualmente ou tente reprocessar mais tarde.",
        )
        result.fields["ai_error"] = str(error)[:200]
        return result, error
