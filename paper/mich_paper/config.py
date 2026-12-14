"""Settings, read once from the environment, and the paper-only guard.

Nothing here ever prints a key. `load_keys` reads the two names from the environment or from the 600 env file the
deploy mounts read-only (default /run/secrets/alpaca-paper.env; on the host /home/mharm/sysop/secrets/alpaca-paper.env).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Mapping
from urllib.parse import urlparse

PAPER_HOST = "paper-api.alpaca.markets"
PAPER_BASE_URL = f"https://{PAPER_HOST}"
DATA_HOST = "data.alpaca.markets"
DATA_BASE_URL = f"https://{DATA_HOST}"
KEY_ENV_FILE = "/run/secrets/alpaca-paper.env"

# Env names other Alpaca tooling uses for the endpoint or the live/paper switch. If any of them points anywhere but
# paper we refuse to start instead of quietly ignoring it: a mis-set variable is a sign that someone expects live.
_ENDPOINT_NAMES = ("ALPACA_BASE_URL", "ALPACA_ENDPOINT", "APCA_API_BASE_URL", "ALPACA_API_URL", "ALPACA_TRADING_URL")


class ConfigError(RuntimeError):
    pass


def assert_paper_url(url: str) -> str:
    """Hard refusal of anything that is not the Alpaca paper trading host over https."""
    p = urlparse(url)
    if p.scheme != "https" or p.hostname != PAPER_HOST or p.port not in (None, 443) or p.username or p.password:
        raise ConfigError(f"refusing to use a non-paper Alpaca base URL: {p.scheme}://{p.hostname}")
    return f"https://{PAPER_HOST}"


def assert_paper_environment(env: "Mapping[str, str] | None" = None) -> None:
    env = os.environ if env is None else env
    for name in _ENDPOINT_NAMES:
        v = (env.get(name) or "").strip()
        if v:
            assert_paper_url(v)
    flag = (env.get("ALPACA_PAPER_TRADE") or env.get("APCA_PAPER") or "").strip().lower()
    if flag in ("false", "0", "no", "off"):
        raise ConfigError("refusing to start: ALPACA_PAPER_TRADE says live trading")


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().removeprefix("export ").strip()
        out[k] = v.strip().strip("'\"")
    return out


def load_keys(env: "Mapping[str, str] | None" = None, env_file: str | None = None) -> tuple[str, str]:
    """(key id, secret). Environment first, then the mounted env file. Live key ids (AK...) are refused."""
    env = os.environ if env is None else env
    key, secret = env.get("ALPACA_API_KEY"), env.get("ALPACA_SECRET_KEY")
    if not (key and secret):
        path = Path(env_file or env.get("MICH_PAPER_KEY_FILE") or KEY_ENV_FILE)
        if not path.is_file():
            raise ConfigError(f"no Alpaca keys: set ALPACA_API_KEY / ALPACA_SECRET_KEY or mount {path}")
        vals = _parse_env_file(path)
        key, secret = vals.get("ALPACA_API_KEY"), vals.get("ALPACA_SECRET_KEY")
    if not (key and secret):
        raise ConfigError("ALPACA_API_KEY / ALPACA_SECRET_KEY missing")
    if not key.startswith("PK"):
        raise ConfigError("refusing a key id that does not look like a paper key (paper key ids start with PK)")
    return key, secret


@dataclass(frozen=True)
class Settings:
    paper_dir: Path = field(default_factory=lambda: Path(os.environ.get("MICH_PAPER_DIR", "/data/mich/paper")))
    citronix_dir: Path | None = None  # None: whatever `import options_backtester` finds (vendor/ or the image)
    tick_seconds: float = float(os.environ.get("MICH_PAPER_TICK_S", "5"))
    # schedule, America/New_York wall clock (see docs/decisions.md > Paper trading > Schedule)
    decide_at: str = os.environ.get("MICH_PAPER_DECIDE_AT", "10:00")
    eod_after_close_min: int = int(os.environ.get("MICH_PAPER_EOD_MIN_AFTER_CLOSE", "20"))
    latest_decide: str = "15:00"  # no entry runs after this (expiry-day cut-off from Alpaca is 15:30)
    retry_every_min: int = 15
    max_attempts: int = 3
    # order handling
    phase_timeout_s: float = float(os.environ.get("MICH_PAPER_PHASE_TIMEOUT_S", "25"))
    poll_s: float = 1.0
    entry_reserve_pct: float = 0.02   # of a new book's cash kept as a cushion for the net cost of later rolls
    cash_reserve: float = 25.0  # a book never plans to go below this (fees, rounding)
    stock_limit_cap: float = 0.0010  # a share order's limit is at most 0.10% through the touch
    option_aggressiveness: float = 0.5  # 0 = mid, 1 = the touch; limit never goes past the touch
    max_spread_frac: float = 0.25  # a leg whose spread is wider than this share of its mid (and > $0.50) is skipped
    # data
    history_days: int = 1400
    quote_max_age_s: int = 900
    minimums_refresh_s: int = 1800

    @property
    def db_path(self) -> Path:
        return self.paper_dir / "books.db"

    @property
    def inbox(self) -> Path:
        return self.paper_dir / "inbox"

    @property
    def public(self) -> Path:
        return self.paper_dir / "public"

    @property
    def results(self) -> Path:
        return self.public / "commands"

    @property
    def notify_outbox(self) -> Path:
        return self.paper_dir / "notify"

    @property
    def archive(self) -> Path:
        return self.paper_dir / "archive"
