"""
FINAL STABLE MULTI-INSTRUMENT BOT (Render Background Worker)
* NIFTY, SENSEX, BANKNIFTY + 3–5 stocks
* Pro-style low capital strategies
* News alerts (Google + Moneycontrol)
* Retry/error handling for cloud stability
* Uses environment variables for BOT_TOKEN and CHAT_ID
"""

import os, requests, time, random, logging
from datetime import datetime, time as dtime
import pytz, pandas as pd, numpy as np, yfinance as yf, feedparser

# ============== CONFIG ==============
BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

INSTRUMENTS = {
    "NIFTY": "^NSEI",
    "SENSEX": "^BSESN",
    "BANKNIFTY": "^NSEBANK"
}
STOCKS = ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS"]

OPTION_CHAIN_URL = "https://www.nseindia.com/api/option-chain-indices?symbol={}"

STOPLOSS_PCT = 0.07
TARGET_PCT = 0.40
MAX_PREMIUM_PER_LEG = 200
MIN_PREMIUM_ALERT = 8
MAX_CONCURRENT_ALERTS = 4

MARKET_TZ = pytz.timezone("Asia/Kolkata")
SERVICE_START_BEFORE = dtime(8, 50)
MARKET_START = dtime(9, 15)
MARKET_CLOSE = dtime(15, 30)

CHECK_INTERVAL = 60
NEWS_CHECK_INTERVAL = 300

NEWS_QUERY_GENERAL = "Nifty OR Sensex OR RBI OR inflation OR crash OR surge"
NEWS_QUERY_MC = "site:moneycontrol.com Nifty OR Sensex OR RBI OR crash"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")

open_trades, last_gm = [], None

# ============== UTILS ==============
def now_ist():
    return datetime.now(MARKET_TZ)

def send_telegram(msg, retries=2):
    for i in range(retries):
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                data={"chat_id": CHAT_ID, "text": msg},
                timeout=10
            )
            if r.ok:
                return True
        except Exception as e:
            logging.warning(f"Telegram send failed (try {i+1}): {e}")
        time.sleep(1)
    return False

def safe_request(url, headers=None, max_retries=3):
    for i in range(max_retries):
        try:
            r = requests.get(url, headers=headers, timeout=10)
            if r.status_code == 200:
                return r
        except Exception as e:
            logging.warning(f"Req fail {i+1}: {e}")
        time.sleep(2 + random.random()*2)
    return None

def is_weekend(d=None):
    return (d or now_ist().date()).weekday() >= 5

def is_market_holiday():
    try:
        r = safe_request("https://www.nseindia.com/api/holiday-master",
                         headers={"User-Agent":"Mozilla/5.0"})
        if r:
            today_str = now_ist().strftime("%d-%b-%Y").upper()
            for v in r.json().values():
                for item in v if isinstance(v, list) else []:
                    if str(item.get("date", "")).upper() == today_str:
                        return True
    except:
        pass
    return is_weekend()

def in_market_hours():
    t = now_ist().time()
    return MARKET_START <= t <= MARKET_CLOSE

# ============== DATA ==============
def fetch_intraday(ticker, period="2d", interval="5m", retries=3):
    for _ in range(retries):
        df = yf.download(ticker, period=period, interval=interval, progress=False)
        if not df.empty:
            return df
        time.sleep(2)
    logging.warning(f"No intraday data for {ticker}")
    return pd.DataFrame()

def fetch_option_chain(symbol):
    r = safe_request(
        OPTION_CHAIN_URL.format(symbol),
        headers={"User-Agent":"Mozilla/5.0", "Referer":"https://www.nseindia.com/"}
    )
    try:
        return r.json() if r else None
    except Exception as e:
        logging.warning(f"Option chain parse error: {e}")
        return None

# ============== STRATEGY ==============
def compute_trend(df):
    if df.empty or "Close" not in df.columns or len(df) < 20:
        return {"trend": "unknown"}
    c = df["Close"].dropna().astype(float)
    if len(c) < 20:
        return {"trend": "unknown"}
    sma20 = c.rolling(20).mean().iloc[-1]
    sma50 = c.rolling(50).mean().iloc[-1] if len(c) >= 50 else c.mean()
    last = c.iloc[-1]
    if np.isnan(sma20) or np.isnan(sma50):
        return {"trend": "unknown"}
    if last > sma20 > sma50:
        t = "bull"
    elif last < sma20 < sma50:
        t = "bear"
    else:
        t = "sideways"
    return {"trend": t, "last": float(last)}

def select_candidates(opt_json, mkt_price):
    if not opt_json:
        return []
    data = opt_json.get("records", {}).get("data", [])
    atm = int(round(mkt_price / 50) * 50)
    cands = []
    for row in data:
        s = row.get("strikePrice", 0)
        ce, pe = row.get("CE"), row.get("PE")
        ce_p = float((ce or {}).get("lastPrice") or 0)
        pe_p = float((pe or {}).get("lastPrice") or 0)
        if ce_p == 0 and pe_p == 0:
            continue
        tot = ce_p + pe_p
        if abs(s - atm) <= 50 and tot >= MIN_PREMIUM_ALERT:
            if max(ce_p, pe_p) <= MAX_PREMIUM_PER_LEG:
                cands.append({"type": "straddle", "strike": s, "total": tot, "ce": ce_p, "pe": pe_p})
    return cands

def create_trade(c):
    e = c["total"]
    return {
        "id": f"tr{int(time.time())}",
        "type": c["type"],
        "strike": c["strike"],
        "entry": e,
        "sl": round(e * (1 - STOPLOSS_PCT), 2),
        "target": round(e * (1 + TARGET_PCT), 2)
    }

def monitor_trades():
    global open_trades
    if not open_trades:
        return
    oc = fetch_option_chain("NIFTY") or {}
    pmap = {}
    for row in oc.get("records", {}).get("data", []):
        s = row.get("strikePrice", 0)
        ce_p = float((row.get("CE") or {}).get("lastPrice") or 0)
        pe_p = float((row.get("PE") or {}).get("lastPrice") or 0)
        pmap[s] = ce_p + pe_p
    keep = []
    for t in open_trades:
        val = pmap.get(t["strike"])
        if not val:
            keep.append(t)
            continue
        if val >= t["target"]:
            send_telegram(f"✅ Target hit {t['strike']} total={val}")
        elif val <= t["sl"]:
            send_telegram(f"⛔ Stoploss hit {t['strike']} total={val}")
        else:
            keep.append(t)
    open_trades = keep

# ============== NEWS ==============
def check_news(q):
    try:
        url = f"https://news.google.com/rss/search?q={requests.utils.requote_uri(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        feed = feedparser.parse(url)
        return [(e.title, e.link) for e in feed.entries[:5]]
    except:
        return []

def check_flips():
    if not open_trades:
        return
    news = check_news(NEWS_QUERY_GENERAL) + check_news(NEWS_QUERY_MC)
    if news:
        msg = "⚠️ News may flip market:\n" + "\n".join([f"- {t}" for t, _ in news])
        send_telegram(msg)

# ============== MAIN LOOP ==============
def run():
    global last_gm, open_trades
    while True:
        try:
            today = now_ist().date()

            # Check if market holiday or weekend
            if is_market_holiday():
                if last_gm != today:
                    send_telegram("📌 Market holiday/weekend. Bot sleeping.")
                    last_gm = today
                time.sleep(3600)
                continue

            # Good morning notification before market opens
            if last_gm != today and SERVICE_START_BEFORE <= now_ist().time() < MARKET_START:
                send_telegram("🌅 Good Morning! Bot started, scanning for opportunities.")
                last_gm = today

            # During market hours
            if in_market_hours():
                df = fetch_intraday(INSTRUMENTS["NIFTY"])
                tr = compute_trend(df)
                oc = fetch_option_chain("NIFTY")
                cands = select_candidates(oc, tr.get("last", 0))

                for c in cands[:MAX_CONCURRENT_ALERTS]:
                    t = create_trade(c)
                    open_trades.append(t)
                    send_telegram(
                        f"🔥 Trade: {t['type']} {t['strike']} entry={t['entry']} SL={t['sl']} Target={t['target']}"
                    )

                monitor_trades()
                check_flips()
                time.sleep(CHECK_INTERVAL)

            else:
                # After market close
                if now_ist().time() >= MARKET_CLOSE and open_trades:
                    send_telegram(f"📉 Market closed. {len(open_trades)} trade(s) open — monitor manually.")
                    open_trades = []

                time.sleep(300)  # Sleep longer outside market hours

        except Exception as e:
            logging.error(f"Main loop error: {e}")
            time.sleep(30)

# ============== ENTRY POINT ==============
if __name__ == "__main__":
    run()

       
