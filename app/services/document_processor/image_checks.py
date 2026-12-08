"""Validacao de imagens antes de qualquer processamento (S8)."""

import io

from app.services.document_processor.common import ExtractionError


MAX_PIXELS = 40_000_000  # ~ 40 MP


def check_image(content: bytes) -> tuple[int, int]:
    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
            if width * height > MAX_PIXELS:
                raise ExtractionError("Imagem excede a resolução máxima permitida.")
            image.verify()
    except ExtractionError:
        raise
    except Image.DecompressionBombError:
        raise ExtractionError("Imagem excede a resolução máxima permitida.")
    except Exception:
        raise ExtractionError("Imagem inválida ou corrompida.")
    return width, height
