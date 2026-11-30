import pytest


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Every test gets an empty data dir and a secrets dir with obviously fake keys. No network, no real keys."""
    data, sec = tmp_path / "data", tmp_path / "secrets"
    sec.mkdir()
    (sec / "tiingo.env").write_text("TIINGO_API_KEY=FAKE-TIINGO-TOKEN\n")
    (sec / "alpaca.env").write_text("ALPACA_API_KEY_ID=FAKE-ID\nALPACA_API_SECRET=FAKE-SECRET\n"
                                    "ALPACA_DATA_URL=https://data.example.test\nALPACA_BASE_URL=https://paper.example.test\n")
    monkeypatch.setenv("MICH_DATA_DIR", str(data))
    monkeypatch.setenv("MICH_SECRETS_DIR", str(sec))
    from mich_crosscheck import alpaca, tiingo
    monkeypatch.setattr(tiingo, "MIN_INTERVAL", 0.0)
    monkeypatch.setattr(alpaca, "MIN_INTERVAL", 0.0)
    return data


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None, url="https://x.test/y"):
        self.status_code, self._p, self.headers, self.url = status, payload, headers or {}, url
        self.text = str(payload)

    def json(self):
        if self._p is None:
            raise ValueError("no json")
        return self._p


class FakeSession:
    """Records calls; returns queued responses in order."""

    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        r = self.responses.pop(0)
        r.url = url + "?" + "&".join(f"{k}={v}" for k, v in (params or {}).items())
        return r
