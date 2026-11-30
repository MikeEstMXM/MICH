"""Auth + at-rest encryption helpers.

- Passwords: argon2 hashing/verification.
- Sessions: JWT (HS256) in an httpOnly cookie.
- Plaid access tokens: AES-GCM envelope encryption. Tokens are NEVER logged.
"""

from __future__ import annotations

import base64
import os
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from jose import JWTError, jwt

from app.core.config import get_settings

_ph = PasswordHasher()
_settings = get_settings()


# --- Passwords ---------------------------------------------------------------

def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _ph.verify(hashed, password)
    except VerifyMismatchError:
        return False


# --- JWT ---------------------------------------------------------------------

def create_access_token(subject: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=_settings.jwt_expire_minutes
    )
    payload = {"sub": subject, "exp": expire}
    return jwt.encode(payload, _settings.jwt_secret, algorithm=_settings.jwt_algorithm)


def decode_access_token(token: str) -> str | None:
    try:
        payload = jwt.decode(
            token, _settings.jwt_secret, algorithms=[_settings.jwt_algorithm]
        )
        return payload.get("sub")
    except JWTError:
        return None


# --- Token encryption (AES-256-GCM) ------------------------------------------

def _key() -> bytes:
    raw = _settings.token_encryption_key
    if not raw:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY is not set; refusing to handle Plaid tokens."
        )
    return base64.urlsafe_b64decode(raw)


def encrypt_token(plaintext: str) -> str:
    """Return urlsafe-base64(nonce || ciphertext). Never log the plaintext."""
    aes = AESGCM(_key())
    nonce = os.urandom(12)
    ct = aes.encrypt(nonce, plaintext.encode(), None)
    return base64.urlsafe_b64encode(nonce + ct).decode()


def decrypt_token(blob: str) -> str:
    data = base64.urlsafe_b64decode(blob)
    nonce, ct = data[:12], data[12:]
    aes = AESGCM(_key())
    return aes.decrypt(nonce, ct, None).decode()
