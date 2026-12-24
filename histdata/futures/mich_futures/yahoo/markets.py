"""Our market code -> Yahoo root and exchange suffix. The ONE place to edit when Yahoo's code for a market is found or changes.

Yahoo's codes differ from the vendor's (euro: 6E there, E6 here; 30-year bond: ZB there, US here), so every line below was confirmed
by price, not by name (`verify.py`, results in `yahoo/markets.json`): the front-month series of the Yahoo root has to move like
ours (daily-return correlation over the last year) and sit at the same level. Where the prices could not settle it, the line says so.

Suffix = Yahoo's exchange label: CME, CBT (CBOT), NYM (NYMEX), CMX (COMEX), NYB (ICE US softs and the dollar index).
`front=False` means Yahoo has no `ROOT=F` series for it but does list the contracts (the dollar index).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class YahooMarket:
    root: str
    suffix: str
    front: bool = True
    scale: float = 1.0          # multiply Yahoo prices by this to get our unit (1.0 for every market so far; verify.py reports the ratio)


def _y(root, suffix, front=True):
    return YahooMarket(root, suffix, front)


YAHOO: dict[str, YahooMarket] = {
    # stock indexes
    "ES": _y("ES", "CME"), "NQ": _y("NQ", "CME"), "YM": _y("YM", "CBT"), "RTY": _y("RTY", "CME"), "EW": _y("EMD", "CME"),
    "ESG": _y("ESG", "CME"), "MES": _y("MES", "CME"), "MNQ": _y("MNQ", "CME"), "M2K": _y("M2K", "CME"),
    "XAE": _y("XAE", "CME"), "XAF": _y("XAF", "CME"), "XAI": _y("XAI", "CME"),
    "NKD": _y("NKD", "CME"), "NIY": _y("NIY", "CME"),
    # bonds and rates
    "ZT": _y("ZT", "CBT"), "ZF": _y("ZF", "CBT"), "ZN": _y("ZN", "CBT"), "TN": _y("TN", "CBT"), "US": _y("ZB", "CBT"), "UB": _y("UB", "CBT"),
    "ZQ": _y("ZQ", "CBT"), "SR3": _y("SR3", "CME"), "SR1": _y("SR1", "CME"),
    # energy
    "CL": _y("CL", "NYM"), "MCL": _y("MCL", "NYM"), "BZ": _y("BZ", "NYM"), "HO": _y("HO", "NYM"), "RB": _y("RB", "NYM"),
    "NG": _y("NG", "NYM"), "HH": _y("HH", "NYM"), "QG": _y("QG", "NYM"), "TTF": _y("TTF", "NYM"),
    # metals
    "GC": _y("GC", "CMX"), "MGC": _y("MGC", "CMX"), "SI": _y("SI", "CMX"), "SIL": _y("SIL", "CMX"), "HG": _y("HG", "CMX"),
    "PL": _y("PL", "NYM"), "PA": _y("PA", "NYM"), "ALI": _y("ALI", "CMX"), "HRC": _y("HRC", "CMX"),
    # grains
    "ZC": _y("ZC", "CBT"), "XC": _y("XC", "CBT"), "ZS": _y("ZS", "CBT"), "ZW": _y("ZW", "CBT"), "KE": _y("KE", "CBT"),
    "ZL": _y("ZL", "CBT"), "ZM": _y("ZM", "CBT"), "ZO": _y("ZO", "CBT"), "ZR": _y("ZR", "CBT"),
    # softs, livestock, dairy, other
    "KC": _y("KC", "NYB"), "SB": _y("SB", "NYB"), "CC": _y("CC", "NYB"), "CT": _y("CT", "NYB"), "OJ": _y("OJ", "NYB"),
    "LE": _y("LE", "CME"), "GF": _y("GF", "CME"), "HE": _y("HE", "CME"),
    "DC": _y("DC", "CME"), "CB": _y("CB", "CME"), "CSC": _y("CSC", "CME"), "LBS": _y("LBR", "CME"), "GSCI": _y("GD", "CME"),
    # currencies
    "E6": _y("6E", "CME"), "B6": _y("6B", "CME"), "J1": _y("6J", "CME"), "A6": _y("6A", "CME"), "AD": _y("6C", "CME"),
    "E1": _y("6S", "CME"), "N6": _y("6N", "CME"), "MP": _y("6M", "CME"), "BR": _y("6L", "CME"), "T6": _y("6Z", "CME"),
    "E7": _y("E7", "CME"), "J7": _y("J7", "CME"),
    "KRW": _y("KRW", "CME"), "NOK": _y("NOK", "CME"), "SEK": _y("SEK", "CME"), "SIR": _y("SIR", "CME"), "CNH": _y("CNH", "CME"),
    "RP": _y("RP", "CME"), "RY": _y("RY", "CME"), "PJY": _y("PJY", "CME"),
    "DX": _y("DX", "NYB", front=False),
    # crypto
    "BTC": _y("BTC", "CME"), "MBT": _y("MBT", "CME"), "MET": _y("MET", "CME"),
}

# Held markets Yahoo does not carry, checked 2026-12-24 (=F series and the contract codes the exchange uses both answer 404):
NOT_ON_YAHOO = {
    "B": "ICE Brent (BRN=F, B=F: 404; BZ is the CME Brent look-alike and is carried)",
    "VX": "Cboe VIX futures (404)", "VXM": "Cboe mini VIX (404)", "FVSA": "Eurex VSTOXX (404)",
    "FDAX": "Eurex (no Eurex on Yahoo)", "FDXM": "Eurex", "FDXS": "Eurex", "FSMX": "Eurex", "FTDX": "Eurex", "FESX": "Eurex",
    "FGBS": "Eurex", "FGBM": "Eurex", "FGBL": "Eurex", "FGBX": "Eurex", "FOAT": "Eurex", "FBTP": "Eurex", "FBTS": "Eurex",
    "FBON": "Eurex", "FEU3": "Eurex", "FXXP": "Eurex", "FMWO": "ICE Europe / Eurex",
    "FTUK": "ICE Europe", "G": "ICE Europe", "ER": "ICE Europe", "SO3": "ICE Europe", "C": "ICE Europe", "RM": "ICE Europe",
    "FCE": "Euronext", "MFC": "Euronext", "FTI": "Euronext", "MAX": "Euronext", "EBM": "Euronext", "PSI": "Euronext", "BFX": "Euronext",
    "MME": "ICE US (404)", "MFS": "ICE US (404)", "MURA": "ICE US (404)", "ZTWA": "ICE US (404)", "ZRPA": "ICE US (404)",
    "RS": "ICE Canada (404)", "PRK": "CME pork cutout (404)", "JB": "SGX (404)", "FDIV": "Eurex (404)",
}
