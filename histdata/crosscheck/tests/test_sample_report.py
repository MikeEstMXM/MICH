import pandas as pd

from mich_crosscheck import report, sample


def test_sample_composition_matches_brief():
    syms = [p.symbol for p in sample.SAMPLE]
    assert len(syms) == len(set(syms)) == 30
    kinds = pd.Series([p.kind for p in sample.SAMPLE]).value_counts().to_dict()
    assert kinds == {"large_cap": 10, "merger": 7, "bankruptcy": 5, "otc_noncompliance": 5, "other": 3}
    assert {"WFM", "SHLD", "LK", "XLNX", "META"} <= set(syms)
    assert all(p.why for p in sample.SAMPLE)


def test_sample_frame_picks_row_by_symbol_and_delist_year():
    u = pd.DataFrame([
        {"symbol": "SHLD", "name": "Sears", "security_type": "common", "list_date": "2008-01-05",
         "delist_date": "2018-11-25", "terminal_delisting": True, "status": "delisted", "delist_reason": "bankruptcy"},
        {"symbol": "SHLD", "name": "ETF", "security_type": "etf", "list_date": "2020-11-30",
         "delist_date": "2021-10-15", "terminal_delisting": True, "status": "delisted", "delist_reason": "unknown"},
        {"symbol": "AVGO", "name": "Avago", "security_type": "common", "list_date": "2011-01-01",
         "delist_date": "2016-01-29", "terminal_delisting": True, "status": "delisted", "delist_reason": "merger"},
        {"symbol": "AVGO", "name": "Broadcom", "security_type": "common", "list_date": "2016-03-12",
         "delist_date": None, "terminal_delisting": False, "status": "active", "delist_reason": None},
    ])
    f = sample.sample_frame(u).set_index("symbol")
    assert f.loc["SHLD", "u_name"] == "Sears" and f.loc["SHLD", "universe_rows"] == 1
    assert f.loc["AVGO", "u_name"] == "Broadcom"  # large cap -> the active era
    assert f.loc["WFM", "universe_rows"] == 0  # not in this toy universe: no crash, no facts


def _symbols():
    return pd.DataFrame([{
        "symbol": "WFM", "kind": "merger", "u_delist_date": "2017-08-28", "u_delist_reason": "merger",
        "alpaca_first": pd.Timestamp("2016-01-04"), "alpaca_last": pd.Timestamp("2017-08-25"),
        "tiingo_first": pd.Timestamp("2016-01-04"), "tiingo_last": pd.Timestamp("2017-08-28"),
        "days_compared": 416, "close_within_0p5pct": 1.0, "volume_ratio_median": 1.059, "flags": ""}])


def test_results_table_row():
    t = report.results_table(_symbols())
    assert "| WFM | merger | 2017-08-28 (merger) | 2016-01-04 / 2017-08-25 | 2016-01-04 / 2017-08-28 | 416 | 100.00% | 1.059 |" in t


def test_update_result_md_replaces_only_the_generated_block(tmp_path):
    days = pd.DataFrame({"symbol": ["WFM"], "date": [pd.Timestamp("2017-08-28")], "in_alpaca": [False],
                         "in_tiingo": [True], "cause": ["Tiingo-only, after Alpaca's last bar"],
                         "close_rel_diff": [float("nan")], "volume_ratio": [float("nan")], "adj_ratio": [float("nan")]})
    p = tmp_path / "RESULT.md"
    p.write_text(f"# Hand-written intro\n\n{report.START}\nOLD\n{report.END}\n\nHand-written outro\n")
    report.update_result_md(_symbols(), days, path=p)
    report.update_result_md(_symbols(), days, path=p)  # idempotent
    txt = p.read_text()
    assert "Hand-written intro" in txt and "Hand-written outro" in txt and "OLD" not in txt
    assert txt.count(report.START) == 1 and "| WFM | merger" in txt
