from __future__ import annotations

import json

import numpy as np
import pandas as pd

from mich_report.__main__ import main


def test_end_to_end_writes_report_csvs_and_json(world, tmp_path):
    out_user, out_data = tmp_path / "user", tmp_path / "data_out"
    assert main(["--date", "2026-11-30", "--out-user", str(out_user), "--out-data", str(out_data)]) == 0
    md = (out_user / "2026-11-30-nasdaq-alpaca-completeness.md").read_text()
    for section in ("## The short version", "## 1. Headline numbers", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "## 7.", "## 8.", "## How to reproduce"):
        assert section in md
    assert "| Universe: securities (rows) | 13 |" in md
    assert "| Symbols with **zero** missing sessions | 7 (77.8%) |" in md
    assert "nan" not in md.lower().replace("financ", "")  # no NaN leaked into the text
    csvs = sorted(p.name for p in out_user.glob("*.csv"))
    assert "2026-11-30-nasdaq-alpaca-completeness-delist-vs-last-bar.csv" in csvs and len(csvs) == 11
    for name in csvs:
        assert name in md   # every CSV is linked from the report
    res = json.loads((out_data / "results.json").read_text())
    assert res["headline"]["universe_rows"] == 13 and res["gaps"]["short_sessions"] == 3
    assert (out_data / "coverage_by_window.csv").exists() and (out_data / "rename_pairs.csv").exists()
    delist = pd.read_csv(out_user / "2026-11-30-nasdaq-alpaca-completeness-delist-vs-last-bar.csv")
    assert sorted(delist["symbol"]) == ["BBB", "CCC"]


def test_no_secrets_are_read_or_needed(world, tmp_path, monkeypatch):
    # the report never touches the secrets folder: point it at a missing path and it still runs
    monkeypatch.setenv("MICH_SECRETS_DIR", str(tmp_path / "does-not-exist"))
    assert main(["--date", "2026-11-30", "--no-adjusted", "--out-user", str(tmp_path / "u"), "--out-data", str(tmp_path / "d")]) == 0
