"""The pull's symbol set: universe symbols ∪ Alpaca active assets ∪ Alpaca inactive assets, one row per distinct symbol.

Saved as bars/symbol_manifest.parquet (a plan, written once and reused so batches stay identical between restarts).
Nothing is dropped: symbols that will not be requested get `skip_reason` instead.
"""
from __future__ import annotations

import re

import pandas as pd

from . import config
from .client import AlpacaClient

VALID_SHAPE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")  # anything else (~ - / space ...) 400s a whole call (PROBE.md §7)

# Order of the pull = order of value: delisted names are the point of the project.
TIER_NAMES = {1: "universe_terminal_delisting", 2: "universe_active", 3: "universe_other", 4: "alpaca_assets_only"}


def manifest_path():
    return config.bars_dir() / "symbol_manifest.parquet"


def load_universe() -> pd.DataFrame:
    return pd.read_parquet(config.data_dir() / "universe" / "universe.parquet")


def fetch_assets(cl: AlpacaClient, refresh: bool = False) -> pd.DataFrame:
    """Alpaca /v2/assets (active + inactive, us_equity). Same params as the probe, so normally a cache hit."""
    frames = []
    for st in ("active", "inactive"):
        rows = cl.get_ok("/v2/assets", {"status": st, "asset_class": "us_equity"}, api="trading", source="alpaca_probe", refresh=refresh).body
        df = pd.DataFrame(rows)[["symbol", "exchange"]]
        df["alpaca_status"] = st
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def build_symbol_table(universe: pd.DataFrame, assets: pd.DataFrame) -> pd.DataFrame:
    u = universe[universe.symbol.notna()].copy()
    u["symbol"] = u.symbol.str.strip().str.upper()
    u["weak"] = u.sources.map(lambda s: "sec_ftd" in list(s)) | (u.symbol_basis == "sec_ftd_name_date")
    g = u.groupby("symbol")
    uni = pd.DataFrame({
        "universe_rows": g.size(),
        "universe_statuses": g.status.agg(lambda s: ",".join(sorted(set(s)))),
        "universe_terminal_rows": g.terminal_delisting.sum().astype(int),
        "universe_active_rows": g.status.agg(lambda s: int((s == "active").sum())),
        "security_types": g.security_type.agg(lambda s: ",".join(sorted(set(s.dropna())))),
        "all_test": g.security_type.agg(lambda s: bool((s == "test").all())),
        "weak_symbol": g.weak.max(),
        "n_ciks": g.cik.nunique(),
    })
    uni["reused_ticker"] = uni.n_ciks >= 2  # >= 2 distinct CIKs: 510 symbols / 1,097 rows at the probe
    uni["in_universe"] = True

    a = assets.groupby("symbol").agg(
        in_alpaca_active=("alpaca_status", lambda s: bool((s == "active").any())),
        in_alpaca_inactive=("alpaca_status", lambda s: bool((s == "inactive").any())),
        alpaca_exchanges=("exchange", lambda s: ",".join(sorted(set(s.dropna())))),
    )
    df = uni.join(a, how="outer")
    df.index.name = "symbol"
    df = df.reset_index()
    df["in_universe"] = df.in_universe.fillna(False).astype(bool)
    for c in ("in_alpaca_active", "in_alpaca_inactive", "all_test", "weak_symbol", "reused_ticker"):
        df[c] = df[c].fillna(False).astype(bool)
    for c in ("universe_rows", "universe_terminal_rows", "universe_active_rows", "n_ciks"):
        df[c] = df[c].fillna(0).astype(int)
    for c in ("universe_statuses", "security_types", "alpaca_exchanges"):
        df[c] = df[c].fillna("")

    def origin(r) -> str:
        parts = (["universe"] if r.in_universe else []) + (["alpaca_active"] if r.in_alpaca_active else []) + \
                (["alpaca_inactive"] if r.in_alpaca_inactive else [])
        return "+".join(parts)

    df["origin"] = df.apply(origin, axis=1)
    df["valid_shape"] = df.symbol.map(lambda s: bool(VALID_SHAPE.match(s)))
    df["tier"] = 4
    df.loc[df.in_universe & (df.universe_active_rows > 0), "tier"] = 2
    df.loc[df.in_universe & (df.tier != 2), "tier"] = 3
    df.loc[df.in_universe & (df.universe_terminal_rows > 0), "tier"] = 1
    df["skip_reason"] = ""
    df.loc[~df.valid_shape, "skip_reason"] = "invalid_shape"
    df.loc[df.valid_shape & df.in_universe & df.all_test, "skip_reason"] = "test_symbol"  # ZXYZ.A-style rows carry fake bars (PROBE.md §7)
    df["pull"] = df.skip_reason == ""
    return df.sort_values(["tier", "symbol"]).reset_index(drop=True)


def load_or_build(cl: AlpacaClient | None = None, *, rebuild: bool = False) -> pd.DataFrame:
    p = manifest_path()
    if p.exists() and not rebuild:
        return pd.read_parquet(p)
    cl = cl or AlpacaClient(source="alpaca_probe")
    df = build_symbol_table(load_universe(), fetch_assets(cl))
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    return df


def make_batches(df: pd.DataFrame, batch_size: int = 200) -> list[dict]:
    """Stable batches: tier order, symbols sorted inside a tier, `batch_size` per batch."""
    import hashlib

    out = []
    for tier, sub in df[df.pull].groupby("tier", sort=True):
        syms = sorted(sub.symbol)
        for i in range(0, len(syms), batch_size):
            chunk = syms[i:i + batch_size]
            bid = f"t{tier}-{hashlib.sha1(','.join(chunk).encode()).hexdigest()[:10]}"
            out.append({"batch_id": bid, "tier": int(tier), "symbols": chunk})
    return out
