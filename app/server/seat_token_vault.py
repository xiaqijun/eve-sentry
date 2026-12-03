"""Encrypted server settings and the SeAT service token vault."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet

from app.server.auth_store import AuthRepository


SEAT_TOKEN_COPY_SETTING = "seat_service_token_copy"


class EncryptedSettingVault:
    """Keep ciphertext in the database and the encryption key in private state."""

    def __init__(self, repository: AuthRepository, key_path: Path, setting_key: str) -> None:
        self.repository = repository
        self.key_path = key_path
        self.setting_key = setting_key

    def load(self) -> str:
        ciphertext = self.repository.setting(self.setting_key)
        if not ciphertext:
            return ""
        return Fernet(self._read_key()).decrypt(ciphertext.encode("ascii")).decode("utf-8")

    def save(self, token: str, now: str, *, settings: dict[str, str] | None = None) -> None:
        try:
            key = self._read_key()
        except FileNotFoundError:
            key = self._create_key()
        ciphertext = Fernet(key).encrypt(token.encode("utf-8")).decode("ascii")
        self.repository.set_settings({**(settings or {}), self.setting_key: ciphertext}, now)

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


class SeatTokenVault(EncryptedSettingVault):
    def __init__(self, repository: AuthRepository, key_path: Path) -> None:
        super().__init__(repository, key_path, SEAT_TOKEN_COPY_SETTING)
