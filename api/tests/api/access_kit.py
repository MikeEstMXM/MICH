"""A stand-in for Cloudflare Access: a signing key, the certs endpoint, and tokens, for the options JWT tests."""
from __future__ import annotations

import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

TEAM = "harmlab.cloudflareaccess.com"
AUD = "a" * 64
OWNER = "owner@example.com"
HEADER = "Cf-Access-Jwt-Assertion"


def _b64(n: int) -> str:
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


class Key:
    def __init__(self, kid: str):
        self.kid = kid
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nums = self.private.public_key().public_numbers()
        self.jwk = {"kty": "RSA", "kid": kid, "alg": "RS256", "use": "sig", "n": _b64(nums.n), "e": _b64(nums.e)}
        self.pem = self.private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    def token(self, **over) -> str:
        now = int(time.time())
        claims = {"aud": [AUD], "iss": f"https://{TEAM}", "email": OWNER, "iat": now, "exp": now + 600, "type": "app", "sub": "u1"}
        claims.update(over)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, self.pem, algorithm="RS256", headers={"kid": self.kid})


class Certs:
    """Stands in for https://<team>/cdn-cgi/access/certs"""

    def __init__(self, *keys: Key):
        self.keys = list(keys)
        self.calls = 0
        self.fail = False

    def __call__(self, url: str) -> dict:
        self.calls += 1
        assert url == f"https://{TEAM}/cdn-cgi/access/certs"
        if self.fail:
            raise OSError("network down")
        return {"keys": [k.jwk for k in self.keys], "public_cert": {}}


class Clock:
    def __init__(self):
        self.t = time.time()

    def __call__(self) -> float:
        return self.t


@pytest.fixture(scope="session")
def key() -> Key:
    return Key("key-1")


@pytest.fixture(scope="session")
def other_key() -> Key:
    return Key("key-2")
