"""API keys at rest: encrypted with SCOUT_SECRET_KEY when it is set, else in clear.

A copy of the data folder alone then does not give the keys.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:"


class Vault:
    def __init__(self, secret: str) -> None:
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
        self._fernet = Fernet(key) if secret else None

    @property
    def encrypted(self) -> bool:
        return self._fernet is not None

    def seal(self, value: str) -> str:
        if not value or self._fernet is None:
            return value
        return PREFIX + self._fernet.encrypt(value.encode()).decode()

    def open(self, stored: str) -> str:
        """The clear value; empty if it was sealed with another key (it must be typed again)."""
        if not stored.startswith(PREFIX):
            return stored
        if self._fernet is None:
            return ""
        try:
            return self._fernet.decrypt(stored[len(PREFIX) :].encode()).decode()
        except InvalidToken:
            return ""
