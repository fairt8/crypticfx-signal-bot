"""Merged Binance + MEXC scan universe and dedupe tests (mocked HTTP).
Run: python -m pytest -q tests/test_universe.py
Does not call Binance, MEXC, Telegram or any database."""
import os, sys
os.environ.update(DATABASE_URL="", TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="1",
                  MEXC_API_KEY="", MEXC_API_SECRET="", WEEX_API_KEY="", WEEX_API_SECRET="", WEEX_API_PASSPHRASE="",
                  AUTOTRADE_WORKER="0", ENABLE_SCHEDULER="0", OPENMARKET_API_KEY="", OPENMARKET_ENABLED="0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
import pytest
from app import config as C, binance, mexc_spot


def test_merge_drops_pairs_already_on_binance_list():
    b = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    m = ["ETHUSDT", "MXUSDT", "SOLUSDT", "KIIUSDT", "MXUSDT"]
    merged, only = binance.merge_universe(b, m, 500)
    assert only == ["MXUSDT", "KIIUSDT"]
    assert merged == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "MXUSDT", "KIIUSDT"]
    assert len(merged) == len(set(merged))


def test_merge_caps_mexc_additions():
    b = ["AUSDT", "BUSDT"]
    m = ["BUSDT"] + [f"M{i}USDT" for i in range(10)]
    merged, only = binance.merge_universe(b, m, 3)
    assert only == ["M0USDT", "M1USDT", "M2USDT"]
    assert len(merged) == 5


def test_merge_zero_mexc_keeps_binance_only():
    merged, only = binance.merge_universe(["AUSDT"], ["BUSDT"], 0)
    assert merged == ["AUSDT"] and only == []


def _binance_info():
    rows = [("BTC", "TRADING"), ("ETH", "TRADING"), ("USDC", "TRADING"), ("BTCUP", "TRADING"), ("OLD", "BREAK")]
    return {"symbols": [dict(symbol=b + "USDT", baseAsset=b, quoteAsset="USDT", status=st) for b, st in rows]}


def test_scan_universe_binance_top_by_24h_plus_mexc_only(monkeypatch):
    def bget(path, **p):
        if path == "/api/v3/exchangeInfo": return _binance_info()
        if path == "/api/v3/ticker/24hr":
            return [dict(symbol="BTCUSDT", quoteVolume="10"), dict(symbol="ETHUSDT", quoteVolume="50"),
                    dict(symbol="USDCUSDT", quoteVolume="999")]
        raise AssertionError(path)
    monkeypatch.setattr(binance, "get", bget)

    def mget(path, **p):
        if path == "/api/v3/exchangeInfo":
            rows = [dict(symbol=s, baseAsset=s[:-4], quoteAsset="USDT", status="1", isSpotTradingAllowed=True)
                    for s in ("ETHUSDT", "MXUSDT", "KIIUSDT", "BRLUSDT", "ABC3LUSDT", "LOWUSDT")]
            rows.append(dict(symbol="OFFUSDT", baseAsset="OFF", quoteAsset="USDT", status="1", isSpotTradingAllowed=False))
            return {"symbols": rows}
        if path == "/api/v3/ticker/24hr":
            return [dict(symbol="ETHUSDT", quoteVolume="900"), dict(symbol="MXUSDT", quoteVolume="300"),
                    dict(symbol="KIIUSDT", quoteVolume="500"), dict(symbol="BRLUSDT", quoteVolume="800"),
                    dict(symbol="ABC3LUSDT", quoteVolume="800"), dict(symbol="LOWUSDT", quoteVolume="1"),
                    dict(symbol="OFFUSDT", quoteVolume="999")]
        raise AssertionError(path)
    monkeypatch.setattr(mexc_spot, "get", mget)
    monkeypatch.setattr(mexc_spot, "_V24", {"t": 0, "v": {}})
    saved = set(binance.MEXC_ONLY)
    try:
        u = binance.scan_universe(2, 2)
        assert u == ["ETHUSDT", "BTCUSDT", "KIIUSDT", "MXUSDT"]
        assert binance.MEXC_ONLY == {"KIIUSDT", "MXUSDT"}
        assert binance.UNIVERSE_INFO == dict(binance=2, mexc_only=2, total=4)
    finally:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.update(saved)


def test_scan_universe_survives_mexc_failure(monkeypatch):
    def bget(path, **p):
        if path == "/api/v3/exchangeInfo": return _binance_info()
        return [dict(symbol="BTCUSDT", quoteVolume="10"), dict(symbol="ETHUSDT", quoteVolume="50")]
    def boom(*a, **k): raise RuntimeError("mexc down")
    monkeypatch.setattr(binance, "get", bget)
    monkeypatch.setattr(mexc_spot, "get", boom)
    saved = set(binance.MEXC_ONLY)
    try:
        assert binance.scan_universe(2, 5) == ["ETHUSDT", "BTCUSDT"]
        assert binance.MEXC_ONLY == set()
    finally:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.update(saved)


def test_mexc_klines_match_binance_frame_and_drop_open_candle(monkeypatch):
    now = pd.Timestamp.now(tz="UTC")
    step = 4 * 3600 * 1000
    start = int(now.timestamp() * 1000) - 3 * step
    rows = []
    for i in range(3):
        o = start + i * step
        rows.append([o, "1.0", "2.0", "0.5", "1.5", "10", o + step - 1, "15"])
    rows.append([int(now.timestamp() * 1000) - 1000, "1", "1", "1", "1", "1", int(now.timestamp() * 1000) + step, "1"])  # still open
    seen = {}
    def mget(path, **p):
        seen.update(p); return rows
    monkeypatch.setattr(mexc_spot, "get", mget)
    df = mexc_spot.klines("MXUSDT", "1h", 1000)
    assert seen["interval"] == "60m" and seen["limit"] == 500
    assert list(df.columns) == ["t", "o", "h", "l", "c", "v", "ct"]
    assert len(df) == 3 and df["c"].iloc[-1] == 1.5
    assert str(df["t"].dt.tz) == "UTC"


def test_klines_route_mexc_only_symbols_to_mexc(monkeypatch):
    calls = []
    monkeypatch.setattr(mexc_spot, "klines", lambda s, i, l=300: calls.append(("mexc", s)) or "m")
    monkeypatch.setattr(binance, "_klines_binance", lambda s, i, l=300: calls.append(("binance", s)) or pd.DataFrame({"x": [1]}))
    saved = set(binance.MEXC_ONLY)
    try:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.add("MXUSDT")
        assert binance.klines("MXUSDT", "4h") == "m"
        binance.klines("BTCUSDT", "4h")
        assert calls == [("mexc", "MXUSDT"), ("binance", "BTCUSDT")]
    finally:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.update(saved)


def test_liquidity_floor_uses_mexc_volume_for_mexc_only_pairs(monkeypatch):
    monkeypatch.setattr(C, "MIN_CRYPTO_VOL_USD", 1_000_000)
    monkeypatch.setattr(binance, "vol24", lambda ttl=600: {"BTCUSDT": 5e9, "THINUSDT": 10})
    monkeypatch.setattr(mexc_spot, "vol24", lambda ttl=600: {"MXUSDT": 2e6, "DUSTUSDT": 1000})
    saved = set(binance.MEXC_ONLY)
    try:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.update({"MXUSDT", "DUSTUSDT"})
        sigs = [dict(market="crypto", symbol=s) for s in ("BTCUSDT", "THINUSDT", "MXUSDT", "DUSTUSDT")]
        sigs.append(dict(market="forex", symbol="EURUSD"))
        keep, skip = binance.liquid(sigs)
        assert [s["symbol"] for s in keep] == ["BTCUSDT", "MXUSDT", "EURUSD"]
        assert len(skip) == 2
    finally:
        binance.MEXC_ONLY.clear(); binance.MEXC_ONLY.update(saved)
