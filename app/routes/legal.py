"""Documentos públicos para leitura antes de criar uma conta."""
from fastapi import APIRouter, Response

from app.services.legal import legal_document

router = APIRouter(prefix="/legal", tags=["Termos e privacidade"])


@router.get("/terms")
def get_terms(response: Response):
    """Versão atual dos termos e do aviso, sem autenticação."""
    response.headers["Cache-Control"] = "no-store"
    return legal_document()
