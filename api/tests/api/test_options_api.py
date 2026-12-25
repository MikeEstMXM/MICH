"""The private /api/options routes: Cloudflare Access JWT on every request, strict input checks, files only via the manifest."""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient

from mich_api.access import AccessSettings, AuthError, ConfigError, Verifier
from mich_api.main import create_app
from ..options_kit import PERIODS, build
from ..futures_kit import build as build_futures
from .access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, Key, key, other_key  # noqa: F401  (fixtures)

STRATEGY, PERIOD = "SPY_30D_95_110_COLLAR", "2020"
ALLOWED = frozenset({OWNER, "second@example.com"})


@pytest.fixture
def results(tmp_path):
    d = tmp_path / "options-results"
    build(d)
    return d


@pytest.fixture
def certs(key):
    return Certs(key)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def access():
    return AccessSettings(team_domain=TEAM, aud=AUD, allowed_emails=ALLOWED)


@pytest.fixture
def client(settings, results, access, certs, clock):
    cfg = dataclasses.replace(settings, options_dir=results, futures_dir=build_futures(results.parent / "futures"), access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=certs, clock=clock))) as c:
        yield c


@pytest.fixture
def H(key):
    def make(k=None, **claims):
        return {HEADER: (k or key).token(**claims)}
    return make


def get(client, path, headers=None, **params):
    return client.get(path, params=params or None, headers=headers or {})


RESULT = f"/api/options/result?strategy={STRATEGY}&period={PERIOD}"
FROM_MANIFEST = ["/api/options/meta", RESULT]   # these two answer from the manifest
FUTURES = ["/api/options/futures", "/api/options/futures/closes", "/api/options/futures/ES", "/api/options/futures/ES/front"]
PRIVATE = FROM_MANIFEST + FUTURES  # the whole Access matrix below runs on each (what they serve: test_futures_api.py)


# -- the happy path ---------------------------------------------------------------------------------------------------
def test_meta_lists_strategies_periods_labels_and_params(client, H):
    r = get(client, "/api/options/meta", H())
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    j = r.json()
    assert [s["key"] for s in j["strategies"]] == ["SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD"]
    assert j["strategies"][0]["label"] and j["strategies"][0]["params"][0] == {"key": "target_dte", "label": "Days to expiry", "value": "30"}
    assert [p["id"] for p in j["periods"]] == [p["id"] for p in PERIODS] and j["periods"][1]["label"] == "2010\u20132015"
    assert j["benchmark"]["key"] == "SPY_BUY_HOLD" and j["amount"] == 10_000
    assert set(j["summary"]) == {p["id"] for p in PERIODS}
    cell = j["summary"][PERIOD][STRATEGY]
    assert set(cell) == {"cagr", "max_dd"} and cell["max_dd"] <= 0
    assert set(j["summary"][PERIOD]) == {"SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD", "SPY_BUY_HOLD"}
    assert len(j["results"]) == 4 and {"strategy": STRATEGY, "period": PERIOD} in j["results"]
    assert "file" not in json.dumps(j) and "sha256" not in json.dumps(j)  # internals stay internal


def test_result_is_the_stored_file(client, H, results):
    r = get(client, "/api/options/result", H(), strategy=STRATEGY, period=PERIOD)
    assert r.status_code == 200 and r.headers["content-type"] == "application/json" and r.headers["cache-control"] == "private, no-store"
    assert r.content == (results / f"{STRATEGY}__{PERIOD}.json").read_bytes()
    j = r.json()
    assert j["strategy"]["key"] == STRATEGY and j["period"]["id"] == PERIOD
    assert set(j["series"]) == {"dates", "portfolio", "benchmark", "drawdown", "benchmark_drawdown"}


def test_a_rerun_of_the_script_is_picked_up_without_a_restart(client, H, results):
    before = get(client, "/api/options/meta", H()).json()["source_commit"]
    build(results, commit="e" * 40)
    assert get(client, "/api/options/meta", H()).json()["source_commit"] == "e" * 40 != before


# -- Access JWT -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", PRIVATE + ["/api/options/nope", "/api/options", "/api/options/"])
def test_no_token_is_401(client, path):
    r = get(client, path)
    assert r.status_code in (401, 404), (path, r.text)
    if path in PRIVATE:
        assert r.status_code == 401 and r.headers["cache-control"] == "no-store" and r.json()["error"]["code"] == "unauthorized"


@pytest.mark.parametrize("path", PRIVATE)
def test_every_check(client, H, key, path):
    now = int(time.time())
    for bad in (H(aud=["b" * 64]), H(aud=[]), H(aud=None), H(iss="https://evil.cloudflareaccess.com"), H(iss=None),
                H(exp=now - 3600, iat=now - 7200), H(exp=None), H(iat=None), H(email=None), H(email="nobody")):
        assert get(client, path, bad).status_code == 401, bad
    assert get(client, path, H(email="stranger@example.com")).status_code == 403
    assert get(client, path, H(aud=["x" * 64, AUD])).status_code == 200  # ours among several
    assert get(client, path, H(email="Owner@Example.COM")).status_code == 200  # case is ignored
    assert get(client, path, H(email="second@example.com")).status_code == 200


def test_signed_by_someone_else_is_401(client):
    assert get(client, "/api/options/meta", {HEADER: Key("key-1").token()}).status_code == 401  # same kid, different private key


def test_tampered_payload_is_401(client, H):
    h, p, s = H()[HEADER].split(".")
    claims = json.loads(base64.urlsafe_b64decode(p + "=="))
    claims["email"] = "stranger@example.com"
    p2 = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    assert get(client, "/api/options/meta", {HEADER: f"{h}.{p2}.{s}"}).status_code == 401


def test_alg_none_is_401(client):
    def b(x):
        return base64.urlsafe_b64encode(json.dumps(x).encode()).rstrip(b"=").decode()
    now = int(time.time())
    tok = b({"alg": "none", "kid": "key-1"}) + "." + b({"aud": [AUD], "iss": f"https://{TEAM}", "email": OWNER, "iat": now, "exp": now + 99}) + "."
    assert get(client, "/api/options/meta", {HEADER: tok}).status_code == 401


def test_hs256_with_the_public_key_as_secret_is_401(client, key):
    import hashlib as h, hmac

    def b(x):
        return base64.urlsafe_b64encode(x).rstrip(b"=").decode()
    now = int(time.time())
    secret = key.private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    head = b(json.dumps({"alg": "HS256", "kid": "key-1", "typ": "JWT"}).encode())
    body = b(json.dumps({"aud": [AUD], "iss": f"https://{TEAM}", "email": OWNER, "iat": now, "exp": now + 99}).encode())
    sig = b(hmac.new(secret, f"{head}.{body}".encode(), h.sha256).digest())
    assert get(client, "/api/options/meta", {HEADER: f"{head}.{body}.{sig}"}).status_code == 401


@pytest.mark.parametrize("junk", ["", "x", "a.b.c", "Bearer abc", "a" * 9000])
def test_garbage_tokens_are_401(client, junk):
    assert get(client, "/api/options/meta", {HEADER: junk}).status_code == 401


def test_the_email_header_and_the_cookie_are_not_trusted(client):
    r = client.get("/api/options/meta", headers={"Cf-Access-Authenticated-User-Email": OWNER}, cookies={"CF_Authorization": "whatever"})
    assert r.status_code == 401


def test_unknown_kid_refetches_once_then_rejects(client, key, certs, clock):
    rogue = Key("key-rogue")
    assert get(client, "/api/options/meta", {HEADER: key.token()}).status_code == 200
    before = certs.calls
    clock.t += 31
    assert get(client, "/api/options/meta", {HEADER: rogue.token()}).status_code == 401
    assert certs.calls == before + 1
    for _ in range(5):
        get(client, "/api/options/meta", {HEADER: rogue.token()})
    assert certs.calls == before + 1  # not hammering Cloudflare


def test_key_rotation_is_picked_up(client, key, other_key, certs, clock):
    assert get(client, "/api/options/meta", {HEADER: key.token()}).status_code == 200
    certs.keys = [key, other_key]
    clock.t += 31
    assert get(client, "/api/options/meta", {HEADER: other_key.token()}).status_code == 200


def test_fails_closed_when_the_keys_cannot_be_fetched(client, key, certs):
    certs.fail = True
    r = get(client, "/api/options/meta", {HEADER: key.token()})
    assert r.status_code == 503 and r.json()["error"]["code"] == "auth_unavailable"


def test_stale_keys_serve_for_a_day_then_stop(client, key, certs, clock):
    tok = {HEADER: key.token(exp=int(time.time()) + 4 * 86400)}  # (the token's own clock is real time; only the key cache runs on the fake one)
    assert get(client, "/api/options/meta", tok).status_code == 200
    certs.fail = True
    clock.t += 2 * 3600
    assert get(client, "/api/options/meta", tok).status_code == 200
    clock.t += 24 * 3600
    assert get(client, "/api/options/meta", tok).status_code == 503


def test_not_configured_serves_nothing(settings, results, H):
    cfg = dataclasses.replace(settings, options_dir=results, access=None)
    with TestClient(create_app(cfg)) as c:
        for path in PRIVATE:
            r = c.get(path, headers=H())
            assert r.status_code == 503 and r.json()["error"]["code"] == "options_unavailable"
        assert c.get("/api/meta").status_code == 200  # the public side does not care


def test_public_routes_need_no_token_and_are_unchanged(client):
    assert client.get("/healthz").status_code == 200
    r = client.get("/api/meta")
    assert r.status_code == 200 and "public" in r.headers["cache-control"]
    assert client.get("/api/range?p=1M").status_code == 200


def test_options_never_cached_by_a_shared_cache(client, H):
    for path in PRIVATE:
        cc = get(client, path, H()).headers["cache-control"]
        assert "no-store" in cc and "public" not in cc


# -- strict inputs ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("strategy", ["", "spy_30d_95_110_collar", "../../etc/passwd", "SPY%2F..%2Fmanifest", "..", "A" * 49, "SPY 30D", "NOPE", "TREND_PUT_SPREAD__2020",
                                      "SPY_30D_95_110_COLLAR.json", "SPY_30D_95_110_COLLAR\x00", "manifest", "*", "SPY_30D_95_110_COLLAR;"])
def test_bad_strategy_is_422(client, H, strategy):
    r = get(client, "/api/options/result", H(), strategy=strategy, period=PERIOD)
    assert r.status_code == 422 and r.json()["error"]["field"] == "strategy" and r.json()["error"]["code"] == "invalid_strategy"


@pytest.mark.parametrize("period", ["", "1999", "2020-2019x", "../2020", "2020.json", "20200", "2010-2023", "2010-", "-2020", " 2020", "2020\n", "all", "2020/../2022"])
def test_bad_period_is_422(client, H, period):
    r = get(client, "/api/options/result", H(), strategy=STRATEGY, period=period)
    assert r.status_code == 422 and r.json()["error"]["field"] == "period" and r.json()["error"]["code"] == "invalid_period"


def test_a_pair_the_manifest_does_not_list_is_422(client, H, results):
    r = get(client, "/api/options/result", H(), strategy="BULL_PUT_SPREAD", period=PERIOD)  # a real strategy name, not in this manifest
    assert r.status_code == 422 and r.json()["error"]["field"] == "strategy"


def test_missing_duplicate_and_unknown_parameters(client, H):
    assert get(client, "/api/options/result", H(), strategy=STRATEGY).status_code == 422
    assert get(client, "/api/options/result", H(), period=PERIOD).status_code == 422
    assert get(client, "/api/options/result", H()).status_code == 422
    r = client.get(f"/api/options/result?strategy={STRATEGY}&strategy=TREND_PUT_SPREAD&period={PERIOD}", headers=H())
    assert r.status_code == 422 and r.json()["error"]["code"] == "duplicate_parameter"
    r = client.get(f"{RESULT}&file=manifest.json", headers=H())
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_parameter"
    assert client.get("/api/options/meta?strategy=x", headers=H()).status_code == 422


def test_only_get_and_head(client, H):
    for m in ("post", "put", "delete", "patch"):
        assert client.request(m.upper(), "/api/options/meta", headers=H()).status_code == 405


def test_traversal_in_the_url_path_finds_nothing(client, H):
    for p in ("/api/options/../options-results/manifest.json", "/api/options/result/../../manifest.json", "/api/options/%2e%2e/meta/x", "/api/options/result%2F..%2Fmeta"):
        r = get(client, p, H())
        assert r.status_code in (404, 405, 422) and "generated_at" not in r.text, (p, r.status_code)


# -- the manifest is the only authority -------------------------------------------------------------------------------
def rewrite_manifest(results, edit):
    p = results / "manifest.json"
    man = json.loads(p.read_text())
    edit(man)
    p.write_text(json.dumps(man))


@pytest.mark.parametrize("name", ["../manifest.json", "/etc/passwd", "SPY_30D_95_110_COLLAR__2020.json/../x.json", "x.json", "TREND_PUT_SPREAD__2020.json", "SPY_30D_95_110_COLLAR__2020.JSON"])
def test_a_manifest_naming_another_file_is_refused(client, H, results, name):
    rewrite_manifest(results, lambda m: m["results"][0].__setitem__("file", name))
    for path in FROM_MANIFEST:
        r = get(client, path, H())
        assert r.status_code == 503 and r.json()["error"]["code"] == "options_unavailable"
        assert "root:" not in r.text


def test_manifest_entry_outside_its_own_lists_is_refused(client, H, results):
    rewrite_manifest(results, lambda m: m["results"].append({"strategy": "GHOST", "period": "2020", "file": "GHOST__2020.json", "bytes": 5, "sha256": "0" * 64}))
    assert get(client, "/api/options/meta", H()).status_code == 503


def test_a_file_that_changed_since_the_manifest_is_not_served(client, H, results):
    f = results / f"{STRATEGY}__{PERIOD}.json"
    f.write_bytes(f.read_bytes().replace(b"2020", b"2021", 1))
    assert get(client, "/api/options/result", H(), strategy=STRATEGY, period=PERIOD).status_code == 503
    assert get(client, "/api/options/result", H(), strategy="TREND_PUT_SPREAD", period=PERIOD).status_code == 200  # others are fine


def test_a_symlink_in_the_directory_is_not_followed(client, H, results, tmp_path):
    outside = tmp_path / "secret.json"
    f = results / f"{STRATEGY}__{PERIOD}.json"
    outside.write_bytes(f.read_bytes())  # same bytes, so only the symlink check can stop it
    f.unlink()
    f.symlink_to(outside)
    assert get(client, "/api/options/result", H(), strategy=STRATEGY, period=PERIOD).status_code == 503


def test_missing_or_broken_manifest_is_503(client, H, results):
    (results / "manifest.json").write_text("{not json")
    assert get(client, "/api/options/meta", H()).status_code == 503
    (results / "manifest.json").unlink()
    assert get(client, "/api/options/result", H(), strategy=STRATEGY, period=PERIOD).status_code == 503
    (results / "manifest.json").write_text(json.dumps({"schema": 99}))
    assert get(client, "/api/options/meta", H()).status_code == 503


def test_a_missing_directory_is_503_not_a_crash(settings, access, certs, clock, tmp_path, H):
    cfg = dataclasses.replace(settings, options_dir=tmp_path / "nope", access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=certs, clock=clock))) as c:
        assert c.get("/api/options/meta", headers=H()).status_code == 503


def test_error_bodies_leak_no_paths(client, H, results):
    rewrite_manifest(results, lambda m: m["results"][0].__setitem__("file", "../manifest.json"))
    for path in FROM_MANIFEST:
        t = get(client, path, H()).text
        assert str(results) not in t and "manifest" not in t


# -- settings ---------------------------------------------------------------------------------------------------------
def test_settings_from_env():
    assert AccessSettings.from_env({}) is None
    s = AccessSettings.from_env({"CF_ACCESS_TEAM_DOMAIN": "https://Harmlab.cloudflareaccess.com/", "CF_ACCESS_AUD": "abc", "ALLOWED_EMAILS": " A@x.com, b@x.com ,"})
    assert s is not None and s.team_domain == "harmlab.cloudflareaccess.com" and s.issuer == "https://harmlab.cloudflareaccess.com"
    assert s.allowed_emails == {"a@x.com", "b@x.com"} and s.jwks_url == "https://harmlab.cloudflareaccess.com/cdn-cgi/access/certs"


@pytest.mark.parametrize("env", [
    {"CF_ACCESS_TEAM_DOMAIN": "t.cloudflareaccess.com"},  # partial: a typo must not switch the check off
    {"CF_ACCESS_TEAM_DOMAIN": "t.cloudflareaccess.com", "CF_ACCESS_AUD": "a"},
    {"CF_ACCESS_TEAM_DOMAIN": "a/b", "CF_ACCESS_AUD": "a", "ALLOWED_EMAILS": "a@x.com"},
    {"CF_ACCESS_TEAM_DOMAIN": "t.x.com", "CF_ACCESS_AUD": "a", "ALLOWED_EMAILS": "not-an-email"},
    {"CF_ACCESS_TEAM_DOMAIN": "t.x.com", "CF_ACCESS_AUD": "a", "ALLOWED_EMAILS": "a@x.com", "CF_ACCESS_CERTS_URL": "http://evil.example/certs"},
])
def test_bad_settings_raise(env):
    with pytest.raises(ConfigError):
        AccessSettings.from_env(env)


def test_verifier_directly_distinguishes_401_403_503(key, certs, access, clock):
    v = Verifier(access, fetch=certs, clock=clock)
    assert v.authorise(key.token()) == OWNER
    with pytest.raises(AuthError) as e:
        v.authorise(None)
    assert e.value.status == 401
    with pytest.raises(AuthError) as e:
        v.authorise(key.token(email="stranger@example.com"))
    assert e.value.status == 403


def test_a_malformed_key_in_the_certs_is_503_not_a_crash(client, key, certs):
    certs.keys = [type("K", (), {"jwk": {"kty": "RSA", "kid": "key-1", "n": "!!", "e": "AQAB"}})()]
    r = get(client, "/api/options/meta", {HEADER: key.token()})
    assert r.status_code == 503 and r.json()["error"]["code"] == "auth_unavailable"


def test_a_manifest_missing_header_fields_is_503_not_500(client, H, results):
    rewrite_manifest(results, lambda m: m.pop("generated_at"))
    assert get(client, "/api/options/meta", H()).status_code == 503
    assert get(client, "/api/options/result", H(), strategy=STRATEGY, period=PERIOD).status_code == 503


def test_a_bad_access_setting_disables_options_but_not_the_site(monkeypatch, settings, results):
    monkeypatch.setenv("CF_ACCESS_AUD", "only-this-one-is-set")
    monkeypatch.delenv("CF_ACCESS_TEAM_DOMAIN", raising=False)
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    from mich_api.config import Settings
    cfg = dataclasses.replace(settings, options_dir=results, access=Settings().access)
    assert cfg.access is None
    with TestClient(create_app(cfg)) as c:
        assert c.get("/healthz").status_code == 200 and c.get("/api/meta").status_code == 200
        assert c.get("/api/options/meta").status_code == 503
