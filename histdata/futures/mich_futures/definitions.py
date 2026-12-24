"""What each vendor symbol is. The one place to edit when a market is added, renamed or re-mapped.

Every symbol in the vendor's daily file is a market, known or not: a symbol that is not listed here still flows through with its
code as the name (`identified: false`) and no positioning. `identity_basis` says how sure we are:

  verified    an independent series (ETF, FRED spot, ...) moves with it (weekly return correlation >= 0.9) and the level fits
  web         the exchange or vendor documents the code (checked 2026-12-24), level fits
  convention  the usual exchange code for that product and the price level fits; no independent series was checked
"""
from __future__ import annotations

from dataclasses import dataclass

# ---- headline markets: first on the page, the only inputs of the summary line. (symbol, plan group) in page order ----
HEADLINE: tuple[tuple[str, str], ...] = (
    ("ES", "Stocks"), ("NQ", "Stocks"), ("YM", "Stocks"), ("RTY", "Stocks"),
    ("ZN", "Bonds"), ("US", "Bonds"),
    ("GC", "Commodities"), ("SI", "Commodities"), ("CL", "Commodities"), ("NG", "Commodities"), ("HG", "Commodities"),
    ("DX", "Others"), ("E6", "Others"), ("BTC", "Others"), ("VX", "Others"),
)
HEADLINE_SYMBOLS = tuple(s for s, _ in HEADLINE)

# ---- CFTC: dataset, participant (how its columns are named), contract market code ----
TFF = "gpe5-46if"          # Traders in Financial Futures, futures only
DISAGG = "72hh-3qpy"       # Disaggregated, futures only
# participant -> (long column, short column); open interest is open_interest_all in both datasets
PARTICIPANTS = {
    (TFF, "Asset Manager"): ("asset_mgr_positions_long", "asset_mgr_positions_short"),
    (TFF, "Leveraged Funds"): ("lev_money_positions_long", "lev_money_positions_short"),
    (DISAGG, "Managed Money"): ("m_money_positions_long_all", "m_money_positions_short_all"),
}
AM, LEV, MM = (TFF, "Asset Manager"), (TFF, "Leveraged Funds"), (DISAGG, "Managed Money")


@dataclass(frozen=True)
class Market:
    name: str
    group: str                      # Stocks | Bonds | Commodities | Others
    subgroup: str
    basis: str = "convention"       # verified | web | convention
    etf: str | None = None          # a label only; every number comes from the future
    main: str | None = None         # the main market this listing is a smaller or duplicate version of
    relation: str | None = None     # mini | micro | duplicate | alt-quote
    cftc: tuple[tuple[str, str], str] | None = None   # ((dataset, participant), contract market code)


def _m(name, group, sub, basis="convention", etf=None, main=None, relation=None, cftc=None):
    return Market(name, group, sub, basis, etf, main, relation, cftc)


V, W, C = "verified", "web", "convention"
S, B, K, O = "Stocks", "Bonds", "Commodities", "Others"

MARKETS: dict[str, Market] = {
    # --- stock indexes: US
    "ES": _m("S&P 500", S, "US indexes", V, "SPY", cftc=(AM, "13874A")),
    "NQ": _m("Nasdaq-100", S, "US indexes", V, "QQQ", cftc=(AM, "209742")),
    "YM": _m("Dow Jones", S, "US indexes", V, "DIA", cftc=(AM, "124603")),
    "RTY": _m("Russell 2000", S, "US indexes", V, "IWM", cftc=(AM, "239742")),
    "EW": _m("S&P MidCap 400", S, "US indexes", V, "MDY", cftc=(AM, "33874A")),
    "ESG": _m("S&P 500 ESG", S, "US indexes", V),
    "MES": _m("Micro S&P 500", S, "US indexes", V, "SPY", "ES", "micro", cftc=(AM, "13874U")),
    "MNQ": _m("Micro Nasdaq-100", S, "US indexes", V, "QQQ", "NQ", "micro", cftc=(AM, "209747")),
    "M2K": _m("Micro Russell 2000", S, "US indexes", V, "IWM", "RTY", "micro", cftc=(AM, "239747")),
    "XAE": _m("S&P Energy sector", S, "US sectors", W, "XLE", cftc=(AM, "138749")),
    "XAF": _m("S&P Financials sector", S, "US sectors", W, "XLF", cftc=(AM, "13874C")),
    "XAI": _m("S&P Industrials sector", S, "US sectors", W, "XLI", cftc=(AM, "13874F")),
    # --- stock indexes: world
    "NKD": _m("Nikkei 225 (dollars)", S, "World indexes", W, cftc=(AM, "240741")),
    "NIY": _m("Nikkei 225 (yen)", S, "World indexes", W, main="NKD", relation="alt-quote", cftc=(AM, "240743")),
    "MME": _m("MSCI Emerging Markets", S, "World indexes", V, "EEM", cftc=(AM, "244042")),
    "MFS": _m("MSCI EAFE", S, "World indexes", W, "EFA", cftc=(AM, "244041")),
    "FMWO": _m("MSCI World", S, "World indexes", W),
    "MURA": _m("MSCI China", S, "World indexes", W, "MCHI"),
    "ZTWA": _m("MSCI Emerging Markets Asia", S, "World indexes", W),
    "ZRPA": _m("MSCI Europe", S, "World indexes", W),
    "BFX": _m("BEL 20 (Belgium)", S, "World indexes", W, "EWK"),                 # named by FinzData's market list (card 20); EWK weekly corr 0.96
    "FDIV": _m("DivDAX (Germany)", S, "World indexes", W, "EWG"),               # named by FinzData's market list (card 20)
    "FDAX": _m("DAX (Germany)", S, "World indexes", V, "EWG"),
    "FDXM": _m("Mini DAX", S, "World indexes", V, "EWG", "FDAX", "mini"),
    "FDXS": _m("Micro DAX", S, "World indexes", V, "EWG", "FDAX", "micro"),
    "FSMX": _m("MDAX (Germany, mini)", S, "World indexes", W),
    "FTDX": _m("TecDAX (Germany)", S, "World indexes"),
    "FESX": _m("Euro Stoxx 50", S, "World indexes", V, "FEZ"),
    "FXXP": _m("Stoxx Europe 600", S, "World indexes", V),
    "FTUK": _m("FTSE 100 (UK)", S, "World indexes", V, "EWU"),
    "FCE": _m("CAC 40 (France)", S, "World indexes", V, "EWQ"),
    "MFC": _m("Mini CAC 40", S, "World indexes", V, "EWQ", "FCE", "mini"),
    "FTI": _m("AEX (Netherlands)", S, "World indexes", C, "EWN"),
    "MAX": _m("Mini AEX", S, "World indexes", C, "EWN", "FTI", "mini"),
    "PSI": _m("PSI 20 (Portugal)", S, "World indexes", W),
    # --- bonds
    "ZT": _m("2-year Treasury note", B, "US Treasuries", C, "SHY", cftc=(AM, "042601")),
    "ZF": _m("5-year Treasury note", B, "US Treasuries", V, "IEI", cftc=(AM, "044601")),
    "ZN": _m("10-year Treasury note", B, "US Treasuries", V, "IEF", cftc=(AM, "043602")),
    "TN": _m("Ultra 10-year Treasury note", B, "US Treasuries", V, cftc=(AM, "043607")),
    "US": _m("30-year Treasury bond", B, "US Treasuries", V, "TLT", cftc=(AM, "020601")),
    "UB": _m("Ultra Treasury bond", B, "US Treasuries", V, "EDV", cftc=(AM, "020604")),
    "G": _m("UK long gilt", B, "World bonds", C),
    "JB": _m("SGX mini JGB (Japan 10-year)", B, "World bonds", W),               # named by FinzData's market list (card 20); stopped trading 2026-02-06
    "FGBS": _m("Euro-Schatz (2-year German)", B, "World bonds"),
    "FGBM": _m("Euro-Bobl (5-year German)", B, "World bonds"),
    "FGBL": _m("Euro-Bund (10-year German)", B, "World bonds"),
    "FGBX": _m("Euro-Buxl (30-year German)", B, "World bonds"),
    "FOAT": _m("Euro-OAT (10-year French)", B, "World bonds"),
    "FBTP": _m("Euro-BTP (10-year Italian)", B, "World bonds"),
    "FBTS": _m("Short Euro-BTP (Italian)", B, "World bonds"),
    "FBON": _m("Euro-BONO (Spanish)", B, "World bonds", W),
    "SR3": _m("3-month SOFR", B, "Short-term rates", C, cftc=(AM, "134741")),
    "SR1": _m("1-month SOFR", B, "Short-term rates", C, cftc=(AM, "134742")),
    "ZQ": _m("30-day Fed Funds", B, "Short-term rates", C, cftc=(AM, "045601")),
    "ER": _m("3-month Euribor (ICE)", B, "Short-term rates"),
    "FEU3": _m("3-month Euribor (Eurex)", B, "Short-term rates", C, main="ER", relation="duplicate"),
    "SO3": _m("3-month SONIA", B, "Short-term rates"),
    # --- energy
    "CL": _m("Crude oil (WTI)", K, "Energy", V, "USO", cftc=(MM, "067651")),
    "MCL": _m("Micro crude oil (WTI)", K, "Energy", V, "USO", "CL", "micro"),
    "B": _m("Brent crude oil (ICE)", K, "Energy", V, "BNO"),
    "BZ": _m("Brent crude oil (CME)", K, "Energy", V, "BNO", "B", "duplicate", cftc=(MM, "06765T")),
    "HO": _m("Heating oil (ULSD)", K, "Energy", C, cftc=(MM, "022651")),
    "RB": _m("Gasoline (RBOB)", K, "Energy", V, "UGA", cftc=(MM, "111659")),
    "NG": _m("Natural gas (Henry Hub)", K, "Energy", V, "UNG", cftc=(MM, "023651")),
    "HH": _m("Natural gas (Henry Hub, last day)", K, "Energy", V, "UNG", "NG", "duplicate"),
    "QG": _m("E-mini natural gas", K, "Energy", V, "UNG", "NG", "mini"),
    "TTF": _m("Natural gas (Dutch TTF)", K, "Energy", C),
    # --- metals
    "GC": _m("Gold", K, "Metals", V, "GLD", cftc=(MM, "088691")),
    "MGC": _m("Micro gold", K, "Metals", V, "GLD", "GC", "micro", cftc=(MM, "088695")),
    "SI": _m("Silver", K, "Metals", V, "SLV", cftc=(MM, "084691")),
    "SIL": _m("Micro silver", K, "Metals", V, "SLV", "SI", "micro"),
    "HG": _m("Copper", K, "Metals", V, "CPER", cftc=(MM, "085692")),
    "PL": _m("Platinum", K, "Metals", C, "PPLT", cftc=(MM, "076651")),
    "PA": _m("Palladium", K, "Metals", C, "PALL", cftc=(MM, "075651")),
    "ALI": _m("Aluminum", K, "Metals", C, cftc=(MM, "191693")),
    "HRC": _m("Steel (hot-rolled coil)", K, "Metals", C, cftc=(MM, "192651")),
    # --- grains
    "ZC": _m("Corn", K, "Grains", V, "CORN", cftc=(MM, "002602")),
    "XC": _m("Mini corn", K, "Grains", V, "CORN", "ZC", "mini"),
    "ZS": _m("Soybeans", K, "Grains", V, "SOYB", cftc=(MM, "005602")),
    "ZW": _m("Wheat (Chicago)", K, "Grains", V, "WEAT", cftc=(MM, "001602")),
    "KE": _m("Wheat (Kansas City)", K, "Grains", V, "WEAT", cftc=(MM, "001612")),
    "ZL": _m("Soybean oil", K, "Grains", C, cftc=(MM, "007601")),
    "ZM": _m("Soybean meal", K, "Grains", C, cftc=(MM, "026603")),
    "ZO": _m("Oats", K, "Grains", C, cftc=(MM, "004603")),
    "ZR": _m("Rough rice", K, "Grains", C, cftc=(MM, "039601")),
    "RS": _m("Canola", K, "Grains", C, cftc=(MM, "135731")),
    "EBM": _m("Milling wheat (Euronext)", K, "Grains"),
    # --- softs
    "KC": _m("Coffee (arabica)", K, "Softs", C, cftc=(MM, "083731")),
    "RM": _m("Coffee (robusta)", K, "Softs"),
    "SB": _m("Sugar", K, "Softs", V, "CANE", cftc=(MM, "080732")),
    "CC": _m("Cocoa (New York)", K, "Softs", C, cftc=(MM, "073732")),
    "C": _m("Cocoa (London)", K, "Softs", W),
    "CT": _m("Cotton", K, "Softs", C, cftc=(MM, "033661")),
    "OJ": _m("Orange juice", K, "Softs", C, cftc=(MM, "040701")),
    # --- livestock, dairy, other
    "LE": _m("Live cattle", K, "Livestock", C, cftc=(MM, "057642")),
    "GF": _m("Feeder cattle", K, "Livestock", C, cftc=(MM, "061641")),
    "HE": _m("Lean hogs", K, "Livestock", C, cftc=(MM, "054642")),
    "PRK": _m("Pork cutout", K, "Livestock", W),
    "DC": _m("Milk (Class III)", K, "Dairy", C, cftc=(MM, "052641")),
    "CB": _m("Butter", K, "Dairy", C, cftc=(MM, "050642")),
    "CSC": _m("Cheese", K, "Dairy", C, cftc=(MM, "063642")),
    "LBS": _m("Lumber", K, "Other", C, cftc=(MM, "058644")),
    "GSCI": _m("S&P GSCI commodity index", K, "Other"),
    # --- currencies
    "DX": _m("US dollar index", O, "Currencies", V, "UUP", cftc=(AM, "098662")),
    "E6": _m("Euro", O, "Currencies", V, "FXE", cftc=(AM, "099741")),
    "E7": _m("E-mini euro", O, "Currencies", V, "FXE", "E6", "mini"),
    "B6": _m("British pound", O, "Currencies", V, "FXB", cftc=(AM, "096742")),
    "J1": _m("Japanese yen", O, "Currencies", V, "FXY", cftc=(AM, "097741")),
    "J7": _m("E-mini Japanese yen", O, "Currencies", V, "FXY", "J1", "mini"),
    "A6": _m("Australian dollar", O, "Currencies", V, "FXA", cftc=(AM, "232741")),
    "AD": _m("Canadian dollar", O, "Currencies", V, "FXC", cftc=(AM, "090741")),
    "E1": _m("Swiss franc", O, "Currencies", V, "FXF", cftc=(AM, "092741")),
    "N6": _m("New Zealand dollar", O, "Currencies", C, cftc=(AM, "112741")),
    "MP": _m("Mexican peso", O, "Currencies", C, cftc=(AM, "095741")),
    "BR": _m("Brazilian real", O, "Currencies", V, cftc=(AM, "102741")),
    "T6": _m("South African rand", O, "Currencies", C, cftc=(AM, "122741")),
    "CNH": _m("Chinese yuan (offshore)", O, "Currencies"),
    "KRW": _m("Korean won", O, "Currencies"),
    "NOK": _m("Norwegian krone", O, "Currencies"),
    "SEK": _m("Swedish krona", O, "Currencies"),
    "SIR": _m("Indian rupee", O, "Currencies", W),
    "RP": _m("Euro / British pound", O, "Currencies", C, cftc=(AM, "299741")),
    "RY": _m("Euro / Japanese yen", O, "Currencies", C, cftc=(AM, "399741")),
    "PJY": _m("British pound / Japanese yen", O, "Currencies", C),
    # --- crypto, volatility
    "BTC": _m("Bitcoin", O, "Crypto", V, "IBIT", cftc=(AM, "133741")),
    "MBT": _m("Micro Bitcoin", O, "Crypto", V, "IBIT", "BTC", "micro", cftc=(AM, "133742")),
    "MET": _m("Micro Ether", O, "Crypto", C, cftc=(AM, "146022")),
    "VX": _m("VIX", O, "Volatility", V, cftc=(LEV, "1170E1")),
    "VXM": _m("Mini VIX", O, "Volatility", V, main="VX", relation="mini"),
    "FVSA": _m("VSTOXX (Europe volatility)", O, "Volatility"),
}
# BFX, FDIV and JB were left unnamed until FinzData's market list named them (BEL 20, DivDAX, SGX mini JGB; `finzdata/roots.json`).


def market_for(symbol: str) -> dict:
    """Definition of a symbol, known or not. Unknown symbols keep their code as the name."""
    m = MARKETS.get(symbol)
    if m is None:
        return {"name": symbol, "group": "Others", "subgroup": "Unidentified", "identified": False, "identity_basis": None,
                "etf": None, "main": None, "relation": None, "cftc": None}
    return {"name": m.name, "group": m.group, "subgroup": m.subgroup, "identified": True, "identity_basis": m.basis,
            "etf": m.etf, "main": m.main, "relation": m.relation, "cftc": m.cftc}


def cftc_codes() -> dict[tuple[str, str], list[str]]:
    """(dataset, participant) -> contract market codes we ask the CFTC for."""
    out: dict[tuple[str, str], list[str]] = {}
    for m in MARKETS.values():
        if m.cftc:
            out.setdefault(m.cftc[0], []).append(m.cftc[1])
    return {k: sorted(set(v)) for k, v in out.items()}
