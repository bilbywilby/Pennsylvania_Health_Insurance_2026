"""Deterministic HMAC-SHA256 local PII scrubber."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Any


class PIIScrubber:
    """Pseudonymizes identifiers using a secret key from env or a 0600 salt file."""

    def __init__(self, secret: bytes | str | None = None, salt_path: Path | None = None) -> None:
        if isinstance(secret, bytes):
            self._key = secret
        elif isinstance(secret, str) and secret:
            self._key = secret.encode("utf-8")
        else:
            # Backward-compat: accept legacy var name (one release cycle)

            env_secret = os.environ.get("KEYSTONE_HMAC_SECRET", "").strip()
            if env_secret:
                self._key = env_secret.encode("utf-8")
            else:
                target_salt = salt_path or (Path.home() / ".keystone.salt")
                self._key = self._load_or_create_salt(target_salt)

    @staticmethod
    def _load_or_create_salt(salt_path: Path) -> bytes:
        salt_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(salt_path.parent, 0o700)
        if salt_path.exists():
            data = salt_path.read_bytes().strip()
            if data:
                return data
        key_hex = secrets.token_hex(32).encode("utf-8")
        fd = os.open(salt_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, key_hex + b"\n")
        finally:
            os.close(fd)
        os.chmod(salt_path, 0o600)
        return key_hex

    def token(self, raw_value: str, namespace: str = "acct") -> str:
        """Return a deterministic salted HMAC-SHA256 token."""
        payload = f"{namespace}:{raw_value.strip()}".encode("utf-8")
        digest = hmac.new(self._key, payload, hashlib.sha256).hexdigest()[:16]
        return f"{namespace}_{digest}"

    def scrub_record(self, record: dict[str, Any]) -> dict[str, Any]:
        """Return a shallow copy with sensitive identifier fields replaced by HMAC tokens."""
        scrubbed = dict(record)
        for field_name in ("patient_name", "member_id", "account_id", "ssn", "dob", "address"):
            val = scrubbed.get(field_name)
            if isinstance(val, str) and val.strip():
                scrubbed[field_name] = self.token(val, namespace=field_name)
        return scrubbed
