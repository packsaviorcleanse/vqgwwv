# free signals: https://194-242-56-10.sslip.io/m/gh
"""Instrument catalog: contract specs for every tradable symbol, broker-symbol canonicalization and currency conversion.

A *canonical* symbol (``EURUSD``, ``XAUUSD``, ``BTCUSD``) names the same market at every broker. Each broker
account maps it to its own symbol (``EURUSDm`` on an MT5 broker, ``B-BTC_USDT`` on CoinDCX, ``BTC-USD`` on
Coinbase) and may have its own contract details; those come from the broker. ``BUILTIN`` holds sensible specs
for the Demo / Paper desk and for strategies that round prices.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, replace
from typing import Callable, Iterable, Optional

ASSET_CLASSES = ("forex", "metal", "crypto", "index", "other")
USD_LIKE = {"USD", "USDT", "USDC"}


@dataclass(frozen=True)
class InstrumentSpec:
    """Contract details used for sizing, rounding and strategy thresholds."""

    symbol: str
    pip_size: float  # price units per pip
    point: float  # price units per broker point
    contract_size: float  # units of the base asset per 1.0 lot
    volume_min: float
    volume_step: float
    volume_max: float
    digits: int
    sessions_matter: bool
    asset_class: str = "other"
    base: str = ""
    quote: str = "USD"
    description: str = ""
    broker_symbol: str = ""  # the broker's name for it (empty = same as ``symbol``)
    # synthetic Demo market parameters (price level, per-bar volatility, relative or absolute)
    demo_price: float = 0.0
    demo_vol: float = 0.0
    demo_spread_points: tuple[int, int] = (10, 20)

    @property
    def canonical(self) -> str:
        return self.symbol

    def to_dict(self) -> dict:
        d = asdict(self)
        d["demo_spread_points"] = list(self.demo_spread_points)
        return d


def _fx(sym: str, price: float, vol_rel: float, desc: str) -> InstrumentSpec:
    jpy = sym.endswith("JPY")
    return InstrumentSpec(sym, 0.01 if jpy else 0.0001, 0.001 if jpy else 0.00001, 100000.0, 0.01, 0.01, 100.0,
                          3 if jpy else 5, False, "forex", sym[:3], sym[3:], desc, demo_price=price, demo_vol=vol_rel,
                          demo_spread_points=(6, 16))


def _crypto(base: str, price: float, digits: int, desc: str, vmin: float = 0.01) -> InstrumentSpec:
    point = 10.0 ** -digits
    return InstrumentSpec(f"{base}USD", point * 100, point, 1.0, vmin, vmin, 100000.0 if price < 10 else 1000.0, digits,
                          False, "crypto", base, "USD", desc, demo_price=price, demo_vol=0.0012,
                          demo_spread_points=(int(price * 0.0001 / point) or 1, int(price * 0.0003 / point) or 3))


BUILTIN: dict[str, InstrumentSpec] = {
    # Gold: 1 pip = $0.10, 1 point = $0.01, 1 lot = 100 oz. The Demo generator for XAUUSD/BTCUSD is the original one.
    "XAUUSD": InstrumentSpec("XAUUSD", 0.10, 0.01, 100.0, 0.01, 0.01, 50.0, 2, True, "metal", "XAU", "USD", "Gold vs US Dollar",
                             demo_price=2650.0, demo_vol=0.55, demo_spread_points=(16, 30)),
    "XAGUSD": InstrumentSpec("XAGUSD", 0.01, 0.001, 5000.0, 0.01, 0.01, 50.0, 3, True, "metal", "XAG", "USD", "Silver vs US Dollar",
                             demo_price=31.0, demo_vol=0.0011, demo_spread_points=(20, 40)),
    # Bitcoin CFD: 1 lot = 1 BTC
    "BTCUSD": InstrumentSpec("BTCUSD", 1.0, 0.01, 1.0, 0.01, 0.01, 20.0, 2, False, "crypto", "BTC", "USD", "Bitcoin vs US Dollar",
                             demo_price=95000.0, demo_vol=0.0011, demo_spread_points=(1200, 2400)),
    "ETHUSD": _crypto("ETH", 3400.0, 2, "Ethereum vs US Dollar"),
    "SOLUSD": _crypto("SOL", 190.0, 2, "Solana vs US Dollar"),
    "XRPUSD": _crypto("XRP", 2.2, 4, "XRP vs US Dollar", vmin=1.0),
    "BNBUSD": _crypto("BNB", 680.0, 2, "BNB vs US Dollar"),
    "DOGEUSD": _crypto("DOGE", 0.32, 5, "Dogecoin vs US Dollar", vmin=10.0),
    "ADAUSD": _crypto("ADA", 0.95, 4, "Cardano vs US Dollar", vmin=1.0),
    "LTCUSD": _crypto("LTC", 105.0, 2, "Litecoin vs US Dollar"),
    "AVAXUSD": _crypto("AVAX", 38.0, 2, "Avalanche vs US Dollar", vmin=0.1),
    "LINKUSD": _crypto("LINK", 23.0, 3, "Chainlink vs US Dollar", vmin=0.1),
    "EURUSD": _fx("EURUSD", 1.0850, 0.00035, "Euro vs US Dollar"),
    "GBPUSD": _fx("GBPUSD", 1.2700, 0.00040, "British Pound vs US Dollar"),
    "USDJPY": _fx("USDJPY", 151.50, 0.00040, "US Dollar vs Japanese Yen"),
    "USDCHF": _fx("USDCHF", 0.8850, 0.00035, "US Dollar vs Swiss Franc"),
    "AUDUSD": _fx("AUDUSD", 0.6550, 0.00040, "Australian Dollar vs US Dollar"),
    "NZDUSD": _fx("NZDUSD", 0.5950, 0.00040, "New Zealand Dollar vs US Dollar"),
    "USDCAD": _fx("USDCAD", 1.3900, 0.00030, "US Dollar vs Canadian Dollar"),
    "EURGBP": _fx("EURGBP", 0.8450, 0.00025, "Euro vs British Pound"),
    "EURJPY": _fx("EURJPY", 164.20, 0.00045, "Euro vs Japanese Yen"),
    "GBPJPY": _fx("GBPJPY", 192.30, 0.00050, "British Pound vs Japanese Yen"),
    "EURCHF": _fx("EURCHF", 0.9600, 0.00025, "Euro vs Swiss Franc"),
    "AUDJPY": _fx("AUDJPY", 99.20, 0.00045, "Australian Dollar vs Japanese Yen"),
}


class _Specs(dict):
    """``SPECS[symbol]`` for strategies and sizing. Unknown symbols that a broker registered resolve too."""

    def __missing__(self, key: str) -> InstrumentSpec:
        canon = canonicalize(key)
        if canon and canon != key and dict.__contains__(self, canon):
            return dict.__getitem__(self, canon)
        raise KeyError(key)


SPECS: dict[str, InstrumentSpec] = _Specs(BUILTIN)


def register(spec: InstrumentSpec) -> None:
    """Make a broker-only canonical symbol known to strategies (``SPECS``). Built-in specs are never replaced."""
    if spec.symbol not in SPECS:
        SPECS[spec.symbol] = spec


def get_spec(symbol: str) -> Optional[InstrumentSpec]:
    try:
        return SPECS[symbol]
    except KeyError:
        return None


def asset_class_of(symbol: str) -> str:
    s = get_spec(symbol)
    return s.asset_class if s else "other"


# ------------------------------------------------------------------ canonicalization
_CRYPTO_BASES = {"BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "ADA", "LTC", "AVAX", "LINK", "DOT", "MATIC", "POL", "TRX", "SHIB",
                 "BCH", "XLM", "ATOM", "UNI", "NEAR", "APT", "ARB", "OP", "SUI", "PEPE", "TON", "ETC", "FIL", "INJ", "AAVE"}
_FIAT = {"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "SGD", "HKD", "NOK", "SEK", "DKK", "ZAR", "MXN", "TRY",
         "PLN", "CNH", "INR", "HUF", "CZK"}
_ALIASES = {"GOLD": "XAUUSD", "SILVER": "XAGUSD", "XBTUSD": "BTCUSD", "BITCOIN": "BTCUSD", "ETHEREUM": "ETHUSD"}


def canonicalize(name: str, base: str = "", quote: str = "") -> str:
    """Best-effort canonical symbol for a broker symbol.

    ``EURUSDm``/``EURUSD.``/``EURUSD.pro`` → EURUSD, ``GOLD`` → XAUUSD, ``B-BTC_USDT`` → BTCUSD, ``BTC-USD`` → BTCUSD.
    When the broker reports base/quote currencies they win. USDT/USDC quotes are treated as USD.
    """
    raw = (name or "").strip()
    up = raw.upper()
    b_, q_ = (base or "").upper(), (quote or "").upper()
    q_ = "USD" if q_ in USD_LIKE else q_
    # Broker currencies win only for real pairs: CFDs on indices and stocks report base == profit currency
    # (SPI200 → AUD/AUD, AAPL → USD/USD), and a named alias (GOLD) carries no base in its name.
    if b_ and q_ and b_ != q_ and (not up or b_ in up):
        return f"{b_}{q_}"
    if up in _ALIASES:
        return _ALIASES[up]
    for k, v in _ALIASES.items():
        if up.startswith(k) and len(up) <= len(k) + 4:
            return v
    m = re.match(r"^B-([A-Z0-9]+)_([A-Z]+)$", up)  # CoinDCX futures
    if m:
        return canonicalize("", m.group(1), m.group(2))
    m = re.match(r"^([A-Z0-9]+)[-_/]([A-Z]+)(?:-PERP.*)?$", up)  # Coinbase BTC-USD, BTC/USD, BTC_USDT
    if m:
        return canonicalize("", m.group(1), m.group(2))
    m = re.match(r"^([A-Z]{3})([A-Z]{3})", up)  # MT5 forex/metal with suffix
    if m and (m.group(1) in _FIAT | {"XAU", "XAG", "XPT", "XPD"}) and m.group(2) in _FIAT:
        return m.group(1) + m.group(2)
    for b in sorted(_CRYPTO_BASES, key=len, reverse=True):  # BTCUSD, BTCUSDT, BTCUSDm, ETHUSD.
        if up.startswith(b):
            rest = up[len(b):]
            for q in ("USDT", "USDC", "USD"):
                if rest.startswith(q):
                    return f"{b}USD"
    m = re.match(r"^([A-Z0-9]+?)(?:[._#-][A-Z0-9]{0,6})?$", up)  # index/stock CFD with a broker suffix: SPI200.r → SPI200
    return m.group(1) if m else up


def classify(canonical: str, hint: str = "") -> str:
    """Asset class from a canonical symbol (and an optional broker path such as ``Forex\\Majors``)."""
    h = hint.lower()
    if canonical in BUILTIN:
        return BUILTIN[canonical].asset_class
    if "crypto" in h:
        return "crypto"
    if "metal" in h or canonical[:3] in {"XAU", "XAG", "XPT", "XPD"}:
        return "metal"
    if "forex" in h or "fx" in h or (len(canonical) == 6 and canonical[:3] in _FIAT and canonical[3:] in _FIAT):
        return "forex"
    if "ind" in h:
        return "index"
    for b in _CRYPTO_BASES:
        if canonical.startswith(b) and canonical.endswith("USD"):
            return "crypto"
    return "other"


def split_pair(canonical: str) -> tuple[str, str]:
    s = get_spec(canonical)
    if s and s.base:
        return s.base, s.quote
    if canonical.endswith("USD"):
        return canonical[:-3], "USD"
    if len(canonical) == 6:
        return canonical[:3], canonical[3:]
    return canonical, "USD"


# ------------------------------------------------------------------ currency conversion
def quote_to_usd(quote: str, price_of: Callable[[str], Optional[float]]) -> float:
    """How many USD one unit of ``quote`` currency is worth, using live prices of USD pairs.

    ``price_of(symbol)`` returns the last price of a canonical symbol or None. Falls back to 1.0 only for USD-like
    quotes; for others with no price available it raises, because sizing with a wrong rate is not acceptable.
    """
    q = (quote or "USD").upper()
    if q in USD_LIKE:
        return 1.0
    direct = price_of(f"{q}USD")
    if direct:
        return float(direct)
    inverse = price_of(f"USD{q}")
    if inverse:
        return 1.0 / float(inverse)
    raise LookupError(f"No {q}USD or USD{q} price available to convert {q} to USD.")


@dataclass
class CatalogEntry:
    """One instrument as a broker account offers it."""

    canonical: str
    broker_symbol: str
    asset_class: str
    spec: InstrumentSpec
    description: str = ""
    tradable: bool = True
    note: str = ""  # e.g. "USDT-quoted", "long only (spot)"

    def to_dict(self) -> dict:
        return {"canonical": self.canonical, "symbol": self.broker_symbol, "asset_class": self.asset_class,
                "description": self.description or self.spec.description, "tradable": self.tradable, "note": self.note,
                "digits": self.spec.digits, "point": self.spec.point, "contract_size": self.spec.contract_size,
                "volume_min": self.spec.volume_min, "volume_step": self.spec.volume_step, "volume_max": self.spec.volume_max}


def builtin_catalog(symbols: Optional[Iterable[str]] = None) -> list[CatalogEntry]:
    keys = list(symbols) if symbols is not None else list(BUILTIN)
    return [CatalogEntry(k, k, BUILTIN[k].asset_class, BUILTIN[k], BUILTIN[k].description) for k in keys if k in BUILTIN]


def spec_with(spec: InstrumentSpec, **kw) -> InstrumentSpec:
    return replace(spec, **kw)


__all__ = ["InstrumentSpec", "SPECS", "BUILTIN", "CatalogEntry", "register", "get_spec", "canonicalize", "classify",
           "split_pair", "quote_to_usd", "builtin_catalog", "asset_class_of", "spec_with", "ASSET_CLASSES", "USD_LIKE",
           "field"]
