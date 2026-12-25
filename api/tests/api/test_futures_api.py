"""GET /api/options/futures, /futures/closes, /futures/<SYM>, /futures/<SYM>/front: the price documents, behind the same Access check as their
siblings (that matrix runs on them in test_options_api.py). Here: what is served, what is dropped, what a request can name, 503s, and new
files picked up without a restart."""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mich_api import futures as fm
from mich_api.access import AccessSettings, Verifier
from mich_api.main import create_app
from ..futures_kit import MARKETS, VERSION, board_and_details, build, build_closes, build_prices, closes_doc, market, write_json
from .access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, key, other_key  # noqa: F401  (fixtures)

BOARD, CLOSES = "/api/options/futures", "/api/options/futures/closes"
REAL = Path(os.environ.get("MICH_FUTURES_REAL", Path.home() / "data/mich/futures"))


@pytest.fixture
def folder(tmp_path):
    return build(tmp_path / "futures")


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


def get(client, path, H, **params):
    return client.get(path, params=params or None, headers=H)


# -- what is served ---------------------------------------------------------------------------------------------------
def test_every_route_is_private_json(client, H):
    for path in (BOARD, CLOSES, f"{BOARD}/ES", f"{BOARD}/ES/front"):
        r = get(client, path, H)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "private, no-store" and r.headers["content-type"] == "application/json", path


def test_the_board_is_served_as_the_job_wrote_it(client, H):
    j = get(client, BOARD, H).json()
    want, _, _ = board_and_details()
    assert j == want
    assert [m["symbol"] for m in j["markets"]] == list(MARKETS) and j["version"] == VERSION and j["groups"] == ["Stocks", "Bonds", "Commodities", "Others"]
    es = j["markets"][0]
    assert es["contract"] == "ESH27" and es["expiry"] == "2027-03" and es["price"] == 5000.25 and es["change"] == 20.25


def test_a_market_is_its_detail_document_cut_to_what_the_page_uses(client, H):
    j = get(client, f"{BOARD}/ES", H).json()
    _, details, _ = board_and_details()
    want = json.loads(json.dumps(details["ES"]))
    del want["history"]["volume"]                     # the page does not draw volume
    assert j == want
    assert [e["contract"] for e in j["expiries"]] == ["ESH27", "ESM27", "ESU27"] and j["front"] == {"first": "2026-12-08", "last": "2026-12-23"}
    assert set(j["curve"]["contracts"]) == {"ESH27", "ESM27", "ESU27"} and j["curve"]["contracts"]["ESM27"][0] is None
    assert get(client, f"{BOARD}/MES", H).json()["front"] is None and get(client, f"{BOARD}/GC", H).json()["positioning"] is None


def test_the_front_series_is_served_whole(client, H):
    j = get(client, f"{BOARD}/ES/front", H).json()
    _, _, fronts = board_and_details()
    assert j == fronts["ES"] and len(j["dates"]) == len(j["close"]) == 12


def test_the_closes_are_the_charts_only(client, H):
    j = get(client, CLOSES, H).json()
    assert set(j) == {"schema", "as_of", "markets"} and j["as_of"] == "2026-12-23" and [m["symbol"] for m in j["markets"]] == list(MARKETS)
    assert set(j["markets"][0]) == {"symbol", "dates", "close"} and len(j["markets"][0]["dates"]) == len(j["markets"][0]["close"]) == 30


def test_the_closes_keep_the_newest_when_a_market_holds_a_lot(client, H, folder):
    d = closes_doc()
    d["markets"][0] = market("ES", n=fm.MAX_CLOSES + 200)
    build_closes(folder, d)
    es = get(client, CLOSES, H).json()["markets"][0]
    assert len(es["close"]) == fm.MAX_CLOSES and es["dates"][-1] == "2026-12-23"


def test_no_warnings_or_job_internals_in_any_answer(client, H):
    for path in (BOARD, CLOSES, f"{BOARD}/ES", f"{BOARD}/ES/front"):
        text = get(client, path, H).text
        for word in ("flags", "stale", "unchanged", "bad_bars", "no_volume", "identity_basis", "dataset", "thresholds", "missing", "scores", "\"text\"",
                     "summary", "warning", "caveat", "preliminary", "final", "partial"):
            assert word not in text, (path, word)


def test_every_market_and_every_live_expiry_on_the_board_is_reachable(client, H):
    board = get(client, BOARD, H).json()
    closes = {m["symbol"] for m in get(client, CLOSES, H).json()["markets"]}
    for m in board["markets"]:
        d = get(client, f"{BOARD}/{m['symbol']}", H).json()
        assert len(d["expiries"]) == m["expiries"] and d["expiries"][0]["contract"] == m["contract"]
        assert set(d["curve"]["contracts"]) == {e["contract"] for e in d["expiries"]}
        assert get(client, f"{BOARD}/{m['symbol']}/front", H).status_code == (200 if d["front"] else 404)
        assert m["symbol"] in closes


# -- what a request can name ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", [BOARD, CLOSES, f"{BOARD}/ES", f"{BOARD}/ES/front"])
def test_an_unknown_parameter_is_422(client, H, path):
    r = get(client, path, H, chart="ES")
    assert r.status_code == 422 and r.json()["error"]["field"] == "chart"


@pytest.mark.parametrize("name", ["NOPE", "es", "Es", "E", "ES ", "..", "%2e%2e", "ES%2f..", "ES.json", "ES;ls", "0123456789ABC", "ZZZ9", "%00", "ÉS"])
def test_a_name_that_is_not_on_the_board_is_422_and_never_reaches_a_path(client, H, name):
    for suffix in ("", "/front"):
        r = client.get(f"{BOARD}/{name}{suffix}", headers=H)
        assert r.status_code in (404, 422), (name, r.status_code)       # (a name with a slash is no route at all)
        if r.status_code == 422:
            assert r.json()["error"] == {"code": "unknown_market", "message": "no such market", "field": "symbol"}


def test_the_closes_route_is_not_a_market(client, H, folder):
    d = closes_doc()
    assert get(client, f"{BOARD}/closes", H).json()["as_of"] == "2026-12-23"     # the route, not a market named closes
    assert "closes" not in {m["symbol"] for m in get(client, BOARD, H).json()["markets"]} and d


def test_a_market_the_board_does_not_list_is_unknown_even_if_its_file_exists(client, H, folder):
    _, details, _ = board_and_details()
    write_json(folder / "prices" / VERSION / "STRAY.json", {**details["ES"], "symbol": "STRAY"})
    r = client.get(f"{BOARD}/STRAY", headers=H)
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_market"


def test_a_market_without_a_front_series_is_404_not_a_file_read(client, H):
    r = client.get(f"{BOARD}/MES/front", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "no_front_series"


def test_a_front_file_the_detail_promises_but_is_missing_is_503(client, H, folder):
    (folder / "prices" / "front" / "ES.json").unlink()
    r = client.get(f"{BOARD}/ES/front", headers=H)
    assert r.status_code == 503 and r.json()["error"]["code"] == "futures_unavailable"


def test_a_front_file_the_detail_does_not_promise_is_not_served(client, H, folder):
    _, _, fronts = board_and_details()
    write_json(folder / "prices" / "front" / "MES.json", {**fronts["ES"], "symbol": "MES"})
    assert client.get(f"{BOARD}/MES/front", headers=H).status_code == 404


# -- new data without a restart ---------------------------------------------------------------------------------------
def test_new_files_are_picked_up_without_a_restart(client, H, folder):
    assert get(client, f"{BOARD}/ES", H).json()["expiries"][0]["price"] == 5000.25
    board, details, fronts = board_and_details(version="fedcba9876543210")
    details["ES"]["expiries"][0]["price"] = 5001.0
    details["ES"]["front"]["last"] = "2026-12-24"
    fronts["ES"]["dates"][-1] = "2026-12-24"
    for sym, d in details.items():
        write_json(folder / "prices" / "fedcba9876543210" / f"{sym}.json", d)
    write_json(folder / "prices" / "front" / "ES.json", fronts["ES"])
    write_json(folder / "prices" / "board.json", board)
    assert get(client, BOARD, H).json()["version"] == "fedcba9876543210"
    j = get(client, f"{BOARD}/ES", H).json()
    assert j["expiries"][0]["price"] == 5001.0 and j["version"] == "fedcba9876543210"
    assert get(client, f"{BOARD}/ES/front", H).json()["dates"][-1] == "2026-12-24"
    build_closes(folder, closes_doc(as_of="2026-12-24"))
    assert get(client, CLOSES, H).json()["as_of"] == "2026-12-24"


def test_a_front_file_rewritten_in_place_is_picked_up(client, H, folder):
    assert len(get(client, f"{BOARD}/GC/front", H).json()["dates"]) == 12
    _, _, fronts = board_and_details()
    fronts["GC"]["dates"], fronts["GC"]["close"] = fronts["GC"]["dates"][1:], fronts["GC"]["close"][1:]
    write_json(folder / "prices" / "front" / "GC.json", fronts["GC"])
    assert len(get(client, f"{BOARD}/GC/front", H).json()["dates"]) == 11


# -- 503s ------------------------------------------------------------------------------------------------------------
def _unavailable(r):
    assert r.status_code == 503 and r.json()["error"]["code"] == "futures_unavailable" and r.headers["retry-after"] == "30"


def test_missing_prices_is_503_on_every_price_route_but_the_closes_still_answer(client, H, folder):
    (folder / "prices" / "board.json").unlink()
    for path in (BOARD, f"{BOARD}/ES", f"{BOARD}/ES/front", f"{BOARD}/NOPE"):
        _unavailable(client.get(path, headers=H))
    assert get(client, CLOSES, H).status_code == 200


def test_missing_closes_is_503_and_the_prices_still_answer(client, H, folder):
    (folder / "sentiment.json").unlink()
    _unavailable(client.get(CLOSES, headers=H))
    assert get(client, BOARD, H).status_code == 200


def test_a_missing_folder_is_503_without_naming_it(client, H, settings, access, key, tmp_path):
    cfg = dataclasses.replace(settings, futures_dir=tmp_path / "nope", access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
        for path in (BOARD, CLOSES, f"{BOARD}/ES", f"{BOARD}/ES/front"):
            r = c.get(path, headers=H)
            _unavailable(r)
            assert str(tmp_path) not in r.text


def test_a_board_that_names_a_version_with_no_files_is_503(client, H, folder):
    board, _, _ = board_and_details(version="aaaaaaaaaaaaaaaa")
    write_json(folder / "prices" / "board.json", board)
    assert get(client, BOARD, H).status_code == 200
    _unavailable(client.get(f"{BOARD}/ES", headers=H))


def test_a_detail_of_another_version_or_market_is_503(client, H, folder):
    _, details, _ = board_and_details()
    write_json(folder / "prices" / VERSION / "ES.json", {**details["ES"], "version": "bbbbbbbbbbbbbbbb"})
    _unavailable(client.get(f"{BOARD}/ES", headers=H))
    write_json(folder / "prices" / VERSION / "ES.json", {**details["GC"]})
    _unavailable(client.get(f"{BOARD}/ES", headers=H))


def _bad_board():
    def b():
        return board_and_details()[0]
    d = b(); d["schema"] = 2; yield "schema", d
    d = b(); d["markets"][0]["symbol"] = d["markets"][1]["symbol"]; yield "duplicate symbol", d
    d = b(); d["markets"][0]["symbol"] = "../x"; yield "symbol with a slash", d
    d = b(); d["markets"][0]["symbol"] = "es"; yield "lowercase symbol", d
    d = b(); d["markets"][0]["price"] = float("nan"); yield "nan", d
    d = b(); d["markets"][0]["price"] = "7441.5"; yield "price as text", d
    d = b(); d["markets"][0]["price"] = 10 ** 400; yield "integer too big for a float", d
    d = b(); d["markets"][0]["price"] = 1e30; yield "absurd price", d
    d = b(); d["markets"][0]["date"] = "2026-02-30"; yield "date not on the calendar", d
    d = b(); d["markets"][0]["expiry"] = "2027-13"; yield "month 13", d
    d = b(); d["markets"][0]["volume"] = -1; yield "negative volume", d
    d = b(); d["markets"][0]["decimals"] = 2.5; yield "decimals not a whole number", d
    d = b(); del d["markets"][0]["decimals"]; yield "no decimals", d
    d = b(); d["markets"][0]["name"] = ""; yield "empty name", d
    d = b(); d["markets"] = []; yield "no markets", d
    d = b(); d["headline"] = [{"symbol": "NOPE", "group": "Stocks"}]; yield "headline", d
    d = b(); d["groups"] = []; yield "groups", d
    d = b(); d["version"] = "../../etc"; yield "version is a path", d
    d = b(); d["version"] = "ABCDEF0123456789"; yield "version in capitals", d
    d = b(); d["as_of"] = "2026-13-45"; yield "not a calendar day", d
    del d["as_of"]; yield "no as_of", d
    yield "not an object", []


@pytest.mark.parametrize("why,bad", list(_bad_board()), ids=[w for w, _ in _bad_board()])
def test_a_malformed_board_is_503_never_a_500_or_half_an_answer(client, H, folder, why, bad):
    (folder / "prices" / "board.json").write_text(json.dumps(bad))   # json.dumps writes NaN as the bare word, which the API must refuse
    _unavailable(client.get(BOARD, headers=H))
    _unavailable(client.get(f"{BOARD}/ES", headers=H))


def _bad_detail():
    def d0():
        return board_and_details()[1]["ES"]
    d = d0(); d["expiries"] = []; yield "no expiries", d
    d = d0(); d["most_active"] = "XXH27"; yield "most active not an expiry", d
    d = d0(); d["expiries"][1]["contract"] = d["expiries"][0]["contract"]; yield "duplicate contract", d
    d = d0(); d["history"]["close"].pop(); yield "history lengths", d
    d = d0(); d["history"]["dates"][0] = "yesterday"; yield "history date", d
    d = d0(); d["curve"]["contracts"]["ESM27"].pop(); yield "curve lengths", d
    d = d0(); d["curve"]["contracts"]["ESM27"][1] = "x"; yield "curve value", d
    d = d0(); d["positioning"]["net_pct"] = "12"; yield "positioning", d
    d = d0(); d["front"] = {"first": "2026-12-08"}; yield "front without last", d
    d = d0(); d["history"]["close"][0] = 10 ** 400; yield "integer too big for a float", d
    d = d0(); d["symbol"] = "GC"; yield "another market's document", d
    d = d0(); d["expiries"] = [dict(d["expiries"][0], contract=f"C{i}") for i in range(fm.MAX_EXPIRIES + 1)]; yield "too many expiries", d
    yield "not an object", []


@pytest.mark.parametrize("why,bad", list(_bad_detail()), ids=[w for w, _ in _bad_detail()])
def test_a_malformed_detail_is_503_and_the_rest_still_answer(client, H, folder, why, bad):
    (folder / "prices" / VERSION / "ES.json").write_text(json.dumps(bad))
    _unavailable(client.get(f"{BOARD}/ES", headers=H))
    assert get(client, f"{BOARD}/GC", H).status_code == 200 and get(client, BOARD, H).status_code == 200


def _bad_front():
    def f0():
        return board_and_details()[2]["ES"]
    d = f0(); d["close"].pop(); yield "lengths", d
    d = f0(); d["dates"][0] = "2026-02-30"; yield "date", d
    d = f0(); d["symbol"] = "GC"; yield "another market", d
    d = f0(); d["dates"], d["close"] = [], []; yield "empty", d
    d = f0(); d["close"][0] = float("inf"); yield "infinity", d
    yield "not an object", []


@pytest.mark.parametrize("why,bad", list(_bad_front()), ids=[w for w, _ in _bad_front()])
def test_a_malformed_front_is_503(client, H, folder, why, bad):
    (folder / "prices" / "front" / "ES.json").write_text(json.dumps(bad))
    _unavailable(client.get(f"{BOARD}/ES/front", headers=H))
    assert get(client, f"{BOARD}/ES", H).status_code == 200


def _bad_closes():
    def c():
        return closes_doc()
    d = c(); d["schema"] = 2; yield "schema", d
    d = c(); d["markets"][0]["chart"]["close"].pop(); yield "chart lengths", d
    d = c(); d["markets"][0]["chart"]["dates"][0] = "2026-02-30"; yield "chart day not on the calendar", d
    d = c(); d["markets"][0]["chart"]["close"][0] = 1e30; yield "absurd close", d
    d = c(); d["markets"][0]["chart"]["close"][0] = 10 ** 400; yield "integer too big for a float", d
    d = c(); d["markets"][1]["symbol"] = d["markets"][0]["symbol"]; yield "duplicate symbol", d
    d = c(); d["markets"] = []; yield "no markets", d
    d = c(); d["as_of"] = "2026-13-45"; yield "as_of", d
    d = c(); del d["markets"][0]["chart"]; yield "no chart", d
    yield "not an object", []


@pytest.mark.parametrize("why,bad", list(_bad_closes()), ids=[w for w, _ in _bad_closes()])
def test_malformed_closes_are_503(client, H, folder, why, bad):
    (folder / "sentiment.json").write_text(json.dumps(bad))
    _unavailable(client.get(CLOSES, headers=H))


def test_garbage_and_oversize_files_are_503_and_a_good_one_comes_back(client, H, folder, monkeypatch):
    for path, name in ((folder / "prices" / "board.json", BOARD), (folder / "sentiment.json", CLOSES)):
        good = path.read_bytes()
        path.write_text("{not json")
        _unavailable(client.get(name, headers=H))
        path.write_bytes(good)
        assert client.get(name, headers=H).status_code == 200
    monkeypatch.setattr(fm, "MAX_BOARD_BYTES", 100)
    build_prices(folder, version="1111111111111111")
    _unavailable(client.get(BOARD, headers=H))


def test_a_bad_file_never_leaves_the_older_one_being_served(client, H, folder):
    assert client.get(f"{BOARD}/ES", headers=H).status_code == 200
    (folder / "prices" / VERSION / "ES.json").write_text("{")
    _unavailable(client.get(f"{BOARD}/ES", headers=H))
    build_prices(folder)
    assert client.get(f"{BOARD}/ES", headers=H).status_code == 200


def test_a_symlink_in_the_folder_is_not_followed(client, H, folder, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text((folder / "prices" / VERSION / "ES.json").read_text())
    (folder / "prices" / VERSION / "ES.json").unlink()
    (folder / "prices" / VERSION / "ES.json").symlink_to(outside)
    _unavailable(client.get(f"{BOARD}/ES", headers=H))


def test_a_pipe_in_place_of_a_file_is_refused_and_does_not_block_the_next_read(client, H, folder):
    path = folder / "sentiment.json"
    saved = path.read_bytes()
    path.unlink()
    os.mkfifo(path)
    _unavailable(client.get(CLOSES, headers=H))       # would hang here if the pipe were opened
    assert client.get(BOARD, headers=H).status_code == 200      # and the others still answer
    path.unlink()
    path.write_bytes(saved)
    assert client.get(CLOSES, headers=H).status_code == 200


def test_a_headline_symbol_listed_twice_is_served_once(client, H, folder):
    board, _, _ = board_and_details()
    board["headline"] = board["headline"] + [board["headline"][0]]
    write_json(folder / "prices" / "board.json", board)
    assert [h["symbol"] for h in get(client, BOARD, H).json()["headline"]] == ["ES", "ZN", "GC"]


def test_a_market_the_vendor_adds_later_is_served(client, H, folder):
    board, details, _ = board_and_details()
    new = {**details["GC"], "symbol": "ZZNEW", "name": "ZZNEW", "group": "Metals-and-more", "subgroup": "Odd things"}
    board["markets"].append({k: v for k, v in {**board["markets"][-1], **{k: new[k] for k in ("symbol", "name", "group", "subgroup")}}.items()})
    write_json(folder / "prices" / VERSION / "ZZNEW.json", new)
    write_json(folder / "prices" / "board.json", board)
    assert "ZZNEW" in {m["symbol"] for m in get(client, BOARD, H).json()["markets"]}
    assert get(client, f"{BOARD}/ZZNEW", H).json()["group"] == "Metals-and-more"


def test_the_cache_stays_small_and_still_answers_every_market(folder):
    board, details, _ = board_and_details()
    for i in range(fm.CACHED_DOCUMENTS + 30):
        sym = f"X{i:03d}"
        board["markets"].append({**board["markets"][0], "symbol": sym, "name": sym, "main": None, "relation": None})
        write_json(folder / "prices" / VERSION / f"{sym}.json", {**details["MES"], "symbol": sym, "name": sym, "main": None, "relation": None})
    write_json(folder / "prices" / "board.json", board)
    store = fm.FuturesStore(folder)
    for m in board["markets"]:
        assert json.loads(store.detail(m["symbol"]))["symbol"] == m["symbol"]
    assert len(store._cache) <= fm.CACHED_DOCUMENTS + 2
    assert json.loads(store.board())["version"] == VERSION        # the board stays cached however many markets were opened
    assert folder / "prices" / "board.json" in store._cache


# -- the real folder ---------------------------------------------------------------------------------------------------
def _real_board_is_current() -> bool:
    try:
        return "decimals" in json.loads((REAL / "prices" / "board.json").read_text())["markets"][0]
    except (OSError, ValueError, KeyError, IndexError):
        return False


@pytest.mark.skipif(not _real_board_is_current(), reason="no futures prices on this machine, or written by a job older than this API (the next nightly run rewrites them)")
def test_the_real_board_and_every_market_pass_and_keep_every_expiry():
    s = fm.FuturesStore(REAL)
    board = json.loads(s.board())
    raw = json.loads((REAL / "prices" / "board.json").read_text())
    assert [m["symbol"] for m in board["markets"]] == [m["symbol"] for m in raw["markets"]] and len(board["markets"]) > 100
    for m in board["markets"]:
        d = json.loads(s.detail(m["symbol"]))
        rows = json.loads((REAL / "prices" / board["version"] / f"{m['symbol']}.json").read_text())["expiries"]
        assert [e["contract"] for e in d["expiries"]] == [e["contract"] for e in rows] and d["expiries"][0]["contract"] == m["contract"] or d["most_active"] == m["contract"]
        assert len(d["expiries"]) == m["expiries"]
        if d["front"]:
            f = json.loads(s.front(m["symbol"]))
            assert f["dates"][0] == d["front"]["first"] and f["dates"][-1] == d["front"]["last"]


@pytest.mark.skipif(not (REAL / "sentiment.json").exists(), reason="no futures data on this machine")
def test_the_real_closes_pass_and_keep_every_symbol():
    raw = json.loads((REAL / "sentiment.json").read_bytes())
    out = json.loads(fm.FuturesStore(REAL).closes())
    assert [m["symbol"] for m in out["markets"]] == [m["symbol"] for m in raw["markets"]]
    assert len(json.dumps(out)) < len(json.dumps(raw))


COMPOSE = Path(__file__).resolve().parents[3] / "deploy" / "compose.example.yaml"


@pytest.mark.skipif(not COMPOSE.exists(), reason="deploy/ is not in this checkout (the Docker test stage)")
def test_the_compose_example_mounts_the_folder_read_only_and_holds_no_vendor_key():
    text = COMPOSE.read_text()
    assert "MARKETPARQUET" not in text.upper() and "FINZDATA" not in text.upper()      # the keys stay on the host with the job
    assert "/data/mich/futures:ro" in text              # a folder, read-only (a single-file mount would miss the job's rename)
    assert "MICH_FUTURES_DIR" in text
