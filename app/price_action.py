"""Background price-action strategies (user 2026-12-28: "Integrate the ideas recommended by you and improvement on BRK.
Add them as background only then they automatically change to secondary or primary base on their profitability after
4 to 6 weeks after of paper trading"). Rules: price-action proposal from the two price-action books.

Every strategy here starts in the BACKGROUND tier (app/strategies.py + app/promotion.py): signals are generated, saved and
outcome-tracked as paper trades, but never posted to Telegram and never auto-traded until the promotion check moves the
strategy to SECONDARY or PRIMARY.

Strategies (4H signal candles, closed candles only):
  PA-PIN      trend pullback pin bar at a key level                    crypto + forex
  PA-PIN50    same setup, conservative limit entry at 50% of the pin bar range (valid 3 bars)   [improvement G]
  PA-FAKEY    inside-bar false breakout (trend pullback or range edge)  crypto + forex
  PA-FLIP     role-reversal retest with a rejection candle             crypto + forex
  PA-RANGE    range-boundary rejection                                 crypto + forex
  PA-IB       inside-bar breakout with the trend (stop entry)          crypto + forex
  PA-MA21     pullback to the 21 EMA with engulfing / pin bar          crypto + forex
  PA-TL       trendline bounce                                         crypto + forex
  PA-CHANNEL  channel-edge bounce                                      crypto + forex
  PA-PEAK     double/triple top/bottom entry at the 2nd/3rd touch      crypto + forex
  PA-HS       head & shoulders / inverse H&S neckline break            crypto
  BRK-RT      BRK improvement E: oversized breakout candle (> 2xATR) -> wait for the retest; otherwise = BRK   crypto
  CHK-RQ      improvement F: CHK signals whose candle is a true rejection candle (pin/engulfing) at a 4H/daily level  crypto
Improvements A-D (HTF level ahead, choppy, confluence n/6, target blocked) are computed for every new live signal and stored
in the pa_tags table only (never written to the signal, never shown on alerts).
Only candles already fetched by the scan are used (4H; daily/weekly resampled from 4H; 1H for CHK-RQ)."""
import numpy as np, pandas as pd

KEYS = ("PA-PIN", "PA-PIN50", "PA-FAKEY", "PA-FLIP", "PA-RANGE", "PA-IB", "PA-MA21", "PA-TL", "PA-CHANNEL", "PA-PEAK", "PA-HS", "BRK-RT", "CHK-RQ")
MARKETS = {k: ("crypto", "forex") for k in KEYS}
MARKETS["PA-HS"] = ("crypto",); MARKETS["BRK-RT"] = ("crypto",); MARKETS["CHK-RQ"] = ("crypto",)
TOL = 0.25
BUF = 0.1
MIN_STOP = 0.003

def atr(d, n=14):
    pc = d.c.shift(); tr = np.maximum(d.h - d.l, np.maximum(abs(d.h - pc), abs(d.l - pc)))
    return tr.rolling(n).mean().values

def ema(x, n): return pd.Series(x).ewm(span=n, adjust=False).mean().values

def pivots(H, L, k):
    Z = []
    for j in range(k, len(H) - k):
        for typ, v, ok in (("H", H[j], H[j] == H[j-k:j+k+1].max()), ("L", L[j], L[j] == L[j-k:j+k+1].min())):
            if not ok: continue
            p = (j, float(v), typ)
            if Z and Z[-1][2] == typ:
                if (typ == "H" and v >= Z[-1][1]) or (typ == "L" and v <= Z[-1][1]): Z[-1] = p
            else: Z.append(p)
    return Z

def resample(h4, rule):
    x = h4.set_index("t")
    d = x.resample(rule, origin="epoch").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()
    if not len(d): return d.reset_index()
    step = pd.Timedelta(rule)
    last_close = h4.ct.iloc[-1] if "ct" in h4 else h4.t.iloc[-1] + pd.Timedelta("4h")
    d = d[d.index + step <= last_close]
    return d.reset_index()

def structure(d, k=2):
    if d is None or len(d) < 2 * k + 6: return ""
    Z = pivots(d.h.values, d.l.values, k)
    H = [p[1] for p in Z if p[2] == "H"]; L = [p[1] for p in Z if p[2] == "L"]
    if len(H) < 2 or len(L) < 2: return ""
    if H[-1] > H[-2] and L[-1] > L[-2]: return "long"
    if H[-1] < H[-2] and L[-1] < L[-2]: return "short"
    return ""

def clusters(levels, tol):
    out = []
    for v in sorted(levels):
        if out and v - out[-1][-1] <= tol: out[-1].append(v)
        else: out.append([v])
    return [(float(np.mean(c)), len(c)) for c in out]

class Ctx:
    def __init__(self, symbol, market, h4, h1=None):
        self.s, self.m = symbol, market
        d = h4.reset_index(drop=True)
        self.d = d; self.n = len(d); self.i = self.n - 1
        self.O, self.H, self.L, self.C = (d[c].values.astype(float) for c in "ohlc")
        self.a = atr(d); self.A = float(self.a[self.i]) if self.n and not np.isnan(self.a[self.i]) else float("nan")
        self.e21 = ema(self.C, 21)
        self.Z4 = pivots(self.H, self.L, 3)
        self.d1 = resample(d, "24h"); self.w1 = resample(d, "168h")
        self.trend = structure(self.d1, 2)
        self.h1 = h1
        self._lv = None
    def levels(self):
        if self._lv is None:
            px = [p[1] for p in self.Z4]
            if len(self.d1) > 6: px += [p[1] for p in pivots(self.d1.h.values, self.d1.l.values, 2)]
            self._lv = clusters(px, TOL * self.A)
        return self._lv
    def htf_levels(self):
        px = []
        if len(self.d1) > 6: px += [p[1] for p in pivots(self.d1.h.values, self.d1.l.values, 2)]
        if len(self.w1) > 5: px += [p[1] for p in pivots(self.w1.h.values, self.w1.l.values, 1)]
        return [c for c, _ in clusters(px, TOL * self.A)]
    def fib_zone(self):
        if len(self.d1) < 8: return None
        Z = pivots(self.d1.h.values, self.d1.l.values, 2)
        if len(Z) < 2: return None
        a, b = Z[-2], Z[-1]
        hi, lo = max(a[1], b[1]), min(a[1], b[1]); r = hi - lo
        if r <= 0: return None
        if b[2] == "H": return hi - 0.618 * r, hi - 0.5 * r
        return lo + 0.5 * r, lo + 0.618 * r
    def trendlines(self):
        out = []
        for typ, side in (("L", 1), ("H", -1)):
            P = [p for p in self.Z4 if p[2] == typ][-3:]
            if len(P) < 2: continue
            groups = [P[-2:]] + ([P[-3:-1], P] if len(P) == 3 else [])
            for pts in groups:
                (x1, y1, _), (x2, y2, _) = pts[0], pts[-1]
                if x2 == x1: continue
                sl = (y2 - y1) / (x2 - x1)
                if side == 1 and sl <= 0: continue
                if side == -1 and sl >= 0: continue
                ok = True
                for x in range(x1, self.n):
                    v = y2 + sl * (x - x2)
                    if (side == 1 and self.C[x] < v - TOL * self.A) or (side == -1 and self.C[x] > v + TOL * self.A): ok = False; break
                if ok: out.append((y2 + sl * (self.i - x2), side, sl, pts))
        return out
    def opposing(self, entry, direction):
        lv = [c for c, _ in self.levels()]
        if direction == "long":
            up = [v for v in lv if v > entry]; return min(up) if up else None
        dn = [v for v in lv if v < entry]; return max(dn) if dn else None
    def last_swing(self, typ):
        P = [p[1] for p in self.Z4 if p[2] == typ]
        return P[-1] if P else None
    def rng(self, i): return self.H[i] - self.L[i]
    def pin(self, i, direction):
        r = self.rng(i)
        if r <= 0: return False
        o, h, l, c = self.O[i], self.H[i], self.L[i], self.C[i]; body = abs(c - o)
        if body > r / 3: return False
        if direction == "long":
            lw = min(o, c) - l
            return lw >= 2 * r / 3 and min(o, c) >= l + 2 * r / 3 and l <= self.L[max(0, i-4):i+1].min()
        uw = h - max(o, c)
        return uw >= 2 * r / 3 and max(o, c) <= h - 2 * r / 3 and h >= self.H[max(0, i-4):i+1].max()
    def engulf(self, i, direction):
        if i < 1: return False
        o, c, po, pc = self.O[i], self.C[i], self.O[i-1], self.C[i-1]
        if direction == "long": return c > o and pc < po and c >= po and o <= pc and abs(c - o) > abs(pc - po)
        return c < o and pc > po and c <= po and o >= pc and abs(c - o) > abs(pc - po)
    def inside(self, j):
        return j >= 1 and self.H[j] <= self.H[j-1] and self.L[j] >= self.L[j-1]
    def fakey(self, i, direction):
        if i < 2 or not self.inside(i - 1): return False
        mh, ml = self.H[i-2], self.L[i-2]
        if mh - ml < 0.5 * self.a[i]: return False
        if direction == "long": return self.L[i] < ml and self.C[i] > ml and self.C[i] <= mh
        return self.H[i] > mh and self.C[i] < mh and self.C[i] >= ml
    def rejection(self, i, direction):
        return self.pin(i, direction) or self.engulf(i, direction) or self.fakey(i, direction)
    def body_dir(self, i, direction):
        return (self.C[i] > self.O[i]) if direction == "long" else (self.C[i] < self.O[i])
    def range_box(self, look=60):
        if self.trend: return None
        i0 = max(0, self.n - look); tol = 0.5 * self.A
        hs = [p[1] for p in self.Z4 if p[2] == "H" and p[0] >= i0]; ls = [p[1] for p in self.Z4 if p[2] == "L" and p[0] >= i0]
        rc = [c for c in clusters(hs, tol) if c[1] >= 2]; sc = [c for c in clusters(ls, tol) if c[1] >= 2]
        if not rc or not sc: return None
        res = max(rc, key=lambda c: c[0]); sup = min(sc, key=lambda c: c[0])
        hgt = res[0] - sup[0]
        if not (3 * self.A <= hgt <= 10 * self.A): return None
        # touches = distinct swing pivots at the boundary (level-wear rule), not every bar that sits near it
        rt = sum(1 for p in self.Z4 if p[2] == "H" and p[0] >= i0 and abs(p[1] - res[0]) <= 0.5 * self.A)
        st = sum(1 for p in self.Z4 if p[2] == "L" and p[0] >= i0 and abs(p[1] - sup[0]) <= 0.5 * self.A)
        return dict(res=res[0], sup=sup[0], res_touches=rt, sup_touches=st)
    def choppy(self):
        if self.n < 32 or np.isnan(self.A): return False
        i0 = self.n - 30
        Z = [p for p in self.Z4 if p[0] >= i0]
        Hs = [p[1] for p in Z if p[2] == "H"]; Ls = [p[1] for p in Z if p[2] == "L"]
        clear = len(Hs) >= 2 and len(Ls) >= 2 and ((Hs[-1] > Hs[-2] and Ls[-1] > Ls[-2]) or (Hs[-1] < Hs[-2] and Ls[-1] < Ls[-2]))
        if clear: return False
        tol = 0.5 * self.A
        rc = [c for c in clusters(Hs, tol) if c[1] >= 2]; sc = [c for c in clusters(Ls, tol) if c[1] >= 2]
        rng20 = self.H[-20:].max() - self.L[-20:].min()
        diffs = np.abs(np.diff(self.C[-21:])); er = abs(self.C[-1] - self.C[-21]) / diffs.sum() if diffs.sum() > 0 else 0
        unclear = (not rc or not sc) or (rng20 < 3 * self.A and er < 0.2)
        return bool(unclear)
    def level_hits(self, i, direction):
        tol = TOL * self.A; hits = []
        if any(self.L[i] - tol <= c <= self.H[i] + tol for c, _ in self.levels()): hits.append("swing level")
        e = self.e21[i]
        if self.L[i] - tol <= e <= self.H[i] + tol: hits.append("21 EMA")
        fz = self.fib_zone()
        if fz and self.L[i] - tol <= fz[1] and self.H[i] + tol >= fz[0]: hits.append("Fib 50-61.8%")
        for v, side, sl, pts in self.trendlines():
            if (side == 1 and direction == "long") or (side == -1 and direction == "short"):
                if self.L[i] - tol <= v <= self.H[i] + tol: hits.append("trendline"); break
        return hits

def _floor(entry, sl, direction, market):
    if market == "crypto" and abs(entry - sl) < MIN_STOP * entry:
        sl = entry * (1 - MIN_STOP) if direction == "long" else entry * (1 + MIN_STOP)
    return sl

def _sig(ctx, strategy, direction, entry, sl, tp, why, pending=False, tags=None, bar=None):
    d = ctx.d; k = ctx.i if bar is None else bar
    sd = 1 if direction == "long" else -1
    sl = _floor(entry, sl, direction, ctx.m)
    risk = sd * (entry - sl)
    if risk <= 0 or sd * (tp - entry) <= 0: return None
    rr = sd * (tp - entry) / risk
    ct = d.ct.iloc[k] if "ct" in d else d.t.iloc[k] + pd.Timedelta("4h")
    from . import strategies as SG
    return dict(symbol=ctx.s, market=ctx.m, direction=direction, entry=float(entry), sl=float(sl), tp=float(tp), rr=round(float(rr), 2),
                htf_top=float(max(entry, tp)), htf_bottom=float(min(entry, sl)), htf_time=str(d.t.iloc[k]), tap_time=str(d.t.iloc[k]),
                confirm_time=str(ct), price_now=float(entry), in_session=True, confidence=50, setup_score=None,
                strategy=strategy, tags=[strategy] + list(tags or []), experimental=1,
                status="pending" if pending else "open", filled_at=None if pending else str(ct),
                reasons=[f"{strategy} [{SG.label(strategy)}] · background paper trade"] + why)

def _target_level(ctx, entry, sl, direction, min_rr=2.0, cap=3.0, fallback=True):
    sd = 1 if direction == "long" else -1; risk = sd * (entry - sl)
    if risk <= 0: return None
    lv = ctx.opposing(entry, direction)
    if lv is None: return entry + sd * cap * risk if fallback else None
    r = sd * (lv - entry) / risk
    if r < min_rr: return None
    return entry + sd * min(r, cap) * risk

def _one_per_dir(sigs):
    seen = set(); out = []
    for s in sigs:
        k = (s["strategy"], s["direction"])
        if k in seen: continue
        seen.add(k); out.append(s)
    return out

def pa_pin(ctx):
    out = []; i = ctx.i
    if ctx.trend not in ("long", "short") or ctx.choppy(): return out
    dr = ctx.trend
    if not ctx.pin(i, dr): return out
    hits = ctx.level_hits(i, dr)
    conf = len(hits) + (1 if ctx.body_dir(i, dr) else 0)
    if conf < 2: return out
    sd = 1 if dr == "long" else -1
    entry = ctx.C[i]; sl = (ctx.L[i] if dr == "long" else ctx.H[i]) - sd * BUF * ctx.A
    tp = _target_level(ctx, entry, sl, dr)
    if tp is None: return out
    why = [f"Daily structure {dr} (HH+HL / LH+LL)", f"4H {'bullish' if dr=='long' else 'bearish'} pin bar at pullback: {', '.join(hits)}",
           f"Confluence {conf} (level types + body in trade direction)", "Entry: market at the 4H close; stop beyond the pin tail -/+ 0.1 ATR",
           "Target: nearest opposing swing level (min 2R, cap 3R)"]
    s = _sig(ctx, "PA-PIN", dr, entry, sl, tp, why)
    if s: out.append(s)
    mid = (ctx.H[i] + ctx.L[i]) / 2
    tp2 = _target_level(ctx, mid, sl, dr)
    if tp2 is not None:
        s2 = _sig(ctx, "PA-PIN50", dr, mid, sl, tp2, why[:3] + ["Entry: limit at 50% of the pin bar range, valid 3 bars (12h)", "Stop beyond the pin tail; target nearest opposing level (min 2R, cap 3R)"],
                  pending=True, tags=["VALID3"])
        if s2: out.append(s2)
    return out

def pa_fakey(ctx):
    out = []; i = ctx.i
    if ctx.choppy(): return out
    box = ctx.range_box()
    for dr in ("long", "short"):
        if not ctx.fakey(i, dr): continue
        sd = 1 if dr == "long" else -1
        ext = ctx.L[i] if dr == "long" else ctx.H[i]
        mode = None; tp = None; entry = ctx.C[i]; sl = ext - sd * BUF * ctx.A
        if ctx.trend == dr and ctx.level_hits(i, dr):
            mode = "trend"
            sw = ctx.last_swing("H" if dr == "long" else "L")
            risk = sd * (entry - sl)
            if sw is not None and risk > 0 and sd * (sw - entry) >= 2 * risk: tp = sw
            else: tp = _target_level(ctx, entry, sl, dr)
        if mode is None and box:
            if dr == "long" and ext < box["sup"] + TOL * ctx.A and ctx.C[i] > box["sup"] - TOL * ctx.A:
                mode = "range"; tp = box["res"]
            if dr == "short" and ext > box["res"] - TOL * ctx.A and ctx.C[i] < box["res"] + TOL * ctx.A:
                mode = "range"; tp = box["sup"]
        if mode is None or tp is None: continue
        risk = sd * (entry - sl)
        if risk <= 0 or sd * (tp - entry) < (2.0 if mode == "trend" else 1.5) * risk: continue
        if mode == "trend" and sd * (tp - entry) > 3 * risk: tp = entry + sd * 3 * risk
        why = [f"4H {'bullish' if dr=='long' else 'bearish'} fakey: inside bar, false break of the mother bar, close back inside",
               f"Location: {mode} mode",
               "Entry: market at the close of the false-break bar; stop beyond its extreme -/+ 0.1 ATR"]
        s = _sig(ctx, "PA-FAKEY", dr, entry, sl, tp, why)
        if s: out.append(s)
    return out

def _touch_levels(ctx):
    return [(c, n) for c, n in clusters([p[1] for p in ctx.Z4], TOL * ctx.A) if n >= 2]

def pa_flip(ctx):
    out = []; i = ctx.i
    for lv, nt in _touch_levels(ctx):
        for dr in ("long", "short"):
            sd = 1 if dr == "long" else -1
            if ctx.trend and ctx.trend != dr: continue
            for b in range(max(1, i - 21), i - 2):
                if not (sd * (ctx.C[b] - lv) >= 0.1 * ctx.a[b] and sd * (ctx.C[b-1] - lv) <= 0): continue
                seg = range(b + 1, i + 1)
                if any(sd * (ctx.C[j] - lv) < -0.5 * ctx.a[j] for j in seg): break
                touch = [j for j in seg if (ctx.L[j] <= lv + TOL * ctx.A if dr == "long" else ctx.H[j] >= lv - TOL * ctx.A)]
                if not touch or touch[0] - b < 3: break
                t0 = touch[0]
                if i not in (t0, t0 + 1) or not ctx.rejection(i, dr): break
                ext = min(ctx.L[t0:i+1]) if dr == "long" else max(ctx.H[t0:i+1])
                entry = ctx.C[i]; sl = ext - sd * BUF * ctx.A
                bse = max(ctx.H[b:t0+1]) if dr == "long" else min(ctx.L[b:t0+1])
                risk = sd * (entry - sl)
                if risk <= 0: break
                tp = bse if sd * (bse - entry) >= 2 * risk else None
                if tp is None:
                    nxt = ctx.opposing(max(bse, entry) if dr == "long" else min(bse, entry), dr)
                    if nxt is not None and sd * (nxt - entry) >= 2 * risk: tp = nxt
                if tp is None: break
                kind = "pin" if ctx.pin(i, dr) else "engulfing" if ctx.engulf(i, dr) else "fakey"
                why = [f"4H close broke {'above' if dr=='long' else 'below'} level {lv:.6g} ({nt} prior touches) by >= 0.1 ATR",
                       f"Retest {i - b} bars later, {kind} rejection in the break direction",
                       f"Daily structure {ctx.trend or 'neutral'} not opposite", "Stop beyond the retest swing -/+ 0.1 ATR; target breakout swing extreme / next level, min 2R"]
                s = _sig(ctx, "PA-FLIP", dr, entry, sl, tp, why)
                if s: out.append(s)
                break
    return _one_per_dir(out)

def pa_range(ctx):
    out = []; i = ctx.i; box = ctx.range_box()
    if not box: return out
    ma = pd.Series(ctx.C).rolling(20).mean().values; sd20 = pd.Series(ctx.C).rolling(20).std(ddof=0).values
    for dr in ("long", "short"):
        sd = 1 if dr == "long" else -1
        if dr == "long":
            edge, opp, touches = box["sup"], box["res"], box["sup_touches"]
            at = ctx.L[i] <= edge + TOL * ctx.A
            bb = ctx.L[i] < ma[i] - 2 * sd20[i] and ctx.C[i] > ma[i] - 2 * sd20[i]
        else:
            edge, opp, touches = box["res"], box["sup"], box["res_touches"]
            at = ctx.H[i] >= edge - TOL * ctx.A
            bb = ctx.H[i] > ma[i] + 2 * sd20[i] and ctx.C[i] < ma[i] + 2 * sd20[i]
        if not at or touches >= 3 or not ctx.rejection(i, dr): continue
        entry = ctx.C[i]
        ext = ctx.L[i] if dr == "long" else ctx.H[i]
        far = min(ext, edge) if dr == "long" else max(ext, edge)
        sl = far - sd * BUF * ctx.A; tp = opp - sd * BUF * ctx.A
        risk = sd * (entry - sl)
        if risk <= 0 or sd * (tp - entry) < 1.5 * risk: continue
        why = [f"4H range {box['sup']:.6g} - {box['res']:.6g} (>= 2 touches each side, no daily trend)",
               f"{'Support' if dr=='long' else 'Resistance'} reached with a rejection candle; boundary touches {touches} (< 3, level-wear rule)" + ("; Bollinger Band pierce + close back inside" if bb else ""),
               "Stop beyond the signal extreme / boundary -/+ 0.1 ATR; target opposite boundary (min 1.5R)"]
        s = _sig(ctx, "PA-RANGE", dr, entry, sl, tp, why)
        if s: out.append(s)
    return out

def pa_ib(ctx):
    out = []; i = ctx.i; dr = ctx.trend
    if dr not in ("long", "short") or not ctx.inside(i) or ctx.choppy(): return out
    sd = 1 if dr == "long" else -1
    mh, ml = ctx.H[i-1], ctx.L[i-1]; mr = mh - ml
    if mr > 2.5 * ctx.A or mr <= 0: return out
    near = ctx.level_hits(i - 1, dr) or ctx.level_hits(i, dr)
    brk_after = any((ctx.C[j] > ctx.H[j-1]) if dr == "long" else (ctx.C[j] < ctx.L[j-1]) for j in range(max(1, i - 3), i))
    if not near and not brk_after: return out
    entry = mh + 0.05 * ctx.A if dr == "long" else ml - 0.05 * ctx.A
    sl = ml - BUF * ctx.A if dr == "long" else mh + BUF * ctx.A
    tp = _target_level(ctx, entry, sl, dr)
    if tp is None: return out
    why = [f"Daily structure {dr}; 4H inside bar (mother range {mr / ctx.A:.2f} ATR)",
           ("Mother bar near a pullback level: " + ", ".join(near)) if near else "Inside bar right after a breakout",
           "Entry: stop order 0.05 ATR beyond the mother bar in the trend direction, valid 3 bars; cancelled if the other side breaks first",
           "Stop: opposite side of the mother bar -/+ 0.1 ATR; target next swing level (min 2R, cap 3R)"]
    s = _sig(ctx, "PA-IB", dr, entry, sl, tp, why, pending=True, tags=["STOP", "VALID3"])
    if s:
        s["htf_top"] = float(mh); s["htf_bottom"] = float(ml)
        out.append(s)
    return out

def pa_ma21(ctx):
    out = []; i = ctx.i; dr = ctx.trend
    if dr not in ("long", "short") or i < 6 or ctx.choppy(): return out
    sd = 1 if dr == "long" else -1
    if sd * (ctx.e21[i] - ctx.e21[i-5]) <= 0: return out
    e = ctx.e21[i]
    touched = ctx.L[i] <= e if dr == "long" else ctx.H[i] >= e
    closed_back = ctx.C[i] > e if dr == "long" else ctx.C[i] < e
    if not touched or not closed_back or not (ctx.pin(i, dr) or ctx.engulf(i, dr)): return out
    entry = ctx.C[i]
    sw = min(ctx.L[max(0, i-5):i+1]) if dr == "long" else max(ctx.H[max(0, i-5):i+1])
    sl = sw - sd * BUF * ctx.A
    prev = ctx.last_swing("H" if dr == "long" else "L")
    risk = sd * (entry - sl)
    if risk <= 0: return out
    tp = prev if prev is not None and sd * (prev - entry) >= 2 * risk else _target_level(ctx, entry, sl, dr)
    if tp is None: return out
    why = [f"Daily structure {dr}; 4H 21 EMA sloping {'up' if dr=='long' else 'down'}",
           f"Pullback touched the 21 EMA, {'bullish' if dr=='long' else 'bearish'} {'pin bar' if ctx.pin(i, dr) else 'engulfing bar'} closed back {'above' if dr=='long' else 'below'} it",
           "Stop beyond the pullback swing -/+ 0.1 ATR; target previous swing high/low, min 2R"]
    s = _sig(ctx, "PA-MA21", dr, entry, sl, tp, why)
    if s: out.append(s)
    return out

def pa_tl(ctx):
    tl, ch = [], []; i = ctx.i
    if ctx.choppy(): return tl, ch
    for v, side, slope, pts in ctx.trendlines():
        dr = "long" if side == 1 else "short"; sd = side
        if ctx.trend and ctx.trend != dr: continue
        near = (ctx.L[i] <= v + TOL * ctx.A and ctx.C[i] > v) if dr == "long" else (ctx.H[i] >= v - TOL * ctx.A and ctx.C[i] < v)
        if not near or not (ctx.pin(i, dr) or ctx.engulf(i, dr)): continue
        entry = ctx.C[i]; ext = ctx.L[i] if dr == "long" else ctx.H[i]
        sl = min(ext, v) - BUF * ctx.A if dr == "long" else max(ext, v) + BUF * ctx.A
        x1 = pts[0][0]; xs = np.arange(x1, i + 1)
        opp_now = (max(ctx.H[x1:i+1] - slope * xs) if dr == "long" else min(ctx.L[x1:i+1] - slope * xs)) + slope * i
        risk = sd * (entry - sl)
        if risk <= 0: continue
        why = [f"4H {'rising support' if dr=='long' else 'falling resistance'} trendline through {len(pts)} swing points, no close through it",
               f"Price returned to the line with a with-trend {'pin bar' if ctx.pin(i, dr) else 'engulfing bar'}",
               "Stop beyond the signal candle / line -/+ 0.1 ATR"]
        tp = _target_level(ctx, entry, sl, dr)
        if tp is not None:
            s = _sig(ctx, "PA-TL", dr, entry, sl, tp, why + ["Target: nearest opposing swing level (min 2R, cap 3R)"])
            if s: tl.append(s)
        if sd * (opp_now - entry) >= 2 * risk:
            s = _sig(ctx, "PA-CHANNEL", dr, entry, sl, opp_now, why + ["Target: opposite channel edge (parallel line), min 2R"])
            if s: ch.append(s)
    return _one_per_dir(tl), _one_per_dir(ch)

def pa_peak(ctx):
    """Double/triple top (bottom) entry at the 2nd/3rd touch, before the neckline breaks, on a reversal candle."""
    out = []; i = ctx.i
    if i < 20: return out
    tol = 0.5 * ctx.A
    for dr in ("short", "long"):
        sd = -1 if dr == "short" else 1
        if ctx.trend == ("long" if dr == "short" else "short"): continue
        if not (ctx.pin(i, dr) or ctx.engulf(i, dr)): continue
        P = [p for p in ctx.Z4 if p[2] == ("H" if dr == "short" else "L") and i - 150 <= p[0] <= i - 4]
        if not P: continue
        ext = ctx.H[i] if dr == "short" else ctx.L[i]
        prior = [p for p in P if abs(p[1] - ext) <= tol]
        if not prior: continue
        first = prior[0][0]
        if i - first < 6: continue
        if dr == "short":
            top = max(ext, max(p[1] for p in prior))
            if i - 1 > first and ctx.H[first+1:i].max() > top + tol: continue
            neck = ctx.L[first:i+1].min()
            if ctx.C[i] <= neck: continue
            sl = top + BUF * ctx.A; tp = neck
        else:
            bot = min(ext, min(p[1] for p in prior))
            if i - 1 > first and ctx.L[first+1:i].min() < bot - tol: continue
            neck = ctx.H[first:i+1].max()
            if ctx.C[i] >= neck: continue
            sl = bot - BUF * ctx.A; tp = neck
        entry = ctx.C[i]; risk = sd * (entry - sl)
        if risk <= 0 or sd * (tp - entry) < 1.0 * risk: continue
        n = len(prior) + 1
        why = [f"4H {'double' if n == 2 else 'triple' if n == 3 else str(n) + 'x'} {'top' if dr=='short' else 'bottom'}: touch #{n} within 0.5 ATR, neckline {neck:.6g} not broken",
               f"{'Bearish' if dr=='short' else 'bullish'} reversal candle at the touch ({'pin bar' if ctx.pin(i, dr) else 'engulfing bar'})",
               "Stop beyond the pattern extreme + 0.1 ATR; target = neckline"]
        s = _sig(ctx, "PA-PEAK", dr, entry, sl, tp, why)
        if s: out.append(s)
    return out

def pa_hs(ctx):
    """Head & shoulders / inverse H&S neckline break, same breakout rules as BRK (volume, outer-30% close, stop level -/+ 0.5 ATR, 3R)."""
    from . import patterns_live as PL
    d = ctx.d; a = ctx.a; out = []
    if ctx.n < 60: return out
    hs = PL.pattern_setups(d, a, {"HEAD_SHOULDERS", "INV_HEAD_SHOULDERS"})
    if not hs: return out
    O, H, L, Cl = ctx.O, ctx.H, ctx.L, ctx.C
    V = d.v.values.astype(float) if "v" in d else np.zeros(ctx.n)
    vavg = pd.Series(V).rolling(20).mean().shift(1).values; novol = np.nansum(V) == 0
    def filt(b, sg):
        rng = H[b] - L[b]
        if rng <= 0: return False
        outer = (Cl[b] - L[b]) / rng >= 0.7 if sg == 1 else (H[b] - Cl[b]) / rng >= 0.7
        return outer and (novol or (vavg[b] > 0 and V[b] > vavg[b]))
    for e in PL.entries(d, a, hs, "immediate", "lvl", brk_filter=filt):
        if e["k"] != ctx.i: continue
        sg = 1 if e["dir"] == "long" else -1
        entry = e["entry"]; sl = e["sl"]
        if sg * (entry - sl) <= 0: continue
        sl = _floor(entry, sl, e["dir"], ctx.m)
        tp = entry + sg * 3.0 * sg * (entry - sl)
        s = _sig(ctx, "PA-HS", e["dir"], entry, sl, tp, [f"4H {PL.NICE.get(e['pat'], e['pat'])}: close beyond the neckline at {e['level']:.6g}, volume above 20-bar avg, close in outer 30%",
                                                       "Entry: breakout close; stop level -/+ 0.5 ATR; target 3R (same rules as BRK)"])
        if s: out.append(s)
    return _one_per_dir(out)

def _touches_before(ctx, level, b, look=60):
    i0 = max(0, b - look)
    if b <= i0: return 0
    return int(np.sum((np.abs(ctx.H[i0:b] - level) <= TOL * ctx.A) | (np.abs(ctx.L[i0:b] - level) <= TOL * ctx.A)))

def brk_rt(ctx):
    """BRK improvement E. Breakout candle range <= 2 ATR: same entry as live BRK. > 2 ATR: no immediate entry; wait up to 10 bars
    for a retest of the broken line + confirming close (PAT retest logic). Live BRK is not touched."""
    from . import patterns_live as PL, config as C
    out = []
    if ctx.m not in C.BRK_MARKETS or ctx.n < 60: return out
    d, a, E = PL.brk_series(ctx.d, ctx.m, levels=C.BRK_LEVELS)
    H, L, O, Cl = ctx.H, ctx.L, ctx.O, ctx.C
    i = ctx.i
    for e in E:
        b = e["brk"]; sg = 1 if e["dir"] == "long" else -1
        if np.isnan(a[b]) or a[b] <= 0: continue
        ratio = (H[b] - L[b]) / a[b]
        if ratio <= 2:
            if e["k"] != i: continue
            entry = e["entry"]; sl = e["sl"]; note = f"Breakout candle {ratio:.2f} ATR (<= 2): immediate entry, same as BRK"
        else:
            if not (b < i <= b + 10): continue
            touch = None; got = None
            for j in range(b + 1, i + 1):
                lv = e["level"]; aj = a[j]
                if (sg == 1 and Cl[j] < lv - 0.5 * aj) or (sg == -1 and Cl[j] > lv + 0.5 * aj): break
                if touch is None and ((sg == 1 and L[j] <= lv) or (sg == -1 and H[j] >= lv)): touch = j
                if touch is not None and sg * (Cl[j] - O[j]) > 0 and sg * (Cl[j] - lv) > 0:
                    got = j; break
            if got != i: continue
            entry = Cl[i]; sl = e["level"] - sg * 0.5 * a[i]
            note = f"Oversized breakout candle {ratio:.2f} ATR (> 2) at {d.t.iloc[b]}: waited for the retest of {e['level']:.6g} + confirming close ({i - b} bars)"
        if sg * (entry - sl) <= 0: continue
        wear = _touches_before(ctx, e["level"], b)
        sl2 = _floor(entry, sl, e["dir"], ctx.m)
        s = _sig(ctx, "BRK-RT", e["dir"], entry, sl, entry + sg * 3.0 * abs(entry - sl2),
                 [f"BRK setup: {PL.NICE.get(e['pat'], e['pat'])} level {e['level']:.6g}", note,
                  f"Level tested {wear}x before the break" + (" (3+: level-wear favours the breakout)" if wear >= 3 else ""), "Target 3R"])
        if s: out.append(s)
    return _one_per_dir(out)

def chk_rq(ctx, chk_sig):
    """Improvement F: CHK signal whose 1H candle is a true rejection candle (pin/engulfing) at a 4H or daily level."""
    h1 = ctx.h1
    if chk_sig is None or h1 is None or not len(h1): return []
    dr = chk_sig["direction"]
    x = Ctx.__new__(Ctx)
    x.O, x.H, x.L, x.C = (h1[c].values.astype(float) for c in "ohlc")
    j = len(h1) - 1
    if not (Ctx.pin(x, j, dr) or Ctx.engulf(x, j, dr)): return []
    tol = TOL * ctx.A
    lv = [c for c, _ in ctx.levels()]
    if not any(h1.l.iloc[j] - tol <= v <= h1.h.iloc[j] + tol for v in lv): return []
    return [dict(chk_sig, strategy="CHK-RQ", tags=["CHK-RQ"], experimental=1,
                 reasons=["CHK-RQ [background] · CHK candle is a true rejection candle (pin/engulfing) at a 4H/daily level"] + list(chk_sig.get("reasons") or [])[1:])]

def evaluate(symbol, market, h4, h1=None, chk_sig=None):
    """All background strategies for one symbol on its last closed 4H bar. Returns signal dicts."""
    if h4 is None or len(h4) < 80: return []
    ctx = Ctx(symbol, market, h4, h1)
    if np.isnan(ctx.A) or ctx.A <= 0: return []
    out = []
    if market in ("crypto", "forex"):
        for f in (pa_pin, pa_fakey, pa_flip, pa_range, pa_ib, pa_ma21, pa_peak):
            try: out += f(ctx)
            except Exception as e: print(f"[pa] {f.__name__} {symbol}: {type(e).__name__}: {e}", flush=True)
        try:
            a, b = pa_tl(ctx); out += a + b
        except Exception as e: print(f"[pa] pa_tl {symbol}: {type(e).__name__}: {e}", flush=True)
    if market == "crypto":
        for f in (pa_hs, brk_rt):
            try: out += f(ctx)
            except Exception as e: print(f"[pa] {f.__name__} {symbol}: {type(e).__name__}: {e}", flush=True)
        try: out += chk_rq(ctx, chk_sig)
        except Exception as e: print(f"[pa] chk_rq {symbol}: {type(e).__name__}: {e}", flush=True)
    return out

def shadow_tags(sig, h4):
    """Improvements A-D for a live signal, computed from its 4H candles. Returns dict; never modifies the signal."""
    ctx = Ctx(sig["symbol"], sig.get("market", "crypto"), h4)
    if np.isnan(ctx.A) or ctx.A <= 0: return {}
    dr = sig["direction"]; sd = 1 if dr == "long" else -1
    entry = float(sig["entry"]); sl = float(sig["sl"]); tp = float(sig["tp"]) if sig.get("tp") else None
    risk = abs(entry - sl); t = {}
    ahead = [v for v in ctx.htf_levels() if sd * (v - entry) > 0]
    if ahead and risk > 0:
        near = min(ahead, key=lambda v: abs(v - entry)); dist = abs(near - entry)
        t["htf_level_ahead"] = bool(dist < risk or (tp and dist < 0.5 * abs(tp - entry)))
        t["htf_level_r"] = round(dist / risk, 2)
    else: t["htf_level_ahead"] = False
    t["choppy"] = False if str(sig.get("strategy", "")).startswith("DON") else ctx.choppy()
    i = ctx.i; c = 0; f = []
    if ctx.trend == dr: c += 1; f.append("HTF trend")
    hits = ctx.level_hits(i, dr)
    for name, lab in (("swing level", "S/R"), ("21 EMA", "21 EMA"), ("Fib 50-61.8%", "Fib"), ("trendline", "trendline")):
        if name in hits: c += 1; f.append(lab)
    if ctx.rejection(i, dr): c += 1; f.append("rejection candle")
    t["confluence"] = c; t["confluence_factors"] = f
    opp = ctx.opposing(entry, dr)
    t["target_blocked"] = bool(opp is not None and risk > 0 and sd * (opp - entry) < 2 * risk)
    if opp is not None and risk > 0: t["next_level_r"] = round(sd * (opp - entry) / risk, 2)
    return t
