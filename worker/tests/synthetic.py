"""A small stand-in for citronix's HistoricalDataStore: weekly Black-Scholes chains (SPY unless `symbol` says otherwise) over a made-up spot path.

Only what the engine and the strategies call: get_sessions, get_spot, get_risk_free_rate, set_decision_time, load_chain_df and
query_quotes (with the real store's behaviour for a contract that is not in the chain: bid = ask = 0 and a model mid). Chains are built
on first use. Prices are Black-Scholes at `vol(d)` with a spread of 1% of the price (at least a cent), so deep out-of-the-money
contracts really do have a zero bid, as in the real data.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Callable

import numpy as np
import pandas as pd
from scipy.special import ndtr

RATE = 0.03


def bs(kind: np.ndarray, S: float, K: np.ndarray, T: np.ndarray, vol: float, r: float = RATE, q: float = 0.0):
    sd = vol * np.sqrt(T)
    d1 = (np.log(S / K) + (r - q + 0.5 * vol * vol) * T) / sd
    d2 = d1 - sd
    call = S * np.exp(-q * T) * ndtr(d1) - K * np.exp(-r * T) * ndtr(d2)
    put = K * np.exp(-r * T) * ndtr(-d2) - S * np.exp(-q * T) * ndtr(-d1)
    delta = np.where(kind == "call", ndtr(d1), ndtr(d1) - 1.0)
    return np.where(kind == "call", call, put), delta


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class SyntheticStore:
    def __init__(self, sessions: list[date], spot: Callable[[int], float], vol: Callable[[date], float] = lambda d: 0.20,
                 rates: dict | None = None, symbol: str = "SPY") -> None:
        self.symbol = symbol
        self.sessions = sessions
        self._spots = [float(spot(i)) for i in range(len(sessions))]
        self._index = {d: i for i, d in enumerate(sessions)}
        self.vol = vol
        self._chains: dict[date, pd.DataFrame] = {}
        self._rates = rates or {sessions[0]: 0.03}
        self.tweak: Callable[[date, pd.DataFrame], pd.DataFrame] | None = None   # tests edit chains here (e.g. zero a bid)

    # ---- the store's interface ----
    start_date = property(lambda s: s.sessions[0])
    end_date = property(lambda s: s.sessions[-1])
    total_sessions = property(lambda s: len(s.sessions))

    def set_decision_time(self, t) -> None:
        pass

    def get_sessions(self, start=None, end=None):
        s = date.fromisoformat(str(start)[:10]) if start else self.sessions[0]
        e = date.fromisoformat(str(end)[:10]) if end else self.sessions[-1]
        return [d for d in self.sessions if s <= d <= e]

    def get_spot(self, d: date, as_of=None) -> float:
        return self._spots[self._index[d]]

    def get_risk_free_rate(self, d: date, as_of=None) -> float:
        return 0.03

    def load_chain_df(self, d: date, as_of=None) -> pd.DataFrame:
        if d not in self._chains:
            self._chains[d] = self._build(d)
        return self._chains[d].copy()

    def query_quotes(self, d: date, occ_symbols, contract_meta=None, risk_free_rate=0.045, dividend_yield=0.015, as_of=None) -> dict:
        df = self.load_chain_df(d)
        out = {}
        for r in df[df["occ_symbol"].isin(occ_symbols)].to_dict("records"):
            bid, ask, last = float(r["bid"]), float(r["ask"]), float(r["last"])
            mid = round((bid + ask) / 2.0, 4) if bid > 0 and ask > 0 else (last if last > 0 else (bid or ask))
            out[str(r["occ_symbol"])] = {"occ_symbol": r["occ_symbol"], "bid": bid, "ask": ask, "mid": mid, "last": last, "iv": float(r["implied_volatility"]),
                                         "delta": float(r["delta"]), "strike": float(r["strike"]), "expiration_date": str(r["expiration_date"]),
                                         "option_type": str(r["option_type"]), "quoted": True, "is_executable": bid > 0 or ask > 0}
        spot = self.get_spot(d)
        for occ in set(occ_symbols) - set(out):
            m = (contract_meta or {}).get(occ)
            if not m:
                continue
            exp = m["expiration_date"] if isinstance(m["expiration_date"], date) else date.fromisoformat(str(m["expiration_date"])[:10])
            T = (exp - d).days / 365.25
            kind = str(m["option_type"]).lower()
            if T <= 0:
                mark = max(0.0, spot - m["strike"]) if kind == "call" else max(0.0, m["strike"] - spot)
            else:
                mark = float(bs(np.array([kind]), spot, np.array([m["strike"]]), np.array([T]), 0.2)[0][0])
            out[occ] = {"occ_symbol": occ, "bid": 0.0, "ask": 0.0, "mid": round(mark, 4), "last": mark, "iv": m.get("iv", 0.2), "delta": 0.0,
                        "strike": m["strike"], "expiration_date": exp.isoformat(), "option_type": kind, "quoted": False, "is_executable": False}
        return out

    # ---- chains ----
    def _build(self, d: date) -> pd.DataFrame:
        spot, vol = self.get_spot(d), self.vol(d)
        exps = [d + timedelta(days=k) for k in range(1, 131) if (d + timedelta(days=k)).weekday() == 4]
        strikes = np.arange(round(spot * 0.72), round(spot * 1.32) + 1, 1.0)
        frames = []
        for e in exps:
            T = (e - d).days / 365.25
            for kind in ("put", "call"):
                kinds = np.array([kind] * len(strikes))
                price, delta = bs(kinds, spot, strikes, np.full(len(strikes), T), vol)
                half = np.maximum(0.005, 0.01 * price)
                bid = np.round(np.maximum(0.0, price - half), 2)
                ask = np.round(price + half, 2)
                occ = np.char.add(f"{self.symbol}{e:%y%m%d}{'C' if kind == 'call' else 'P'}", np.char.zfill((strikes * 1000).astype(int).astype(str), 8))
                frames.append(pd.DataFrame({"occ_symbol": occ, "expiration_date": e.isoformat(), "strike": strikes, "option_type": kind, "bid": bid,
                                            "ask": ask, "last": np.where(bid > 0, np.round(price, 2), 0.0), "implied_volatility": vol, "delta": delta}))
        df = pd.concat(frames, ignore_index=True)
        df["underlying_price"] = spot
        if self.tweak:
            df = self.tweak(d, df)
        return df


def make(n: int = 320, start: date = date(2020, 1, 2), path: Callable[[int], float] | None = None, **kw) -> SyntheticStore:
    days = weekdays(start, n)
    path = path or (lambda i: 300.0 * (1 + 0.0004 * i) * (1 + 0.04 * np.sin(i / 17.0)))
    return SyntheticStore(days, path, **kw)
