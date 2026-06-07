"""Application configuration loaded from environment variables.

Secrets (DB URL, JWT secret, token encryption key, Plaid + Twelve Data keys) come
from the environment only. Never commit real values — see `.env.example`.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Core
    database_url: str = "sqlite+aiosqlite:///./dev.db"
    jwt_secret: str = "dev-insecure-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7

    # Envelope-encryption key for Plaid access tokens (urlsafe base64, 32 bytes).
    # Generate with: python -c "import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
    token_encryption_key: str = ""

    # Single-user seed credentials (password is hashed on first run).
    auth_email: str = "owner@example.com"
    auth_password: str = "change-me"

    # Plaid (Sandbox first)
    plaid_client_id: str = ""
    plaid_secret: str = ""
    plaid_env: str = "sandbox"  # sandbox | production

    # Market data
    twelvedata_api_key: str = ""

    # Reporting
    default_base_currency: str = "USD"

    cors_origins: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
