import base64

import pytest

from app.services.document_processor import image_checks
from app.services.document_processor.common import ExtractionError
from tests.fixtures.documents import png_bytes

# Fixture JPEG estática 40x20 RGB, gerada antes da remoção do Pillow.
JPEG = base64.b64decode("/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAUACgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD2aiiigAooooAKKKKACiiigAooooAKKKKAP//Z")


def test_png_and_jpeg():
    assert image_checks.check_image(png_bytes()) == (40, 20)
    assert image_checks.check_image(JPEG) == (40, 20)


@pytest.mark.parametrize("data", [
    b"texto", b"II*\x00" + b"x" * 100, b"<svg></svg>",
    b"\x89PNG\r\n\x1a\n" + b"bad",
    png_bytes()[:45], JPEG[:50],
])
def test_rejects_invalid_or_corrupt_formats(data):
    with pytest.raises(ExtractionError, match="inválida|corrompida"):
        image_checks.check_image(data)


def test_checks_resolution_before_full_decode(monkeypatch):
    monkeypatch.setattr(image_checks, "MAX_PIXELS", 799)
    with pytest.raises(ExtractionError, match="resolução máxima"):
        image_checks.check_image(png_bytes())


def test_missing_native_validator_does_not_accept_image(monkeypatch):
    monkeypatch.setattr(image_checks.shutil, "which", lambda name: None)
    with pytest.raises(ExtractionError, match="indisponível"):
        image_checks.check_image(png_bytes())
