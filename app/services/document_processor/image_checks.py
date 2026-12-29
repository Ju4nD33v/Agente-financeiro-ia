"""Validacao restrita de PNG/JPEG antes de qualquer processamento (S8).

O ImageMagick roda em processo isolado, com formatos explícitos, sem
delegates e com limites de recursos. Não usa Pillow nem operações ImageMath.
"""
from pathlib import Path
import os
import shutil
import subprocess

from app.services.document_processor.common import ExtractionError

MAX_PIXELS = 40_000_000
MAX_SIDE = 32_000
POLICY_DIR = Path(__file__).with_name("imagemagick")
INVALID = "Imagem inválida ou corrompida."
TOO_LARGE = "Imagem excede a resolução máxima permitida."


def _inspect(content: bytes, coder: str, *, ping: bool) -> tuple[int, int]:
    executable = shutil.which("magick")
    # ImageMagick 6 em distribuições Linux antigas; não usar convert.exe do Windows.
    if not executable and os.name != "nt":
        executable = shutil.which("convert")
    if not executable:
        raise ExtractionError("Validador de imagens indisponível. Instale o ImageMagick.")
    args = [
        executable, "-regard-warnings", "-limit", "memory", "512MiB",
        "-limit", "map", "0", "-limit", "disk", "0",
        "-limit", "thread", "1", "-limit", "time", "10",
        "-limit", "width", str(MAX_SIDE), "-limit", "height", str(MAX_SIDE),
    ]
    if ping:
        args.append("-ping")
    # Nome/origem controlados, apenas stdin e saída textual; nunca shell ou path de usuário.
    args.extend([f"{coder}:-", "-format", "%w %h\n", "info:"])
    try:
        result = subprocess.run(args, input=content, capture_output=True, check=False, timeout=15,
                                env={**os.environ, "MAGICK_CONFIGURE_PATH": str(POLICY_DIR)})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ExtractionError("Não foi possível validar a imagem com segurança.") from error
    if result.returncode != 0:
        if b"width or height exceeds limit" in result.stderr.lower():
            raise ExtractionError(TOO_LARGE)
        raise ExtractionError(INVALID)
    try:
        # Exige uma única imagem válida e dimensões positivas.
        [line] = result.stdout.decode("ascii").splitlines()
        width, height = map(int, line.split())
    except (UnicodeError, ValueError):
        raise ExtractionError(INVALID) from None
    if width <= 0 or height <= 0:
        raise ExtractionError(INVALID)
    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        raise ExtractionError(TOO_LARGE)
    return width, height


def check_image(content: bytes) -> tuple[int, int]:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        coder = "PNG"
    elif content.startswith(b"\xff\xd8\xff"):
        coder = "JPEG"
    else:
        raise ExtractionError(INVALID)
    # Primeiro limita a resolução sem decodificar todos os pixels; depois
    # decodifica o arquivo integralmente para rejeitar dados corrompidos.
    dimensions = _inspect(content, coder, ping=True)
    if _inspect(content, coder, ping=False) != dimensions:
        raise ExtractionError(INVALID)
    return dimensions
