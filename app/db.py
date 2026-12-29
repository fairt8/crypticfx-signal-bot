import sqlite3, json, os, socket, uuid
from datetime import datetime, timezone, timedelta
from . import config as C

PG = bool(C.DATABASE_URL)
if PG:
    import psycopg
    from psycopg.rows import dict_row

import collections, time as _time
ERRORS = collections.deque(maxlen=200)   # recent DB errors (time + kind only, never the message/URL): desk health banner
def note_error(e):
    m = str(e).lower(); quota = "quota" in m
    op = isinstance(e, sqlite3.OperationalError) or (PG and isinstance(e, psycopg.OperationalError))   # connection / server-side failures only
    if quota or op: ERRORS.append(dict(t=_time.time(), kind="quota" if quota else "db"))
class _Conn:
    """Tiny adapter so the same SQL (with ? placeholders) runs on SQLite and Postgres."""
    def __init__(self):
        try:
            if PG: self.c = psycopg.connect(C.DATABASE_URL, row_factory=dict_row, autocommit=False, connect_timeout=15)
            else: self.c = sqlite3.connect(C.DB_PATH, check_same_thread=False, timeout=30); self.c.row_factory = sqlite3.Row
        except Exception as e: note_error(e); raise
    def execute(self, sql, params=()):
        try:
            if PG: return self.c.execute(sql.replace("?", "%s"), params or None)
            return self.c.execute(sql, params)
        except Exception as e: note_error(e); raise
    def __enter__(self): return self
    def __exit__(self, et, e, tb):
        try: (self.c.rollback if et else self.c.commit)()
        except Exception as x: note_error(x); raise
        finally: self.c.close()
def conn(): return _Conn()

ID = "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY"
DDL = f"""CREATE TABLE IF NOT EXISTS signals(id {ID}, created_at TEXT, symbol TEXT, market TEXT,
          direction TEXT, entry REAL, sl REAL, tp REAL, rr REAL, confidence INTEGER, in_session INTEGER, reasons TEXT,
          htf_top REAL, htf_bottom REAL, htf_time TEXT, tap_time TEXT, confirm_time TEXT, price_at_signal REAL,
          status TEXT DEFAULT 'pending', filled_at TEXT, closed_at TEXT, result_r REAL, posted INTEGER DEFAULT 0,
          strategy TEXT DEFAULT 'FVG', tags TEXT DEFAULT 'FVG', experimental INTEGER DEFAULT 0,
          UNIQUE(symbol, confirm_time, strategy))"""
COLS = ["id","created_at","symbol","market","direction","entry","sl","tp","rr","confidence","in_session","reasons","htf_top",
        "htf_bottom","htf_time","tap_time","confirm_time","price_at_signal","status","filled_at","closed_at","result_r","posted",
        "strategy","tags","experimental"]
def init():
    with conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
        if PG:
            c.execute(DDL); return
        exists = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='signals'").fetchone()
        cols = [r[1] for r in c.execute("PRAGMA table_info(signals)")] if exists else []
        if exists and "strategy" not in cols:   # migrate v1 SQLite table (unique key widened to include strategy)
            c.execute("ALTER TABLE signals RENAME TO signals_v1"); c.execute(DDL)
            old = [x for x in COLS if x in cols]
            c.execute(f"INSERT INTO signals({','.join(old)}) SELECT {','.join(old)} FROM signals_v1"); c.execute("DROP TABLE signals_v1")
        else: c.execute(DDL)

# ---- key/value + leader lease (restart/multi-instance safety, works on both backends) ----
INSTANCE = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
def kv_get(k):
    with conn() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return (r["v"] if PG else r[0]) if r else None
def kv_set(k, v):
    with conn() as c: c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))
def lease(name="scheduler", ttl_s=600):
    """Return True if this process holds (or just took) the named lease. Lease = 'owner|expires_iso' in kv, set atomically."""
    now = datetime.now(timezone.utc); exp = (now + timedelta(seconds=ttl_s)).isoformat(); key = "lease:" + name
    with conn() as c:
        c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO NOTHING", (key, "|1970-01-01T00:00:00+00:00"))
        cur = c.execute("UPDATE kv SET v=? WHERE k=? AND (v LIKE ? OR substr(v, instr(v,'|')+1) < ?)" if not PG else
                        "UPDATE kv SET v=%s WHERE k=%s AND (v LIKE %s OR split_part(v,'|',2) < %s)",
                        (f"{INSTANCE}|{exp}", key, INSTANCE + "|%", now.isoformat()))
        return cur.rowcount == 1
def insert(s):
    with conn() as c:
        cur = c.execute("""INSERT INTO signals(created_at,symbol,market,direction,entry,sl,tp,rr,confidence,in_session,
          reasons,htf_top,htf_bottom,htf_time,tap_time,confirm_time,price_at_signal,strategy,tags,experimental,status,filled_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol, confirm_time, strategy) DO NOTHING RETURNING id""",
          (datetime.now(timezone.utc).isoformat(), s["symbol"], s["market"], s["direction"], s["entry"], s["sl"], s["tp"], s["rr"],
           s["confidence"], int(s["in_session"]), json.dumps(s["reasons"]), s["htf_top"], s["htf_bottom"], s["htf_time"],
           s["tap_time"], s["confirm_time"], s["price_now"], s.get("strategy","FVG"), ",".join(s.get("tags",["FVG"])),
           int(s.get("experimental",0)), s.get("status","pending"), s.get("filled_at")))
        r = cur.fetchone()
        return (r["id"] if PG else r[0]) if r else None
def exists(symbol, confirm_time, strategy):
    with conn() as c:
        return c.execute("SELECT 1 FROM signals WHERE symbol=? AND confirm_time=? AND strategy=?", (symbol, confirm_time, strategy)).fetchone() is not None
def recent(days=30, limit=500, filtered=False):
    """Recent signal rows. 'filtered' rows (candles21 filter: saved, never posted/traded) are left out unless filtered=True."""
    since = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat(); w = "" if filtered else " AND status<>'filtered'"
    with conn() as c:
        return [row(r) for r in c.execute(f"SELECT * FROM signals WHERE created_at>=?{w} ORDER BY id DESC LIMIT ?", (since, limit))]
def get(i):
    with conn() as c:
        r = c.execute("SELECT * FROM signals WHERE id=?", (i,)).fetchone(); return row(r) if r else None
def open_signals():
    with conn() as c: return [row(r) for r in c.execute("SELECT * FROM signals WHERE status IN ('pending','open')")]
def update(i, **kw):
    with conn() as c: c.execute(f"UPDATE signals SET {','.join(k+'=?' for k in kw)} WHERE id=?", (*kw.values(), i))
def row(r):
    d = dict(r); d["reasons"] = json.loads(d["reasons"] or "[]"); d["tags"] = (d.get("tags") or "FVG").split(",")
    d["net_r"] = net_r(d) if d.get("result_r") is not None else None
    try: d["tp1"] = d["entry"] + (1.5 if d["direction"] == "long" else -1.5) * abs(d["entry"] - d["sl"])   # TP1 (1:1.5), display only; stats use tp (1:3)
    except Exception: d["tp1"] = None
    try: d["tp2"] = d["entry"] + (3.0 if d["direction"] == "long" else -3.0) * abs(d["entry"] - d["sl"])   # TP2 (1:3), display only
    except Exception: d["tp2"] = None
    return d
CLOSED = ("tp", "sl", "be", "retired")   # be = TP1 hit (50% off), rest at entry; retired = closed at market when its strategy was retired
COST = {"crypto": 0.001, "forex": 0.0002, "metal": 0.0005}   # same round-trip cost assumptions as the backtests
def net_r(r):
    if r["result_r"] is None: return None
    risk = abs(r["entry"]-r["sl"])/r["entry"]; k = "metal" if str(r["symbol"]).startswith("XA") else r["market"]   # XAUUSD, XAGUSD, synthetic XAUAUD
    return r["result_r"] - (COST[k]/risk if risk > 0 else 0)
STRATS = ("MF-REJ", "PAT-TRIPLE", "PAT-WEDGE", "BRK", "CHK", "FVG-D1", "FVG-PLAN", "PAT-TRIPLE-C", "FVG+TREND", "FVG", "PAT-CUP")   # + DON20, DON28 (own tables); labels from strategies.py
EXACT = ("FVG+TREND",)   # match on the strategy column only (old FVG rows merely *tagged* FVG+TREND used the old stop, not the live 1h-candle rule)
def by_strategy(days=60):
    from . import strategies as SG
    rs = recent(days, 20000); out = {}
    for k in STRATS:
        label = SG.full(k)
        sub = [r for r in rs if r.get("strategy") == k or (k not in EXACT and k in r["tags"])]; cl = [r for r in sub if r["status"] in CLOSED]
        w = sum((r["result_r"] or 0) > 0 for r in cl); nets = [net_r(r) for r in cl]
        out[k] = dict(label=label, short=SG.short(k), tier_label=SG.label(k), status=SG.status(k), signals=len(sub), closed=len(cl), open=sum(r["status"] in ("open","pending") for r in sub),
            win_rate=round(100*w/len(cl),1) if cl else None, gross_r=round(sum(r["result_r"] for r in cl),2),
            net_r=round(sum(nets),2), net_per_trade=round(sum(nets)/len(cl),3) if cl else None)
    try:
        from . import don20; dk = don20.keys()
    except Exception: dk = ["DON20"]
    for k in dk:   # Donchian strategies: own tables (DON20 ⭐, DON28 🔷)
        try: out[k] = dict(don20.summary(k), label=SG.full(k), short=k, tier_label=SG.label(k), status=SG.status(k))
        except Exception as e: out[k] = dict(label=SG.full(k), status=SG.status(k), signals=0, closed=0, open=0, win_rate=None, gross_r=0, net_r=0, net_per_trade=None, error=str(e))
    rank = {s: i for i, s in enumerate(SG.ORDER)}   # PRIMARY, SECONDARY, then RETIRED
    return dict(sorted(out.items(), key=lambda kv: (rank.get(kv[1].get("status"), 9), list(SG.STATUS).index(kv[0]) if kv[0] in SG.STATUS else 99)))
def stats(days=30, tier=None):
    """Headline stats: ⭐ PRIMARY + 🔷 SECONDARY signal strategies (or one tier); 🗄 retired ones are only in by_strategy."""
    from . import strategies as SG
    ok = (lambda k: SG.status(k) == tier) if tier else SG.main_stats
    rs = [r for r in recent(days, 10000) if ok(SG.eff(r.get("strategy"), r.get("tags")))]; closed = [r for r in rs if r["status"] in CLOSED]
    w = sum((r["result_r"] or 0) > 0 for r in closed)
    return dict(total=len(rs), tp=w, sl=len(closed)-w, open=sum(r["status"]=="open" for r in rs),
        pending=sum(r["status"]=="pending" for r in rs), expired=sum(r["status"]=="expired" for r in rs),
        win_rate=round(100*w/len(closed),1) if closed else None, gross_r=round(sum(r["result_r"] or 0 for r in closed),2),
        net_r=round(sum(net_r(r) or 0 for r in closed),2))   # net after costs, same as by_strategy / per-signal net_r

def release_lease(name="scheduler"):
    """Give the lease up on shutdown so a redeployed instance can take over immediately."""
    try:
        with conn() as c:
            c.execute("UPDATE kv SET v=? WHERE k=? AND v LIKE ?" if not PG else "UPDATE kv SET v=%s WHERE k=%s AND v LIKE %s",
                      ("|1970-01-01T00:00:00+00:00", "lease:" + name, INSTANCE + "|%"))
    except Exception: pass
def count_today(symbol, strategy):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with conn() as c:
        rs = c.execute("SELECT confirm_time FROM signals WHERE symbol=? AND strategy=? AND status<>'filtered'", (symbol, strategy)).fetchall()
    return sum(1 for r in rs if str(r["confirm_time"]).startswith(day))

# ---- background price-action: shadow tags for improvements A-D (never written to the signal / alerts) ----
def pa_tags_init():
    with conn() as c:
        c.execute(f"""CREATE TABLE IF NOT EXISTS pa_tags(id {ID}, created_at TEXT, signal_id INTEGER, strategy TEXT, symbol TEXT,
                   market TEXT, direction TEXT, tags TEXT, UNIQUE(signal_id))""")
def pa_tags_put(sig, tags):
    with conn() as c:
        c.execute("""INSERT INTO pa_tags(created_at,signal_id,strategy,symbol,market,direction,tags) VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(signal_id) DO NOTHING""", (datetime.now(timezone.utc).isoformat(), sig["id"], sig.get("strategy"), sig["symbol"],
                  sig.get("market"), sig.get("direction"), json.dumps(tags)))
