import os
from pathlib import Path
try:
    from dotenv import load_dotenv; load_dotenv()
except Exception:
    pass
E = os.getenv
BASE = Path(__file__).resolve().parent.parent
DB_PATH = E("DB_PATH", str(BASE / "signals.db"))
SUMMARY_EVERY_H = int(E("SUMMARY_EVERY_H", "6"))  # PnL/position summary cadence (hours)
DATABASE_URL = E("DATABASE_URL", "")  # Postgres (e.g. Neon) when set; SQLite fallback otherwise
BINANCE_BASE = E("BINANCE_BASE", "https://data-api.binance.vision")  # public market-data mirror; api.binance.com also works
BINANCE_API_KEY = E("BINANCE_API_KEY", "")
CRYPTO_TOP_N = int(E("CRYPTO_TOP_N", "500"))   # Binance USDT spot pairs in the scan universe (top by 24h quote volume; was 300 by 48h volume)
MEXC_TOP_N = int(E("MEXC_TOP_N", "500"))         # extra MEXC USDT spot pairs (top by 24h quote volume) NOT already in the Binance list; 0 = Binance only
FOREX_PROVIDER = E("FOREX_PROVIDER", "yfinance")  # yfinance | twelvedata | openmarket
TWELVEDATA_API_KEY = E("TWELVEDATA_API_KEY", "")
# OpenMarket.xyz Data API (https://api.openmarket.xyz). Fallback when Binance/yfinance fail or lack a symbol.
# Off unless OPENMARKET_ENABLED=1 and OPENMARKET_API_KEY is set. Do not switch FOREX_PROVIDER to openmarket
# unless you have confirmed forex coverage on your plan; official docs list crypto exchanges only.
OPENMARKET_API_KEY = E("OPENMARKET_API_KEY", "")
OPENMARKET_ENABLED = E("OPENMARKET_ENABLED", "0") == "1"
OPENMARKET_BASE = E("OPENMARKET_BASE", "https://api.openmarket.xyz")
OPENMARKET_CRYPTO_EXCHANGE = E("OPENMARKET_CRYPTO_EXCHANGE", "BINANCE")          # spot, matches primary klines
OPENMARKET_CRYPTO_EXCHANGE_ALT = E("OPENMARKET_CRYPTO_EXCHANGE_ALT", "BINANCE_FUTURES")
OPENMARKET_FOREX_EXCHANGE = E("OPENMARKET_FOREX_EXCHANGE", "INTERBANK_FX")        # best-effort; not in the official enum
OPENMARKET_TIMEOUT_S = float(E("OPENMARKET_TIMEOUT_S", "15"))
OPENMARKET_CACHE_S = int(E("OPENMARKET_CACHE_S", "60"))
OPENMARKET_MAX_PER_MIN = int(E("OPENMARKET_MAX_PER_MIN", "8"))
def _clean_token(t):
    t = "".join((t or "").split()).strip("'\"`")   # drop whitespace/newlines anywhere and surrounding quotes
    if t.lower().startswith("bot") and ":" in t: t = t[3:]
    return t
TELEGRAM_BOT_TOKEN = _clean_token(E("TELEGRAM_BOT_TOKEN", ""))
TELEGRAM_CHAT_ID = E("TELEGRAM_CHAT_ID", "")
TELEGRAM_MODE = E("TELEGRAM_MODE", "auto")          # auto | webhook | polling
TELEGRAM_WEBHOOK_SECRET = E("TELEGRAM_WEBHOOK_SECRET", "")
PUBLIC_URL = E("PUBLIC_URL", "") or E("RENDER_EXTERNAL_URL", "")   # Render sets RENDER_EXTERNAL_URL automatically
SCAN_WORKERS = int(E("SCAN_WORKERS", "8"))
LLM_API_KEY = E("LLM_API_KEY", "")
LLM_BASE_URL = E("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = E("LLM_MODEL", "gpt-4o-mini")
RR = float(E("RR", "3.0"))
SCAN_MINUTES = int(E("SCAN_MINUTES", "5"))
FETCH_BUDGET_S = int(E("FETCH_BUDGET_S", "240"))    # max wall time for the whole crypto kline batch
YF_BUDGET_S = int(E("YF_BUDGET_S", "90"))           # max wall time per yfinance batch download
SCAN_WATCHDOG_S = int(E("SCAN_WATCHDOG_S", "420"))  # a scan running longer than this is abandoned
UNIVERSE_REFRESH_HOURS = int(E("UNIVERSE_REFRESH_HOURS", "6"))
LTF = E("LTF", "15m")  # entry/confirmation timeframe (user choice: 15m)
LTF_FREQ = {"5m":"5min","15m":"15min","1m":"1min"}[LTF]
MAX_CONFIRM_AGE_BARS = int(E("MAX_CONFIRM_AGE_BARS", "2"))  # LTF FVG must have completed within the last N LTF bars (2x15m = 30 min)
PENDING_EXPIRY = E("PENDING_EXPIRY", "48h")  # unfilled limit orders expire
ENABLE_SCHEDULER = E("ENABLE_SCHEDULER", "1") == "1"
MIN_POST_SCORE = int(E("MIN_POST_SCORE", "70"))  # live: only crypto FVG setups with raw setup score >= this are saved/posted (backtest v3)
MIN_CONFIDENCE_TO_POST = int(E("MIN_CONFIDENCE_TO_POST", "0"))
# --- Backtest-derived (backtest-report.md, 13 Oct 2026, 15m entry) ---
MIN_STOP_PCT_CRYPTO = float(E("MIN_STOP_PCT_CRYPTO", "0.3"))  # skip crypto setups whose stop is closer than this % (fees dominate)
MIN_STOP_PCT_FOREX = float(E("MIN_STOP_PCT_FOREX", "0"))
# confidence % = logistic(a + b*raw_setup_score), fitted on closed backtest trades. Forex slope was negative/noise -> flat base rate.
EXPERIMENTAL_MARKETS = set(E("EXPERIMENTAL_MARKETS", "crypto").split(","))  # markets where the crypto-FVG family / CHK run (gate kept; not a tier)
ENABLE_CHK = E("ENABLE_CHK", "1") == "1"   # CHK: 🔷 SECONDARY (user 2026-10-31); live since 2026-10-27 (was paused 2026-10-21..27). Pause: ENABLE_CHK=0
MIN_CRYPTO_VOL_USD = float(E("MIN_CRYPTO_VOL_USD", "1000000"))   # skip NEW crypto signals (all strategies) when 24h quote volume < this; 0 = off (bt_filters/backtest-report-filters.md)
PREFERRED_CRYPTO_VOL_USD = float(E("PREFERRED_CRYPTO_VOL_USD", "10000000"))   # user 2026-12-28: pairs with 24h quote volume >= $10M rank ahead of $1M-$10M pairs wherever signals are capped/prioritized; $1M floor unchanged
CHK_CONFIDENCE = int(E("CHK_CONFIDENCE", "27"))  # observed CHK crypto win rate across the whole backtest (~27%: 22.4% IS, 30.7% OOS)
FVG_STOP = E("FVG_STOP", "fvg")  # "fvg" = beyond the 3 FVG candles (video); "swing" = swing low/high of the leg (creator PDF plan)
DAILY_REFRESH_HOURS = float(E("DAILY_REFRESH_HOURS", "6"))
CACHE_MAX_SYMBOLS = int(E("CACHE_MAX_SYMBOLS", "600"))   # cap on per-symbol in-memory candle caches (binance._DAILY)
PAT_DONE_MAX = int(E("PAT_DONE_MAX", "5000"))          # cap on the PAT/BRK "bar already evaluated" set
ENABLE_D1 = E("ENABLE_D1", "1") == "1"
CALIB = {"crypto": (-1.3039, 0.00523), "forex": (-1.0018, 0.0)}  # refit 13 Oct on 15m FVG backtest (backtest-report-v2.md)
ENABLE_FVG_PLAN = E("ENABLE_FVG_PLAN", "1") == "1"    # FVG-PLAN [🔷 SECONDARY]: 1.5× swing stop, 3R (user 2026-10-31)
ENABLE_FVG_LIVE = E("ENABLE_FVG_LIVE", "0") == "1"    # plain "FVG (live)" rows: RETIRED 2026-10-18 (code kept; FVG-D1 / FVG-PLAN derive from the same setup)
ENABLE_FVG_TREND = E("ENABLE_FVG_TREND", "1") == "1"  # FVG+TREND [🔷 SECONDARY] own rows: 1h-candle stop at fill, 3R (user 2026-10-31, research/stop_variants_3r)
PTP_STRATS = set(filter(None, E("PTP_STRATS", "FVG,FVG-D1,CHK").split(",")))  # tracked outcome = 50% at TP1 (1.5R), SL to entry, rest to TP (bt_ptp)
ENABLE_MF = E("ENABLE_MF", "1") == "1"   # MF-REJ [⭐ PRIMARY] forex zone rejection (strategy.MF_PAIRS)
ENABLE_DON20 = E("ENABLE_DON20", "1") == "1"   # DON20 [⭐ PRIMARY] daily Donchian-20 crypto breakout
ENABLE_DON28 = E("ENABLE_DON28", "1") == "1"   # DON28 [🔷 SECONDARY] = DON20 + coin SMA200 filter (runs inside the DON20 daily run)
ENABLE_PAT = E("ENABLE_PAT", "1") == "1"   # PAT-WEDGE / PAT-TRIPLE (FX + crypto) 4H pattern retests (tiers in strategies.py) (app/patterns_live.py)
ENABLE_BRK = E("ENABLE_BRK", "1") == "1"   # BRK [⭐ PRIMARY] 4H crypto neckline/trendline breakout (see BRK_MARKETS/BRK_LEVELS)
PAT_ENABLED = set(x for x in E("PAT_ENABLED", "PAT-TRIPLE,PAT-WEDGE,PAT-TRIPLE-C").split(",") if x)   # live PAT-*: FX triple (⭐), crypto wedge 1.5× stop (⭐), crypto triple 2× stop (🔷); PAT-CUP retired
BRK_MARKETS = set(E("BRK_MARKETS", "crypto").split(","))   # BRK markets (forex BRK lost in backtest: -0.06/-0.09R)
BRK_LEVELS = E("BRK_LEVELS", "pattern")   # pattern = neckline/trendline breaks only; horizontal | both re-enable S/R-level breaks (lost in backtest)
PAT_MAX_PER_SCAN = int(E("PAT_MAX_PER_SCAN", "3"))   # max new posts per PAT-*/BRK strategy per scan (no bursts)
PAT_FX = ["EURUSD","GBPUSD","USDJPY","USDCHF","AUDUSD","USDCAD","NZDUSD","EURJPY","GBPJPY","XAUUSD"]   # PAT-TRIPLE / BRK forex universe (backtested)
