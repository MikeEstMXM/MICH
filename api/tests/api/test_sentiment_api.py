"""GET /api/options/sentiment: the futures sentiment document, behind the same Access check as its siblings (that matrix runs on it in
test_options_api.py). Here: what is served, what is dropped, 503s, and a new file picked up without a restart."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mich_api import sentiment as sm
from mich_api.access import AccessSettings, Verifier
from mich_api.main import create_app
from ..sentiment_kit import NINE, build, doc, market
from .access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, key, other_key  # noqa: F401  (fixtures)

PATH = "/api/options/sentiment"
REAL = Path(os.environ.get("MICH_FUTURES_REAL", Path.home() / "data/mich/futures"))


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "futures"
    build(d)
    return d


@pytest.fixture
def access():
    return AccessSettings(team_domain=TEAM, aud=AUD, allowed_emails=frozenset({OWNER}))


@pytest.fixture
def client(settings, folder, access, key):
    cfg = dataclasses.replace(settings, futures_dir=folder, access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
        yield c


@pytest.fixture
def H(key):
    return {HEADER: key.token()}


def test_serves_the_document_private_and_trimmed(client, H):
    r = client.get(PATH, headers=H)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store" and r.headers["content-type"] == "application/json"
    j = r.json()
    assert j["as_of"] == "2026-12-23" and j["positioning_as_of"] == "2026-12-21" and j["groups"] == ["Stocks", "Bonds", "Commodities", "Others"]
    assert j["summary"] == {"state": "mixed", "lean": 0.0, "inputs": {s: "flat" for s in NINE}}
    assert len(j["markets"]) == 12 and [h["symbol"] for h in j["headline"]] == list(NINE)
    es = next(m for m in j["markets"] if m["symbol"] == "ES")
    assert set(es) == {"symbol", "name", "group", "subgroup", "etf", "main", "headline", "last_date", "moves", "trend", "positioning", "chart"}
    assert es["etf"] == "SPY" and es["moves"] == {"d1": 0.5, "d5": -1.25, "d21": 3.0} and len(es["chart"]["dates"]) == len(es["chart"]["close"]) == 60
    assert set(es["positioning"]) == {"side", "net_pct", "percentile", "change_pts", "report_date", "participant"}
    assert next(m for m in j["markets"] if m["symbol"] == "MES")["main"] == "ES"


def test_no_warnings_or_job_internals_in_the_answer(client, H):
    text = client.get(PATH, headers=H).text
    for word in ("flags", "stale", "unchanged", "bad_bars", "no_volume", "identity_basis", "dataset", "thresholds", "missing", "scores", "\"text\"", "warning", "caveat"):
        assert word not in text, word


def test_the_unknown_parameter_is_422(client, H):
    r = client.get(PATH, params={"chart": "ES"}, headers=H)
    assert r.status_code == 422 and r.json()["error"]["field"] == "chart"


def test_a_new_file_is_picked_up_without_a_restart(client, H, folder):
    assert client.get(PATH, headers=H).json()["as_of"] == "2026-12-23"
    d = doc(as_of="2026-12-24")
    build(folder, d)
    assert client.get(PATH, headers=H).json()["as_of"] == "2026-12-24"


def test_unavailable_state_and_missing_funds_are_served_as_they_are(client, H, folder):
    d = doc(positioning_as_of=None, summary={"state": "unavailable", "lean": None, "inputs": {"ES": None}})
    for m in d["markets"]:
        m["positioning"] = None
    build(folder, d)
    j = client.get(PATH, headers=H).json()
    assert j["positioning_as_of"] is None and j["summary"] == {"state": "unavailable", "lean": None, "inputs": {"ES": None}}


def test_missing_file_or_folder_is_503(client, H, folder, settings, access, key, tmp_path):
    (folder / "sentiment.json").unlink()
    r = client.get(PATH, headers=H)
    assert r.status_code == 503 and r.json()["error"]["code"] == "sentiment_unavailable" and r.headers["retry-after"] == "30"
    assert str(folder) not in r.text
    cfg = dataclasses.replace(settings, futures_dir=tmp_path / "nope", access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
        assert c.get(PATH, headers=H).status_code == 503


def _bad_docs():
    d = doc(); d["schema"] = 2; yield "schema", d
    d = doc(); d["markets"][0]["symbol"] = d["markets"][1]["symbol"]; yield "duplicate symbol", d
    d = doc(); d["markets"][0]["trend"] = "sideways"; yield "trend", d
    d = doc(); d["markets"][0]["moves"]["d1"] = float("nan"); yield "nan", d
    d = doc(); d["markets"][0]["chart"]["close"].pop(); yield "chart lengths", d
    d = doc(); d["markets"][0]["chart"]["dates"][0] = "yesterday"; yield "chart date", d
    d = doc(); d["markets"][0]["last_date"] = None; yield "last date", d
    d = doc(); d["markets"][0]["positioning"]["net_pct"] = "12"; yield "net", d
    d = doc(); d["markets"] = []; yield "no markets", d
    d = doc(); d["summary"]["state"] = "great"; yield "state", d
    d = doc(); d["summary"]["lean"] = None; yield "lean missing", d
    d = doc(); d["headline"] = [{"symbol": "NOPE", "group": "Stocks"}]; yield "headline", d
    d = doc(); d["groups"] = []; yield "groups", d
    d = doc(); del d["summary"]; yield "no summary", d
    d = doc(); d["markets"][0]["moves"]["d1"] = 10 ** 400; yield "integer too big for a float", d
    d = doc(); d["summary"]["lean"] = 10 ** 400; yield "lean too big for a float", d
    d = doc(); d["markets"][0]["chart"]["close"][0] = 1e30; yield "absurd close", d
    d = doc(); d["as_of"] = "2026-13-45"; yield "not a calendar day", d
    d = doc(); d["markets"][0]["chart"]["dates"][0] = "2026-02-30"; yield "chart day not on the calendar", d
    yield "not an object", []


@pytest.mark.parametrize("why,bad", list(_bad_docs()), ids=[w for w, _ in _bad_docs()])
def test_a_malformed_document_is_503_never_a_500_or_half_an_answer(client, H, folder, why, bad):
    path = folder / "sentiment.json"
    path.write_text(json.dumps(bad))   # json.dumps writes NaN as the bare word, which the API must refuse
    assert client.get(PATH, headers=H).status_code == 503, why


def test_garbage_and_oversize_files_are_503(client, H, folder, monkeypatch):
    (folder / "sentiment.json").write_text("{not json")
    assert client.get(PATH, headers=H).status_code == 503
    build(folder)
    assert client.get(PATH, headers=H).status_code == 200
    monkeypatch.setattr(sm, "MAX_BYTES", 100)
    build(folder, doc(version="x"))
    assert client.get(PATH, headers=H).status_code == 503


def test_a_bad_file_never_leaves_the_older_one_being_served(client, H, folder):
    assert client.get(PATH, headers=H).status_code == 200
    (folder / "sentiment.json").write_text("{")
    assert client.get(PATH, headers=H).status_code == 503
    build(folder)
    assert client.get(PATH, headers=H).status_code == 200


def test_a_headline_symbol_listed_twice_is_served_once(client, H, folder):
    d = doc()
    d["headline"] = d["headline"] + [d["headline"][0]]
    build(folder, d)
    assert [h["symbol"] for h in client.get(PATH, headers=H).json()["headline"]] == list(NINE)


def test_a_symbol_the_vendor_adds_later_is_served(client, H, folder):
    d = doc()
    d["markets"].append(market("ZZNEW", group="Metals-and-more", subgroup="Odd things", name="ZZNEW"))
    build(folder, d)
    j = client.get(PATH, headers=H).json()
    assert "ZZNEW" in {m["symbol"] for m in j["markets"]}


@pytest.mark.skipif(not (REAL / "sentiment.json").exists(), reason="no futures data on this machine")
def test_the_real_file_passes_and_keeps_every_symbol():
    raw = json.loads((REAL / "sentiment.json").read_bytes())
    out = sm.shape(raw)
    assert [m["symbol"] for m in out["markets"]] == [m["symbol"] for m in raw["markets"]]
    assert len(json.dumps(out)) < len(json.dumps(raw))


COMPOSE = Path(__file__).resolve().parents[3] / "deploy" / "compose.example.yaml"


@pytest.mark.skipif(not COMPOSE.exists(), reason="deploy/ is not in this checkout (the Docker test stage)")
def test_the_compose_example_mounts_the_folder_read_only_and_holds_no_vendor_key():
    text = COMPOSE.read_text()
    assert "MARKETPARQUET" not in text.upper()          # the key stays on the host with the job
    assert "/data/mich/futures:ro" in text              # a folder, read-only (a single-file mount would miss the job's rename)
    assert "MICH_FUTURES_DIR" in text
