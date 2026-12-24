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
