import csv
import io
from pathlib import Path
import defusedxml.ElementTree as ET
from fastapi import HTTPException

from app.config import get_settings

MAX_FILE_SIZE_BYTES = get_settings().max_upload_bytes

ALLOWED_EXTENSIONS = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".xml": "application/xml",
    ".ofx": "application/x-ofx",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
}


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Codificação de texto inválida.")


def validate_and_identify_file(filename: str, content: bytes) -> tuple[str, str]:
    if not filename:
        raise HTTPException(status_code=400, detail="Nome do arquivo ausente.")

    if not content:
        raise HTTPException(status_code=400, detail="O arquivo enviado está vazio.")

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Formato não suportado. Envie PDF, JPG, PNG, XML, OFX, CSV, XLS ou XLSX.",
        )

    if ext == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="Arquivo PDF inválido ou corrompido.")

    elif ext in {".jpg", ".jpeg"}:
        if not content.startswith(b"\xff\xd8\xff"):
            raise HTTPException(status_code=400, detail="Arquivo JPG inválido ou corrompido.")

    elif ext == ".png":
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="Arquivo PNG inválido ou corrompido.")

    elif ext == ".xml":
        try:
            ET.fromstring(content)
        except Exception:
            raise HTTPException(status_code=400, detail="Arquivo XML malformado.")

    elif ext == ".ofx":
        head = content[:4096].upper()
        if b"OFXHEADER" not in head and b"<OFX" not in head:
            raise HTTPException(status_code=400, detail="Arquivo OFX inválido.")

    elif ext == ".xlsx":
        # XLSX e um ZIP (Office Open XML).
        if not content.startswith(b"PK\x03\x04"):
            raise HTTPException(status_code=400, detail="Arquivo XLSX inválido ou corrompido.")

    elif ext == ".xls":
        # Formato binario OLE2 (Excel 97-2003).
        if not content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise HTTPException(status_code=400, detail="Arquivo XLS inválido ou corrompido.")

    elif ext == ".csv":
        if b"\x00" in content[:4096]:
            raise HTTPException(status_code=400, detail="Arquivo CSV inválido (conteúdo binário).")
        try:
            text = _decode_text(content)
            rows = [
                row
                for row in csv.reader(io.StringIO(text))
                if any(cell.strip() for cell in row)
            ]
            if not rows:
                raise ValueError("CSV sem linhas.")
        except Exception:
            raise HTTPException(status_code=400, detail="Arquivo CSV ilegível ou vazio.")

    return ext, ALLOWED_EXTENSIONS[ext]