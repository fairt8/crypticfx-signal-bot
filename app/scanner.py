import time, logging, threading
import pandas as pd
from . import config as C, binance, forex, strategy, db, telegram, outcomes, variants as V
log = logging.getLogger("scanner")
STATE = dict(universe=[], universe_at=0, last_scan=None, forex_rank=[], strength={}, active_ccy=[], sessions=[], errors=[])

def crypto_universe():
    if not STATE["universe"] or time.time()-STATE["universe_at"] > C.UNIVERSE_REFRESH_HOURS*3600:
        STATE["universe"] = binance.scan_universe(); STATE["universe_at"] = time.time()
    return STATE["universe"]

_PAT_DONE = set()
PAT_STRATS = ("PAT-WEDGE", "PAT-TRIPLE", "PAT-TRIPLE-C", "PAT-CUP", "BRK")
FVG_FAMILY = ("FVG", "FVG-D1", "FVG-PLAN", "FVG+TREND")
def fvg_trend(sig, m5):
    """FVG+TREND row: same setup/entry as FVG; stop beyond the last closed 1h candle (provisional now, final at the fill), 3R."""
    c = V.c60_stop(m5, m5.t.iloc[-1], sig["direction"], sig["entry"]) if m5 is not None and len(m5) else None   # no LTF bars: signal stop
    sl, tp = V.levels(sig["entry"], c if c is not None else sig["sl"], sig["direction"], sig["market"])
    return dict(sig, strategy="FVG+TREND", tags=["FVG+TREND"], experimental=0, sl=sl, tp=tp, rr=V.RR, orig_sl=sig["sl"], stop_mode="c60",
                reasons=["FVG+TREND [🔷 SECONDARY]"] + sig["reasons"][1:] + ["Stop: beyond the last closed 1h candle at the fill (−/+0.1 ATR), min 0.3%; SL/TP are re-set when the limit fills; target 3R"])
def patterns_for(data, market, found, budget_end):
    """PAT-*/BRK on the already-fetched closed 4H candles (no extra downloads). Max PAT_MAX_PER_SCAN per strategy."""
    if not (C.ENABLE_PAT or C.ENABLE_BRK): return
    from . import patterns_live as PL, candles21 as K
    if not STATE.get("candle_filters"):
        STATE["candle_filters"] = sorted(f"{k[0]} {k[1]}" for k in K.RULES if K.active(*k))
        print(f"[candles21] opposite-candle filters active: {', '.join(STATE['candle_filters']) or 'none'}", flush=True)
    got = {}
    for s, v in data.items():
        if time.time() > budget_end: STATE["errors"].append(f"patterns {market}: time budget hit"); break
        if market == "forex" and s not in C.PAT_FX: continue
        try:
            h4 = v[0]; sigs = []
            if h4 is None or not len(h4): continue
            key = (s, str(h4.t.iloc[-1]))
            if key in _PAT_DONE: continue   # this closed 4H bar was already evaluated (Render loop); DB unique key dedupes anyway
            if C.ENABLE_PAT: sigs += PL.live_pat(s, market, h4, names=C.PAT_ENABLED or {"__none__"})
            if C.ENABLE_BRK: sigs += PL.live_brk(s, market, h4)
            for g in sigs: got.setdefault(g["strategy"], []).append(g)
            _PAT_DONE.add(key)
        except Exception as e: STATE["errors"].append(f"patterns {s}: {e}")
    if len(_PAT_DONE) > C.PAT_DONE_MAX: _PAT_DONE.clear()   # ~1 key per symbol per 4H bar; bounded
    for k, L in got.items():
        ok = [g for g in L if g.get("status") != "filtered"]   # candles21-filtered rows: saved as 'filtered', never posted, outside the cap
        ok = binance.preferred_first(ok)   # >= $10M 24h volume pairs take the per-scan slots first; $1M-$10M still eligible
        found.extend(ok[:max(0, C.PAT_MAX_PER_SCAN - sum(g.get("strategy") == k and g.get("status") != "filtered" for g in found))])   # cap per strategy per whole scan
        found.extend(g for g in L if g.get("status") == "filtered")
    STATE.setdefault("pat_counts", {})[market] = {k: len(L) for k, L in got.items()}


_PA_DONE = {}
def background_pa(cache, found, t0):
    """Background price-action strategies on candles already fetched (no extra downloads). Each symbol is evaluated once
    per closed 4H bar. Returns (signals, counts). Time-boxed so it can never push the scan past the watchdog."""
    from . import price_action as PA, strategies as SG
    budget_end = t0 + C.SCAN_WATCHDOG_S * 0.9
    chk = {(g["symbol"], g.get("confirm_time")): g for g in found if g.get("strategy") == "CHK"}
    chk_by_sym = {}
    for g in found:
        if g.get("strategy") == "CHK": chk_by_sym[g["symbol"]] = g
    out = []; counts = {}; evaluated = 0; skipped_budget = 0
    for sym, v in cache.items():
        if time.time() > budget_end: skipped_budget += 1; continue
        try:
            h4 = v[0]; h1 = v[2] if len(v) > 2 else None
            if h4 is None or not len(h4): continue
            market = "crypto" if sym.endswith("USDT") else "forex"
            key = str(h4.t.iloc[-1])
            if _PA_DONE.get(sym) == key: continue
            cs = chk_by_sym.get(sym)
            if cs is not None and market == "crypto":
                ct = h4.ct.iloc[-1] if "ct" in h4 else h4.t.iloc[-1] + pd.Timedelta("4h")
                if str(cs.get("confirm_time")) < str(h4.t.iloc[-1]): cs = None   # CHK signal from an older bar
            sigs = PA.evaluate(sym, market, h4, h1, cs)
            _PA_DONE[sym] = key; evaluated += 1
            for g in sigs:
                counts[g["strategy"]] = counts.get(g["strategy"], 0) + 1
            out += sigs
        except Exception as e: STATE["errors"].append(f"background {sym}: {e}")
    if len(_PA_DONE) > 5000: _PA_DONE.clear()
    if skipped_budget: STATE["errors"].append(f"background pa: time budget hit, {skipped_budget} symbols skipped")
    return out, dict(evaluated=evaluated, found=counts, skipped_budget=skipped_budget)

def shadow_tags(live_new, cache):
    """Improvements A-D: tags for new live signals stored in pa_tags only (signal rows and alerts unchanged)."""
    from . import price_action as PA
    n = 0
    for s in live_new:
        v = cache.get(s["symbol"])
        if not v or v[0] is None or not len(v[0]): continue
        try:
            t = PA.shadow_tags(s, v[0])
            if t: db.pa_tags_put(s, t); n += 1
        except Exception as e: STATE["errors"].append(f"pa tags {s.get('symbol')}: {e}")
    return n

def qualifies(sig):
    """Live filter: crypto FVG-family setups with setup_score >= MIN_POST_SCORE; MF-REJ, CHK, PAT-*/BRK use their own rules.
    Retired strategies (strategies.STATUS) never get new rows."""
    from . import strategies as SG
    if sig.get("strategy") in SG.BACKGROUND: return True   # background paper strategies (tier may later be promoted)
    if not SG.active(SG.eff(sig.get("strategy"), sig.get("tags"))): return False
    if sig.get("strategy") in ("MF-REJ", "CHK") or sig.get("strategy") in PAT_STRATS: return True
    return sig.get("market") == "crypto" and sig.get("strategy") in FVG_FAMILY and (sig.get("setup_score") or 0) >= C.MIN_POST_SCORE

def scan(crypto=True, fx=True, post=True, gen=None):
    t0 = time.time(); found = []; cache = {}; watch = []
    try:
        from . import trades; n = trades.retire_close()   # close open/pending trades of retired strategies at market (idempotent)
        if n: print(f"[scan] retired strategies: closed {n} trades", flush=True)
    except Exception as e: STATE["errors"].append(f"retire_close: {e}")
    if crypto:
        try: data = binance.fetch_many(crypto_universe())
        except Exception as e: STATE["errors"].append(f"crypto universe: {e}"); data = {}
        cache.update(data)
        for s,(h4,m5,h1) in data.items():
            try:
                sig = strategy.analyze(s, "crypto", h4, m5)
                if sig and C.ENABLE_D1 and "crypto" in C.EXPERIMENTAL_MARKETS and (sig.get("setup_score") or 0) >= C.MIN_POST_SCORE:
                    b = strategy.daily_bias(binance.daily(s))   # only fetched when a setup exists (cached 6h)
                    if b == sig["direction"]:   # FVG-D1 (🔷 SECONDARY): same setup/levels as FVG, only when the daily structure agrees
                        found.append(dict(sig, strategy="FVG-D1", tags=["FVG-D1"], experimental=0,
                                          reasons=["FVG-D1 [🔷 SECONDARY]"] + sig["reasons"][1:] + [f"Daily structure bias {b} agrees (FVG-D1)"]))
                if sig and C.ENABLE_FVG_TREND and (sig.get("setup_score") or 0) >= C.MIN_POST_SCORE and any("EMA50/EMA200 trend aligned" in w for w in sig["reasons"]):
                    found.append(fvg_trend(sig, m5))   # 🔷 SECONDARY: 1h-candle stop (final at fill), 3R
                if sig and C.ENABLE_FVG_LIVE: found.append(sig)   # plain FVG (live): RETIRED
                if sig and C.ENABLE_FVG_PLAN and "crypto" in C.EXPERIMENTAL_MARKETS:
                    pv = strategy.plan_variant(sig)
                    if pv: found.append(V.apply("FVG-PLAN", pv))   # 🔷 SECONDARY: 1.5× swing stop, 3R
                w = strategy.watch_info(s, "crypto", h4, m5)
                if w: watch.append(w)
                if C.ENABLE_CHK and "crypto" in C.EXPERIMENTAL_MARKETS:
                    sig = strategy.analyze_chk(s, "crypto", h4, h1)
                    if sig: found.append(sig)
            except Exception as e: STATE["errors"].append(f"{s}: {e}")
        try: patterns_for(data, "crypto", found, t0 + C.SCAN_WATCHDOG_S*0.6)
        except Exception as e: STATE["errors"].append(f"patterns crypto: {e}")
    if fx:
        try:
            data = forex.provider().fetch_many(forex.FOREX_30); cache.update(data)
            rows, st, act = forex.rank_pairs(data)
            STATE.update(forex_rank=rows, strength=st, active_ccy=act, sessions=forex.open_sessions())
            info = {r["pair"]: r for r in rows}
            for p,(h4,m5,h1) in data.items():
                try:
                    sig = strategy.analyze(p, "forex", h4, m5, info.get(p))
                    if sig: found.append(sig)
                    w = strategy.watch_info(p, "forex", h4, m5)
                    if w: watch.append(w)
                    if C.ENABLE_CHK and "forex" in C.EXPERIMENTAL_MARKETS:
                        sig = strategy.analyze_chk(p, "forex", h4, h1)
                        if sig: found.append(sig)
                except Exception as e: STATE["errors"].append(f"{p}: {e}")
            try: patterns_for(data, "forex", found, t0 + C.SCAN_WATCHDOG_S*0.8)
            except Exception as e: STATE["errors"].append(f"patterns forex: {e}")
            if C.ENABLE_MF:
              try:
                  import pandas as pd
                  from . import mf
                  sp, ss = strategy.mf_strong_pair(st, data, pd.Timestamp.now(tz="UTC").floor("h"))   # session of the last closed 1H candle ≈ current hour
                  STATE["mf_strong_pair"] = dict(pair=sp, session=ss)
                  extra = [p for p in forex.MF_EXTRA if p in strategy.MF_PAIRS and p not in data]
                  xd = {}
                  for p in [p for p in extra if p in forex.SYNTH and all(q in data for q in forex.SYNTH[p])]:
                      try: xd[p] = forex.synth_triple(data[forex.SYNTH[p][0]], data[forex.SYNTH[p][1]])   # e.g. XAUAUD = XAUUSD / AUDUSD
                      except Exception as e: STATE["errors"].append(f"MF synth {p}: {e}")
                  extra = [p for p in extra if p not in xd]
                  if extra:   # CNH etc.: fetched for MF only, not ranked or scanned by the other strategies
                      try: xd.update(forex.provider().fetch_many(extra))
                      except Exception as e: STATE["errors"].append(f"MF extra: {e}")
                  if xd: cache.update(xd); data = {**data, **xd}   # cache -> outcome tracking (stop/TP) on the same synthetic prices
                  cands = []
                  for p in dict.fromkeys(list(strategy.MF_PAIRS) + ([sp] if sp else [])):
                      if p not in data: continue
                      try:
                          kw = dict(today_count=db.count_today(p, "MF-REJ"), strong_session=ss if p == sp else None)
                          if strategy.mf_precheck(p, data[p][0], data[p][2], **kw): cands.append((p, kw))
                      except Exception as e: STATE["errors"].append(f"MF {p}: {e}")
                  mf.prefetch_htf([p for p, _ in cands], deadline=t0 + C.SCAN_WATCHDOG_S*0.85)   # one batched 1y download, cached 6h
                  mfs = []
                  for p, kw in cands:
                      try:
                          sig = strategy.analyze_mf(p, data[p][0], data[p][2], h4_long=mf.htf_h4(p, data[p][0]), **kw)
                          if sig and not db.exists(sig["symbol"], sig["confirm_time"], "MF-REJ"): mfs.append(sig)
                      except Exception as e: STATE["errors"].append(f"MF {p}: {e}")
                  mfs.sort(key=lambda g: (g["symbol"] not in strategy.MF_DESIGNATED, -g["rr"]))   # MF-REJ is forex only: the $10M crypto preference does not apply
                  found += mfs[:strategy.MF_MAX_PER_SCAN]   # overall MF cap per scan
                  STATE["mf_last"] = dict(prechecked=[p for p, _ in cands], signals=len(mfs), posted=min(len(mfs), strategy.MF_MAX_PER_SCAN))
              except Exception as e: STATE["errors"].append(f"MF: {e}")
        except Exception as e: STATE["errors"].append(f"forex: {e}")
    if gen is not None and gen != STATE.get("gen"):   # watchdog abandoned this scan: don't save/post stale results
        print("[scan] abandoned scan finished late; results dropped", flush=True); return []
    pa_t0 = time.time(); pa_new_live = []
    try: pa_found, pa_info = background_pa(cache, found, t0)
    except Exception as e: STATE["errors"].append(f"background pa: {e}"); pa_found, pa_info = [], {}
    new = []
    found = [g for g in found if qualifies(g)]   # filtered signals are not saved, so dashboard/stats match what is posted
    found, thin = binance.liquid(found)   # crypto liquidity floor (MIN_CRYPTO_VOL_USD, 24h quote volume); forex untouched
    if thin: STATE["skipped_low_volume"] = thin[-20:]
    filtered = []
    for sig in found:
        i = db.insert(sig)
        if not i: continue
        if sig.get("status") == "filtered":   # saved for the record (desk 'not sent' list); no Telegram post, no outcome tracking
            filtered.append(i); print(f"[candles21] #{i} {sig['strategy']} {sig['symbol']} {sig['direction']} filtered: {sig['reasons'][-1]}", flush=True)
        else: new.append(db.get(i))
    live_new = list(new)
    pa_found, pa_thin = binance.liquid(pa_found)   # same crypto $1M liquidity floor as live signals
    for sig in pa_found:   # background paper signals: saved + outcome-tracked, never posted
        try:
            i = db.insert(sig)
            if i: new.append(db.get(i))
        except Exception as e: STATE["errors"].append(f"background insert {sig.get('strategy')}: {e}")
    try: shadow_tags(live_new, cache)
    except Exception as e: STATE["errors"].append(f"pa shadow tags: {e}")
    if filtered: STATE["candle_filtered"] = (STATE.get("candle_filtered") or []) [-50:] + filtered
    if post:   # one Telegram post per setup: FVG + FVG-PLAN rows from the same setup are posted together
        groups = {}
        from . import strategies as _SG
        for s in new:   # live signals, plus background-strategy signals only once that strategy has been promoted
            if s in live_new or _SG.status(s.get("strategy")) in _SG.TIERS: groups.setdefault((s["symbol"], s["confirm_time"], s["strategy"] in FVG_FAMILY), []).append(s)
        for g in groups.values():
            try: telegram.post_group(g)
            except Exception as e: STATE["errors"].append(f"telegram: {e}")
    STATE["watch"] = watch
    try: STATE["outcomes"] = outcomes.update_all(cache, post=post)
    except Exception as e: STATE["errors"].append(f"outcomes: {e}")
    if C.ENABLE_DON20:
        try:
            from . import don20; don20.check_stops(cache, post=post)
        except Exception as e: STATE["errors"].append(f"don20 stops: {e}")
    try:
        from . import alerts; alerts.refresh()   # profitable-strategy set, recomputed every scan (shared via DB)
    except Exception as e: STATE["errors"].append(f"alerts: {e}")
    try:
        from . import promotion; promotion.maybe_daily()
    except Exception as e: STATE["errors"].append(f"promotion: {e}")
    STATE["pa_secs"] = round(time.time() - pa_t0, 1)
    STATE["last_scan"] = time.strftime("%Y-%m-%d %H:%M:%S %Z"); STATE["last_scan_ts"] = time.time(); STATE["errors"] = STATE["errors"][-20:]
    _cr = [k for k in cache if k.endswith("USDT")]
    STATE["last_counts"] = dict(scanned_crypto=len(_cr),
        scanned_binance=len([k for k in _cr if k not in binance.MEXC_ONLY]), scanned_alt_only=len([k for k in _cr if k in binance.MEXC_ONLY]),  # extra pairs from the second spot exchange, not on the Binance list
        universe_crypto=len(STATE["universe"]),
        scanned_forex=len([k for k in cache if not k.endswith("USDT")]), candidates=len(found), new=len(new), candle_filtered=len(filtered), background_new=len(new) - len(live_new), pa_secs=STATE.get("pa_secs"), background=pa_info)
    print(f"[scan] done in {time.time()-t0:.0f}s {STATE['last_counts']}", flush=True)
    return new

_started = False
TTL = lambda: C.SCAN_MINUTES*60 + 120
def _renew(stop):
    """Keep the scheduler lease alive while a scan runs (so a long scan never loses leadership mid-way)."""
    while not stop.wait(60):
        try: db.lease("scheduler", ttl_s=TTL())
        except Exception as e: print(f"[lease] renew failed: {e}", flush=True)
def _run_once():
    STATE["gen"] = gen = STATE.get("gen", 0) + 1
    def target():
        try: scan(gen=gen)
        except Exception as e: STATE["errors"].append(f"scan: {e}"); print(f"[scan] crashed: {e!r}", flush=True)
    th = threading.Thread(target=target, daemon=True, name=f"scan-{gen}")
    stop = threading.Event(); threading.Thread(target=_renew, args=(stop,), daemon=True).start()
    STATE["scan_started"] = time.strftime("%Y-%m-%d %H:%M:%S %Z"); STATE["scan_started_ts"] = time.time(); th.start(); th.join(C.SCAN_WATCHDOG_S); stop.set()
    if th.is_alive():
        STATE["gen"] = gen + 1   # orphan the hung scan; its results will be dropped
        STATE["errors"].append(f"watchdog: scan {gen} exceeded {C.SCAN_WATCHDOG_S}s, abandoned")
        print(f"[scan] watchdog abandoned scan {gen}", flush=True)
def loop():
    while True:
        t = time.time()
        try:
            if db.lease("scheduler", ttl_s=TTL()):   # only one instance scans/posts, even if two overlap during a deploy
                STATE["leader"] = True; _run_once()
            else:
                STATE["leader"] = False; time.sleep(60); continue   # follower: retry soon so a redeploy takes over within ~1 min
        except BaseException as e:
            STATE["errors"].append(f"loop: {e}"); print(f"[loop] {e!r}", flush=True)
        time.sleep(max(30, C.SCAN_MINUTES*60 - (time.time()-t)))
def start():
    global _started
    if _started: return
    _started = True; threading.Thread(target=loop, daemon=True, name="scheduler").start()

if __name__ == "__main__":
    import sys, json; db.init()
    new = scan(crypto="--no-crypto" not in sys.argv, fx="--no-forex" not in sys.argv, post="--no-post" not in sys.argv)
    print(json.dumps(STATE.get("last_counts"), indent=1)); print("errors:", STATE["errors"][:5])
    for s in new: print(s["id"], s["symbol"], s["direction"], s["entry"], s["sl"], s["tp"], s["confidence"], s["in_session"], s["status"])
