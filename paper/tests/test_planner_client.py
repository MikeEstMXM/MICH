from __future__ import annotations

import itertools
import json

import pytest

from mich_paper import config
from mich_paper.alpaca import AlpacaClient, AlpacaError, DuplicateClientOrderId, NotFound, parse_occ, to_compact, to_padded
from mich_paper.market import Quote
from mich_paper.planner import (coverage_problems, make_cid, net, option_limit, pieces_for, split_fill, stock_limit,
                                account_coverage_ok)


# ---- netting and the split ------------------------------------------------------------------------------------------
def test_net_cancels_opposite_requests_and_drops_zero():
    r = net({1: {"A": 3, "B": 2}, 2: {"A": -3, "B": -1, "C": 1}})
    assert r == {"B": {1: 2, 2: -1}, "C": {2: 1}}  # A nets to zero: nothing is sent for it


def test_split_full_fill_returns_requests():
    assert split_fill({1: 3, 2: -1}, 2) == {1: 3, 2: -1}


def test_split_partial_is_pro_rata_and_adds_up():
    out = split_fill({1: 6, 2: 3, 3: 1}, 5)       # net 10, half filled
    assert sum(out.values()) == 5
    assert out == {1: 3, 2: 2, 3: 0} or sum(out.values()) == 5 and all(0 <= out[b] <= r for b, r in {1: 6, 2: 3, 3: 1}.items())
    assert out[1] == 3 and out[2] in (1, 2)


def test_split_sells_and_offsets():
    # net -5, 2 of 5 sold externally: the buyer is crossed against the sellers (whole request, +1), so the sellers' parts add up to -3
    out = split_fill({1: -4, 2: -2, 3: 1}, -2)
    assert out == {1: -2, 2: -1, 3: 1} and sum(out.values()) == -2


def test_split_properties_over_many_mixed_sign_requests():
    import random
    rnd = random.Random(7)
    done = 0
    for _ in range(20_000):
        reqs = {b: rnd.randint(-12, 12) for b in range(1, rnd.randint(2, 6))}
        n = sum(reqs.values())
        if n == 0:
            continue
        filled = rnd.randint(1, abs(n)) * (1 if n > 0 else -1)
        out = split_fill(reqs, filled)
        assert sum(out.values()) == filled, (reqs, filled, out)
        for b, q in out.items():
            assert abs(q) <= abs(reqs[b]) and (q == 0 or (q > 0) == (reqs[b] > 0)), (reqs, filled, out)
        done += 1
    assert done > 10_000


def test_split_incremental_never_overfills_mixed_signs():
    from mich_paper.planner import incremental_split
    reqs = {1: -12, 2: 5, 3: 5}                        # the reviewer's wedge case
    booked: dict[int, int] = {}
    total = 0
    for step in (-1, -1):
        part = incremental_split(reqs, booked, total + step, total)
        for b, q in part.items():
            booked[b] = booked.get(b, 0) + q
        total += step
        assert sum(booked.values()) == total and all(abs(booked[b]) <= abs(reqs[b]) for b in booked)


def test_split_rejects_overfill_and_wrong_sign():
    with pytest.raises(ValueError):
        split_fill({1: 2}, 3)
    with pytest.raises(ValueError):
        split_fill({1: 2}, -1)


# ---- coverage -------------------------------------------------------------------------------------------------------
def test_coverage_each_book_by_its_own_shares():
    ok = {1: {"SPY": 100, "SPY270115C00725000": -1}}
    assert coverage_problems(ok) == {}
    bad = {1: {"SPY": 100, "SPY270115C00725000": -1}, 2: {"SPY": 0, "SPY270115C00725000": -1}}
    assert list(coverage_problems(bad)) == [2]            # book 1's shares do not cover book 2's call
    assert 1 not in coverage_problems(bad)
    assert 1 in coverage_problems({1: {"SPY": 99, "SPY270115C00725000": -1}})
    assert 1 in coverage_problems({1: {"SPY": -5}})
    assert coverage_problems({1: {"SPY": 100, "SPY270115P00600000": -1}}) == {}   # short puts are not calls


def test_account_coverage():
    assert account_coverage_ok({"SPY": 200, "SPY270115C00725000": -2})
    assert not account_coverage_ok({"SPY": 100, "SPY270115C00725000": -2})


# ---- ids, pieces, prices --------------------------------------------------------------------------------------------
def test_cid_is_deterministic_and_short():
    a = make_cid("2026-12-14", "k3f9", 12, "C2", 3)
    assert a == make_cid("2026-12-14", "k3f9", 12, "C2", 3) == "mich-20261214-k3f9-r12-C2-03"
    assert make_cid("2026-12-14", "zzzz", 12, "C2", 3) != a and len(make_cid("2026-12-14", "k3f9", 123456, "C1", 99, "b")) <= 48


def test_pieces_split_close_and_open():
    # account long 2 puts, net sell 3: close 2, open (short) 1
    out = pieces_for("SPY270115P00600000", {1: -2, 2: -1}, 2)
    assert [(p.phase, p.intent, p.qty) for p in out] == [("A", "sell_to_close", 2), ("C2", "sell_to_open", 1)]
    assert sum(sum(p.requests.values()) for p in out) == -3
    assert [(p.phase, p.intent) for p in pieces_for("SPY270115C00725000", {1: -1}, 0)] == [("C2", "sell_to_open")]
    assert [(p.phase, p.intent) for p in pieces_for("SPY270115C00725000", {1: 1}, -1)] == [("A", "buy_to_close")]
    assert pieces_for("SPY", {1: 100}, 0)[0].phase == "B"


def test_option_limit_between_mid_and_touch_never_past_it():
    q = Quote(1.00, 1.10, 1.05)
    buy, _ = option_limit("buy", q, 0.5, 0.25)
    sell, _ = option_limit("sell", q, 0.5, 0.25)
    assert 1.05 <= buy <= 1.10 and 1.00 <= sell <= 1.05
    assert option_limit("buy", q, 1.0, 0.25)[0] == 1.10 and option_limit("sell", q, 1.0, 0.25)[0] == 1.00
    assert option_limit("buy", Quote(0, 0, 1), 0.5, 0.25)[0] is None
    assert option_limit("buy", Quote(1.0, 3.0, 2), 0.5, 0.25)[0] is None   # too wide
    assert option_limit("buy", Quote(0.0, 0.05, 0.02), 0.5, 0.25)[0] == 0.05  # buying back a worthless short


def test_stock_limit_cap():
    q = Quote(700.0, 700.1, 700)
    assert stock_limit("buy", q, 0.001)[0] == 700.81 and stock_limit("sell", q, 0.001)[0] == 699.3
    assert stock_limit("buy", None, 0.001)[0] is None and stock_limit("buy", Quote(690, 700, 0), 0.001)[0] is None


# ---- OCC helpers ----------------------------------------------------------------------------------------------------
def test_occ_roundtrip():
    p = parse_occ("SPY261231C00725000")
    assert p == {"root": "SPY", "expiration": "2026-12-31", "type": "call", "strike": 725.0}
    assert to_padded("SPY261231C00725000") == "SPY   261231C00725000" and to_compact("SPY   261231C00725000") == "SPY261231C00725000"
    assert parse_occ("SPY") is None


# ---- Alpaca client --------------------------------------------------------------------------------------------------
def _client(responses, sleeps=None):
    it = iter(responses)
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, body, timeout))
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r

    c = AlpacaClient("PKTEST", "secret", transport=transport, sleep=(sleeps.append if sleeps is not None else lambda s: None))
    return c, calls


def test_client_retries_get_on_5xx_and_network_error():
    sleeps: list = []
    c, calls = _client([(503, b"{}"), OSError("boom"), (200, b'{"account_number":"PA1"}')], sleeps)
    assert c.get_account()["account_number"] == "PA1"
    assert len(calls) == 3 and len(sleeps) == 2 and all(call[3] == 15.0 for call in calls)  # timeout on every call


def test_client_gives_up_after_retries():
    c, calls = _client([(500, b"{}")] * 10)
    with pytest.raises(AlpacaError):
        c.get_account()
    assert len(calls) == 4


def test_client_duplicate_cid_is_its_own_error_and_not_retried():
    c, calls = _client([(422, json.dumps({"code": 40010001, "message": "client_order_id must be unique"}).encode())])
    with pytest.raises(DuplicateClientOrderId):
        c.submit_order({"client_order_id": "x", "symbol": "SPY"})
    assert len(calls) == 1


def test_client_order_retry_reuses_the_same_body():
    ok = json.dumps({"id": "1"}).encode()
    c, calls = _client([(504, b""), (200, ok)])
    c.submit_order({"client_order_id": "mich-1", "symbol": "SPY", "qty": "1"})
    assert calls[0][2] == calls[1][2] and b"mich-1" in calls[0][2]


def test_client_other_4xx_is_not_retried_and_404_is_notfound():
    c, calls = _client([(403, b'{"message":"forbidden"}')])
    with pytest.raises(AlpacaError) as e:
        c.get_account()
    assert e.value.status == 403 and len(calls) == 1
    c, _ = _client([(404, b'{"message":"order not found"}')])
    with pytest.raises(NotFound):
        c.get_order("x")


def test_order_needs_a_client_order_id():
    c, _ = _client([])
    with pytest.raises(ValueError):
        c.submit_order({"symbol": "SPY"})


# ---- paper-only guard -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("url", ["https://api.alpaca.markets", "http://paper-api.alpaca.markets", "https://paper-api.alpaca.markets.evil.com",
                                 "https://evil.com@paper-api.alpaca.markets/x", "https://paper-api.alpaca.markets:8443", "https://example.com"])
def test_non_paper_urls_refused(url):
    with pytest.raises(config.ConfigError):
        config.assert_paper_url(url)
    with pytest.raises(config.ConfigError):
        AlpacaClient("PKTEST", "s", base_url=url)


def test_paper_url_ok_and_live_key_refused_and_repr_has_no_secret():
    assert config.assert_paper_url("https://paper-api.alpaca.markets") == "https://paper-api.alpaca.markets"
    with pytest.raises(config.ConfigError):
        AlpacaClient("AKLIVEKEY", "s")
    assert "secretvalue" not in repr(AlpacaClient("PKTEST", "secretvalue"))


def test_environment_that_asks_for_live_is_refused():
    for env in ({"ALPACA_BASE_URL": "https://api.alpaca.markets"}, {"APCA_API_BASE_URL": "https://api.alpaca.markets"},
                {"ALPACA_PAPER_TRADE": "false"}):
        with pytest.raises(config.ConfigError):
            config.assert_paper_environment(env)
    config.assert_paper_environment({"ALPACA_BASE_URL": "https://paper-api.alpaca.markets", "ALPACA_PAPER_TRADE": "true"})


def test_keys_from_env_file_and_live_key_refused(tmp_path):
    f = tmp_path / "k.env"
    f.write_text("ALPACA_API_KEY=PKABC\nALPACA_SECRET_KEY='sec'\n")
    assert config.load_keys({}, str(f)) == ("PKABC", "sec")
    f.write_text("ALPACA_API_KEY=AKLIVE\nALPACA_SECRET_KEY=s\n")
    with pytest.raises(config.ConfigError):
        config.load_keys({}, str(f))
    with pytest.raises(config.ConfigError):
        config.load_keys({}, str(tmp_path / "missing.env"))


def test_last_round_goes_a_hair_through_the_touch_but_never_far():
    q = Quote(5.53, 5.70, 5.6)
    assert option_limit("sell", q, 1.0, 0.25, through=True)[0] == 5.47      # 1 % of the mid (5.6 cents) below the bid
    assert option_limit("buy", q, 1.0, 0.25, through=True)[0] == 5.76
    big = Quote(100.0, 100.2, 100.1)
    assert option_limit("sell", big, 1.0, 0.25, through=True)[0] == 98.99   # 1 % of the mid below the bid, within the 2 % cap
    assert option_limit("sell", big, 1.0, 0.25)[0] == 100.0                 # not through the touch before the last round
