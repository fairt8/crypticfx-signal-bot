"""Auto-promotion of the background price-action strategies (user 2026-12-28), runs on the server inside the scan loop.

For each background strategy, paper start date = first time it is seen (stored in kv 'pa:promotion').
Checked at most once per day (kv 'pa:promotion:last_check'):
  * before 28 days of paper trading: never promoted.
  * from 28 days, with >= 20 closed paper trades:
        net R > 0 and profit factor >= 1.3 -> PRIMARY
        net R > 0 and profit factor >= 1.0 -> SECONDARY
        otherwise stays background and is re-checked daily.
  * at 42 days the decision is final, same rules; if still < 20 closed trades but net R > 0 and >= 10 closed trades
        -> SECONDARY; otherwise stays background.
Net R is after costs (db.net_r); profit factor = sum of winning net R / abs(sum of losing net R).
Only background strategies are ever changed, and only upward. Existing strategies are never demoted or changed.
A promotion sends the owner one Telegram message with the stats."""
import json
from datetime import datetime, timezone, timedelta
from . import db

KEY = "pa:promotion"
KEY_CHECK = "pa:promotion:last_check"
MIN_DAYS, FINAL_DAYS = 28, 42
MIN_TRADES, FINAL_MIN_TRADES = 20, 10
PF_PRIMARY, PF_SECONDARY = 1.3, 1.0
CLOSED = ("tp", "sl", "be")

def _now(): return datetime.now(timezone.utc)
def _load():
    try: return json.loads(db.kv_get(KEY) or "{}")
    except Exception: return {}
def _save(d): db.kv_set(KEY, json.dumps(d))

def state():
    """{strategy: {tier, started_at, ...}} for the background strategies (creates missing start dates)."""
    from . import price_action as PA
    d = _load(); changed = False
    for k in PA.KEYS:
        if k not in d:
            d[k] = dict(tier="background", started_at=_now().isoformat()); changed = True
    if changed: _save(d)
    return d

def tier_of(k):
    try: return (_load().get(k) or {}).get("tier", "background")
    except Exception: return "background"

def stats(k):
    with db.conn() as c:
        rows = [db.row(r) for r in c.execute("SELECT * FROM signals WHERE strategy=? AND status IN ('tp','sl','be')", (k,))]
    nets = [r["net_r"] for r in rows if r.get("net_r") is not None]
    win = sum(x for x in nets if x > 0); loss = -sum(x for x in nets if x < 0)
    pf = (win / loss) if loss > 0 else (float("inf") if win > 0 else 0.0)
    return dict(closed=len(nets), net_r=round(sum(nets), 2), profit_factor=(round(pf, 2) if pf != float("inf") else None),
                pf_inf=pf == float("inf"), wins=sum(1 for x in nets if x > 0))

def decide(days, st, final_done=False):
    """Returns 'primary' | 'secondary' | None (stay background)."""
    n, net = st["closed"], st["net_r"]
    pf = float("inf") if st.get("pf_inf") else (st.get("profit_factor") or 0.0)
    if days < MIN_DAYS or final_done: return None
    if n >= MIN_TRADES:
        if net > 0 and pf >= PF_PRIMARY: return "primary"
        if net > 0 and pf >= PF_SECONDARY: return "secondary"
        return None
    if days >= FINAL_DAYS and n >= FINAL_MIN_TRADES and net > 0: return "secondary"
    return None

def check(now=None, notify=True, force=False):
    """Daily promotion check. Returns list of promotions."""
    now = now or _now()
    if not force:
        last = db.kv_get(KEY_CHECK)
        if last and now - datetime.fromisoformat(last) < timedelta(hours=23): return []
    db.kv_set(KEY_CHECK, now.isoformat())
    d = state(); out = []
    for k, v in d.items():
        if v.get("tier", "background") != "background": continue
        days = (now - datetime.fromisoformat(v["started_at"])).total_seconds() / 86400
        st = stats(k)
        to = decide(days, st, v.get("final", False))
        v["last_check"] = dict(at=now.isoformat(), days=round(days, 1), **st)
        if to:
            v.update(tier=to, promoted_at=now.isoformat(), promoted_stats=st, promoted_days=round(days, 1))
            out.append(dict(strategy=k, tier=to, days=round(days, 1), **st))
        elif days >= FINAL_DAYS:
            v["final"] = True
    _save(d)
    if out and notify:
        try:
            from . import telegram, strategies as SG
            for p in out:
                pf = "∞" if p["pf_inf"] else p["profit_factor"]
                telegram.send(f"⬆️ <b>Strategy promoted</b>\n{SG.short(p['strategy'])} moved from 🕶 BACKGROUND to "
                              f"{'⭐ PRIMARY' if p['tier'] == 'primary' else '🔷 SECONDARY'} after {p['days']} days of paper trading.\n"
                              f"Closed paper trades: {p['closed']} · wins {p['wins']} · net {p['net_r']:+.2f}R · profit factor {pf}\n"
                              f"From now on its new signals are alerted like other {p['tier']} strategies. Auto-trade is not changed.", html=True)
        except Exception as e: print(f"[promotion] notify failed: {type(e).__name__}", flush=True)
    for p in out: print(f"[promotion] {p['strategy']} -> {p['tier']} {p}", flush=True)
    return out

def maybe_daily():
    try: return check()
    except Exception as e:
        print(f"[promotion] check failed: {type(e).__name__}: {e}", flush=True); return []
