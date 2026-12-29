"""Live Chris Creamer premium and discount zones from confirmed 15-minute swings.

Same rules as the TradingView indicator and the reference Python:

* 15-minute bars sit on the 09:15 session grid.
* A swing is confirmed only after 3 bars on the right have closed (pivothigh/low 3, 3).
* The latest confirmed swing picks the anchors. Swings run across sessions.
* Premium is 0.62–0.886 up from the low. Discount is the same ratios down from the high.
* Triggers use completed 5-minute candles and the zone only. Order flow, OI and GEX
  are not consulted. Paper trading only. Nothing here places an order.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))
LEFT = RIGHT = 3
FIB_LO, FIB_HI = 0.62, 0.886
PREMIUM_FILL = "rgba(128,0,0,0.38)"
DISCOUNT_FILL = "rgba(0,128,0,0.32)"
PREMIUM_LINE = "#800000"
DISCOUNT_LINE = "#008000"
REF_PREMIUM_FILL = "rgba(128,0,0,0.10)"
REF_DISCOUNT_FILL = "rgba(0,128,0,0.10)"


def _naive(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def _now_naive(now: datetime | None = None) -> pd.Timestamp:
    if now is None:
        now = datetime.now(IST)
    return _naive(now)


def prepare(bars: pd.DataFrame) -> pd.DataFrame:
    """Session 5-minute bars, naive IST, 09:15 inclusive to 15:30 exclusive."""
    if bars is None or len(bars) == 0:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    work = bars.copy()
    work.index = pd.DatetimeIndex([_naive(ts) for ts in work.index])
    for col in ("Open", "High", "Low", "Close"):
        if col not in work.columns:
            return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if "Volume" not in work.columns:
        work["Volume"] = 0.0
    else:
        work["Volume"] = pd.to_numeric(work["Volume"], errors="coerce").fillna(0.0)
    work = work.dropna(subset=["Open", "High", "Low", "Close"]).sort_index()
    mins = work.index.hour * 60 + work.index.minute
    return work[(mins >= 9 * 60 + 15) & (mins < 15 * 60 + 30)]


def drop_forming_bar(five: pd.DataFrame, now: datetime | None = None) -> pd.DataFrame:
    """Keep only 5-minute bars that have closed (bar start + 5 min <= now)."""
    work = prepare(five)
    if work.empty:
        return work
    cutoff = _now_naive(now)
    return work[work.index + pd.Timedelta(minutes=5) <= cutoff]


def to_15m(five: pd.DataFrame) -> pd.DataFrame:
    work = prepare(five)
    if work.empty:
        return work
    bars = work.resample("15min", origin="start_day", offset="9h15min", label="left", closed="left").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    ).dropna()
    if len(bars) and len(work):
        last5_close = work.index[-1] + pd.Timedelta(minutes=5)
        bars = bars[bars.index + pd.Timedelta(minutes=15) <= last5_close]
    return bars


def confirmed_pivots(b15: pd.DataFrame, left: int = LEFT, right: int = RIGHT) -> list[dict]:
    """Confirmed 15m pivots, stamped with the time each became known."""
    if b15 is None or len(b15) < left + right + 1:
        return []
    high = b15["High"].to_numpy(float)
    low = b15["Low"].to_numpy(float)
    out = []
    for i in range(left, len(b15) - right):
        known = b15.index[i + right] + pd.Timedelta(minutes=15)
        left_h, right_h = high[i - left:i], high[i + 1:i + right + 1]
        left_l, right_l = low[i - left:i], low[i + 1:i + right + 1]
        if high[i] > left_h.max() and high[i] > right_h.max():
            out.append({"kind": "H", "price": float(high[i]), "bar": b15.index[i], "known": known})
        if low[i] < left_l.min() and low[i] < right_l.min():
            out.append({"kind": "L", "price": float(low[i]), "bar": b15.index[i], "known": known})
    out.sort(key=lambda p: (p["known"], p["bar"]))
    return out


def anchors(pivots: list[dict]) -> dict | None:
    highs = [p for p in pivots if p["kind"] == "H"]
    lows = [p for p in pivots if p["kind"] == "L"]
    if not highs or not lows:
        return None
    last_h = max(highs, key=lambda p: p["bar"])
    last_l = max(lows, key=lambda p: p["bar"])
    if last_h["bar"] == last_l["bar"]:
        return {"leg": "outside", "high": last_h, "low": last_l}
    if last_h["bar"] > last_l["bar"]:
        anchor_l = last_l
        anchor_h = max([p for p in highs if p["bar"] > last_l["bar"]], key=lambda p: p["price"])
        return {"leg": "up", "high": anchor_h, "low": anchor_l}
    anchor_h = last_h
    anchor_l = min([p for p in lows if p["bar"] > last_h["bar"]], key=lambda p: p["price"])
    return {"leg": "down", "high": anchor_h, "low": anchor_l}


def fib_bands(high: float, low: float, f1: float = FIB_LO, f2: float = FIB_HI) -> dict:
    span = float(high) - float(low)
    return {
        "premium": [round(float(low) + f1 * span, 2), round(float(low) + f2 * span, 2)],
        "discount": [round(float(high) - f2 * span, 2), round(float(high) - f1 * span, 2)],
    }


def zone_edges(high: float, low: float) -> dict:
    bands = fib_bands(high, low)
    return {
        "premium_low": bands["premium"][0],
        "premium_high": bands["premium"][1],
        "discount_low": bands["discount"][0],
        "discount_high": bands["discount"][1],
    }


def zones_from_pivots(pivots: list[dict], *, kind: str = "live") -> dict | None:
    picked = anchors(pivots)
    if picked is None:
        return None
    hp, lp = picked["high"]["price"], picked["low"]["price"]
    if hp <= lp:
        return None
    fmt = lambda t: pd.Timestamp(t).strftime("%Y-%m-%d %H:%M")
    bands = fib_bands(hp, lp)
    edges = zone_edges(hp, lp)
    caption = (
        "Live zones from the latest confirmed 15-minute swing"
        if kind == "live"
        else "Previous session zones, frozen at the prior close"
    )
    return {
        "kind": kind,
        "leg": picked["leg"],
        "swing_high": round(hp, 2),
        "swing_high_time": fmt(picked["high"]["bar"]),
        "swing_low": round(lp, 2),
        "swing_low_time": fmt(picked["low"]["bar"]),
        "high": {"price": round(hp, 2), "time": pd.Timestamp(picked["high"]["bar"])},
        "low": {"price": round(lp, 2), "time": pd.Timestamp(picked["low"]["bar"])},
        "caption": caption,
        **bands,
        **edges,
    }


def zones_as_of(five: pd.DataFrame, left: int = LEFT, right: int = RIGHT) -> dict | None:
    """Zones using only the completed 5-minute bars in `five`."""
    work = prepare(five)
    if work.empty:
        return None
    return zones_from_pivots(confirmed_pivots(to_15m(work), left, right), kind="live")


def previous_session_zones(five: pd.DataFrame, left: int = LEFT, right: int = RIGHT) -> dict | None:
    """Zones from sessions before the latest day on the chart. Frozen for comparison."""
    work = prepare(five)
    if work.empty:
        return None
    today = pd.Timestamp(work.index[-1]).date()
    prior = work[pd.DatetimeIndex(work.index).date < today]
    if prior.empty:
        return None
    zones = zones_from_pivots(confirmed_pivots(to_15m(prior), left, right), kind="previous")
    return zones


class TriggerState:
    """Creamer triggers on completed 5-minute candles. Zone and candles only."""

    def __init__(self):
        self.rows: list[dict] = []
        self.below = False
        self.reclaim_idx: int | None = None
        self.last_dbot: float | None = None
        self.fired: set = set()

    @staticmethod
    def _run(rows, i, ok):
        n, k = 0, i
        while k >= 1 and ok(k):
            n += 1
            k -= 1
        return n

    def step(self, t, o, c, zones: dict | None) -> list[dict]:
        self.rows.append({"t": t, "o": float(o), "c": float(c)})
        i = len(self.rows) - 1
        rows = self.rows
        close = float(c)
        if zones is None or i < 1:
            return []
        p_lo, p_hi = zones["premium"]
        d_lo, d_hi = zones["discount"]
        if self.last_dbot is None or abs(d_lo - self.last_dbot) > 1e-9:
            self.below, self.reclaim_idx, self.last_dbot = False, None, d_lo
        day = pd.Timestamp(t).strftime("%Y-%m-%d")
        zkey = (tuple(zones["premium"]), tuple(zones["discount"]))

        red_dn = lambda k: rows[k]["c"] < rows[k]["o"] and rows[k]["c"] < rows[k - 1]["c"]
        grn_up = lambda k: rows[k]["c"] > rows[k]["o"] and rows[k]["c"] > rows[k - 1]["c"]
        in_d = lambda k: d_lo <= rows[k]["c"] <= d_hi
        n_red = self._run(rows, i, red_dn)
        n_grn = self._run(rows, i, grn_up)

        out = []
        base = {
            "bar": pd.Timestamp(t).strftime("%Y-%m-%d %H:%M"),
            "time": pd.Timestamp(t),
            "close_time": (pd.Timestamp(t) + pd.Timedelta(minutes=5)).strftime("%H:%M"),
            "close": round(close, 2),
            "entry": round(close, 2),
            "premium": zones["premium"],
            "discount": zones["discount"],
        }

        if n_red >= 2 and p_lo <= close <= p_hi and (day, "sell", zkey) not in self.fired:
            self.fired.add((day, "sell", zkey))
            out.append({
                **base, "type": "PREMIUM_SELL", "candles": n_red, "side": "short",
                "paper": "Paper: buy put. Nothing is sent.",
                "reason": f"{n_red} red 5-minute candles closed lower inside premium",
            })
        if n_grn >= 2 and in_d(i) and (day, "buy", zkey) not in self.fired:
            self.fired.add((day, "buy", zkey))
            out.append({
                **base, "type": "DISCOUNT_BUY", "candles": n_grn, "side": "long",
                "paper": "Paper: buy call. Nothing is sent.",
                "reason": f"{n_grn} green 5-minute candles closed higher inside discount",
            })

        prev_c = rows[i - 1]["c"]
        if close < d_lo:
            self.below, self.reclaim_idx = True, None
        elif self.below and prev_c < d_lo <= close:
            self.below, self.reclaim_idx = False, i
        if self.reclaim_idx is not None and i == self.reclaim_idx + 2:
            if (grn_up(i) and grn_up(i - 1) and in_d(i) and in_d(i - 1)
                    and (day, "buy", zkey) not in self.fired):
                self.fired.add((day, "buy", zkey))
                out.append({
                    **base, "type": "DISCOUNT_RECLAIM", "side": "long",
                    "paper": "Paper: buy call. Nothing is sent.",
                    "reason": "Discount bottom reclaimed, then 2 green 5-minute candles inside the zone",
                    "reclaim_bar": pd.Timestamp(rows[self.reclaim_idx]["t"]).strftime("%H:%M"),
                })
            self.reclaim_idx = None
        return out


def zones_by_bar(five: pd.DataFrame) -> dict:
    """Zones known at each completed bar's close. A later bar does not rewrite an earlier zone."""
    work = prepare(five)
    out = {}
    for t in work.index:
        out[t] = zones_as_of(work.loc[:t])
    return out


def session_triggers(five: pd.DataFrame, now: datetime | None = None) -> list[dict]:
    """Today's Creamer signals on completed 5-minute candles. No lookahead."""
    work = drop_forming_bar(five, now=now) if now is not None else prepare(five)
    if work.empty:
        return []
    day = pd.Timestamp(work.index[-1]).date()
    known = zones_by_bar(work)
    state = TriggerState()
    hits = []
    for t, row in work.iterrows():
        stepped = state.step(t, row["Open"], row["Close"], known.get(t))
        if pd.Timestamp(t).date() == day:
            hits.extend(stepped)
    return hits


def latest_signal(five: pd.DataFrame, now: datetime | None = None) -> dict | None:
    hits = session_triggers(five, now=now)
    return hits[-1] if hits else None


def paper_signal(five: pd.DataFrame, gex_net: float | None = None, order_flow_ok: bool | None = None,
                 now: datetime | None = None) -> dict:
    """Paper reading of the latest Creamer signal. GEX and order flow never block it."""
    del gex_net, order_flow_ok
    setup = latest_signal(five, now=now)
    if setup is None:
        return {
            "take": False,
            "setup": None,
            "line": "No Creamer buy or sell on the completed 5-minute candles. Paper trading only.",
        }
    side = "put" if setup["side"] == "short" else "call"
    return {
        "take": True,
        "setup": setup,
        "line": (
            f"{setup['type']}: {setup['reason']}. Close {setup['close']:,.2f}. "
            f"Paper: buy {side}. Nothing is sent."
        ),
    }


def signal_lines() -> tuple[str, ...]:
    return (
        "PREMIUM_SELL: 2–3 red 5-minute candles in a row, each closing lower, closing inside premium. Paper: buy put.",
        "DISCOUNT_BUY: 2–3 green 5-minute candles in a row, each closing higher, closing inside discount. Paper: buy call.",
        "DISCOUNT_RECLAIM: a close below the discount bottom, a close back above it, then 2 green candles inside discount. Paper: buy call.",
        "Each side fires once per zone per day. Order flow and open interest are information only.",
    )
