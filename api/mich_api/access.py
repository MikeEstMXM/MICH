"""Cloudflare Access JWT check for the private /api/options routes. Nothing here trusts the network: the token is
verified on every request, even though Access already sits in front (the API container is reachable from other
containers, so Access alone is not enough). Same pattern as the courses notes API.

Checked: RS256 signature against the team's published keys, `aud` contains our application's AUD tag, `iss` is the team
domain, `exp`/`iat` present and valid, the token names an `email`, and that email is on the allow-list.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable

import jwt

HEADER = "Cf-Access-Jwt-Assertion"


class ConfigError(RuntimeError):
    pass


class AuthError(Exception):
    """401 = no or bad token; 403 = good token, wrong person; 503 = cannot check (fail closed)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


@dataclass(frozen=True)
class AccessSettings:
    team_domain: str           # CF_ACCESS_TEAM_DOMAIN, e.g. "myteam.cloudflareaccess.com" (no scheme)
    aud: str                   # CF_ACCESS_AUD: the Access application's AUD tag
    allowed_emails: frozenset  # ALLOWED_EMAILS: comma separated, compared case-insensitively
    certs_url: str | None = None  # CF_ACCESS_CERTS_URL: override, tests only

    @property
    def issuer(self) -> str:
        return f"https://{self.team_domain}"

    @property
    def jwks_url(self) -> str:
        return self.certs_url or f"{self.issuer}/cdn-cgi/access/certs"

    @classmethod
    def from_env(cls, env=None) -> "AccessSettings | None":
        """None when none of the three names is set (the options routes then answer 503). A partial or malformed
        setting raises, so a typo cannot silently turn the check off."""
        env = os.environ if env is None else env
        names = ("CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD", "ALLOWED_EMAILS")
        if not any((env.get(n) or "").strip() for n in names):
            return None

        def need(name: str) -> str:
            v = (env.get(name) or "").strip()
            if not v:
                raise ConfigError(f"{name} is required (CF_ACCESS_TEAM_DOMAIN, CF_ACCESS_AUD and ALLOWED_EMAILS go together)")
            return v

        team = need("CF_ACCESS_TEAM_DOMAIN").removeprefix("https://").strip("/").lower()
        if "/" in team or " " in team:
            raise ConfigError("CF_ACCESS_TEAM_DOMAIN must be a bare host name such as myteam.cloudflareaccess.com")
        emails = frozenset(e.strip().lower() for e in need("ALLOWED_EMAILS").split(",") if e.strip())
        if not emails or any("@" not in e for e in emails):
            raise ConfigError("ALLOWED_EMAILS must be a comma separated list of email addresses")
        certs = (env.get("CF_ACCESS_CERTS_URL") or "").strip() or None
        if certs and not certs.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ConfigError("CF_ACCESS_CERTS_URL (tests only) must be https:// or a local http:// address")
        return cls(team_domain=team, aud=need("CF_ACCESS_AUD"), allowed_emails=emails, certs_url=certs)


def fetch_json(url: str, timeout: float = 3.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "mich-sim-api"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (https URL built from our own env)
        data = r.read(256 * 1024 + 1)
    if len(data) > 256 * 1024:
        raise ValueError("certs response too large")
    return json.loads(data)


class Verifier:
    TTL = 3600            # keep the key set an hour
    STALE_OK = 86400      # if Cloudflare is unreachable, an older key set is still usable for a day
    REFRESH_GAP = 30      # an unknown `kid` may trigger a refetch, but not more than every 30 s

    def __init__(self, settings: AccessSettings, fetch: Callable[[str], dict] = fetch_json, clock: Callable[[], float] = time.time):
        self.s, self._fetch, self._clock = settings, fetch, clock
        self._keys: dict[str, dict] = {}
        self._fetched_at = 0.0
        self._attempt_at = 0.0
        self._lock = threading.Lock()

    # -- key set ------------------------------------------------------------------------------------
    def _refresh(self, force: bool) -> None:
        now = self._clock()
        with self._lock:
            fresh = self._keys and now - self._fetched_at < self.TTL
            if fresh and not force:
                return
            if now - self._attempt_at < self.REFRESH_GAP:
                # Looked a moment ago (successfully or not): one attempt per gap, whoever asks.
                if self._keys and now - self._fetched_at < self.STALE_OK:
                    return
                raise AuthError(503, "cannot fetch the Access signing keys")
            self._attempt_at = now
            try:
                doc = self._fetch(self.s.jwks_url)
                keys = {k["kid"]: k for k in doc.get("keys", []) if isinstance(k, dict) and k.get("kid") and k.get("kty") == "RSA"}
                if not keys:
                    raise ValueError("no RSA keys in the certs response")
            except Exception:
                if self._keys and now - self._fetched_at < self.STALE_OK:
                    return
                raise AuthError(503, "cannot fetch the Access signing keys") from None
            self._keys, self._fetched_at = keys, now

    def _key_for(self, kid: str):
        self._refresh(force=False)
        if kid not in self._keys:
            self._refresh(force=True)           # Cloudflare rotates keys: look again once
        jwk = self._keys.get(kid)
        if jwk is None:
            raise AuthError(401, "unknown signing key")
        try:
            return jwt.PyJWK(jwk).key
        except Exception:  # a malformed key in the published set: we cannot verify anything, so fail closed
            raise AuthError(503, "unusable Access signing key") from None

    # -- the check ----------------------------------------------------------------------------------
    def verify(self, token: str | None) -> dict:
        if not token or len(token) > 8192:
            raise AuthError(401, "missing Access token")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise AuthError(401, "malformed token") from None
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise AuthError(401, "unsupported token")
        key = self._key_for(header["kid"])
        try:
            claims = jwt.decode(
                token, key, algorithms=["RS256"], audience=self.s.aud, issuer=self.s.issuer,
                leeway=30, options={"require": ["exp", "iat", "iss", "aud"]},
            )
        except jwt.PyJWTError:
            raise AuthError(401, "invalid token") from None
        email = claims.get("email")
        if not isinstance(email, str) or "@" not in email:
            raise AuthError(401, "token has no email")  # e.g. a service token
        return claims

    def authorise(self, token: str | None) -> str:
        """The signed-in person's lower-cased email, or AuthError."""
        email = self.verify(token)["email"].strip().lower()
        if email not in self.s.allowed_emails:
            raise AuthError(403, "this account is not allowed")
        return email
