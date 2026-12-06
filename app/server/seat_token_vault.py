"""Encryption for server settings and recoverable credentials."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet

from app.server.auth_store import AuthRepository


SEAT_TOKEN_COPY_SETTING = "seat_service_token_copy"


class SecretCipher:
    """Encrypt secrets with a key kept in a private local file."""

    def __init__(self, key_path: Path) -> None:
        self.key_path = key_path

    def encrypt(self, secret: str) -> str:
        try:
            key = self._read_key()
        except FileNotFoundError:
            key = self._create_key()
        return Fernet(key).encrypt(secret.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        return Fernet(self._read_key()).decrypt(ciphertext.encode("ascii")).decode("utf-8")

    def _read_key(self) -> bytes:
        if self.key_path.is_symlink():
            raise PermissionError("Settings key must be a regular file")
        with self.key_path.open("rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or (os.name != "nt" and mode & 0o077):
                raise PermissionError("Settings key must be private")
            return stream.read(128)

    def _create_key(self) -> bytes:
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=self.key_path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(Fernet.generate_key())
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, self.key_path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
        return self._read_key()


class EncryptedSettingVault(SecretCipher):
    """Keep setting ciphertext in the database."""

    def __init__(self, repository: AuthRepository, key_path: Path, setting_key: str) -> None:
        super().__init__(key_path)
        self.repository = repository
        self.setting_key = setting_key

    def load(self) -> str:
        ciphertext = self.repository.setting(self.setting_key)
        return self.decrypt(ciphertext) if ciphertext else ""

    def save(
        self, token: str, now: str, *, settings: dict[str, str] | None = None,
        audits: list[dict[str, Any]] | None = None,
    ) -> None:
        ciphertext = self.encrypt(token)
        self.repository.set_settings({**(settings or {}), self.setting_key: ciphertext}, now, audits=audits)


class SeatTokenVault(EncryptedSettingVault):
    def __init__(self, repository: AuthRepository, key_path: Path) -> None:
        super().__init__(repository, key_path, SEAT_TOKEN_COPY_SETTING)
