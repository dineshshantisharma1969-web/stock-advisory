"""15-minute Nifty structure: actual and peripheral breakouts.

A swing is a fractal, two bars on each side unless the caller asks for three.
A breakout is a later candle whose close is strictly beyond that swing. A wick
through the level does not count, and a close that only touches the level does
not count either. The latest qualifying breakout is the actual one. The one
before it is peripheral.

This draws a picture. It does not place a trade.
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from . import nifty_chart as nchart

WING = 2
SESSIONS = 5
REFRESH_SECONDS = 60

# Maroon premium and green discount, thin enough to sit behind the candles.
PREMIUM_FILL = "rgba(128,0,0,0.16)"
PREMIUM_EDGE = "#800000"
DISCOUNT_FILL = "rgba(34,197,94,0.14)"
DISCOUNT_EDGE = "#22c55e"

FOOTER = (
    "Not investment advice; past performance doesn't guarantee results; "
    "F&O carries high risk; prices are delayed."
)
CAPTION = "Breakout marking is a rule-based reading of Gianluca's method."


def _prepare(bars: pd.DataFrame | None) -> pd.DataFrame | None:
    if bars is None or len(bars) == 0:
        return None
    work = bars.copy()
    work.index = nchart._naive_ist(work.index)
    for col in ("Open", "High", "Low", "Close"):
        if col not in work.columns:
            return None
        work[col] = pd.to_numeric(work[col], errors="coerce")
    if "Volume" not in work.columns:
        work["Volume"] = 0.0
    else:
        work["Volume"] = pd.to_numeric(work["Volume"], errors="coerce").fillna(0.0)
    work = work.dropna(subset=["Open", "High", "Low", "Close"])
    if work.empty:
        return None
    return work.sort_index()


def _px(value) -> str:
    return f"{float(value):,.2f}"


def _when(value) -> str:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(nchart.IST).tz_localize(None)
    return f"{ts.day} {ts:%b %H:%M} IST"


def fractal_swings(bars: pd.DataFrame, wing: int = WING) -> dict:
    """Swing highs and lows. A high needs `wing` strictly lower highs on each side."""
    work = _prepare(bars)
    empty = {"highs": [], "lows": []}
    if work is None:
        return empty
    wing = int(wing)
    if wing < 1 or len(work) < wing * 2 + 1:
        return empty
    highs = work["High"].to_numpy(dtype=float)
    lows = work["Low"].to_numpy(dtype=float)
    found_highs, found_lows = [], []
    for i in range(wing, len(work) - wing):
        left_h, right_h = highs[i - wing:i], highs[i + 1:i + wing + 1]
        left_l, right_l = lows[i - wing:i], lows[i + 1:i + wing + 1]
        hi, lo = highs[i], lows[i]
        when = pd.Timestamp(work.index[i])
        if np.isfinite(hi) and np.isfinite(left_h).all() and np.isfinite(right_h).all():
            if hi > left_h.max() and hi > right_h.max():
                found_highs.append({"kind": "high", "index": i, "price": float(hi), "time": when})
        if np.isfinite(lo) and np.isfinite(left_l).all() and np.isfinite(right_l).all():
            if lo < left_l.min() and lo < right_l.min():
                found_lows.append({"kind": "low", "index": i, "price": float(lo), "time": when})
    return {"highs": found_highs, "lows": found_lows}


def _event(direction: str, level: dict, work: pd.DataFrame, i: int, close: float) -> dict:
    return {
        "direction": direction,
        "level": float(level["price"]),
        "level_time": pd.Timestamp(level["time"]),
        "level_index": int(level["index"]),
        "time": pd.Timestamp(work.index[i]),
        "index": int(i),
        "close": float(close),
    }


def body_breakouts(bars: pd.DataFrame, wing: int = WING) -> list[dict]:
    """Breakouts in time order. The close must be strictly beyond the swing.

    When one candle clears several swings, the line is the latest of those swings.
    A level is used once.
    """
    work = _prepare(bars)
    if work is None:
        return []
    swings = fractal_swings(work, wing=wing)
    confirm: dict[int, list] = {}
    for pivot in swings["highs"] + swings["lows"]:
        confirm.setdefault(int(pivot["index"]) + int(wing), []).append(pivot)
    active_highs: list[dict] = []
    active_lows: list[dict] = []
    events = []
    closes = work["Close"].to_numpy(dtype=float)
    for i in range(len(work)):
        for pivot in confirm.get(i, []):
            if pivot["kind"] == "high":
                active_highs.append(pivot)
            else:
                active_lows.append(pivot)
        close = float(closes[i])
        if not np.isfinite(close):
            continue
        broken_highs = [item for item in active_highs if item["index"] < i and close > item["price"]]
        if broken_highs:
            level = max(broken_highs, key=lambda item: item["index"])
            events.append(_event("up", level, work, i, close))
            active_highs = [item for item in active_highs if not (close > item["price"])]
        broken_lows = [item for item in active_lows if item["index"] < i and close < item["price"]]
        if broken_lows:
            level = max(broken_lows, key=lambda item: item["index"])
            events.append(_event("down", level, work, i, close))
            active_lows = [item for item in active_lows if not (close < item["price"])]
    return events


def _agreement(actual, peripheral) -> str | None:
    if not actual or not peripheral:
        return None
    if actual["direction"] == peripheral["direction"] == "up":
        return "Confirmed up"
    if actual["direction"] == peripheral["direction"] == "down":
        return "Confirmed down"
    return "Not confirmed - opposite directions"


def read(bars: pd.DataFrame, wing: int = WING) -> dict:
    """Actual, peripheral, and the next body-close triggers."""
    work = _prepare(bars)
    events = body_breakouts(work, wing=wing) if work is not None else []
    swings = fractal_swings(work, wing=wing) if work is not None else {"highs": [], "lows": []}
    actual = events[-1] if events else None
    peripheral = events[-2] if len(events) >= 2 else None
    upside = swings["highs"][-1]["price"] if swings["highs"] else None
    downside = swings["lows"][-1]["price"] if swings["lows"] else None
    return {
        "breakouts": events,
        "actual": actual,
        "peripheral": peripheral,
        "agreement": _agreement(actual, peripheral),
        "upside_trigger": upside,
        "downside_trigger": downside,
        "upside_text": "" if upside is None else f"Next upside trigger: body close above {_px(upside)}",
        "downside_text": "" if downside is None else f"Next downside trigger: body close below {_px(downside)}",
        "swings": swings,
    }


def breakout_label(role: str, event: dict) -> str:
    return f"{role} · {event['direction']} · {_px(event['level'])} · {_when(event['time'])}"


def last_sessions(bars: pd.DataFrame, n: int = SESSIONS) -> pd.DataFrame:
    """The newest `n` trading sessions in `bars`. Weekends and NSE holidays drop out."""
    work = _prepare(bars)
    columns = ["Open", "High", "Low", "Close", "Volume"]
    if work is None:
        return pd.DataFrame(columns=columns)
    days = []
    seen = set()
    for ts in work.index:
        day = pd.Timestamp(ts).date()
        if day in seen:
            continue
        seen.add(day)
        if nchart.is_trading_day(day):
            days.append(day)
    keep = set(days[-int(n):])
    mask = [pd.Timestamp(ts).date() in keep for ts in work.index]
    return work.loc[mask]


def refresh_every(now):
    """60 seconds from 9:15 to 15:30 IST. After the close the picture stays put."""
    if nchart.market_open(now):
        return timedelta(seconds=REFRESH_SECONDS)
    return None


def _band(x0, x1, y0, y1, fill, edge) -> dict:
    return dict(
        type="rect", xref="x", yref="y", x0=x0, x1=x1, y0=y0, y1=y1,
        fillcolor=fill, line=dict(color=edge, width=1), layer="below",
    )


def figure(bars: pd.DataFrame, reading: dict | None, zones: dict | None = None) -> go.Figure:
    """Candles, the two breakout lines, and the previous session's premium and discount."""
    work = _prepare(bars)
    title = "NIFTY 50 · 15-minute · last 5 sessions"
    fig = go.Figure()
    reading = reading or {}
    if work is None or len(work) == 0:
        fig.update_layout(title=title, height=720, paper_bgcolor="#0b1220", plot_bgcolor="#0b1220",
                          font=dict(color="#e6edf7"))
        fig.add_annotation(text=FOOTER, xref="paper", yref="paper", x=0, y=-0.08,
                           showarrow=False, xanchor="left", font=dict(size=11, color="#94a3b8"))
        return fig

    fig.add_trace(go.Candlestick(
        x=work.index, open=work["Open"], high=work["High"], low=work["Low"], close=work["Close"],
        name="Nifty", showlegend=False,
        increasing_line_color=nchart.UP, decreasing_line_color=nchart.DOWN,
        increasing_fillcolor=nchart.UP, decreasing_fillcolor=nchart.DOWN,
    ))
    x0, x1 = work.index[0], work.index[-1]
    if x1 == x0:
        x1 = x0 + pd.Timedelta(minutes=15)
    shapes = []
    if zones and zones.get("premium_low") is not None and zones.get("premium_high") is not None:
        shapes.append(_band(
            x0, x1, float(zones["premium_low"]), float(zones["premium_high"]),
            PREMIUM_FILL, PREMIUM_EDGE,
        ))
    if zones and zones.get("discount_low") is not None and zones.get("discount_high") is not None:
        shapes.append(_band(
            x0, x1, float(zones["discount_low"]), float(zones["discount_high"]),
            DISCOUNT_FILL, DISCOUNT_EDGE,
        ))
    fig.update_layout(shapes=shapes)

    def _clear_of_last_session(level: float) -> float:
        """Lift the label off the latest candles when the level runs through them."""
        day = pd.Timestamp(work.index[-1]).normalize()
        sess = work.loc[pd.DatetimeIndex(work.index).normalize() == day]
        if sess.empty:
            return level
        high = float(sess["High"].max())
        low = float(sess["Low"].min())
        if not (low <= level <= high):
            return level
        span = max(float(work["High"].max()) - float(work["Low"].min()), 1.0)
        return high + span * 0.045

    def _mark(event, role, color, dash, width, x, xanchor, yanchor, label_y):
        if not event:
            return
        fig.add_hline(y=float(event["level"]), line=dict(color=color, width=width, dash=dash))
        fig.add_annotation(
            x=x, y=label_y, text=breakout_label(role, event),
            showarrow=False, xanchor=xanchor, yanchor=yanchor,
            font=dict(color=color, size=12),
            bgcolor="rgba(15,23,42,0.88)", borderpad=3,
        )

    peripheral = reading.get("peripheral")
    if peripheral:
        # Hang the label under the line so it does not sit on the band name or the wick.
        _mark(peripheral, "PERIPHERAL breakout", "#fbbf24", "dash", 1.6,
              x0, "left", "top", float(peripheral["level"]))
    actual = reading.get("actual")
    actual_label_y = None
    if actual:
        color = nchart.UP if actual.get("direction") == "up" else nchart.DOWN
        actual_label_y = _clear_of_last_session(float(actual["level"]))
        _mark(actual, "ACTUAL breakout", color, "solid", 2.2, x1, "right", "bottom", actual_label_y)

    levels = [float(work["Low"].min()), float(work["High"].max())]
    if zones:
        for key in ("premium_low", "premium_high", "discount_low", "discount_high"):
            if zones.get(key) is not None and np.isfinite(zones[key]):
                levels.append(float(zones[key]))
    for event in (reading.get("actual"), reading.get("peripheral")):
        if event and event.get("level") is not None:
            levels.append(float(event["level"]))
    if actual_label_y is not None:
        levels.append(float(actual_label_y))
    for key in ("upside_trigger", "downside_trigger"):
        if reading.get(key) is not None and np.isfinite(reading[key]):
            levels.append(float(reading[key]))
    pad = max((max(levels) - min(levels)) * 0.14, 8.0)
    y0, y1 = min(levels) - pad, max(levels) + pad
    fig.add_annotation(
        text=FOOTER, xref="paper", yref="paper", x=0, y=-0.16,
        showarrow=False, xanchor="left", font=dict(size=11, color="#94a3b8"),
    )
    fig.update_layout(
        title=dict(text=title, font=dict(size=16)),
        height=720, xaxis_rangeslider_visible=False,
        margin=dict(l=8, r=28, t=64, b=88),
        yaxis=dict(range=[y0, y1], side="right"),
        paper_bgcolor="#0b1220", plot_bgcolor="#0b1220",
        font=dict(color="#e6edf7"),
        uirevision="gianluca-breakouts",
    )
    fig.update_xaxes(
        tickformat="%d %b %H:%M",
        rangebreaks=[dict(bounds=["sat", "mon"]), dict(bounds=[15.5, 9.25], pattern="hour")],
        gridcolor="rgba(148,163,184,0.16)",
    )
    fig.update_yaxes(gridcolor="rgba(148,163,184,0.16)", tickformat=",.0f")
    return fig
