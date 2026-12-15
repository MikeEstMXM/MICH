"""The ten built-in options strategies (citronix classes, SPY) by key, in the order the app shows them.

The worker runs one of these over any window when the composer asks for a window-matched number (a QQQ page's picker lists them over QQQ's
span); the API only needs the keys. Pure data, no citronix import.

`scripts/run_options.py` keeps its own copy of this list (its file is part of the pre-run's "is it current" check, so editing it would make
the host rerun everything); a test (`test_composer_matched.py`) pins the two lists to each other.
"""
from __future__ import annotations

import hashlib

# key -> (class name in citronix, label)
BUILTINS: list[tuple[str, str, str]] = [
    ("SPY_30D_95_110_COLLAR", "SPYCollar95_110Strategy", "Collar 95/110"),
    ("TREND_PUT_SPREAD", "TrendPutSpreadStrategy", "Trend put spread"),
    ("PARTIAL_COVERED_CALL", "PartialCoveredCallStrategy", "Partial covered call"),
    ("SPY_PUT_SPREAD_COLLAR", "SPYPutSpreadCollarStrategy", "Put-spread collar"),
    ("BULL_PUT_SPREAD", "BullPutCreditSpreadStrategy", "Bull put spread"),
    ("CONDITIONAL_BXMC", "ConditionalBXMCStrategy", "Conditional covered call"),
    ("CITRON_HMM_BXMC", "CitronHMMBXMCStrategy", "Regime covered call"),
    ("RISK_BUDGET_PUT_SPREAD", "RiskBudgetedVariancePremiumStrategy", "Risk-budget put spread"),
    ("DELTA_BUDGET_COLLAR", "RiskBudgetedDeltaCollarStrategy", "Delta-budget collar"),
    ("CITRON_HMM_COLLAR", "CitronHMMCollarStrategy", "Regime collar"),
]
BENCHMARK_CLASS = "SPYBuyHoldStrategy"
KEYS = tuple(k for k, _, _ in BUILTINS)
CLASS_OF = {k: c for k, c, _ in BUILTINS}


def is_builtin(key: object) -> bool:
    return isinstance(key, str) and key in CLASS_OF


def builtin_hash(key: str) -> str:
    """The cache identity of a built-in run (the worker keys its cache by a 64-hex hash; a saved strategy's is its spec's hash)."""
    return hashlib.sha256(f"builtin:{key}".encode()).hexdigest()
