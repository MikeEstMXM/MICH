"""Plaid client factory + Link helpers. Sandbox by default.

Access tokens returned by exchange are encrypted before storage by the caller and
are never logged here.
"""

from __future__ import annotations

from app.core.config import get_settings

_settings = get_settings()


def _host() -> str:
    return {
        "sandbox": "https://sandbox.plaid.com",
        "production": "https://production.plaid.com",
    }.get(_settings.plaid_env, "https://sandbox.plaid.com")


def build_plaid_api():  # pragma: no cover - network/SDK
    import plaid
    from plaid.api import plaid_api

    configuration = plaid.Configuration(
        host=_host(),
        api_key={"clientId": _settings.plaid_client_id, "secret": _settings.plaid_secret},
    )
    return plaid_api.PlaidApi(plaid.ApiClient(configuration))


def create_link_token() -> str:  # pragma: no cover - network/SDK
    from plaid.model.country_code import CountryCode
    from plaid.model.link_token_create_request import LinkTokenCreateRequest
    from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
    from plaid.model.products import Products

    api = build_plaid_api()
    req = LinkTokenCreateRequest(
        products=[Products("investments")],
        client_name="MICH Portfolio Dashboard",
        country_codes=[CountryCode("US")],
        language="en",
        user=LinkTokenCreateRequestUser(client_user_id="owner"),
    )
    return api.link_token_create(req).to_dict()["link_token"]


def exchange_public_token(public_token: str) -> dict:  # pragma: no cover - network/SDK
    from plaid.model.item_public_token_exchange_request import (
        ItemPublicTokenExchangeRequest,
    )

    api = build_plaid_api()
    resp = api.item_public_token_exchange(
        ItemPublicTokenExchangeRequest(public_token=public_token)
    ).to_dict()
    return {"access_token": resp["access_token"], "item_id": resp["item_id"]}
