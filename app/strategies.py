"""Single source of truth for strategy tier + labels (Telegram, dashboard, mini app, stats, summaries).
Two live tiers (user 2026-10-31): ⭐ PRIMARY and 🔷 SECONDARY – both get live signals + alerts.
retired = no new signals, history kept, code kept (monthly backtest app.backtest_all).
Stop/target variants of the live strategies are in app/variants.py (research/stop_variants_3r)."""
STATUS = {
    # ⭐ PRIMARY
    "DON20": "primary", "MF-REJ": "primary", "PAT-TRIPLE": "primary", "PAT-WEDGE": "primary", "BRK": "primary",
    # 🔷 SECONDARY
    "CHK": "secondary", "FVG-D1": "secondary", "FVG-PLAN": "secondary", "PAT-TRIPLE-C": "secondary", "FVG+TREND": "secondary",
    "DON28": "secondary",   # user 2026-11-04: DON20 + coin SMA200 filter (research/don20_filters/don28_3y.py)
    # 🗄 RETIRED (no live signals; monthly backtest only). MF-REJ crypto was never live: research scripts only.
    "FVG": "retired", "PAT-CUP": "retired",
}
TIERS = ("primary", "secondary")
LABEL = {"primary": "⭐ PRIMARY", "secondary": "🔷 SECONDARY", "retired": "🗄 RETIRED"}
NAME = {"DON20": "DON20 · daily Donchian-20 breakout, 3×ATR trail",
        "MF-REJ": "FOREX MF-REJ · Market Fluidity zone rejection (1H)",
        "PAT-TRIPLE": "PAT-TRIPLE · 4H forex triple top/bottom retest",
        "PAT-WEDGE": "PAT-WEDGE · 4H crypto wedge retest · 1.5× stop · 3R",
        "BRK": "BRK · 4H crypto neckline/trendline breakout · 3R",
        "CHK": "CHK · Varsity checklist (1H)",
        "FVG-D1": "FVG-D1 · 4H→15m FVG with daily-bias filter",
        "FVG-PLAN": "FVG-PLAN · FVG creator plan · 1.5× swing stop · 3R",
        "PAT-TRIPLE-C": "PAT-TRIPLE crypto · 4H triple top/bottom retest · 2× stop · 3R",
        "FVG+TREND": "FVG+TREND · FVG with EMA50/200 trend · 1h-candle stop · 3R",
        "DON28": "DON28 · DON20 breakout + coin 200-day SMA filter, 3×ATR trail",
        "FVG": "FVG (old live) · 4H→15m FVG", "PAT-CUP": "PAT-CUP · 4H cup & handle retest"}
SHORT = {"PAT-TRIPLE": "PAT-TRIPLE FX", "PAT-TRIPLE-C": "PAT-TRIPLE crypto", "MF-REJ": "MF-REJ FX"}
ORDER = ["primary", "secondary", "background", "retired"]
# 🕶 BACKGROUND (user 2026-12-28): price-action strategies + BRK/CHK background variants (app/price_action.py).
# Generated, saved and outcome-tracked as paper trades; no Telegram alerts and no auto-trade while background.
# app/promotion.py moves one to secondary/primary after 4-6 weeks of paper trading if profitable (stored in the DB).
BACKGROUND = ("PA-PIN", "PA-PIN50", "PA-FAKEY", "PA-FLIP", "PA-RANGE", "PA-IB", "PA-MA21", "PA-TL", "PA-CHANNEL", "PA-PEAK", "PA-HS", "BRK-RT", "CHK-RQ")
STATUS.update({k: "background" for k in BACKGROUND})
LABEL["background"] = "🕶 BACKGROUND"
NAME.update({"PA-PIN": "PA-PIN · 4H trend pullback pin bar at a key level", "PA-PIN50": "PA-PIN50 · PA-PIN with 50% pin-bar limit entry",
    "PA-FAKEY": "PA-FAKEY · 4H inside-bar false breakout", "PA-FLIP": "PA-FLIP · 4H role-reversal retest + rejection candle",
    "PA-RANGE": "PA-RANGE · 4H range-boundary rejection", "PA-IB": "PA-IB · 4H inside-bar breakout with the trend",
    "PA-MA21": "PA-MA21 · 4H pullback to the 21 EMA + engulfing/pin", "PA-TL": "PA-TL · 4H trendline bounce",
    "PA-CHANNEL": "PA-CHANNEL · 4H channel-edge bounce", "PA-PEAK": "PA-PEAK · double/triple top/bottom at the 2nd/3rd touch",
    "PA-HS": "PA-HS · 4H head & shoulders neckline break (crypto)", "BRK-RT": "BRK-RT · BRK, oversized breakout waits for the retest (crypto)",
    "CHK-RQ": "CHK-RQ · CHK with a true rejection candle at a 4H/daily level (crypto)"})
RETIRE_CLOSE = ("FVG",)   # open/pending trades of these are closed at market by trades.retire_close() (FVG+TREND is live again)
def eff(strategy, tags=()):
    """Effective strategy of a signal row: legacy FVG rows tagged FVG-D1 count as FVG-D1 (the promoted strategy)."""
    if strategy == "FVG" and "FVG-D1" in (tags or ()): return "FVG-D1"
    return strategy or "FVG"
def status(k):
    st = STATUS.get(k, "retired")
    if st == "background":   # promoted tier from the DB (app/promotion.py); background until then
        try:
            from . import promotion
            t = promotion.tier_of(k)
            return t if t in TIERS else "background"
        except Exception: return "background"
    return st
def paused(k):
    """Active strategy with new live signals switched off by its env flag (open trades still tracked, backtest kept)."""
    if k == "CHK":
        from . import config as C; return not C.ENABLE_CHK
    return False
def label(k): return LABEL[status(k)] + (" (paused)" if paused(k) else "")
def active(k): return status(k) != "retired"
def name(k): return NAME.get(k, k)
def short(k): return SHORT.get(k, k)
def full(k): return f"{label(k)} · {name(k)}"
def main_stats(k): return status(k) in TIERS   # headline stats: PRIMARY + SECONDARY
def listing(): return [dict(key=k, short=short(k), status=status(k), label=label(k), name=name(k), paused=paused(k)) for s in ORDER for k in STATUS if status(k) == s]
