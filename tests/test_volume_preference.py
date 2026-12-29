"""Crypto volume rule (user 2026-12-28): minimum 24h quote volume stays $1,000,000 (Binance and MEXC-only pairs);
pairs >= $10,000,000 are preferred when per-scan caps pick which signals to keep."""
import os, sys
os.environ.update(DATABASE_URL="", TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="1", AUTOTRADE_WORKER="0", ENABLE_SCHEDULER="0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import config as C, binance

def test_floor_is_one_million_and_preferred_is_ten_million():
    assert C.MIN_CRYPTO_VOL_USD == 1_000_000
    assert C.PREFERRED_CRYPTO_VOL_USD == 10_000_000

def test_floor_applies_to_binance_and_mexc_only(monkeypatch):
    monkeypatch.setattr(C, "MIN_CRYPTO_VOL_USD", 1_000_000)
    monkeypatch.setattr(binance, "vol24", lambda ttl=600: {"AAAUSDT": 2_000_000, "BBBUSDT": 900_000, "CCCUSDT": 500_000})
    from app import mexc_spot
    monkeypatch.setattr(mexc_spot, "vol24", lambda ttl=600: {"MX1USDT": 1_500_000, "MX2USDT": 700_000})
    monkeypatch.setattr(binance, "MEXC_ONLY", {"MX1USDT", "MX2USDT"})
    sigs = [dict(market="crypto", symbol=s, strategy="BRK") for s in ("AAAUSDT", "BBBUSDT", "CCCUSDT", "MX1USDT", "MX2USDT")]
    sigs.append(dict(market="forex", symbol="EURUSD", strategy="MF-REJ"))
    keep, skip = binance.liquid(sigs)
    assert [s["symbol"] for s in keep] == ["AAAUSDT", "MX1USDT", "EURUSD"]
    assert len(skip) == 3

def test_preferred_first_is_stable_and_drops_nothing(monkeypatch):
    monkeypatch.setattr(binance, "vol24", lambda ttl=600: {"LOWUSDT": 3_000_000, "BIGUSDT": 50_000_000, "MIDUSDT": 1_200_000, "BIG2USDT": 10_000_000})
    monkeypatch.setattr(binance, "MEXC_ONLY", set())
    sigs = [dict(market="crypto", symbol=s) for s in ("LOWUSDT", "BIGUSDT", "MIDUSDT", "BIG2USDT")] + [dict(market="forex", symbol="EURUSD")]
    out = binance.preferred_first(sigs)
    assert [s["symbol"] for s in out] == ["BIGUSDT", "BIG2USDT", "LOWUSDT", "MIDUSDT", "EURUSD"]
    assert len(out) == len(sigs)
