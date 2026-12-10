"""Nifty 50 chart maths: indicators, volume profile, plain-English read, and live candles.

Nothing in here talks to the network. Prices come from `nifty_feed` (Zerodha when the
morning login is done, otherwise Yahoo). The profile is built from those bars.
"""
from __future__ import annotations

import os
import struct
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from . import technicals

IST = timezone(timedelta(hours=5, minutes=30))
NIFTY_TOKEN = 256265
VIX_TOKEN = 264969  # public instrument id, not a secret; replaced by the instrument list when Kite answers
CACHE_NAME = "nifty_chart"

# Same green and red as the rest of the desk.
UP = "#22c55e"
DOWN = "#ef4444"
FIXED_ALPHA = "0.40"
SESSION_ALPHA = "0.22"
BUY_FIXED = f"rgba(34,197,94,{FIXED_ALPHA})"
SELL_FIXED = f"rgba(239,68,68,{FIXED_ALPHA})"
BUY_SESSION = f"rgba(34,197,94,{SESSION_ALPHA})"
SELL_SESSION = f"rgba(239,68,68,{SESSION_ALPHA})"
DEFAULT_PROFILE_WIDTH = 0.38

OPENING_LINE = "Paper trading only."
CLOSING_LINE = ("Not investment advice. Past performance doesn't guarantee results. "
                "F&O carries high risk. Prices are delayed.")

# NSE equity holidays for 2026 (circular NSE/CMTR/71775 plus the 15 Jan election holiday).
HOLIDAYS = frozenset({
    date(2026, 1, 15), date(2026, 1, 26), date(2026, 3, 3), date(2026, 3, 26),
    date(2026, 3, 31), date(2026, 4, 3), date(2026, 4, 14), date(2026, 5, 1),
    date(2026, 5, 28), date(2026, 6, 26), date(2026, 9, 14), date(2026, 10, 2),
    date(2026, 10, 20), date(2026, 11, 10), date(2026, 11, 24), date(2026, 12, 25),
})

KITE_MAX_DAYS = {
    "minute": 60, "3minute": 100, "5minute": 100, "10minute": 100,
    "15minute": 200, "30minute": 200, "60minute": 400, "day": 2000,
}


# ---------------------------------------------------------------- time
def _as_ist(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=IST)
    return now.astimezone(IST)


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def previous_trading_day(d: date) -> date:
    d = d - timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def market_open(now: datetime) -> bool:
    """True from 9:15 am to 3:30 pm IST on a weekday that is not an NSE holiday."""
    now = _as_ist(now)
    if not is_trading_day(now.date()):
        return False
    return (9, 15) <= (now.hour, now.minute) < (15, 30)


def expected_session(now: datetime) -> date:
    """Last session whose daily candle should already be final.

    Before 3:40 pm the previous trading day is enough. After that, today is expected
    when the exchange is open. Weekends and holidays stay on the previous session.
    """
    now = _as_ist(now)
    d = now.date()
    if is_trading_day(d) and (now.hour, now.minute) >= (15, 40):
        return d
    return previous_trading_day(d)


def cache_is_fresh(as_of: date, now: datetime) -> bool:
    return as_of >= expected_session(now)


def status_badge(now: datetime, kite_connected: bool, demo: bool = False) -> str:
    if not market_open(now):
        return "Closed"
    if demo or not kite_connected:
        return "Delayed"
    return "Live"


def date_chunks(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    out = []
    cur = start
    while cur <= end:
        stop = min(end, cur + timedelta(days=max_days - 1))
        out.append((cur, stop))
        cur = stop + timedelta(days=1)
    return out


def nearest_nifty_future(instruments: pd.DataFrame, today: date) -> dict | None:
    """Nearest Nifty index future that has not expired. Bank Nifty is a different name."""
    if instruments is None or instruments.empty:
        return None
    df = instruments
    m = df[(df["name"].astype(str) == "NIFTY") & (df["instrument_type"].astype(str) == "FUT")].copy()
    if m.empty:
        return None
    m["expiry"] = pd.to_datetime(m["expiry"]).dt.date
    m = m[m["expiry"] >= today].sort_values("expiry")
    if m.empty:
        return None
    r = m.iloc[0]
    return {"token": int(r["instrument_token"]), "symbol": str(r["tradingsymbol"]), "expiry": r["expiry"]}


# ---------------------------------------------------------------- indicators
def supertrend_frame(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.DataFrame:
    """Supertrend direction (+1 up / -1 down) and the band price it is sitting on.

    The direction matches `technicals.supertrend`. In an uptrend the level is the
    lower band (price is above it); in a downtrend it is the upper band.
    """
    a = technicals.atr(df, n)
    hl2 = (df["High"] + df["Low"]) / 2
    upper = (hl2 + mult * a).to_numpy(dtype=float)
    lower = (hl2 - mult * a).to_numpy(dtype=float)
    close = df["Close"].to_numpy(dtype=float)
    trend = np.ones(len(df))
    fu, fl = upper.copy(), lower.copy()
    for i in range(1, len(df)):
        fu[i] = upper[i] if upper[i] < fu[i - 1] or close[i - 1] > fu[i - 1] else fu[i - 1]
        fl[i] = lower[i] if lower[i] > fl[i - 1] or close[i - 1] < fl[i - 1] else fl[i - 1]
        if close[i] > fu[i - 1]:
            trend[i] = 1
        elif close[i] < fl[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
    level = np.where(trend > 0, fl, fu)
    return pd.DataFrame({"trend": trend, "level": level}, index=df.index)


def enrich(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    c = out["Close"].astype(float)
    out["dma20"] = technicals.sma(c, 20)
    out["dma50"] = technicals.sma(c, 50)
    macd = technicals.macd(c)
    macd.index = out.index
    out = out.join(macd)
    out["rsi"] = technicals.rsi(c)
    st = supertrend_frame(out)
    out["st_trend"] = st["trend"]
    out["st_level"] = st["level"]
    return out


def swing_levels(df: pd.DataFrame, wing: int = 3) -> dict:
    """Recent swing highs and lows. A swing needs `wing` lower bars on each side."""
    hi = df["High"].to_numpy(dtype=float)
    lo = df["Low"].to_numpy(dtype=float)
    res, sup = [], []
    for i in range(wing, len(df) - wing):
        if hi[i] > hi[i - wing:i].max() and hi[i] > hi[i + 1:i + wing + 1].max():
            res.append(float(hi[i]))
        if lo[i] < lo[i - wing:i].min() and lo[i] < lo[i + 1:i + wing + 1].min():
            sup.append(float(lo[i]))
    return {"support": sup, "resistance": res}


def round_levels(price: float, step: float = 500, count: int = 3) -> tuple[list[float], list[float]]:
    """Nearest round numbers strictly below and above `price`, closest first."""
    base = np.floor(price / step) * step
    if abs(base - price) < 1e-6:
        sup0, res0 = base - step, base + step
    else:
        sup0, res0 = base, base + step
    sup = [float(sup0 - i * step) for i in range(count)]
    res = [float(res0 + i * step) for i in range(count)]
    return sup, res


# ---------------------------------------------------------------- volume profile
@dataclass
class Bin:
    low: float
    high: float
    buy: float = 0.0
    sell: float = 0.0

    @property
    def total(self) -> float:
        return self.buy + self.sell

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2


@dataclass
class Profile:
    bins: list[Bin] = field(default_factory=list)
    poc: float = np.nan
    vah: float = np.nan
    val: float = np.nan
    hvn: list[float] = field(default_factory=list)
    lvn: list[float] = field(default_factory=list)
    value_area: float = 0.70


def _empty_profile(value_area: float = 0.70) -> Profile:
    return Profile(value_area=value_area)


def _accumulate(bars: pd.DataFrame, edges: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = len(edges) - 1
    buy = np.zeros(n)
    sell = np.zeros(n)
    for row in bars.itertuples(index=False):
        vol = float(getattr(row, "Volume", 0) or 0)
        if not np.isfinite(vol) or vol <= 0:
            continue
        span_lo = float(row.Low)
        span_hi = float(row.High)
        if span_hi < span_lo:
            span_lo, span_hi = span_hi, span_lo
        up = float(row.Close) >= float(row.Open)
        parts = []
        for i in range(n):
            ov = min(span_hi, edges[i + 1]) - max(span_lo, edges[i])
            if ov > 0:
                parts.append((i, ov))
        if not parts:
            price = float(row.Close)
            i = int(np.searchsorted(edges, price, side="right") - 1)
            i = min(max(i, 0), n - 1)
            parts = [(i, 1.0)]
        weight = sum(ov for _, ov in parts)
        for i, ov in parts:
            share = vol * ov / weight
            if up:
                buy[i] += share
            else:
                sell[i] += share
    return buy, sell


def _finish(edges: np.ndarray, buy: np.ndarray, sell: np.ndarray, value_area: float) -> Profile:
    bins = [Bin(float(edges[i]), float(edges[i + 1]), float(buy[i]), float(sell[i])) for i in range(len(buy))]
    total = float(sum(b.total for b in bins))
    if total <= 0:
        return Profile(bins=bins, value_area=value_area)
    poc_i = int(np.argmax([b.total for b in bins]))
    included = {poc_i}
    acc = bins[poc_i].total
    target = value_area * total
    while acc < target - 1e-9:
        lo_i = min(included) - 1
        hi_i = max(included) + 1
        v_lo = bins[lo_i].total if lo_i >= 0 else -1.0
        v_hi = bins[hi_i].total if hi_i < len(bins) else -1.0
        if v_lo < 0 and v_hi < 0:
            break
        if v_hi > v_lo:
            included.add(hi_i)
            acc += bins[hi_i].total
        elif v_lo > v_hi:
            included.add(lo_i)
            acc += bins[lo_i].total
        else:
            if hi_i < len(bins):
                included.add(hi_i)
                acc += bins[hi_i].total
            if lo_i >= 0:
                included.add(lo_i)
                acc += bins[lo_i].total
    hvn_i, lvn_i = classify_nodes([b.total for b in bins], poc_i)
    return Profile(
        bins=bins, poc=bins[poc_i].mid,
        vah=max(bins[i].high for i in included), val=min(bins[i].low for i in included),
        hvn=[bins[i].mid for i in hvn_i], lvn=[bins[i].mid for i in lvn_i], value_area=value_area,
    )


def volume_profile(bars: pd.DataFrame, bins: int = 24, value_area: float = 0.70) -> Profile:
    """Fixed-range profile. Up volume is close >= open; each bar is spread across the bins it touches."""
    if bars is None or len(bars) == 0:
        return _empty_profile(value_area)
    bars = bars.dropna(subset=["Low", "High", "Close"])
    if bars.empty:
        return _empty_profile(value_area)
    lo = float(bars["Low"].min())
    hi = float(bars["High"].max())
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        hi = lo + 1.0
    bins = max(int(bins), 1)
    edges = np.linspace(lo, hi, bins + 1)
    buy, sell = _accumulate(bars, edges)
    return _finish(edges, buy, sell, value_area)


def classify_nodes(totals, poc_index: int) -> tuple[list[int], list[int]]:
    """HVN = local peaks well above the median, excluding the POC. LVN = local troughs well below it."""
    totals = [float(x) for x in totals]
    if len(totals) < 3:
        return [], []
    med = float(np.median(totals))
    hvn, lvn = [], []
    for i in range(1, len(totals) - 1):
        if i == poc_index:
            continue
        if totals[i] > totals[i - 1] and totals[i] > totals[i + 1] and totals[i] >= 1.3 * med:
            hvn.append(i)
        if totals[i] < totals[i - 1] and totals[i] < totals[i + 1] and totals[i] <= 0.8 * med:
            lvn.append(i)
    return hvn, lvn


def _group_keys(index, freq: str) -> pd.Series:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if str(freq).upper().startswith("W"):
        keys = idx.to_period("W-FRI")
    else:
        keys = idx.normalize()
    return pd.Series(keys, index=index)


def session_profiles(bars: pd.DataFrame, freq: str = "D", bins: int = 24, value_area: float = 0.70) -> list[dict]:
    """One profile per day, or per week when `freq` starts with W."""
    if bars is None or bars.empty:
        return []
    work = bars.copy()
    work["_k"] = list(_group_keys(work.index, freq))
    out = []
    for key, part in work.groupby("_k", sort=True):
        part = part.drop(columns="_k").sort_index()
        prof = volume_profile(part, bins=bins, value_area=value_area)
        out.append({
            "key": key, "start": part.index[0], "end": part.index[-1],
            "poc": prof.poc, "vah": prof.vah, "val": prof.val, "profile": prof,
        })
    return out


def _add_bar_fast(buy: np.ndarray, sell: np.ndarray, edges: np.ndarray,
                  low: float, high: float, open_: float, close: float, vol: float) -> None:
    if not np.isfinite(vol) or vol <= 0:
        return
    if high < low:
        low, high = high, low
    n = len(buy)
    ov = np.minimum(high, edges[1:]) - np.maximum(low, edges[:-1])
    np.clip(ov, 0, None, out=ov)
    weight = float(ov.sum())
    if weight <= 0:
        i = int(np.searchsorted(edges, close, side="right") - 1)
        i = min(max(i, 0), n - 1)
        if close >= open_:
            buy[i] += vol
        else:
            sell[i] += vol
        return
    share = vol * ov / weight
    if close >= open_:
        buy += share
    else:
        sell += share


def _levels_from_hist(edges: np.ndarray, buy: np.ndarray, sell: np.ndarray, value_area: float):
    total = buy + sell
    gross = float(total.sum())
    if gross <= 0:
        return np.nan, np.nan, np.nan
    poc_i = int(total.argmax())
    included = {poc_i}
    acc = float(total[poc_i])
    target = value_area * gross
    n = len(total)
    while acc < target - 1e-9:
        lo_i = min(included) - 1
        hi_i = max(included) + 1
        v_lo = float(total[lo_i]) if lo_i >= 0 else -1.0
        v_hi = float(total[hi_i]) if hi_i < n else -1.0
        if v_lo < 0 and v_hi < 0:
            break
        if v_hi > v_lo:
            included.add(hi_i)
            acc += v_hi
        elif v_lo > v_hi:
            included.add(lo_i)
            acc += v_lo
        else:
            if hi_i < n:
                included.add(hi_i)
                acc += v_hi
            if lo_i >= 0:
                included.add(lo_i)
                acc += v_lo
    return (float(edges[poc_i] + edges[poc_i + 1]) / 2,
            float(max(edges[i + 1] for i in included)),
            float(min(edges[i] for i in included)))


def developing_value(bars: pd.DataFrame, bins: int = 24, value_area: float = 0.70, freq: str = "D") -> pd.DataFrame:
    """POC, VAH and VAL as they stood after each bar, reset at each session.

    Bin edges use the whole session's high and low so the line is comparable from
    the first bar. Only volume up to that bar is included.
    """
    if bars is None or bars.empty:
        return pd.DataFrame(columns=["poc", "vah", "val"])
    work = bars.sort_index()
    keys = _group_keys(work.index, freq).to_numpy()
    low = work["Low"].to_numpy(dtype=float)
    high = work["High"].to_numpy(dtype=float)
    open_ = work["Open"].to_numpy(dtype=float)
    close = work["Close"].to_numpy(dtype=float)
    vol = work["Volume"].to_numpy(dtype=float) if "Volume" in work.columns else np.zeros(len(work))
    pocs = np.empty(len(work))
    vahs = np.empty(len(work))
    vals = np.empty(len(work))
    start = 0
    while start < len(work):
        key = keys[start]
        stop = start + 1
        while stop < len(work) and keys[stop] == key:
            stop += 1
        lo = float(np.nanmin(low[start:stop]))
        hi = float(np.nanmax(high[start:stop]))
        if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
            hi = lo + 1.0
        edges = np.linspace(lo, hi, max(int(bins), 1) + 1)
        buy = np.zeros(len(edges) - 1)
        sell = np.zeros(len(edges) - 1)
        for i in range(start, stop):
            _add_bar_fast(buy, sell, edges, low[i], high[i], open_[i], close[i], vol[i])
            pocs[i], vahs[i], vals[i] = _levels_from_hist(edges, buy, sell, value_area)
        start = stop
    return pd.DataFrame({"poc": pocs, "vah": vahs, "val": vals}, index=work.index)


def naked_pocs(bars: pd.DataFrame, bins: int = 24, value_area: float = 0.70, freq: str = "D") -> list[float]:
    """POCs of earlier sessions that no later bar has traded through."""
    sessions = session_profiles(bars, freq=freq, bins=bins, value_area=value_area)
    naked = []
    for s in sessions[:-1]:
        poc = s["poc"]
        if not np.isfinite(poc):
            continue
        later = bars[bars.index > s["end"]]
        touched = False
        if len(later):
            touched = bool(((later["Low"] <= poc) & (later["High"] >= poc)).any())
        if not touched:
            naked.append(float(poc))
    return naked


def _x_num(value) -> float:
    if isinstance(value, pd.Timestamp):
        return float(value.value)
    try:
        return float(value)
    except TypeError:
        return float(pd.Timestamp(value).value)


def _x_back(value: float, sample):
    if isinstance(sample, pd.Timestamp) or getattr(sample, "tzinfo", None) is not None and not isinstance(sample, (int, float)):
        return pd.Timestamp(int(round(value)))
    return value


def fixed_profile_rects(profile: Profile, x_left, x_right, width_frac: float = DEFAULT_PROFILE_WIDTH) -> list[dict]:
    """Horizontal bars anchored at the left edge. The busiest price reaches `width_frac` of the width."""
    left, right = _x_num(x_left), _x_num(x_right)
    span = right - left
    alive = [b for b in profile.bins if b.total > 0]
    if not alive or span == 0:
        return []
    max_total = max(b.total for b in alive)
    max_w = width_frac * span
    rects = []
    for b in alive:
        buy_w = max_w * (b.buy / max_total)
        sell_w = max_w * (b.sell / max_total)
        x_buy = left + buy_w
        if buy_w > 0:
            rects.append({"x0": _x_back(left, x_left), "x1": _x_back(x_buy, x_left),
                          "y0": b.low, "y1": b.high, "side": "buy"})
        if sell_w > 0:
            rects.append({"x0": _x_back(x_buy, x_left), "x1": _x_back(x_buy + sell_w, x_left),
                          "y0": b.low, "y1": b.high, "side": "sell"})
    return rects


def volume_unreliable(volume: pd.Series) -> bool:
    v = pd.to_numeric(volume, errors="coerce").fillna(0)
    if len(v) == 0 or float(v.sum()) <= 0:
        return True
    return bool((v <= 0).mean() >= 0.5)


def _naive_ist(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_convert(IST).tz_localize(None)
    return idx


def map_proxy_volume(index_ohlc: pd.DataFrame, proxy_ohlc: pd.DataFrame) -> pd.DataFrame:
    """Keep the index price. Attach the proxy's volume on the same timestamps."""
    out = index_ohlc[["Open", "High", "Low", "Close"]].copy()
    out.index = _naive_ist(out.index)
    vol = pd.to_numeric(proxy_ohlc["Volume"], errors="coerce")
    vol.index = _naive_ist(proxy_ohlc.index)
    vol = vol[~vol.index.duplicated(keep="last")].sort_index()
    aligned = vol.reindex(out.index)
    if aligned.notna().sum() < 0.5 * max(len(out), 1):
        aligned = vol.reindex(out.index, method="nearest", tolerance=pd.Timedelta("5min"))
    out["Volume"] = aligned.fillna(0.0).to_numpy()
    return out


# ---------------------------------------------------------------- candles from ticks
def floor_session(ts, minutes: int) -> pd.Timestamp:
    """Bar open, aligned to the 9:15 cash session (so 9:16 belongs to the 9:15 five-minute bar)."""
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(IST).tz_localize(None)
    if minutes >= 1440:
        return ts.normalize()
    open_ = ts.normalize() + pd.Timedelta(hours=9, minutes=15)
    close = ts.normalize() + pd.Timedelta(hours=15, minutes=30)
    if ts < open_:
        return open_
    if ts > close:
        ts = close
    step = pd.Timedelta(minutes=int(minutes))
    return open_ + (ts - open_) // step * step


def resample_ohlcv(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    if df is None or df.empty or int(minutes) <= 1:
        return df.copy() if df is not None else pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    keys = [floor_session(t, int(minutes)) for t in df.index]
    g = df.groupby(keys, sort=True)
    out = pd.DataFrame({
        "Open": g["Open"].first(), "High": g["High"].max(), "Low": g["Low"].min(),
        "Close": g["Close"].last(), "Volume": g["Volume"].sum(),
    })
    out.index = pd.to_datetime(out.index)
    return out.dropna(subset=["Close"]).sort_index()


class CandleBook:
    """Today's 1-minute candles built from ticks. `frame(5)` rolls them up."""

    def __init__(self):
        self._rows: dict[pd.Timestamp, list] = {}

    def update(self, ts, price: float, volume_delta: float = 0) -> None:
        ts = pd.Timestamp(ts)
        if ts.tzinfo is not None:
            ts = ts.tz_convert(IST).tz_localize(None)
        minutes = ts.hour * 60 + ts.minute
        if minutes < 9 * 60 + 15 or minutes > 15 * 60 + 30:
            return
        bucket = floor_session(ts, 1)
        price = float(price)
        row = self._rows.get(bucket)
        if row is None:
            self._rows[bucket] = [price, price, price, price, float(volume_delta)]
        else:
            row[1] = max(row[1], price)
            row[2] = min(row[2], price)
            row[3] = price
            row[4] += float(volume_delta)

    def add_volume(self, ts, volume_delta: float) -> None:
        if not volume_delta:
            return
        bucket = floor_session(ts, 1)
        row = self._rows.get(bucket)
        if row is not None:
            row[4] += float(volume_delta)

    def frame(self, minutes: int = 1) -> pd.DataFrame:
        if not self._rows:
            return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
        idx = sorted(self._rows)
        df = pd.DataFrame([self._rows[i] for i in idx], index=pd.DatetimeIndex(idx),
                          columns=["Open", "High", "Low", "Close", "Volume"])
        return df if int(minutes) <= 1 else resample_ohlcv(df, int(minutes))


def fold_futures_volume(bar_volume: float, prev_cum, new_cum, replace_daily: bool = False):
    """Turn the futures' running day-volume into a bar volume.

    The first print is only remembered, so the whole morning is not dumped into one
    minute that already has history. A daily bar just takes the running total.
    """
    if new_cum is None:
        return bar_volume, prev_cum
    new_cum = float(new_cum)
    if replace_daily:
        return new_cum, new_cum
    if prev_cum is None:
        return bar_volume, new_cum
    delta = new_cum - float(prev_cum) if new_cum >= float(prev_cum) else new_cum
    return float(bar_volume) + delta, new_cum


def apply_daily_tick(daily: pd.DataFrame, tick: dict, volume: float = 0) -> pd.DataFrame:
    """Replace today's daily candle with the live open/high/low/last."""
    ts = pd.Timestamp(tick["ts"])
    if ts.tzinfo is not None:
        ts = ts.tz_convert(IST).tz_localize(None)
    day = ts.normalize()
    row = pd.DataFrame({
        "Open": [float(tick["open"])], "High": [float(tick["high"])], "Low": [float(tick["low"])],
        "Close": [float(tick["ltp"])], "Volume": [float(volume or 0)],
    }, index=pd.DatetimeIndex([day]))
    base = daily.copy()
    base.index = pd.to_datetime(base.index)
    if getattr(base.index, "tz", None) is not None:
        base.index = base.index.tz_convert(IST).tz_localize(None)
    base = base[base.index < day]
    return pd.concat([base, row]).sort_index()


def merge_bars(base: pd.DataFrame | None, extra: pd.DataFrame | None) -> pd.DataFrame:
    """Keep history before `extra` starts, then use `extra` (live bars win on a tie)."""
    if extra is None or len(extra) == 0:
        return base.copy() if base is not None else pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    extra = extra.copy()
    extra.index = _naive_ist(extra.index)
    if base is None or len(base) == 0:
        return extra.sort_index()
    base = base.copy()
    base.index = _naive_ist(base.index)
    base = base[base.index < extra.index.min()]
    out = pd.concat([base, extra]).sort_index()
    return out[~out.index.duplicated(keep="last")]


# ---------------------------------------------------------------- websocket packets
def pack_ws(packets: list[bytes]) -> bytes:
    out = struct.pack(">H", len(packets))
    for p in packets:
        out += struct.pack(">H", len(p)) + p
    return out


def _prices(packet: bytes, start: int, count: int) -> list[float]:
    return [struct.unpack_from(">i", packet, start + 4 * i)[0] / 100.0 for i in range(count)]


def parse_ws_payload(buf: bytes) -> list[dict]:
    """Kite binary quotes. Index packets are 28 or 32 bytes and have no volume."""
    if not buf or len(buf) < 4:
        return []
    count = struct.unpack_from(">H", buf, 0)[0]
    pos = 2
    out = []
    for _ in range(count):
        if pos + 2 > len(buf):
            break
        size = struct.unpack_from(">H", buf, pos)[0]
        pos += 2
        packet = buf[pos:pos + size]
        pos += size
        if len(packet) < 8:
            continue
        token = struct.unpack_from(">I", packet, 0)[0]
        if len(packet) in (28, 32):
            last, high, low, open_, close = _prices(packet, 4, 5)
            tick = {
                "instrument_token": token, "last_price": last, "volume": 0,
                "ohlc": {"high": high, "low": low, "open": open_, "close": close},
            }
            if len(packet) == 32:
                raw = struct.unpack_from(">i", packet, 28)[0]
                try:
                    tick["exchange_timestamp"] = datetime.fromtimestamp(raw, tz=timezone.utc).astimezone(IST)
                except (OverflowError, OSError, ValueError):
                    tick["exchange_timestamp"] = None
            out.append(tick)
        elif len(packet) in (44, 184):
            last = struct.unpack_from(">i", packet, 4)[0] / 100.0
            volume = struct.unpack_from(">i", packet, 16)[0]
            o, h, l, c = _prices(packet, 28, 4)
            tick = {
                "instrument_token": token, "last_price": last, "volume": int(volume),
                "ohlc": {"open": o, "high": h, "low": l, "close": c},
            }
            if len(packet) >= 64:
                raw = struct.unpack_from(">i", packet, 60)[0]
                try:
                    tick["exchange_timestamp"] = datetime.fromtimestamp(raw, tz=timezone.utc).astimezone(IST)
                except (OverflowError, OSError, ValueError):
                    tick["exchange_timestamp"] = None
            out.append(tick)
        elif len(packet) == 8:
            out.append({
                "instrument_token": token,
                "last_price": struct.unpack_from(">i", packet, 4)[0] / 100.0,
                "volume": 0, "ohlc": {},
            })
    return out


# ---------------------------------------------------------------- analysis
def _px(x) -> str:
    return "—" if x is None or not np.isfinite(x) else f"{float(x):,.0f}"


def _join(levels) -> str:
    vals = [_px(x) for x in levels if np.isfinite(x)]
    if not vals:
        return ""
    if len(vals) == 1:
        return vals[0]
    return ", ".join(vals[:-1]) + " and " + vals[-1]


def _cluster(levels: list[float], price: float) -> list[float]:
    clean = sorted({round(float(x), 2) for x in levels if np.isfinite(x)})
    if not clean:
        return []
    tol = max(30.0, abs(price) * 0.0015)
    groups = [[clean[0]]]
    for x in clean[1:]:
        if x - groups[-1][-1] <= tol:
            groups[-1].append(x)
        else:
            groups.append([x])
    return [float(np.mean(g)) for g in groups]


def _rsi_words(value: float) -> str:
    if value >= 70:
        return "overbought"
    if value <= 30:
        return "oversold"
    if value >= 55:
        return "bullish and not overbought"
    if value <= 45:
        return "bearish and not oversold"
    return "neutral"


def _macd_words(macd: float, signal: float, hist: float, prev_hist: float) -> str:
    if not all(np.isfinite(x) for x in (macd, signal, hist)):
        return "not ready yet"
    if macd > signal and hist > 0:
        words = "above its signal line and the histogram is positive, so upward momentum is in place"
    elif macd < signal and hist < 0:
        words = "below its signal line and the histogram is negative, so downward momentum is in place"
    elif macd >= signal:
        words = "above its signal line"
    else:
        words = "below its signal line"
    if np.isfinite(prev_hist) and hist > prev_hist:
        words += ", and it is strengthening"
    elif np.isfinite(prev_hist) and hist < prev_hist:
        words += ", and it is fading"
    return words


def build_analysis(daily: pd.DataFrame, profile: Profile | None, naked=None, vix_last=None,
                   volume_source: str = "") -> dict:
    """Rule-based note. Every number is computed from the candles and the profile."""
    naked = list(naked or [])
    profile = profile or _empty_profile()
    full = enrich(daily) if "dma20" not in daily.columns else daily
    price = float(full["Close"].iloc[-1])
    n_back = min(21, len(full) - 1)
    prev = float(full["Close"].iloc[-1 - n_back])
    change_pts = price - prev
    change_pct = (price / prev - 1.0) * 100.0 if prev else np.nan
    window = full.iloc[-max(n_back, 1):]
    month_high = float(window["High"].max())
    month_low = float(window["Low"].min())
    dma20 = float(full["dma20"].iloc[-1]) if "dma20" in full else np.nan
    dma50 = float(full["dma50"].iloc[-1]) if "dma50" in full else np.nan
    st_trend = float(full["st_trend"].iloc[-1]) if "st_trend" in full else np.nan
    st_level = float(full["st_level"].iloc[-1]) if "st_level" in full else np.nan
    rsi = float(full["rsi"].iloc[-1]) if "rsi" in full else np.nan
    rsi_prev = float(full["rsi"].iloc[-4]) if "rsi" in full and len(full) > 4 else np.nan
    macd_v = float(full["macd"].iloc[-1]) if "macd" in full else np.nan
    sig_v = float(full["signal"].iloc[-1]) if "signal" in full else np.nan
    hist_v = float(full["hist"].iloc[-1]) if "hist" in full else np.nan
    hist_prev = float(full["hist"].iloc[-2]) if "hist" in full and len(full) > 2 else np.nan

    if np.isfinite(dma20) and np.isfinite(dma50) and price > dma20 > dma50:
        trend = "up"
    elif np.isfinite(dma20) and np.isfinite(dma50) and price < dma20 < dma50:
        trend = "down"
    else:
        trend = "mixed"

    swings = swing_levels(full, wing=2) if len(full) > 6 else {"support": [], "resistance": []}
    rounds_s, rounds_r = round_levels(price, step=500 if price >= 1000 else 1, count=3)
    pool = (list(swings["support"]) + list(swings["resistance"]) + rounds_s + rounds_r
            + [profile.poc, profile.vah, profile.val, st_level, dma20, dma50, month_high, month_low]
            + list(profile.hvn) + list(profile.lvn) + list(naked))
    clustered = _cluster(pool, price)
    supports = sorted((x for x in clustered if x < price - 0.5), reverse=True)[:3]
    resistances = sorted(x for x in clustered if x > price + 0.5)[:3]
    if not supports:
        supports = [round(price * 0.99, 2)]
    if not resistances:
        resistances = [round(price * 1.01, 2)]
    bull = float(resistances[0])
    bear = float(supports[0])

    if trend == "up":
        floors = [x for x in (dma20, profile.val, st_level) if np.isfinite(x) and x < price]
        floor = max(floors) if floors else bear
        base = f"the uptrend stays intact while price holds above {_px(floor)}"
    elif trend == "down":
        caps = [x for x in (dma20, profile.vah, st_level) if np.isfinite(x) and x > price]
        cap = min(caps) if caps else bull
        base = f"the downtrend stays intact while price stays below {_px(cap)}"
    else:
        base = f"price is range-bound until a close breaks {_px(bull)} or {_px(bear)}"

    lines = [
        f"Nifty is {_px(price)}, {change_pts:+,.0f} points ({change_pct:+.1f}%) over the last {n_back} sessions. "
        f"The month high was {month_high:,.0f} and the low was {month_low:,.0f}.",
    ]
    if np.isfinite(dma20) and np.isfinite(dma50):
        vs20 = "above" if price >= dma20 else "below"
        vs50 = "above" if price >= dma50 else "below"
        lines.append(
            f"The trend is {trend}. Price is {vs20} the 20 DMA ({_px(dma20)}) and {vs50} the 50 DMA ({_px(dma50)})."
        )
    else:
        lines.append("There is not enough history for the 50 DMA.")
    if np.isfinite(st_level):
        lines.append(
            f"Supertrend (10, 3) is {'up' if st_trend > 0 else 'down'}, and the line is at {_px(st_level)}."
        )
    if np.isfinite(rsi):
        direction = "flat"
        if np.isfinite(rsi_prev):
            direction = "rising" if rsi > rsi_prev + 0.5 else "falling" if rsi < rsi_prev - 0.5 else "flat"
        lines.append(f"RSI (14) is {rsi:.0f} and {direction}, which is {_rsi_words(rsi)}.")
    else:
        lines.append("RSI (14) needs a few more sessions.")
    lines.append(f"MACD (12, 26, 9) is {_macd_words(macd_v, sig_v, hist_v, hist_prev)}.")
    lines.append(f"Support sits near {_join(supports)}. Resistance sits near {_join(resistances)}.")
    if np.isfinite(profile.poc):
        lines.append(
            f"The point of control (POC) is {_px(profile.poc)}. "
            f"The value area ({profile.value_area:.0%}) runs from {_px(profile.val)} (VAL) to {_px(profile.vah)} (VAH)."
        )
    else:
        lines.append("No volume was available, so a volume profile could not be drawn.")
    if profile.hvn:
        lines.append(f"High-volume nodes sit near {_join(profile.hvn)}.")
    if profile.lvn:
        lines.append(f"Low-volume nodes sit near {_join(profile.lvn)}; price often moves through these quickly.")
    if naked:
        lines.append(f"Naked points of control still open: {_join(naked)}.")
    if vix_last is not None and np.isfinite(vix_last):
        lines.append(f"India VIX is {float(vix_last):.1f}.")
    if volume_source:
        lines.append(f"Volume for the profile comes from {volume_source}.")
    lines.append(
        f"What to watch: Bullish trigger is a close above {bull:,.0f}. "
        f"Bearish trigger is a close below {bear:,.0f}. "
        f"Base case: {base}."
    )
    return {
        "text": "\n\n".join(lines), "price": price, "change_pts": change_pts, "change_pct": change_pct,
        "month_high": month_high, "month_low": month_low, "trend": trend,
        "dma20": dma20, "dma50": dma50, "supertrend": "up" if st_trend > 0 else "down",
        "supertrend_level": st_level, "rsi": rsi,
        "supports": supports, "resistances": resistances,
        "bullish_trigger": bull, "bearish_trigger": bear, "base_case": base,
        "poc": profile.poc, "vah": profile.vah, "val": profile.val,
    }


# ---------------------------------------------------------------- chart
def _dt_index(index):
    """Datetime index in naive IST, or None when the axis is just bar numbers."""
    if isinstance(index, pd.RangeIndex) or len(index) == 0:
        return None
    try:
        idx = pd.DatetimeIndex(pd.to_datetime(index))
    except (ValueError, TypeError):
        return None
    if idx.tz is not None:
        idx = idx.tz_convert(IST).tz_localize(None)
    if int(idx.year.min()) < 1990:
        return None
    return idx


def _is_midnight(index) -> bool:
    idx = _dt_index(index)
    if idx is None:
        return False
    return bool((idx == idx.normalize()).all())


def _rect_shapes(rects, buy_color, sell_color) -> list[dict]:
    """One list, assigned once. Adding hundreds of shapes one at a time is very slow."""
    return [dict(
        type="rect", xref="x", yref="y", x0=r["x0"], x1=r["x1"], y0=r["y0"], y1=r["y1"],
        fillcolor=buy_color if r["side"] == "buy" else sell_color,
        line=dict(width=0), layer="below",
    ) for r in rects]


def _session_width(start, end):
    try:
        span = end - start
    except TypeError:
        return None
    if span == pd.Timedelta(0) or span == 0:
        return pd.Timedelta(hours=5) if isinstance(start, pd.Timestamp) else 1
    return span


def session_profile_traces(sessions: list[dict], width_of_session: float = 0.72) -> list:
    """Session histograms as line segments. Hundreds of rectangle shapes make the page stall."""
    buy_x, buy_y, sell_x, sell_y = [], [], [], []
    poc_x, poc_y = [], []
    for s in sessions:
        span = _session_width(s["start"], s["end"])
        if span is None or s.get("profile") is None:
            continue
        for r in fixed_profile_rects(s["profile"], s["start"], s["start"] + span, width_of_session):
            y = (r["y0"] + r["y1"]) / 2
            if r["side"] == "buy":
                buy_x += [r["x0"], r["x1"], None]
                buy_y += [y, y, None]
            else:
                sell_x += [r["x0"], r["x1"], None]
                sell_y += [y, y, None]
        if np.isfinite(s.get("poc", np.nan)):
            poc_x.append(s["start"])
            poc_y.append(s["poc"])
    traces = []
    if buy_x:
        traces.append(go.Scatter(
            x=buy_x, y=buy_y, mode="lines", name="Session up volume", hoverinfo="skip",
            line=dict(color="rgba(34,197,94,0.55)", width=6),
        ))
    if sell_x:
        traces.append(go.Scatter(
            x=sell_x, y=sell_y, mode="lines", name="Session down volume", hoverinfo="skip",
            line=dict(color="rgba(239,68,68,0.55)", width=6),
        ))
    if poc_x:
        traces.append(go.Scatter(
            x=poc_x, y=poc_y, mode="markers", name="Session POC",
            marker=dict(symbol="diamond", size=8, color="#fbbf24", line=dict(width=0)),
        ))
    return traces


def _draw_oi_levels(fig: go.Figure, oi_levels: dict) -> None:
    """Max pain and the heaviest call and put strikes. The page only passes this when the toggle is on."""
    used = set()

    def _line(y, color, label, dash):
        key = round(float(y), 2)
        if key in used or not np.isfinite(y):
            return
        used.add(key)
        fig.add_hline(y=float(y), line=dict(color=color, width=1.4, dash=dash),
                      row=1, col=1, annotation_text=label, annotation_position="right")

    pain = oi_levels.get("max_pain")
    if pain is not None:
        _line(pain, "#fbbf24", "Max pain", "dash")
    calls = [float(y) for y in (oi_levels.get("calls") or [])]
    puts = [float(y) for y in (oi_levels.get("puts") or [])]
    both = {round(y, 2) for y in calls} & {round(y, 2) for y in puts}
    for y in calls:
        label = "Call & put OI" if round(y, 2) in both else "Call OI"
        _line(y, "#f87171", label, "dot")
    for y in puts:
        _line(y, "#4ade80", "Put OI", "dot")


def build_figure(candles: pd.DataFrame, profile_bars: pd.DataFrame | None = None, *,
                 last_n: int | None = None, width_frac: float = DEFAULT_PROFILE_WIDTH,
                 bins: int = 24, value_area: float = 0.70, session_freq: str = "D",
                 show_dma: bool = True, show_supertrend: bool = True, show_sr: bool = True,
                 show_fixed: bool = True, show_sessions: bool = True, show_developing: bool = True,
                 show_nodes: bool = True, show_naked: bool = True, title: str = "NIFTY 50",
                 oi_levels: dict | None = None) -> go.Figure:
    """Candles with the fixed-range profile overlaid from the left edge, plus RSI and MACD."""
    src = candles.copy()
    if "dma20" not in src.columns:
        src = enrich(src)
    view = src.iloc[-last_n:] if last_n else src
    prof_src = profile_bars if profile_bars is not None else view
    view_dt = _dt_index(view.index)
    if view_dt is not None and profile_bars is not None and len(prof_src):
        start = view_dt.min()
        end = view_dt.max() + (pd.Timedelta(days=1) if _is_midnight(view.index) else pd.Timedelta(minutes=30))
        clipped = prof_src.copy()
        clipped.index = _naive_ist(clipped.index)
        clipped = clipped[(clipped.index >= start) & (clipped.index < end)]
        # Dates with no intraday bars still count, using that day's candle.
        if _is_midnight(view.index):
            covered = set(pd.DatetimeIndex(clipped.index).normalize())
            mask = ~pd.DatetimeIndex(view_dt).normalize().isin(covered)
            cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in view.columns]
            daily_rows = view.loc[mask, cols].copy()
            daily_rows.index = pd.DatetimeIndex(view_dt[mask]).normalize()
            if len(daily_rows) and len(clipped):
                clipped = pd.concat([daily_rows, clipped]).sort_index()
            elif len(daily_rows) and clipped.empty:
                clipped = daily_rows
        if len(clipped):
            prof_src = clipped
    profile = volume_profile(prof_src, bins=bins, value_area=value_area)
    sessions = session_profiles(prof_src, freq=session_freq, bins=bins, value_area=value_area) if show_sessions else []
    naked = naked_pocs(prof_src, bins=bins, value_area=value_area, freq=session_freq) if show_naked else []

    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.62, 0.19, 0.19],
                        vertical_spacing=0.03, subplot_titles=("", "RSI (14)", "MACD (12, 26, 9)"))
    fig.add_trace(go.Candlestick(
        x=view.index, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"],
        name="Nifty", showlegend=False,
        increasing=dict(line=dict(color=UP, width=1), fillcolor=UP),
        decreasing=dict(line=dict(color=DOWN, width=1), fillcolor=DOWN),
    ), row=1, col=1)
    if show_dma:
        fig.add_trace(go.Scatter(x=view.index, y=view["dma20"], name="20 DMA",
                                 line=dict(width=1.4, color="#f59e0b")), row=1, col=1)
        fig.add_trace(go.Scatter(x=view.index, y=view["dma50"], name="50 DMA",
                                 line=dict(width=1.4, color="#38bdf8")), row=1, col=1)
    if show_supertrend and "st_level" in view:
        up = view["st_level"].where(view["st_trend"] > 0)
        dn = view["st_level"].where(view["st_trend"] < 0)
        fig.add_trace(go.Scatter(x=view.index, y=up, name="Supertrend up",
                                 line=dict(width=1.4, color=UP)), row=1, col=1)
        fig.add_trace(go.Scatter(x=view.index, y=dn, name="Supertrend down",
                                 line=dict(width=1.4, color=DOWN)), row=1, col=1)
    if show_developing and len(prof_src):
        dev = developing_value(prof_src, bins=bins, value_area=value_area, freq=session_freq)
        if _is_midnight(view.index) and len(dev):
            day = dev.groupby(pd.to_datetime(dev.index).normalize()).last()
            mapped = []
            for ts in pd.to_datetime(view.index):
                key = ts.normalize()
                mapped.append(day.loc[key] if key in day.index else (np.nan, np.nan, np.nan))
            dev_plot = pd.DataFrame(mapped, index=view.index, columns=["poc", "vah", "val"])
        else:
            dev_plot = dev
        if len(dev_plot):
            fig.add_trace(go.Scatter(x=dev_plot.index, y=dev_plot["poc"], name="Developing POC",
                                     line=dict(width=1.2, color="#fbbf24", dash="solid")), row=1, col=1)
            fig.add_trace(go.Scatter(x=dev_plot.index, y=dev_plot["vah"], name="Developing VAH",
                                     line=dict(width=1, color="#a78bfa", dash="dot")), row=1, col=1)
            fig.add_trace(go.Scatter(x=dev_plot.index, y=dev_plot["val"], name="Developing VAL",
                                     line=dict(width=1, color="#a78bfa", dash="dot")), row=1, col=1)
    x_left, x_right = view.index[0], view.index[-1]
    profile_shapes = []
    if show_fixed:
        profile_shapes += _rect_shapes(fixed_profile_rects(profile, x_left, x_right, width_frac), BUY_FIXED, SELL_FIXED)
    if profile_shapes:
        fig.update_layout(shapes=profile_shapes)
    if show_sessions:
        for trace in session_profile_traces(sessions):
            fig.add_trace(trace, row=1, col=1)
    if np.isfinite(profile.poc):
        fig.add_hline(y=profile.poc, line=dict(color="#fbbf24", width=1.2), row=1, col=1,
                      annotation_text="POC", annotation_position="right")
        fig.add_hline(y=profile.vah, line=dict(color="#a78bfa", width=1, dash="dash"), row=1, col=1,
                      annotation_text="VAH", annotation_position="right")
        fig.add_hline(y=profile.val, line=dict(color="#a78bfa", width=1, dash="dash"), row=1, col=1,
                      annotation_text="VAL", annotation_position="right")
    if show_nodes:
        for y, name in [(y, "HVN") for y in profile.hvn] + [(y, "LVN") for y in profile.lvn]:
            fig.add_hline(y=y, line=dict(color="#f472b6" if name == "HVN" else "#94a3b8", width=1, dash="dot"),
                          row=1, col=1, annotation_text=name, annotation_position="left")
    if show_naked:
        price = float(view["Close"].iloc[-1])
        near = sorted(naked, key=lambda y: abs(y - price))[:6]
        for y in near:
            fig.add_hline(y=y, line=dict(color="#fb923c", width=1, dash="dash"), row=1, col=1,
                          annotation_text="nPOC", annotation_position="right")
    if show_sr:
        swings = swing_levels(view, wing=2)
        sup, res = round_levels(float(view["Close"].iloc[-1]))
        for y in (swings["support"] + sup)[-3:]:
            fig.add_hline(y=y, line=dict(color="rgba(148,163,184,0.45)", width=1, dash="dot"), row=1, col=1)
        for y in (swings["resistance"] + res)[:3]:
            fig.add_hline(y=y, line=dict(color="rgba(148,163,184,0.45)", width=1, dash="dot"), row=1, col=1)
    if oi_levels:
        _draw_oi_levels(fig, oi_levels)

    fig.add_trace(go.Scatter(x=view.index, y=view["rsi"], name="RSI",
                             line=dict(width=1.3, color="#c4b5fd"), showlegend=False), row=2, col=1)
    fig.add_hline(y=70, line=dict(color="rgba(148,163,184,0.4)", dash="dot", width=1), row=2, col=1)
    fig.add_hline(y=30, line=dict(color="rgba(148,163,184,0.4)", dash="dot", width=1), row=2, col=1)
    hist_colors = [UP if v >= 0 else DOWN for v in view["hist"].fillna(0)]
    fig.add_trace(go.Bar(x=view.index, y=view["hist"], marker_color=hist_colors, showlegend=False, name="Histogram"),
                  row=3, col=1)
    fig.add_trace(go.Scatter(x=view.index, y=view["macd"], name="MACD", line=dict(width=1.2, color="#38bdf8")), row=3, col=1)
    fig.add_trace(go.Scatter(x=view.index, y=view["signal"], name="Signal", line=dict(width=1.2, color="#f59e0b")), row=3, col=1)
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Up volume",
                             marker=dict(symbol="square", size=10, color=UP)), row=1, col=1)
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name="Down volume",
                             marker=dict(symbol="square", size=10, color=DOWN)), row=1, col=1)

    fig.update_layout(
        height=820, xaxis_rangeslider_visible=False, margin=dict(l=10, r=56, t=48, b=10),
        title=dict(text=f"<b>{title}</b>", x=0, font=dict(size=18, color="#f8fafc")),
        legend=dict(orientation="h", y=1.02, x=1, xanchor="right", font=dict(size=11)),
        barmode="overlay",
    )
    fig.update_yaxes(title_text="RSI", range=[0, 100], row=2, col=1)
    # Keep the candles readable. Level lines that sit far from the month's prices stay drawn
    # but do not stretch the axis down to them.
    y_lo = float(view["Low"].min())
    y_hi = float(view["High"].max())
    for col in ("dma20", "dma50", "st_level"):
        if col not in view or not len(view):
            continue
        val = view[col].iloc[-1]
        if pd.notna(val):
            y_lo = min(y_lo, float(val))
            y_hi = max(y_hi, float(val))
    pad_y = (y_hi - y_lo) * 0.06 or 1
    fig.update_yaxes(range=[y_lo - pad_y, y_hi + pad_y], row=1, col=1)
    if _is_midnight(view.index):
        fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    elif isinstance(view.index, pd.DatetimeIndex):
        fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"]), dict(bounds=[15.5, 9.25], pattern="hour")])
    try:
        pad = (x_right - x_left) * 0.01
        fig.update_xaxes(range=[x_left, x_right + pad], row=1, col=1)
    except TypeError:
        pass
    return fig


def refresh_saved(fetch=None, timeout=None) -> bool:
    """Download a fresh Nifty bundle and store it. A failed download leaves the previous copy in place.

    During the test run the default (network) fetch is skipped so the daily-bot tests stay offline.
    Callers that pass `fetch` still exercise the save path.
    """
    if fetch is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    if fetch is None:
        from . import nifty_feed
        fetch = nifty_feed.fetch_bundle
        timeout = 90 if timeout is None else timeout
    try:
        if timeout:
            box: dict = {}

            def _run():
                try:
                    box["b"] = fetch()
                except Exception as exc:  # noqa: BLE001
                    box["e"] = exc

            thread = threading.Thread(target=_run, daemon=True)
            thread.start()
            thread.join(timeout)
            if "b" not in box:
                return False
            bundle = box["b"]
        else:
            bundle = fetch()
    except Exception:
        return False
    daily = bundle.get("daily") if isinstance(bundle, dict) else None
    if not isinstance(daily, pd.DataFrame) or daily.empty:
        return False
    try:
        from . import data
        data.save_cache(CACHE_NAME, bundle)
    except Exception:
        return False
    return True
