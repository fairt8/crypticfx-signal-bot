"""MEXC spot PUBLIC market data (no API keys) for the widened crypto scan universe.
Used only for USDT pairs that are not in the Binance top list, so no pair is scanned twice.
Candles are returned in exactly the Binance frame format: columns t o h l c v ct, closed candles only."""
import os, time, requests, pandas as pd
from . import config as C, binance

BASE = os.getenv("MEXC_SPOT_BASE", "https://api.mexc.com").rstrip("/")
S = requests.Session()
INTERVAL = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "60m", "60m": "60m", "4h": "4h", "1d": "1d"}
MAX_LIMIT = 500          # MEXC spot caps klines at 500 per call
LEV = ("3L", "3S", "5L", "5S", "4L", "4S", "2L", "2S")
FIAT = {"BRL", "TRY", "GBP", "AUD", "RUB", "UAH", "NGN", "ZAR", "PLN", "ARS", "JPY", "BIDR", "IDRT", "MXN", "COP", "CZK", "RON"}

def get(path, **p):
    for attempt in range(3):
        r = S.get(BASE + path, params=p, timeout=(5, 15))
        if r.status_code == 429 and attempt < 2:
            time.sleep(1.5 * (attempt + 1)); continue
        r.raise_for_status(); return r.json()

_V24 = {"t": 0, "v": {}}
def vol24(ttl=600):
    """24h quote volume (USDT) on MEXC spot for every symbol, cached 10 min."""
    if time.time() - _V24["t"] > ttl or not _V24["v"]:
        try:
            _V24["v"] = {t["symbol"]: float(t.get("quoteVolume") or 0) for t in get("/api/v3/ticker/24hr")}; _V24["t"] = time.time()
        except Exception: pass
    return _V24["v"]

def eligible_symbols():
    info = get("/api/v3/exchangeInfo")
    out = []
    for s in info.get("symbols", []):
        b = s.get("baseAsset") or ""
        if s.get("quoteAsset") != "USDT" or not s["symbol"].isascii() or not s["symbol"].isalnum(): continue
        if str(s.get("status")) not in ("1", "TRADING", "ENABLED"): continue
        if s.get("isSpotTradingAllowed") is False: continue
        if b in binance.STABLE or b in FIAT: continue
        if any(b.endswith(x) for x in ("UP", "DOWN", "BULL", "BEAR") + LEV): continue
        out.append(s["symbol"])
    return out

def top_usdt_symbols(n, exclude=()):
    """Top n eligible MEXC USDT spot pairs by 24h quote volume, skipping any symbol in exclude."""
    ex = set(exclude)
    syms = [s for s in eligible_symbols() if s not in ex]
    v = vol24(ttl=0)
    return sorted(syms, key=lambda s: -v.get(s, 0))[:max(0, n)]

def klines(symbol, interval, limit=300):
    iv = INTERVAL.get(interval, interval)
    d = get("/api/v3/klines", symbol=symbol, interval=iv, limit=min(int(limit), MAX_LIMIT))
    if not isinstance(d, list): raise RuntimeError(f"MEXC klines {symbol}: unexpected response")
    df = pd.DataFrame([row[:7] for row in d], columns=["t", "o", "h", "l", "c", "v", "ct"])
    df[["o", "h", "l", "c", "v"]] = df[["o", "h", "l", "c", "v"]].astype(float)
    df["t"] = pd.to_datetime(df.t.astype("int64"), unit="ms", utc=True); df["ct"] = pd.to_datetime(df.ct.astype("int64"), unit="ms", utc=True)
    now = pd.Timestamp.now(tz="UTC")
    return df[df.ct < now].reset_index(drop=True)   # closed candles only
