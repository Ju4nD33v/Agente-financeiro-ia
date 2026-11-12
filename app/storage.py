
from pathlib import Path
from typing import Protocol


class StorageBackend(Protocol):
    def save(self, key: str, content: bytes) -> str: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, base_dir: str = "private_storage") -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, key: str) -> Path:
        target = (self.base_dir / key).resolve()

        if not target.is_relative_to(self.base_dir):
            raise ValueError("Caminho de armazenamento inválido.")

        return target

    def save(self, key: str, content: bytes) -> str:
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return key

    def read(self, key: str) -> bytes:
        target = self._safe_path(key)

        if not target.is_file():
            raise FileNotFoundError("Arquivo não encontrado.")

        return target.read_bytes()

    def delete(self, key: str) -> None:
        target = self._safe_path(key)

        if target.exists():
            target.unlink()
