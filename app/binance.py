import requests, pandas as pd
from concurrent.futures import ThreadPoolExecutor
from . import config as C
S = requests.Session()
if C.BINANCE_API_KEY: S.headers["X-MBX-APIKEY"] = C.BINANCE_API_KEY
STABLE = {"USDC","FDUSD","TUSD","BUSD","DAI","USDP","EUR","AEUR","PAX","USDS","EURI","XUSD","USD1","BFUSD","RLUSD","PAXG","WBTC","WBETH","BNSOL"}
def get(path, **p):
    r = S.get(C.BINANCE_BASE + path, params=p, timeout=(5, 15)); r.raise_for_status(); return r.json()

_V24 = {"t": 0, "v": {}}
def vol24(ttl=600):
    """24h quote volume (USDT) for every symbol from ONE /ticker/24hr call, cached 10 min."""
    import time
    if time.time() - _V24["t"] > ttl or not _V24["v"]:
        try: _V24["v"] = {t["symbol"]: float(t["quoteVolume"]) for t in get("/api/v3/ticker/24hr")}; _V24["t"] = time.time()
        except Exception: pass
    return _V24["v"]
def vol_of(sym, cache={}):
    """24h quote volume (USDT) of a crypto pair: MEXC volume for MEXC-only pairs, Binance otherwise. None if unknown."""
    if sym in MEXC_ONLY:
        from . import mexc_spot; return mexc_spot.vol24().get(sym)
    return vol24().get(sym)
def preferred_first(sigs, key=lambda s: (s.get("market"), s.get("symbol"))):
    """Stable reorder: crypto signals on pairs with 24h quote volume >= PREFERRED_CRYPTO_VOL_USD first, then the rest
    ($1M-$10M, forex, unknown volume) in their original order. Nothing is dropped."""
    if not C.PREFERRED_CRYPTO_VOL_USD: return list(sigs)
    def pref(s):
        try:
            mk, sym = key(s)
            if mk != "crypto": return 1
            q = vol_of(sym)
            return 0 if q is not None and q >= C.PREFERRED_CRYPTO_VOL_USD else 1
        except Exception: return 1
    return sorted(sigs, key=pref)
def liquid(sigs, key=lambda s: (s.get("market"), s.get("symbol"))):
    """Split new signals into (kept, skipped) by the crypto liquidity floor. Forex and unknown volumes are kept (fail-open).
    Pairs scanned from MEXC (not on the Binance list) are judged by their MEXC 24h quote volume, same floor."""
    if not C.MIN_CRYPTO_VOL_USD: return list(sigs), []
    keep, skip = [], []; v = None; mv = None
    for s in sigs:
        mk, sym = key(s)
        if mk != "crypto": keep.append(s); continue
        if sym in MEXC_ONLY:
            if mv is None:
                from . import mexc_spot; mv = mexc_spot.vol24()
            q = mv.get(sym)
        else:
            v = v if v is not None else vol24()
            q = v.get(sym)
        (skip if q is not None and q < C.MIN_CRYPTO_VOL_USD else keep).append(s)
    return keep, [f"{key(s)[1]} {(s.get('strategy') or 'DON20') if isinstance(s, dict) else ''}".strip() for s in skip]
def top_usdt_symbols(n=C.CRYPTO_TOP_N):
    """Top n USDT spot pairs by quote volume over the last 48h (rolling 2d window)."""
    info = get("/api/v3/exchangeInfo", permissions="SPOT")
    syms = [s["symbol"] for s in info["symbols"] if s["quoteAsset"]=="USDT" and s["symbol"].isascii() and s["symbol"].isalnum() and s["status"]=="TRADING"
            and s["baseAsset"] not in STABLE and not any(s["baseAsset"].endswith(x) for x in ("UP","DOWN","BULL","BEAR"))]
    # prefilter by 24h volume, then rank by true 48h rolling volume
    t24 = {t["symbol"]: float(t["quoteVolume"]) for t in get("/api/v3/ticker/24hr")}
    pre = sorted(syms, key=lambda s: -t24.get(s,0))[:min(len(syms), n+80)]
    vol = {}
    import json
    for i in range(0, len(pre), 100):
        chunk = pre[i:i+100]
        for t in get("/api/v3/ticker", symbols=json.dumps(chunk, separators=(",",":")), windowSize="2d", type="MINI"):
            vol[t["symbol"]] = float(t["quoteVolume"])
    return sorted(vol, key=lambda s: -vol[s])[:n]

MEXC_ONLY = set()   # symbols in the scan universe that come from MEXC spot (never also scanned from Binance)
SOURCE_OF = {}      # symbol -> "binance" | "mexc" for the current universe
UNIVERSE_INFO = {}  # counts of the last universe build

def top_usdt_symbols_24h(n=C.CRYPTO_TOP_N):
    """Top n USDT spot pairs by 24h quote volume."""
    info = get("/api/v3/exchangeInfo", permissions="SPOT")
    syms = [s["symbol"] for s in info["symbols"] if s["quoteAsset"]=="USDT" and s["symbol"].isascii() and s["symbol"].isalnum() and s["status"]=="TRADING"
            and s["baseAsset"] not in STABLE and not any(s["baseAsset"].endswith(x) for x in ("UP","DOWN","BULL","BEAR"))]
    t24 = {t["symbol"]: float(t["quoteVolume"]) for t in get("/api/v3/ticker/24hr")}
    return sorted(syms, key=lambda s: -t24.get(s, 0))[:n]

def merge_universe(binance_syms, mexc_syms, n_mexc=C.MEXC_TOP_N):
    """Binance list first, then MEXC pairs not already in it (no duplicate pairs). Returns (merged, mexc_only)."""
    b = list(dict.fromkeys(binance_syms)); seen = set(b); m = []
    for s in mexc_syms:
        if len(m) >= n_mexc: break
        if s in seen: continue
        seen.add(s); m.append(s)
    return b + m, m

def scan_universe(n_binance=C.CRYPTO_TOP_N, n_mexc=C.MEXC_TOP_N):
    """Scan universe: top n_binance Binance USDT pairs by 24h quote volume + up to n_mexc MEXC USDT pairs by 24h quote
    volume that are not in the Binance list. If MEXC fails, the Binance list alone is used."""
    b = top_usdt_symbols_24h(n_binance); m = []
    if n_mexc > 0:
        try:
            from . import mexc_spot
            m = mexc_spot.top_usdt_symbols(n_mexc + len(b), exclude=b)
        except Exception as e:
            print(f"[universe] MEXC pair list failed ({type(e).__name__}); Binance list only", flush=True); m = []
    merged, mexc_only = merge_universe(b, m, n_mexc)
    MEXC_ONLY.clear(); MEXC_ONLY.update(mexc_only)
    SOURCE_OF.clear(); SOURCE_OF.update({s: "binance" for s in b}); SOURCE_OF.update({s: "mexc" for s in mexc_only})
    UNIVERSE_INFO.clear(); UNIVERSE_INFO.update(binance=len(b), mexc_only=len(mexc_only), total=len(merged))
    print(f"[universe] {len(merged)} crypto pairs: {len(b)} Binance + {len(mexc_only)} MEXC-only (deduped)", flush=True)
    return merged

def _klines_binance(symbol, interval, limit=300):
    d = get("/api/v3/klines", symbol=symbol, interval=interval, limit=limit)
    df = pd.DataFrame(d, columns="t o h l c v ct qv n tb tq i".split())[["t","o","h","l","c","v","ct"]]
    df[["o","h","l","c","v"]] = df[["o","h","l","c","v"]].astype(float)
    df["t"] = pd.to_datetime(df.t, unit="ms", utc=True); df["ct"] = pd.to_datetime(df.ct, unit="ms", utc=True)
    now = pd.Timestamp.now(tz="UTC")
    return df[df.ct < now].reset_index(drop=True)  # closed candles only

def klines(symbol, interval, limit=300):
    """Closed candles from Binance, falling back to OpenMarket when enabled and the primary fails or is empty.
    Pairs added from MEXC (MEXC_ONLY) are read from MEXC spot public klines instead."""
    if symbol in MEXC_ONLY:
        from . import mexc_spot
        return mexc_spot.klines(symbol, interval, limit)
    err = None
    try:
        df = _klines_binance(symbol, interval, limit)
        if df is not None and len(df):
            return df
    except Exception as e:
        err, df = e, None
    try:
        from . import openmarket as om
        if om.enabled():
            alt = om.crypto_klines(symbol, interval, limit)
            if alt is not None and len(alt):
                print(f"[binance] {symbol} {interval}: OpenMarket fallback ({len(alt)} bars)", flush=True)
                return alt
    except Exception as e:
        print(f"[binance] {symbol} {interval}: OpenMarket fallback failed: {type(e).__name__}", flush=True)
    if err is not None:
        raise err
    return df if df is not None else _klines_binance(symbol, interval, limit)

_DAILY = {}   # symbol -> (fetched_at, df); daily candles change slowly, refresh every DAILY_REFRESH_HOURS
def daily(symbol):
    import time as _t
    hit = _DAILY.get(symbol)
    if hit and _t.time() - hit[0] < C.DAILY_REFRESH_HOURS*3600: return hit[1]
    df = klines(symbol, "1d", 200)[["t","h","l","c","ct"]]
    _DAILY[symbol] = (_t.time(), df); _trim(_DAILY, C.DAILY_REFRESH_HOURS*3600*2, C.CACHE_MAX_SYMBOLS); return df
def _trim(cache, max_age_s, max_n):
    """Bound a {key: (fetched_at, value)} cache: drop entries older than max_age_s, then the oldest beyond max_n.
    (The crypto universe churns every few hours, so without this delisted/rotated symbols stayed in RAM forever.)"""
    import time as _t
    now = _t.time()
    for k in [k for k, v in list(cache.items()) if not v or now - v[0] > max_age_s]: cache.pop(k, None)
    if len(cache) > max_n:
        for k, _ in sorted(cache.items(), key=lambda kv: kv[1][0])[:len(cache) - max_n]: cache.pop(k, None)

def fetch_pair(symbol):
    return klines(symbol, "4h", 300), klines(symbol, C.LTF, 400), (klines(symbol, "1h", 300) if C.ENABLE_CHK else None)

def fetch_many(symbols, workers=None):
    workers = workers or C.SCAN_WORKERS
    out = {}
    def f(s):
        try: return s, fetch_pair(s)
        except Exception as e: return s, None
    # bounded: no single symbol (or the whole batch) can block the scan; stragglers are abandoned
    import time as _t
    from concurrent.futures import wait
    ex = ThreadPoolExecutor(workers); futs = [ex.submit(f, s) for s in symbols]
    done, pending = wait(futs, timeout=C.FETCH_BUDGET_S)
    for fu in done:
        try:
            s, r = fu.result()
            if r: out[s] = r
        except Exception: pass
    ex.shutdown(wait=False, cancel_futures=True)
    if pending: print(f"[binance] fetch budget hit: {len(pending)} symbols skipped", flush=True)
    return out
