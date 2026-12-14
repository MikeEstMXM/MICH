"""The private paper-trading routes: Access JWT + owner email on every call, validation, and the spool hand-off to the trader."""
from __future__ import annotations

import dataclasses
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from mich_api import paper as paper_mod
from mich_api.access import AccessSettings, Verifier
from mich_api.main import create_app
from .access_kit import AUD, HEADER, OWNER, TEAM, Certs, Clock, Key, key, other_key  # noqa: F401  (fixtures)

ALLOWED = frozenset({OWNER})
NOW = lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731


def state(**over):
    st = {
        "schema": 1, "generated_at": NOW(), "status": {"state": "ok", "needs_reinit": False, "out_of_sync": False},
        "unallocated": 100_000.0,
        "strategies": {"SPY_30D_95_110_COLLAR": {"label": "Collar 95/110", "defaults": {"target_dte": 30}},
                       "CONDITIONAL_BXMC": {"label": "Conditional covered call", "defaults": {"target_dte": 35}}},
        "minimums": {"as_of": NOW(), "spot": 700.0, "strategies": {"SPY_30D_95_110_COLLAR": {"amount": 72_000.0},
                                                                    "CONDITIONAL_BXMC": {"amount": 142_000.0}}},
        "books": [{"id": 3, "code": "SPY_30D_95_110_COLLAR", "status": "running"}, {"id": 4, "code": "X", "status": "stopped"}],
    }
    st.update(over)
    return st


@pytest.fixture
def pdir(tmp_path):
    d = tmp_path / "paper"
    (d / "public" / "commands").mkdir(parents=True)
    (d / "inbox").mkdir()
    return d


def write_state(pdir, **over):
    (pdir / "public" / "state.json").write_text(json.dumps(state(**over)))


@pytest.fixture
def access():
    return AccessSettings(team_domain=TEAM, aud=AUD, allowed_emails=ALLOWED)


@pytest.fixture
def client(settings, pdir, access, key):
    cfg = dataclasses.replace(settings, paper_dir=pdir, access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
        yield c


@pytest.fixture
def H(key):
    return lambda **claims: {HEADER: key.token(**claims)}


def inbox_files(pdir):
    return sorted(p for p in os.listdir(pdir / "inbox") if p.endswith(".json"))


class FakeTrader:
    """Answers command files the way the real trader does: reads inbox/<id>.json, writes public/commands/<id>.json."""

    def __init__(self, pdir, reply):
        self.pdir, self.reply, self.seen, self._stop = pdir, reply, [], False
        self.t = threading.Thread(target=self.loop, daemon=True)
        self.t.start()

    def loop(self):
        while not self._stop:
            for n in inbox_files(self.pdir):
                p = self.pdir / "inbox" / n
                try:
                    cmd = json.loads(p.read_text())
                except (OSError, ValueError):
                    continue
                p.unlink()
                self.seen.append(cmd)
                (self.pdir / "public" / "commands" / n).write_text(json.dumps({"id": cmd["id"], **self.reply(cmd)}))
            time.sleep(0.02)

    def stop(self):
        self._stop = True
        self.t.join(2)


@pytest.fixture
def trader(pdir):
    made = []

    def make(reply):
        t = FakeTrader(pdir, reply)
        made.append(t)
        return t

    yield make
    for t in made:
        t.stop()


POST = "/api/options/paper/start"


def post(client, path, body, headers, **kw):
    return client.post(path, content=json.dumps(body), headers={"content-type": "application/json", **headers}, **kw)


# ---- who may call --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("method,path", [("get", "/api/options/paper"), ("post", "/api/options/paper/start"),
                                         ("post", "/api/options/paper/stop"), ("post", "/api/options/paper/reinit")])
def test_every_paper_route_needs_the_owner(client, pdir, H, method, path, other_key):
    write_state(pdir)
    call = lambda h: client.request(method.upper(), path, headers={"content-type": "application/json", **h}, content=b"{}")  # noqa: E731
    assert call({}).status_code == 401
    assert call(H(email="stranger@example.com")).status_code == 403
    assert call({HEADER: other_key.token()}).status_code == 401           # signed by someone else's key
    assert inbox_files(pdir) == []                                          # nothing was handed to the trader


def test_not_configured_means_503(settings, access, key, H):
    cfg = dataclasses.replace(settings, paper_dir=None, access=access)
    with TestClient(create_app(cfg, Verifier(access, fetch=Certs(key), clock=Clock()))) as c:
        r = c.get("/api/options/paper", headers=H())
        assert r.status_code == 503 and r.json()["error"]["code"] == "paper_unavailable"


# ---- GET -----------------------------------------------------------------------------------------------------------
def test_get_serves_the_snapshot_privately_with_trader_liveness(client, pdir, H):
    write_state(pdir)
    r = client.get("/api/options/paper", headers=H())
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    j = r.json()
    assert j["unallocated"] == 100_000.0 and j["trader"]["alive"] is True and j["books"][0]["id"] == 3
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_state(pdir, generated_at=old)
    assert client.get("/api/options/paper", headers=H()).json()["trader"]["alive"] is False


def test_get_without_a_snapshot_or_with_a_broken_one_is_503(client, pdir, H):
    assert client.get("/api/options/paper", headers=H()).status_code == 503
    (pdir / "public" / "state.json").write_text("{not json")
    assert client.get("/api/options/paper", headers=H()).status_code == 503


def test_get_rejects_unknown_parameters(client, pdir, H):
    write_state(pdir)
    assert client.get("/api/options/paper?x=1", headers=H()).status_code == 422


# ---- start ---------------------------------------------------------------------------------------------------------
def test_start_writes_a_command_the_trader_answers(client, pdir, H, trader):
    write_state(pdir)
    t = trader(lambda c: {"status": "accepted", "message": "started", "result": {"book": 7, "amount": 72_000.0}})
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR", "settings": {"target_dte": 45}, "amount": 80_000}, H())
    assert r.status_code == 200 and r.json()["book"] == 7 and r.json()["status"] == "accepted"
    cmd = t.seen[0]
    assert cmd["type"] == "start" and cmd["strategy"] == "SPY_30D_95_110_COLLAR" and cmd["amount"] == 80_000
    assert cmd["settings"] == {"target_dte": 45} and cmd["requested_by"] == OWNER
    assert set(cmd) == {"type", "strategy", "settings", "amount", "id", "requested_by", "ts"}      # nothing else passes through


def test_start_without_amount_leaves_the_default_to_the_trader(client, pdir, H, trader):
    write_state(pdir)
    t = trader(lambda c: {"status": "accepted", "result": {"book": 1}})
    assert post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, H()).status_code == 200
    assert "amount" not in t.seen[0]


@pytest.mark.parametrize("body,code,field", [
    ({"strategy": "NOPE"}, "invalid_strategy", "strategy"),
    ({"strategy": "../../etc"}, "invalid_strategy", "strategy"),
    ({}, "invalid_strategy", "strategy"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "amount": 1000}, "below_minimum", "amount"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "amount": 150_000}, "not_enough_cash", "amount"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "amount": "lots"}, "invalid_amount", "amount"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "amount": True}, "invalid_amount", "amount"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "amount": -5}, "invalid_amount", "amount"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "settings": [1]}, "invalid_settings", "settings"),
    ({"strategy": "SPY_30D_95_110_COLLAR", "evil": 1}, "unknown_field", "evil"),
])
def test_start_422_names_the_field_and_writes_nothing(client, pdir, H, body, code, field):
    write_state(pdir)
    r = post(client, POST, body, H())
    e = r.json()["error"]
    assert r.status_code == 422 and e["code"] == code and e["field"] == field
    assert inbox_files(pdir) == []


def test_trader_refusal_comes_back_as_422_with_its_message(client, pdir, H, trader):
    write_state(pdir)
    trader(lambda c: {"status": "refused", "message": "settings.target_dte: must be between 7 and 120"})
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR", "settings": {"target_dte": 999}}, H())
    assert r.status_code == 422 and "target_dte" in r.json()["error"]["message"]


def test_no_answer_in_time_is_202_pending(client, pdir, H, monkeypatch):
    write_state(pdir)
    monkeypatch.setattr(paper_mod, "WAIT_S", 0.3)
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, H())
    assert r.status_code == 202 and r.json()["status"] == "pending" and len(inbox_files(pdir)) == 1


def test_dead_trader_means_nothing_is_queued(client, pdir, H):
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_state(pdir, generated_at=old)
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, H())
    assert r.status_code == 503 and inbox_files(pdir) == []


def test_commands_are_rate_limited(client, pdir, H, trader):
    write_state(pdir)
    trader(lambda c: {"status": "accepted", "result": {}})
    codes = [post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, H()).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]


# ---- stop and reinit -----------------------------------------------------------------------------------------------
def test_stop_by_book_id(client, pdir, H, trader):
    write_state(pdir)
    t = trader(lambda c: {"status": "accepted", "message": "stopping", "result": {"book": 3, "status": "stopping"}})
    r = post(client, "/api/options/paper/stop", {"book": 3}, H())
    assert r.status_code == 200 and t.seen[0]["type"] == "stop" and t.seen[0]["book"] == 3


@pytest.mark.parametrize("body", [{"book": 99}, {"book": 4}, {"book": "3"}, {"book": True}, {"strategy": "X"}, {}])
def test_stop_unknown_or_stopped_book_is_422(client, pdir, H, body):
    write_state(pdir)
    r = post(client, "/api/options/paper/stop", body, H())
    assert r.status_code == 422 and inbox_files(pdir) == []


def test_reinit_only_when_needed_and_confirmed(client, pdir, H, trader):
    write_state(pdir)
    assert post(client, "/api/options/paper/reinit", {"confirm": "reinit"}, H()).status_code == 409
    write_state(pdir, status={"state": "needs_reinit", "needs_reinit": True, "out_of_sync": False})
    assert post(client, "/api/options/paper/reinit", {}, H()).status_code == 422
    t = trader(lambda c: {"status": "accepted", "message": "re-initialised", "result": {"archived": "x.db"}})
    r = post(client, "/api/options/paper/reinit", {"confirm": "reinit"}, H())
    assert r.status_code == 200 and t.seen[0]["type"] == "reinit" and t.seen[0]["requested_by"] == OWNER


# ---- cross-site requests -------------------------------------------------------------------------------------------
def test_posts_must_be_json_and_same_site(client, pdir, H):
    write_state(pdir)
    r = client.post(POST, content='{"strategy": "SPY_30D_95_110_COLLAR"}', headers={**H(), "content-type": "text/plain"})
    assert r.status_code == 415
    r = client.post(POST, content='{"strategy": "SPY_30D_95_110_COLLAR"}', headers={**H(), "content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, {**H(), "origin": "https://evil.example"})
    assert r.status_code == 403
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, {**H(), "sec-fetch-site": "cross-site"})
    assert r.status_code == 403
    assert inbox_files(pdir) == []


def test_same_origin_post_passes_the_site_check(client, pdir, H, trader):
    write_state(pdir)
    trader(lambda c: {"status": "accepted", "result": {"book": 1}})
    r = post(client, POST, {"strategy": "SPY_30D_95_110_COLLAR"}, {**H(), "origin": "http://testserver", "host": "testserver"})
    assert r.status_code == 200


def test_oversized_or_broken_body_is_422(client, pdir, H):
    write_state(pdir)
    assert client.post(POST, content="x" * 9000, headers={**H(), "content-type": "application/json"}).status_code == 422
    assert client.post(POST, content="{nope", headers={**H(), "content-type": "application/json"}).status_code == 422


def test_the_api_has_no_alpaca_keys_or_urls_in_it():
    import pathlib
    src = "".join(p.read_text() for p in pathlib.Path(paper_mod.__file__).parent.glob("*.py"))
    assert "alpaca" not in src.lower().replace("paper trader", "") or "paper-api" not in src.lower()
    assert "APCA" not in src and "paper-api" not in src.lower() and "secret_key" not in src.lower()
