"""Natenberg C1: a Nifty iron condor sold only when volatility is calm and rich.

The rules are the ones in the Module C backtest, kept fixed:
  - Signal on the previous close. India VIX is between 10.5 and 22, VIX is not
    more than 6% above its 20-day average, ADX(14) is at most 25, and VIX is at
    least 1.05 times 20-day realized volatility.
  - Enter at today's close. Use the listed Nifty expiry closest to 14 days.
    Sell the put and the call whose Black-Scholes delta is nearest 0.16, and buy
    wings 300 points further out.
  - Skip the trade if the credit is under 20 points, or if one lot's stop risk
    is above Rs 15,000. Size toward Rs 12,000 of stop risk, at most 3 lots.
  - Leave a new entry at least 5 sessions after the previous entry.
  - Close when the debit to buy the condor back is at or under 45% of the credit,
    when that debit is at or above 1.85 times the credit, or when 2 days remain.
  - Combined open stop risk stays at or under Rs 40,000.

Fills use NSE closing option prices. A stop is checked on the close, because the
daily file does not show the four legs at the same moment inside the day.
Lot size comes from that day's file. It was 75 in 2025 and 65 later in 2026.
"""
from __future__ import annotations

import io
import math
import zipfile
from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import income, nse

RISK_FREE = 0.068
STRIKE_STEP = 50.0
WING = 300.0
SHORT_DELTA = 0.16
DTE_TARGET = 14
DTE_MIN = 7
DTE_MAX = 28
CREDIT_MIN = 20.0
PROFIT_TAKE = 0.55
STOP_MULT = 1.85
VIX_MIN = 10.5
VIX_MAX = 22.0
VIX_SPIKE = 1.06
ADX_MAX = 25.0
VRP_MIN = 1.05
COOLDOWN = 5
MAX_TRADE_RISK = 15_000.0
TARGET_TRADE_RISK = 12_000.0
MAX_OPEN_RISK = 40_000.0
MAX_LOTS = 3
SLIPPAGE = 0.005
BROKERAGE = 20.0
# Rates stated in the Module C cost note: sell STT 0.1%, exchange 0.03503%,
# stamp 0.003% on buys, SEBI Rs 10 per crore, GST 18% on brokerage and fees.
STT_SELL = 0.001
EXCHANGE = 0.0003503
STAMP_BUY = 0.00003
SEBI = 10.0 / 10_000_000
GST = 0.18

# 1 Jan 2025 to 30 Dec 2026, NSE closing option prices, lot size from each day's file.
# Costs: Rs 20 per order, sell STT, exchange, SEBI, stamp, GST, and 0.50% slippage per leg.
REPLAY = {
    "window": "2025-01-01 to 2026-12-30",
    "trades": 40,
    "win_rate": 0.775,
    "profit_factor": 1.18,
    "net": 29214,
    "max_dd": -43047,
    "y2025_trades": 25,
    "y2025_pf": 1.65,
    "y2025_net": 49266,
    "y2026_trades": 15,
    "y2026_pf": 0.76,
    "y2026_net": -20051,
    "oos_trades": 12,
    "oos_pf": 0.75,
    "oos_net": -16803,
}


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def price(spot: float, strike: float, years: float, sigma: float, kind: str) -> float:
    if years <= 0 or sigma <= 0:
        return max(spot - strike, 0.0) if kind == "CE" else max(strike - spot, 0.0)
    d1 = (math.log(spot / strike) + (RISK_FREE + 0.5 * sigma * sigma) * years) / (sigma * math.sqrt(years))
    d2 = d1 - sigma * math.sqrt(years)
    if kind == "CE":
        return spot * _ncdf(d1) - strike * math.exp(-RISK_FREE * years) * _ncdf(d2)
    return strike * math.exp(-RISK_FREE * years) * _ncdf(-d2) - spot * _ncdf(-d1)


def delta(spot: float, strike: float, years: float, sigma: float, kind: str) -> float:
    if years <= 0 or sigma <= 0:
        if kind == "CE":
            return 1.0 if spot > strike else 0.0
        return -1.0 if spot < strike else 0.0
    d1 = (math.log(spot / strike) + (RISK_FREE + 0.5 * sigma * sigma) * years) / (sigma * math.sqrt(years))
    return _ncdf(d1) if kind == "CE" else _ncdf(d1) - 1.0


def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["High"], df["Low"], df["Close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1.0 / period, adjust=False).mean()
    plus_di = 100.0 * pd.Series(plus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr.replace(0, np.nan)
    minus_di = 100.0 * pd.Series(minus_dm, index=df.index).ewm(alpha=1.0 / period, adjust=False).mean() / atr.replace(0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1.0 / period, adjust=False).mean().fillna(25.0)


def prepare_market(raw: pd.DataFrame) -> pd.DataFrame:
    """Daily Nifty OHLC plus India VIX. VIX stays in index points."""
    df = raw.copy()
    df.index = pd.to_datetime(df.index).tz_localize(None)
    for col in ("High", "Low", "Close", "VIX"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["High", "Low", "Close", "VIX"]).sort_index()
    df["VIX_SMA20"] = df["VIX"].rolling(20).mean()
    log_ret = np.log(df["Close"] / df["Close"].shift(1))
    df["RV20"] = log_ret.rolling(20).std() * math.sqrt(252.0) * 100.0
    df["ADX14"] = _adx(df, 14)
    return df.dropna(subset=["VIX_SMA20", "RV20"])


def filters_pass(row) -> bool:
    vix = float(row["VIX"])
    sma = float(row["VIX_SMA20"])
    rv = float(row["RV20"])
    adx = float(row["ADX14"])
    if not (VIX_MIN <= vix <= VIX_MAX):
        return False
    if sma <= 0 or vix > VIX_SPIKE * sma:
        return False
    if adx > ADX_MAX:
        return False
    if rv <= 1e-6 or (vix / rv) < VRP_MIN:
        return False
    return True


def filter_notes(row) -> list[tuple[str, bool, str]]:
    vix = float(row["VIX"])
    sma = float(row["VIX_SMA20"])
    rv = float(row["RV20"])
    adx = float(row["ADX14"])
    vrp = vix / rv if rv > 1e-6 else float("nan")
    return [
        ("India VIX between 10.5 and 22", VIX_MIN <= vix <= VIX_MAX, f"{vix:.2f}"),
        ("VIX not more than 6% above its 20-day average", sma > 0 and vix <= VIX_SPIKE * sma, f"{vix:.2f} vs {sma:.2f}"),
        ("ADX at most 25", adx <= ADX_MAX, f"{adx:.1f}"),
        ("VIX at least 1.05 times 20-day realized volatility", rv > 1e-6 and vrp >= VRP_MIN, f"{vrp:.2f}"),
    ]


def signal_on(market: pd.DataFrame, day) -> bool:
    """True when the session before `day` passed every entry filter."""
    day = pd.Timestamp(day)
    if day not in market.index:
        return False
    loc = market.index.get_loc(day)
    if not isinstance(loc, (int, np.integer)) or loc < 1:
        return False
    return filters_pass(market.iloc[int(loc) - 1])


def _nearest_strike(spot: float, years: float, sigma: float, kind: str) -> float:
    best = None
    best_diff = 1e9
    start = math.floor(spot * 0.75 / STRIKE_STEP) * STRIKE_STEP
    end = math.ceil(spot * 1.25 / STRIKE_STEP) * STRIKE_STEP
    strike = start
    while strike <= end:
        if kind == "PE" and strike >= spot:
            strike += STRIKE_STEP
            continue
        if kind == "CE" and strike <= spot:
            strike += STRIKE_STEP
            continue
        diff = abs(abs(delta(spot, strike, years, sigma, kind)) - SHORT_DELTA)
        if diff < best_diff:
            best_diff = diff
            best = float(strike)
        strike += STRIKE_STEP
    return best


def choose_strikes(spot: float, vix: float, dte: int) -> dict:
    """vix as a fraction. Strikes sit on the 50-point grid."""
    years = max(dte, 1) / 365.0
    sell_put = _nearest_strike(spot, years, max(vix * 1.10, 0.05), "PE")
    sell_call = _nearest_strike(spot, years, max(vix * 0.96, 0.05), "CE")
    return {
        "buy_put": sell_put - WING,
        "sell_put": sell_put,
        "sell_call": sell_call,
        "buy_call": sell_call + WING,
    }


def choose_expiry(day: date, expiries) -> date | None:
    """Listed expiry closest to 14 days. A tie goes to the later expiry."""
    best = None
    best_gap = None
    for expiry in expiries:
        expiry = expiry if isinstance(expiry, date) else pd.Timestamp(expiry).date()
        dte = (expiry - day).days
        if dte < DTE_MIN or dte > DTE_MAX:
            continue
        gap = abs(dte - DTE_TARGET)
        if best is None or gap < best_gap or (gap == best_gap and expiry > best):
            best = expiry
            best_gap = gap
    return best


def _quote(chain: pd.DataFrame, expiry: date, kind: str, strike: float) -> float | None:
    rows = chain[(chain["expiry"] == expiry) & (chain["type"] == kind) & (chain["strike"] == strike)]
    if rows.empty:
        return None
    value = float(rows["price"].iloc[0])
    return value if math.isfinite(value) and value >= 0 else None


def chain_legs(chain: pd.DataFrame, expiry: date, legs: dict) -> tuple[float, float, float, float] | None:
    buy_put = _quote(chain, expiry, "PE", float(legs["buy_put"]))
    sell_put = _quote(chain, expiry, "PE", float(legs["sell_put"]))
    sell_call = _quote(chain, expiry, "CE", float(legs["sell_call"]))
    buy_call = _quote(chain, expiry, "CE", float(legs["buy_call"]))
    if None in (buy_put, sell_put, sell_call, buy_call):
        return None
    return buy_put, sell_put, sell_call, buy_call


def chain_credit(chain: pd.DataFrame, expiry: date, legs: dict) -> float | None:
    priced = chain_legs(chain, expiry, legs)
    if priced is None:
        return None
    buy_put, sell_put, sell_call, buy_call = priced
    return (sell_put - buy_put) + (sell_call - buy_call)


def exit_decision(trade: dict, debit: float, dte: int) -> str | None:
    if debit >= float(trade["stop"]):
        return "STOP"
    if debit <= float(trade["target"]):
        return "TARGET"
    if dte <= 2:
        return "TIME"
    return None


def size_trade(credit: float, lot: int) -> dict | None:
    stop = credit * STOP_MULT
    risk_per_unit = max(stop - credit, 1.0)
    lot_risk = risk_per_unit * lot
    if lot_risk > MAX_TRADE_RISK or lot <= 0:
        return None
    lots = max(1, min(MAX_LOTS, int(TARGET_TRADE_RISK // lot_risk)))
    while lots > 1 and lots * lot_risk > MAX_TRADE_RISK:
        lots -= 1
    qty = lots * lot
    return {"lots": lots, "qty": qty, "lot": lot, "stop": stop, "risk_rs": round(risk_per_unit * qty, 2)}


def _order_cost(premium: float, qty: int, side: str) -> float:
    turnover = max(premium, 0.0) * qty
    slip = turnover * SLIPPAGE
    brokerage = BROKERAGE
    exchange = turnover * EXCHANGE
    sebi = turnover * SEBI
    stt = turnover * STT_SELL if side == "SELL" else 0.0
    stamp = turnover * STAMP_BUY if side == "BUY" else 0.0
    gst = GST * (brokerage + exchange + sebi)
    return brokerage + exchange + sebi + stt + stamp + gst + slip


def round_trip_cost(entry_legs, exit_legs, qty: int) -> float:
    """Eight orders: buy the wings and sell the shorts, then the reverse."""
    buy_put_in, sell_put_in, sell_call_in, buy_call_in = entry_legs
    buy_put_out, sell_put_out, sell_call_out, buy_call_out = exit_legs
    total = 0.0
    for premium, side in (
        (buy_put_in, "BUY"),
        (sell_put_in, "SELL"),
        (sell_call_in, "SELL"),
        (buy_call_in, "BUY"),
        (buy_put_out, "SELL"),
        (sell_put_out, "BUY"),
        (sell_call_out, "BUY"),
        (buy_call_out, "SELL"),
    ):
        total += _order_cost(premium, qty, side)
    return round(total, 2)


def load_chain(day: date, session=None) -> tuple[pd.DataFrame, int] | None:
    """Nifty option closes and that day's lot size, or None when the file is missing."""
    session = session or nse.session()
    response = session.get(income.URL.format(d=day), timeout=40)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    raw = response.content
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            raw = archive.read(archive.namelist()[0])
    frame = pd.read_csv(io.BytesIO(raw), low_memory=False)
    frame.columns = [c.strip() for c in frame.columns]
    frame = frame[(frame["TckrSymb"].astype(str).str.strip() == "NIFTY") & (frame["FinInstrmTp"].astype(str).str.strip() == "IDO")]
    if frame.empty:
        return None
    lots = pd.to_numeric(frame["NewBrdLotQty"], errors="coerce").dropna()
    lot = int(lots.mode().iloc[0]) if len(lots) else 65
    chain = income.parse_chain(response.content)
    if chain is None or chain.empty:
        return None
    return chain, lot


def build_ticket(market: pd.DataFrame, day, chain: pd.DataFrame | None, lot: int) -> dict:
    """Today's condor ticket. Prices are real only when `chain` is the day's file."""
    day_ts = pd.Timestamp(day)
    ready = signal_on(market, day_ts)
    row = market.loc[day_ts]
    prev = market.iloc[market.index.get_loc(day_ts) - 1]
    ticket = {
        "day": str(day_ts.date()),
        "ready": ready,
        "filters": filter_notes(prev),
        "spot": float(row["Close"]),
        "vix": float(row["VIX"]),
        "lot": lot,
    }
    if not ready or chain is None or chain.empty:
        return ticket
    expiry = choose_expiry(day_ts.date(), sorted(set(chain["expiry"])))
    if expiry is None:
        ticket["reason"] = "No listed expiry sits near 14 days."
        return ticket
    dte = (expiry - day_ts.date()).days
    legs = choose_strikes(float(row["Close"]), float(row["VIX"]) / 100.0, dte)
    credit = chain_credit(chain, expiry, legs)
    ticket.update({"expiry": expiry.isoformat(), "dte": dte, "legs": legs, "credit": credit})
    if credit is None:
        ticket["reason"] = "One of the four strikes has no closing price."
        return ticket
    if credit < CREDIT_MIN:
        ticket["reason"] = "Credit is under 20 points."
        return ticket
    sized = size_trade(credit, lot)
    if sized is None:
        ticket["reason"] = "One lot's stop risk is above Rs 15,000."
        return ticket
    ticket.update(sized)
    ticket["target"] = round(credit * (1.0 - PROFIT_TAKE), 2)
    ticket["stop"] = round(credit * STOP_MULT, 2)
    return ticket


def replay(market: pd.DataFrame, chains: dict, lots: dict) -> list[dict]:
    """Walk each session. `chains` and `lots` are keyed by date."""
    trades = []
    open_trades = []
    last_entry_i = -999
    dates = list(market.index)
    for i, stamp in enumerate(dates):
        day = stamp.date()
        chain = chains.get(day)
        still_open = []
        for trade in open_trades:
            if chain is None:
                still_open.append(trade)
                continue
            debit = chain_credit(chain, date.fromisoformat(trade["expiry"]), trade["legs"])
            legs_now = chain_legs(chain, date.fromisoformat(trade["expiry"]), trade["legs"])
            dte = (date.fromisoformat(trade["expiry"]) - day).days
            reason = None if debit is None else exit_decision(trade, debit, dte)
            if reason is None or debit is None or legs_now is None:
                still_open.append(trade)
                continue
            costs = round_trip_cost(trade["entry_legs"], legs_now, trade["qty"])
            gross = (trade["credit"] - debit) * trade["qty"]
            trades.append({
                **trade,
                "exit": day.isoformat(),
                "exit_debit": round(debit, 2),
                "reason": reason,
                "gross": round(gross, 2),
                "costs": costs,
                "net": round(gross - costs, 2),
            })
        open_trades = still_open

        if chain is None or i - last_entry_i < COOLDOWN or not signal_on(market, stamp):
            continue
        lot = int(lots.get(day) or 65)
        ticket = build_ticket(market, stamp, chain, lot)
        if not ticket.get("qty"):
            continue
        open_risk = sum(t["risk_rs"] for t in open_trades)
        if open_risk + ticket["risk_rs"] > MAX_OPEN_RISK:
            continue
        entry_legs = chain_legs(chain, date.fromisoformat(ticket["expiry"]), ticket["legs"])
        if entry_legs is None:
            continue
        open_trades.append({
            "entry": day.isoformat(),
            "expiry": ticket["expiry"],
            "legs": ticket["legs"],
            "credit": round(float(ticket["credit"]), 2),
            "stop": ticket["stop"],
            "target": ticket["target"],
            "qty": ticket["qty"],
            "lots": ticket["lots"],
            "lot": lot,
            "risk_rs": ticket["risk_rs"],
            "entry_legs": entry_legs,
        })
        last_entry_i = i
    return trades


def metrics(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "net": 0.0, "max_dd": 0.0}
    nets = [float(t["net"]) for t in trades]
    wins = sum(x for x in nets if x > 0)
    losses = -sum(x for x in nets if x <= 0)
    equity = np.cumsum(nets)
    peak = np.maximum.accumulate(equity)
    return {
        "trades": len(trades),
        "win_rate": sum(1 for x in nets if x > 0) / len(nets),
        "profit_factor": (wins / losses) if losses > 0 else None,
        "net": float(sum(nets)),
        "max_dd": float((equity - peak).min()),
    }
