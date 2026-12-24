"""The vendor client: key handling and file parsing (no network)."""
import datetime as dt
import io

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mich_futures import vendor


def parquet(cols):
    sink = io.BytesIO()
    pq.write_table(pa.table(cols), sink)
    return sink.getvalue()


def test_read_key_from_env_file(tmp_path):
    f = tmp_path / "k.env"
    f.write_text("OTHER=1\nMARKETPARQUET_API_KEY=\"bt_secret\"\n")
    assert vendor.read_key(f) == "bt_secret"


def test_read_key_errors_never_contain_the_key(tmp_path):
    f = tmp_path / "k.env"
    f.write_text("MARKETPARQUET_API_KEY_TYPO=bt_secret_value\n")
    with pytest.raises(vendor.VendorError) as e:
        vendor.read_key(f)
    assert "bt_secret_value" not in str(e.value)
    with pytest.raises(vendor.VendorError):
        vendor.read_key(tmp_path / "missing.env")


def test_parse_daily_new_and_old_date_columns():
    base = {"symbol": ["ES", "NQ"], "asset_type": ["Futures"] * 2, "open": [1.0, 2.0], "high": [2.0, 3.0], "low": [0.5, 1.5],
            "close": [1.5, 2.5], "volume": [10.0, None]}
    new = parquet({"date": [dt.date(2026, 12, 22)] * 2, **base})
    old = parquet({"timestamp": [dt.datetime(2026, 3, 20)] * 2, **base})
    assert vendor.parse_daily(new, "2026-12-22")[0] == ("ES", "2026-12-22", 1.0, 2.0, 0.5, 1.5, 10.0)
    rows = vendor.parse_daily(old, "2026-03-20")
    assert rows[1] == ("NQ", "2026-03-20", 2.0, 3.0, 1.5, 2.5, 0.0)        # missing volume -> 0


def test_the_key_is_not_forwarded_on_a_redirect():
    """A redirect from the manifest call must not carry the Authorization header to another host."""
    import http.server
    import threading

    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.server.server_port, self.headers.get("Authorization")))
            if self.path.startswith("/api/v1/manifest"):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{other.server_port}/elsewhere")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    first = http.server.HTTPServer(("127.0.0.1", 0), H)
    other = http.server.HTTPServer(("127.0.0.1", 0), H)
    for srv in (first, other):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(vendor.VendorError):
            vendor._get(f"http://127.0.0.1:{first.server_port}/api/v1/manifest/futures_daily", {"Authorization": "Bearer bt_secret"}, tries=1)
    finally:
        first.shutdown()
        other.shutdown()
    assert [p for p, _ in seen] == [first.server_port]                  # never followed to the second host
    assert all("bt_secret" not in str(e) for e in seen if e[0] != first.server_port)


def test_fetch_window_sends_the_key_only_to_the_manifest_call(monkeypatch):
    calls = []
    manifest = b'{"files": [{"date": "2026-12-22", "download_url": "https://files.example/a.parquet"}]}'
    day = parquet({"date": [dt.date(2026, 12, 22)], "symbol": ["ES"], "asset_type": ["Futures"], "open": [1.0], "high": [2.0],
                   "low": [0.5], "close": [1.5], "volume": [1.0]})

    def fake_get(url, headers=None, tries=4, timeout=60):
        calls.append((url, headers))
        return manifest if "/manifest/" in url else day
    monkeypatch.setattr(vendor, "_get", fake_get)
    rows = vendor.fetch_window(dt.date(2026, 12, 23), key="bt_secret")
    assert rows == [("ES", "2026-12-22", 1.0, 2.0, 0.5, 1.5, 1.0)]
    with_key = [u for u, h in calls if h and "bt_secret" in str(h)]
    assert len(with_key) == 1 and "/manifest/futures_daily" in with_key[0]
    assert all(not h for u, h in calls if "files.example" in u)
