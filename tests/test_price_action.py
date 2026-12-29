"""Background price-action strategies, shadow tags and auto-promotion (synthetic candles only, SQLite temp DB).
Run: python -m pytest -q tests/test_price_action.py"""
import os, sys, tempfile
os.environ.update(DATABASE_URL="", TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID="1", AUTOTRADE_WORKER="0", ENABLE_SCHEDULER="0",
                  OPENMARKET_API_KEY="", OPENMARKET_ENABLED="0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd, pytest
from app import config as C
_TMP_DB = os.path.join(tempfile.mkdtemp(), "t.db")

import pytest as _pt
@_pt.fixture(autouse=True)
def _use_tmp_db(monkeypatch):
    monkeypatch.setattr(C, "DB_PATH", _TMP_DB)
    yield
from app import db, strategies as SG, price_action as PA, promotion as PR, outcomes, alerts

def frame(closes, wick=0.004, start="2026-01-01", freq="4h", vol=1000.0):
    closes = np.asarray(closes, float)
    o = np.r_[closes[0], closes[:-1]]
    h = np.maximum(o, closes) * (1 + wick); l = np.minimum(o, closes) * (1 - wick)
    t = pd.date_range(start, periods=len(closes), freq=freq, tz="UTC")
    return pd.DataFrame(dict(t=t, o=o, h=h, l=l, c=closes, v=vol, ct=t + pd.Timedelta(freq)))

def trend_up(n=300, seed=1):
    rng = np.random.default_rng(seed)
    return 100 * np.exp(np.cumsum(rng.normal(0.0015, 0.012, n)))

def test_background_tier_defaults_and_live_unchanged():
    db.init()
    for k in PA.KEYS: assert SG.status(k) == "background" and SG.active(k)
    assert SG.status("BRK") == "primary" and SG.status("CHK") == "secondary" and SG.status("FVG") == "retired"
    assert not alerts.should_push("PA-PIN") and not alerts.should_push("BRK-RT")
    assert alerts.should_push("BRK")

def test_evaluate_runs_without_errors_and_signals_are_consistent():
    seen = set()
    for seed in range(40):
        for market, sym in (("crypto", "TESTUSDT"), ("forex", "EURUSD")):
            h4 = frame(trend_up(300, seed) if seed % 2 else 100 + np.cumsum(np.random.default_rng(seed).normal(0, 0.8, 300)))
            for cut in (200, 250, 300):
                sigs = PA.evaluate(sym, market, h4.iloc[:cut].reset_index(drop=True))
                for s in sigs:
                    seen.add(s["strategy"])
                    assert s["strategy"] in PA.KEYS
                    if market == "forex": assert s["strategy"] not in ("PA-HS", "BRK-RT", "CHK-RQ")
                    sd = 1 if s["direction"] == "long" else -1
                    assert sd * (s["entry"] - s["sl"]) > 0 and sd * (s["tp"] - s["entry"]) > 0
                    for f in ("confidence", "in_session", "price_now", "confirm_time", "reasons"): assert f in s
    print("strategies that fired:", sorted(seen))

def test_pin_detection():
    h4 = frame(trend_up(120))
    ctx = PA.Ctx("X", "crypto", h4)
    for nm in ("O", "H", "L", "C", "a"): setattr(ctx, nm, getattr(ctx, nm).copy())
    i = ctx.i
    ctx.O[i], ctx.C[i], ctx.H[i], ctx.L[i] = 100.2, 100.4, 100.5, 98.0
    ctx.L[i-3] = 99.0
    assert ctx.pin(i, "long") and not ctx.pin(i, "short")
    ctx.O[i], ctx.C[i], ctx.H[i], ctx.L[i] = 100.2, 100.0, 102.5, 99.9
    ctx.H[i-4:i] = 101.0
    assert ctx.pin(i, "short") and not ctx.pin(i, "long")

def test_fakey_detection():
    h4 = frame(trend_up(120))
    ctx = PA.Ctx("X", "crypto", h4); i = ctx.i
    ctx.a = ctx.a.copy()
    ctx.H[i-2], ctx.L[i-2] = 110, 90
    ctx.H[i-1], ctx.L[i-1] = 105, 95
    ctx.H[i], ctx.L[i], ctx.C[i], ctx.O[i] = 104, 88, 96, 95
    ctx.a[i] = 5
    assert ctx.fakey(i, "long") and not ctx.fakey(i, "short")

def test_shadow_tags_do_not_modify_signal():
    h4 = frame(trend_up(300))
    sig = dict(symbol="X", market="crypto", strategy="BRK", direction="long", entry=float(h4.c.iloc[-1]), sl=float(h4.c.iloc[-1]) * 0.97, tp=float(h4.c.iloc[-1]) * 1.09, reasons=["a"])
    before = dict(sig)
    t = PA.shadow_tags(sig, h4)
    assert sig == before
    assert set(t) >= {"htf_level_ahead", "choppy", "confluence", "target_blocked"} and 0 <= t["confluence"] <= 6

def _m5(rows, start):
    t = pd.date_range(start, periods=len(rows), freq="5min", tz="UTC")
    return pd.DataFrame(dict(t=t, o=[r[0] for r in rows], h=[r[1] for r in rows], l=[r[2] for r in rows], c=[r[3] for r in rows]))

def test_stop_entry_fill_and_cancel():
    base = dict(direction="long", entry=101.0, sl=98.0, tp=107.0, rr=2.0, status="pending", confirm_time="2026-01-01 00:00:00+00:00",
                strategy="PA-IB", tags=["PA-IB", "STOP", "VALID3"], htf_top=100.5, htf_bottom=98.5, market="crypto")
    st, filled, closed, r = outcomes.simulate(dict(base), _m5([(100, 100.4, 99.5, 100.2), (100.2, 101.5, 100.1, 101.2), (101.2, 107.5, 101, 107)], "2026-01-01 00:00"))
    assert st == "tp" and r == 2.0
    st, *_ = outcomes.simulate(dict(base), _m5([(100, 100.4, 98.2, 98.4)], "2026-01-01 00:00"))
    assert st == "cancelled"
    # a normal limit long is unchanged: fills when price trades down to entry
    lim = dict(base, strategy="FVG-PLAN", tags=["FVG-PLAN"], entry=99.0, sl=98.0, tp=102.0)
    st, filled, closed, r = outcomes.simulate(lim, _m5([(100, 100.2, 98.9, 99.5), (99.5, 102.2, 99.4, 102)], "2026-01-01 00:00"))
    assert st == "tp"

def test_valid3_expiry():
    sig = dict(direction="long", entry=99.0, sl=97.0, tp=103.0, rr=2.0, status="pending", confirm_time="2026-01-01 00:00:00+00:00",
               strategy="PA-PIN50", tags=["PA-PIN50", "VALID3"], market="crypto")
    rows = [(100, 100.5, 99.5, 100)] * 200   # never reaches 99 within... it stays above 99
    st, *_ = outcomes.simulate(dict(sig), _m5(rows, "2026-01-01 00:05"))
    assert st == "expired"

def test_promotion_rules():
    assert PR.decide(10, dict(closed=50, net_r=20, profit_factor=3)) is None
    assert PR.decide(28, dict(closed=20, net_r=5, profit_factor=1.3)) == "primary"
    assert PR.decide(30, dict(closed=25, net_r=2, profit_factor=1.1)) == "secondary"
    assert PR.decide(30, dict(closed=25, net_r=-2, profit_factor=0.8)) is None
    assert PR.decide(30, dict(closed=10, net_r=5, profit_factor=2)) is None
    assert PR.decide(42, dict(closed=12, net_r=3, profit_factor=1.2)) == "secondary"
    assert PR.decide(42, dict(closed=8, net_r=3, profit_factor=1.2)) is None
    assert PR.decide(42, dict(closed=25, net_r=1, profit_factor=1.05)) == "secondary"
    assert PR.decide(50, dict(closed=25, net_r=9, profit_factor=2), final_done=True) is None
    assert PR.decide(30, dict(closed=22, net_r=4, profit_factor=None, pf_inf=True)) == "primary"

def test_promotion_persists_and_changes_tier(monkeypatch):
    db.init(); db.kv_set(PR.KEY, ""); 
    from datetime import datetime, timezone, timedelta
    start = datetime.now(timezone.utc) - timedelta(days=30)
    import json
    db.kv_set(PR.KEY, json.dumps({k: dict(tier="background", started_at=start.isoformat()) for k in PA.KEYS}))
    monkeypatch.setattr(PR, "stats", lambda k: dict(closed=24, net_r=6.0, profit_factor=1.5, pf_inf=False, wins=12) if k == "PA-PIN" else dict(closed=24, net_r=-3.0, profit_factor=0.7, pf_inf=False, wins=6))
    out = PR.check(notify=False, force=True)
    assert [p["strategy"] for p in out] == ["PA-PIN"]
    assert SG.status("PA-PIN") == "primary" and SG.status("PA-RANGE") == "background"
    assert alerts.should_push("PA-PIN") and not alerts.should_push("PA-RANGE")
    assert SG.status("BRK") == "primary" and SG.status("CHK") == "secondary"
