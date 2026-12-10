"""Christopher Creamer's volume-profile checklist, on daily prices.

This follows the process he walks through in "How I Won the Monthly World
Trading Championship at 26" (30 August 2026):

  https://www.youtube.com/watch?v=WwC-N2irZdE

He stacks three questions, in this order:

  1. Where is value migrating? Up, down, or sideways.
  2. Is price in a place he would do business? Premium for a short, discount
     for a long, inside his Fibonacci pocket, and not through the 0.886 level.
  3. Did the order flow confirm it? Buyers (or sellers) pushed at the extreme
     and did not get follow-through.

Daily bars can answer 1 and 2. They cannot answer 3. A daily candle has one
volume number, not a footprint of who traded at each price. The checklist
therefore never says "enter". It says look for the short, look for the long,
or do nothing.

He also says the way he added size in the competition is not how a normal
account should be run, and he never adds to a loser. This page does not
change size. The desk still risks 1% of the book.

Paper reading only. Not his competition result, and not a recommendation.
"""
from __future__ import annotations

import math

import pandas as pd

from . import nifty_chart

VIDEO_URL = "https://www.youtube.com/watch?v=WwC-N2irZdE"
VIDEO_TITLE = "How I Won the Monthly World Trading Championship at 26"
# The levels he names on the video: midpoint, then 0.62, 0.705, 0.788, 0.886.
FIB_RATIOS = (0.50, 0.62, 0.705, 0.788, 0.886)
CANCEL_RATIO = 0.886
POCKET = (0.62, 0.886)
BLOCK_BARS = 5
BLOCK_COUNT = 4
LOOKBACK = 60
STEP_GAP = 0.001  # a POC has to move by more than this to count as migrating


def fib_levels(high: float, low: float, direction: str) -> dict[float, float]:
    """His retracement prices. 0.886 is the line that cancels the idea.

    On a down swing the levels are measured up from the low. On an up swing
    they are measured down from the high. A deeper number is a deeper pullback.
    """
    span = float(high) - float(low)
    if direction == "down":
        return {ratio: float(low) + ratio * span for ratio in FIB_RATIOS}
    return {ratio: float(high) - ratio * span for ratio in FIB_RATIOS}


def _finite(value) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number)


def value_migration(pocs: list[float]) -> str:
    """'down' when each newer point of control is lower, 'up' when each is higher."""
    clean = [float(p) for p in pocs if _finite(p) and float(p) > 0]
    if len(clean) < 3:
        return "unknown"
    down = all(clean[i] < clean[i - 1] * (1 - STEP_GAP) for i in range(1, len(clean)))
    up = all(clean[i] > clean[i - 1] * (1 + STEP_GAP) for i in range(1, len(clean)))
    if down:
        return "down"
    if up:
        return "up"
    return "sideways"


def _blocks(df: pd.DataFrame, bars: int = BLOCK_BARS, count: int = BLOCK_COUNT) -> list[pd.DataFrame]:
    need = bars * count
    if len(df) < need:
        return []
    out = []
    end = len(df)
    for _ in range(count):
        start = end - bars
        out.append(df.iloc[start:end])
        end = start
    return list(reversed(out))


def _pocs(df: pd.DataFrame) -> list[float]:
    found = []
    for block in _blocks(df):
        profile = nifty_chart.volume_profile(block)
        found.append(float(profile.poc) if _finite(profile.poc) else float("nan"))
    return found


def _impulse(df: pd.DataFrame, direction: str, lookback: int = LOOKBACK):
    """The swing that started the current push. None when the low and high are in the wrong order."""
    window = df.iloc[-lookback:]
    if len(window) < 15 or direction not in ("up", "down"):
        return None
    if direction == "down":
        highs = window["High"].to_numpy(dtype=float)
        start = int((highs == highs.max()).nonzero()[0][-1])
        if start >= len(window) - 3:
            return None
        lows = window["Low"].iloc[start:].to_numpy(dtype=float)
        stop = start + int((lows == lows.min()).nonzero()[0][-1])
        if stop <= start:
            return None
        high, low = float(window["High"].iloc[start]), float(window["Low"].iloc[stop])
    else:
        lows = window["Low"].to_numpy(dtype=float)
        start = int((lows == lows.min()).nonzero()[0][-1])
        if start >= len(window) - 3:
            return None
        highs = window["High"].iloc[start:].to_numpy(dtype=float)
        stop = start + int((highs == highs.max()).nonzero()[0][-1])
        if stop <= start:
            return None
        high, low = float(window["High"].iloc[stop]), float(window["Low"].iloc[start])
    if not (high > low):
        return None
    return window.iloc[start:stop + 1], high, low


def _place(price: float, vah: float, val: float) -> str:
    if not all(_finite(x) for x in (price, vah, val)):
        return "unknown"
    if price > vah:
        return "premium"
    if price < val:
        return "discount"
    return "inside value"


def _zone(price: float, levels: dict, direction: str) -> str:
    cancel = levels.get(CANCEL_RATIO)
    inner = levels.get(POCKET[0])
    if not all(_finite(x) for x in (price, cancel, inner)):
        return "unknown"
    if direction == "down":
        if price > cancel:
            return "cancelled"
        if inner <= price <= cancel:
            return "pocket"
        return "outside"
    if price < cancel:
        return "cancelled"
    if cancel <= price <= inner:
        return "pocket"
    return "outside"


def decide(migration: str, place: str, zone: str) -> dict:
    """The checklist result. Confirmation is always left to the live footprint."""
    confirm_short = (
        "On the 5-minute footprint, buyers have to push at the high of the candle and get nowhere, "
        "and then sellers have to follow through. If buyers are rewarded with higher prices, he does nothing."
    )
    confirm_long = (
        "On the 5-minute footprint, sellers have to push at the low of the candle and get nowhere, "
        "and then buyers have to follow through. If sellers are rewarded with lower prices, he does nothing."
    )
    pending = "This app cannot see that. A daily bar does not show who traded inside the candle."
    if migration == "down" and place == "premium" and zone == "pocket":
        return {"action": "look_short", "headline": "Look for a short. Do not enter yet.",
                "confirmation": confirm_short, "pending": pending}
    if migration == "up" and place == "discount" and zone == "pocket":
        return {"action": "look_long", "headline": "Look for a long. Do not enter yet.",
                "confirmation": confirm_long, "pending": pending}
    if zone == "cancelled" and migration in ("up", "down"):
        return {"action": "do_nothing", "headline": "Do nothing. Price has gone through his 0.886 level.",
                "confirmation": "He drops the idea once price goes through 0.886.", "pending": ""}
    if migration == "sideways":
        return {"action": "do_nothing", "headline": "Do nothing. Value is not migrating.",
                "confirmation": "He does not force a direction while value is overlapping.", "pending": ""}
    if migration == "unknown":
        return {"action": "do_nothing", "headline": "Do nothing. There is not enough history yet.",
                "confirmation": "", "pending": ""}
    return {"action": "do_nothing", "headline": "Do nothing. Price is not in his area.",
            "confirmation": "Value, premium or discount, and the Fibonacci pocket all have to agree.",
            "pending": ""}


def next_open(last_day) -> str:
    """The next cash session after the last daily bar, 9:15 am India time."""
    day = pd.Timestamp(last_day)
    if day.tzinfo is not None:
        day = day.tz_convert("Asia/Kolkata")
    nxt = day.normalize() + pd.Timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += pd.Timedelta(days=1)
    return f"{nxt.strftime('%A')} {nxt.day} {nxt.strftime('%B %Y')}, 9:15 am IST"


def chart_map(df: pd.DataFrame) -> dict:
    """Picture of the latest balance: value, discount underneath, fib from the low upward.

    Drawn even when the checklist says to wait. The numbers come from the prices,
    not from a fixed drawing.
    """
    blank = {"price": None, "high": None, "low": None, "val": None, "poc": None, "vah": None,
             "levels": {}, "wait": "", "last_day": None}
    if df is None or len(df) < 8:
        return blank
    work = df.copy()
    for col in ("Open", "High", "Low", "Close"):
        if col not in work.columns:
            return blank
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if "Volume" not in work.columns:
        work["Volume"] = 1.0
    else:
        work["Volume"] = pd.to_numeric(work["Volume"], errors="coerce")
    work = work.dropna(subset=["High", "Low", "Close"])
    if len(work) < 8:
        return blank
    filled = work["Volume"].where(work["Volume"] > 0)
    stand_in = float(filled.median()) if filled.notna().any() else 1.0
    work["Volume"] = filled.fillna(stand_in)
    recent = work.iloc[-20:]
    tail_n = min(5, len(recent) - 1)
    tail_lows = recent["Low"].iloc[-tail_n:].to_numpy(dtype=float)
    low_at = len(recent) - tail_n + int((tail_lows == tail_lows.min()).nonzero()[0][-1])
    prior = recent.iloc[:low_at]
    if prior.empty:
        prior = recent.iloc[:low_at + 1]
    high = float(prior["High"].max())
    low = float(recent["Low"].iloc[low_at])
    if not high > low:
        return blank
    balance = nifty_chart.volume_profile(work.iloc[-5:])
    price = float(work["Close"].iloc[-1])
    last = pd.Timestamp(work.index[-1])
    return {
        "price": price, "high": high, "low": low,
        "val": float(balance.val) if _finite(balance.val) else None,
        "poc": float(balance.poc) if _finite(balance.poc) else None,
        "vah": float(balance.vah) if _finite(balance.vah) else None,
        "levels": fib_levels(high, low, "down"),
        "wait": next_open(last),
        "last_day": last.date().isoformat(),
    }


def read(df: pd.DataFrame) -> dict:
    """One checklist for a daily OHLC frame. Never raises on a short or messy series."""
    empty = decide("unknown", "unknown", "unknown")
    empty.update({"migration": "unknown", "place": "unknown", "zone": "unknown",
                  "price": None, "poc": None, "vah": None, "val": None, "levels": {},
                  "high": None, "low": None, "pocs": []})
    if df is None or len(df) < BLOCK_BARS * BLOCK_COUNT:
        return empty
    work = df.copy()
    for col in ("Open", "High", "Low", "Close"):
        if col not in work.columns:
            return empty
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if "Volume" not in work.columns:
        work["Volume"] = 1.0
    work = work.dropna(subset=["High", "Low", "Close"])
    if len(work) < BLOCK_BARS * BLOCK_COUNT:
        return empty
    pocs = _pocs(work)
    migration = value_migration(pocs)
    direction = migration if migration in ("up", "down") else None
    price = float(work["Close"].iloc[-1])
    levels, high, low, poc, vah, val = {}, None, None, None, None, None
    place, zone = "unknown", "unknown"
    if direction:
        impulse = _impulse(work, direction)
        if impulse:
            leg, high, low = impulse
            profile = nifty_chart.volume_profile(leg)
            poc = float(profile.poc) if _finite(profile.poc) else None
            vah = float(profile.vah) if _finite(profile.vah) else None
            val = float(profile.val) if _finite(profile.val) else None
            levels = fib_levels(high, low, direction)
            place = _place(price, vah, val)
            zone = _zone(price, levels, direction)
    verdict = decide(migration, place, zone)
    verdict.update({
        "migration": migration, "place": place, "zone": zone, "price": price,
        "poc": poc, "vah": vah, "val": val, "levels": levels,
        "high": high, "low": low, "pocs": pocs,
    })
    return verdict
