"""python -m mich_report [--date YYYY-MM-DD] [--no-adjusted] [--out-user DIR] [--out-data DIR]"""
from __future__ import annotations

import argparse
import json
import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .render import _FILE_DESC, render
from .run import compute

# tables that become CSVs next to the markdown (the rest only go to the data folder)
USER_CSVS = list(_FILE_DESC)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if math.isnan(o) else float(o)
    if isinstance(o, (pd.Timestamp, date)):
        return str(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return str(o)


def _clean(x):
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, float) and math.isnan(x):
        return None
    return x


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mich_report")
    ap.add_argument("--date", default=date.today().isoformat(), help="date in the output file name (default today)")
    ap.add_argument("--no-adjusted", action="store_true", help="skip the adjustment=all checks (saves ~10 s)")
    ap.add_argument("--out-user", type=Path, default=config.out_dir_user())
    ap.add_argument("--out-data", type=Path, default=config.out_dir_data())
    a = ap.parse_args(argv)
    a.out_user.mkdir(parents=True, exist_ok=True)
    a.out_data.mkdir(parents=True, exist_ok=True)
    N, T = compute(with_adjusted=not a.no_adjusted)
    prefix = f"{a.date}-nasdaq-alpaca-completeness"
    files = {}
    for name, df in T.items():
        df.to_csv(a.out_data / f"{name}.csv", index=False)
    for name in USER_CSVS:
        fn = f"{prefix}-{name.replace('_', '-')}.csv"
        T[name].to_csv(a.out_user / fn, index=False)
        files[name] = fn
    (a.out_data / "results.json").write_text(json.dumps(_clean(N), indent=1, default=_json_default))
    md = render(N, T, prefix, a.date, files)
    out = a.out_user / f"{prefix}.md"
    out.write_text(md)
    print(f"wrote {out} ({len(md.splitlines())} lines), {len(files)} CSVs in {a.out_user}, tables + results.json in {a.out_data}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
