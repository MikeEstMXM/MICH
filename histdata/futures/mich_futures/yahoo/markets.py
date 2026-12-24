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

# Held markets Yahoo does not carry. Probed 2026-12-24: `CODE=F` answers 404 for every one of them except the four noted; for VX, VXM, B and
# FDAX the exchange's contract codes (VXF27.CBT/.CFE, BG27.NYM, FDAXH27.EUX...) answer 404 as well. Value = the venue.
_E = "{}; CODE=F answers 404"
NOT_ON_YAHOO = {
    "B": _E.format("ICE Brent (BZ, the CME Brent look-alike, is carried)"),
    "VX": _E.format("Cboe VIX"), "VXM": _E.format("Cboe mini VIX"), "FVSA": _E.format("Eurex VSTOXX"),
    **{k: _E.format("Eurex") for k in ("FDAX", "FDXM", "FDXS", "FSMX", "FTDX", "FESX", "FGBS", "FGBM", "FGBL", "FGBX", "FOAT", "FBTP", "FBTS",
                                       "FBON", "FEU3", "FXXP", "FDIV")},
    **{k: _E.format("ICE Europe") for k in ("FTUK", "G", "ER", "SO3", "C", "RM", "FMWO")},
    **{k: _E.format("Euronext") for k in ("FCE", "FTI", "MAX", "PSI", "BFX")},
    **{k: _E.format("ICE US index futures") for k in ("MME", "MFS", "MURA", "ZTWA", "ZRPA")},
    "JB": _E.format("SGX"),
    "EBM": "Euronext; EBM=F is an unrelated CME instrument (Micro Bitcoin Euro)",
    "MFC": "Euronext; MFC=F is an unrelated CBOT series (no price match, return correlation 0.29)",
    "PRK": "CME pork cutout; PRK=F answers with no bars", "RS": "ICE canola; RS=F answers with no bars",
}
