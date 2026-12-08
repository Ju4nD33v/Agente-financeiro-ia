"""
Criptografia de credenciais de integracoes (Fernet: AES-128-CBC + HMAC).

Em producao a chave vem obrigatoriamente de CREDENTIALS_ENCRYPTION_KEY.
Fora de producao, sem chave configurada, uma chave e derivada do
JWT_SECRET_KEY para facilitar o desenvolvimento (nunca em producao:
a validacao em app/config.py impede).
"""

import base64
import hashlib
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class CredentialsError(Exception):
    """Credenciais ilegiveis (chave trocada ou dado corrompido)."""


@lru_cache
def _fernet() -> Fernet:
    settings = get_settings()

    if settings.credentials_encryption_key is not None:
        key = settings.credentials_encryption_key.get_secret_value().encode()
    else:
        digest = hashlib.sha256(
            b"credentials:" + settings.jwt_secret_key.get_secret_value().encode()
        ).digest()
        key = base64.urlsafe_b64encode(digest)

    return Fernet(key)


def encrypt_json(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    return _fernet().encrypt(raw).decode()


def decrypt_json(token: str | None) -> dict:
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except (InvalidToken, ValueError):
        raise CredentialsError("Não foi possível ler as credenciais armazenadas.")


def mask_secret(value: str | None) -> str | None:
    """Mostra so o final de um segredo (para exibir na API)."""
    if not value:
        return None
    value = str(value)
    return ("•" * 6) + value[-4:] if len(value) > 8 else "•" * 6
