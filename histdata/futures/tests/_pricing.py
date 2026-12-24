"""Helpers shared by the price-job tests: bars and vendor rows without a network."""
from mich_futures.prices import store as storelib


def bar(sym="ES", contract="ESH27", month="2027-03", d="2026-12-23", close=100.0, volume=10.0, oi=100.0, status="final", source="finzdata", **kw):
    b = {"our_symbol": sym, "contract": contract, "expiry_month": month, "date": d, "source": source, "open": close, "high": close, "low": close,
         "close": close, "volume": volume, "open_interest": oi, "status": status}
    b.update(kw)
    return b


def stored(*bars):
    return {storelib.key_of(b): b for b in bars}


def yrow(sym="ES", contract="ESH27", month="2027-03", d="2026-12-23", close=100.0, flag="", volume=10.0):
    return {"our_symbol": sym, "yahoo_symbol": contract + ".CME", "contract": contract, "expiry_month": month, "kind": "contract", "date": d,
            "source": "yahoo", "open": close, "high": close, "low": close, "close": close, "volume": volume, "flag": flag}


def vendor_row(root, contract, d, close, volume=10, oi=100, status="final"):
    month = "FGHJKMNQUVXZ".index(contract[-3]) + 1
    return {"root": root, "contract": contract, "month": month, "year": 2000 + int(contract[-2:]), "date": d + "T00:00:00", "open": close,
            "high": close, "low": close, "close": close, "volume": volume, "open_interest": oi, "status": status}
