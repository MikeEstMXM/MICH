"""Currency and quote unit of every market: what the price on the board is a price OF. Factual labels only.

`currency` is the currency the price is in (ISO code) or None where it is not a money amount (index points, yields, ratios).
`unit` says what one price means. Where an exchange quotes a currency pair the unit names both sides ("US dollars per euro").
Source: the exchanges' contract specifications, checked against the level of our prices (a Japanese yen future at 0.0064 is dollars
per yen, a Korean won future at 0.00069 is dollars per won, the euro / yen cross at 180 is yen per euro). Not every spec was opened:
codes marked `?` below were set from the price level and the vendor's name alone.

A market the table does not know still works: currency and unit are None.
"""
from __future__ import annotations

PTS = "index points"
_U: dict[str, tuple[str | None, str | None]] = {}


def _add(codes: str, currency: str | None, unit: str | None) -> None:
    for c in codes.split():
        _U[c] = (currency, unit)


# stock indexes
_add("ES NQ YM RTY EW ESG MES MNQ M2K XAE XAF XAI GSCI", "USD", PTS)
_add("NKD", "USD", PTS)
_add("NIY", "JPY", PTS)
_add("MME MFS MURA ZTWA", "USD", PTS)
_add("FMWO", "USD", PTS)                        # ?
_add("ZRPA", "EUR", PTS)                        # ? MSCI Europe NTR in euro (docs/decisions.md)
_add("FDAX FDXM FDXS FSMX FTDX FDIV FESX FXXP FCE MFC FTI MAX PSI BFX", "EUR", PTS)
_add("FTUK", "GBP", PTS)
# interest rates: bonds are quoted in percent of face value, short rates as 100 minus the rate
_add("ZT ZF ZN TN US UB", "USD", "percent of face value")
_add("FGBS FGBM FGBL FGBX FOAT FBTP FBTS FBON", "EUR", "percent of face value")
_add("G", "GBP", "percent of face value")
_add("JB", "JPY", "yen per 100 yen of face value")
_add("ZQ SR1 SR3", "USD", "100 minus the rate (percent)")
_add("ER FEU3", "EUR", "100 minus the rate (percent)")
_add("SO3", "GBP", "100 minus the rate (percent)")
# energy
_add("CL MCL BZ B", "USD", "US dollars per barrel")
_add("HO RB", "USD", "US dollars per gallon")
_add("NG QG HH", "USD", "US dollars per MMBtu")
_add("TTF", "EUR", "euros per MWh")
# metals
_add("GC MGC SI SIL PL PA", "USD", "US dollars per troy ounce")
_add("HG", "USD", "US dollars per pound")
_add("ALI", "USD", "US dollars per tonne")
_add("HRC", "USD", "US dollars per short ton")
# grains, oilseeds
_add("ZC XC ZS ZW KE ZO", "USD", "US cents per bushel")
_add("ZM", "USD", "US dollars per short ton")
_add("ZL", "USD", "US cents per pound")
_add("ZR", "USD", "US dollars per hundredweight")
_add("EBM", "EUR", "euros per tonne")
_add("RS", "CAD", "Canadian dollars per tonne")
# softs
_add("KC SB CT OJ", "USD", "US cents per pound")
_add("CC RM", "USD", "US dollars per tonne")
_add("C", "GBP", "pounds per tonne")
# livestock, dairy, other
_add("LE GF HE PRK", "USD", "US cents per pound")
_add("DC", "USD", "US dollars per hundredweight")
_add("CB CSC", "USD", "US dollars per pound")
_add("LBS", "USD", "US dollars per 1,000 board feet")
# currencies (CME quotes most of them as US dollars per unit of the other currency)
_add("E6 E7", "USD", "US dollars per euro")
_add("B6", "USD", "US dollars per pound")
_add("J1 J7", "USD", "US dollars per yen")
_add("A6", "USD", "US dollars per Australian dollar")
_add("AD", "USD", "US dollars per Canadian dollar")
_add("E1", "USD", "US dollars per Swiss franc")
_add("N6", "USD", "US dollars per New Zealand dollar")
_add("MP", "USD", "US dollars per Mexican peso")
_add("BR", "USD", "US dollars per Brazilian real")
_add("T6", "USD", "US dollars per South African rand")
_add("KRW", "USD", "US dollars per Korean won")
_add("NOK", "USD", "US dollars per Norwegian krone")      # ?
_add("SEK", "USD", "US dollars per Swedish krona")        # ?
_add("SIR", "USD", "US dollars per Indian rupee")         # ?
_add("CNH", "CNH", "offshore yuan per US dollar")
_add("RP", "GBP", "pounds per euro")
_add("RY", "JPY", "yen per euro")
_add("PJY", "JPY", "yen per pound")
_add("DX", None, PTS)
# crypto, volatility
_add("BTC MBT", "USD", "US dollars per bitcoin")
_add("MET", "USD", "US dollars per ether")
_add("VX VXM", None, "volatility index points")
_add("FVSA", None, "volatility index points")


def unit_for(symbol: str) -> tuple[str | None, str | None]:
    """(currency, unit) of a market; (None, None) when unknown."""
    return _U.get(symbol, (None, None))
