"""
Mean Reversion Scanner - S&P 500 daily scan
Framework: Jegadeesh (1990), Lehmann (1990)

Runs once daily via GitHub Actions. No chunking, no API key.
Scores only what it can measure. Never estimates missing data.
"""

import os
import json
import logging
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import yfinance as yf
import gspread
from google.oauth2.service_account import Credentials

# ---------- config ----------
SHEET_ID = os.environ.get("GOOGLE_SHEET_ID", "")
SERVICE_ACCOUNT_JSON = os.environ.get("SERVICE_ACCOUNT_JSON", "")
WORKSHEET = "Results"

# entry filters
RSI_LOWER, RSI_UPPER = 15, 45
RSI_IDEAL_LOW, RSI_IDEAL_HIGH = 20, 35
MA200_HARD_FLOOR = 0.90
MA200_IDEAL_LOW, MA200_IDEAL_HIGH = 0.97, 1.03
DOLLAR_VOL_MIN = 50_000_000
DOLLAR_VOL_HIGH = 200_000_000
BETA_MAX = 1.5
EARNINGS_FORWARD_MIN = 7      # no earnings within 7 calendar days
EARNINGS_CLEAR_BONUS = 14     # >14 days forward scores points
NEWS_LOOKBACK = 10            # trading days
NEWS_MOVE = 0.05              # single-day move that counts as an event

# scoring (only measurable criteria)
PTS_RSI_IDEAL = 25
PTS_RSI_OUTER = 15
PTS_MA200_IDEAL = 25
PTS_MA200_OK = 15
PTS_PRICE_ACTION = 10
PTS_EARNINGS = 10
PTS_NO_NEWS = 10
PTS_VOLUME = 5
PTS_FRESH = 5
MAX_AUTO_SCORE = 90           # decline-origin (10 pts) needs human judgment

MIN_SCORE_TO_REPORT = 40

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s")
log = logging.getLogger(__name__)


def sp500_symbols():
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    df = pd.read_html(url)[0]
    return [s.replace(".", "-") for s in df["Symbol"].tolist()]


def rsi(closes, period=14):
    """Wilder's RSI."""
    if len(closes) < period + 1:
        return None
    delta = closes.diff().dropna()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean().iloc[-1]
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean().iloc[-1]
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - (100 / (1 + rs)))


def days_to_earnings(ticker):
    """Calendar days until next earnings. None if unknown -> DATA N/A."""
    try:
        dates = ticker.get_earnings_dates(limit=8)
        if dates is None or dates.empty:
            return None
        future = dates[dates.index > pd.Timestamp.now(tz=dates.index.tz)]
        if future.empty:
            return None
        return int((future.index.min() - pd.Timestamp.now(tz=dates.index.tz)).days)
    except Exception:
        return None


def had_event_move(hist):
    """True if any single-day move >5% in the lookback window.
    Price-based proxy only — cannot identify the cause."""
    recent = hist["Close"].tail(NEWS_LOOKBACK + 1)
    if len(recent) < 2:
        return None
    moves = recent.pct_change().dropna().abs()
    return bool((moves > NEWS_MOVE).any())


def analyse(symbol):
    t = yf.Ticker(symbol)
    hist = t.history(period="1y", auto_adjust=True)
    if hist.empty or len(hist) < 200:
        return None

    close = hist["Close"]
    price = float(close.iloc[-1])
    ma200 = float(close.rolling(200).mean().iloc[-1])
    ma50 = float(close.rolling(50).mean().iloc[-1])
    ma50_prev = float(close.rolling(50).mean().iloc[-11])

    # data freshness
    last_bar = close.index[-1].date()
    age_days = (datetime.now().date() - last_bar).days

    r5 = float(price / close.iloc[-6] - 1)
    r20 = float(price / close.iloc[-21] - 1)

    dollar_vol = float((close * hist["Volume"]).tail(30).mean())
    r = rsi(close)
    beta = None
    try:
        beta = t.info.get("beta")
    except Exception:
        pass

    # --- structural downtrend: auto-disqualify if all three ---
    if price < ma200 and price < ma50 and ma50 < ma50_prev:
        return None

    # --- Stage 1 entry filters ---
    if r is None or not (RSI_LOWER <= r <= RSI_UPPER):
        return None
    if price / ma200 < MA200_HARD_FLOOR:
        return None
    if not (r5 < 0 and r20 > r5):
        return None
    if dollar_vol < DOLLAR_VOL_MIN:
        return None
    if beta is not None and beta > BETA_MAX:
        return None

    earn_days = days_to_earnings(t)
    if earn_days is not None and earn_days < EARNINGS_FORWARD_MIN:
        return None

    event = had_event_move(hist)

    # --- Stage 2 scoring ---
    score = 0
    flags = []

    if RSI_IDEAL_LOW <= r <= RSI_IDEAL_HIGH:
        score += PTS_RSI_IDEAL
    else:
        score += PTS_RSI_OUTER

    pct_ma = price / ma200
    if MA200_IDEAL_LOW <= pct_ma <= MA200_IDEAL_HIGH:
        score += PTS_MA200_IDEAL
    else:
        score += PTS_MA200_OK

    score += PTS_PRICE_ACTION          # already required by filter

    if earn_days is None:
        flags.append("earnings DATA N/A")
    elif earn_days > EARNINGS_CLEAR_BONUS:
        score += PTS_EARNINGS

    if event is None:
        flags.append("news DATA N/A")
    elif not event:
        score += PTS_NO_NEWS

    if dollar_vol > DOLLAR_VOL_HIGH:
        score += PTS_VOLUME

    if age_days <= 1:
        score += PTS_FRESH
    else:
        flags.append(f"price {age_days}d old")

    if beta is None:
        flags.append("beta DATA N/A")

    return {
        "symbol": symbol,
        "price": round(price, 2),
        "ma200": round(ma200, 2),
        "pct_of_ma200": round(pct_ma * 100, 1),
        "rsi": round(r, 1),
        "ret_5d": round(r5 * 100, 2),
        "ret_20d": round(r20 * 100, 2),
        "dollar_vol_m": round(dollar_vol / 1e6, 1),
        "beta": round(beta, 2) if beta is not None else "N/A",
        "days_to_earnings": earn_days if earn_days is not None else "N/A",
        "event_move_10d": "yes" if event else ("N/A" if event is None else "no"),
        "score": score,
        "max_auto": MAX_AUTO_SCORE,
        "flags": "; ".join(flags) if flags else "",
    }


def band(score):
    if score >= 80:
        return "PRIMARY"
    if score >= 60:
        return "SECONDARY"
    if score >= 40:
        return "WATCH"
    return "MONITOR"


def write_sheet(rows):
    if not SHEET_ID or not SERVICE_ACCOUNT_JSON:
        log.warning("Sheets credentials not set — skipping upload")
        return
    creds = Credentials.from_service_account_info(
        json.loads(SERVICE_ACCOUNT_JSON),
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    ws = gspread.authorize(creds).open_by_key(SHEET_ID).worksheet(WORKSHEET)
    ws.clear()

    header = [
        "Scan date", "Symbol", "Price", "200d MA", "% of 200d MA", "RSI",
        "5d %", "20d %", "$ vol (M)", "Beta", "Days to earnings",
        ">5% move 10d", "Score", "Max auto", "Band", "Flags",
    ]
    today = datetime.now().strftime("%Y-%m-%d")
    body = [
        [
            today, r["symbol"], r["price"], r["ma200"], r["pct_of_ma200"], r["rsi"],
            r["ret_5d"], r["ret_20d"], r["dollar_vol_m"], r["beta"],
            r["days_to_earnings"], r["event_move_10d"], r["score"], r["max_auto"],
            band(r["score"]), r["flags"],
        ]
        for r in rows
    ]
    ws.update([header] + body)
    log.info("Wrote %d rows to Google Sheets", len(body))


def main():
    symbols = sp500_symbols()
    log.info("Scanning %d symbols", len(symbols))

    hits, errors = [], 0
    for i, sym in enumerate(symbols, 1):
        try:
            res = analyse(sym)
            if res and res["score"] >= MIN_SCORE_TO_REPORT:
                hits.append(res)
                log.info("%-6s score %d  %s", sym, res["score"], band(res["score"]))
        except Exception as e:
            errors += 1
            log.debug("%s failed: %s", sym, e)
        if i % 100 == 0:
            log.info("... %d/%d", i, len(symbols))

    hits.sort(key=lambda r: r["score"], reverse=True)
    log.info("Done. %d candidates, %d symbols errored", len(hits), errors)

    pd.DataFrame(hits).to_csv(
        f"scan_{datetime.now():%Y%m%d}.csv", index=False
    )
    write_sheet(hits)


if __name__ == "__main__":
    main()
