"""5-minute Nifty picture: a fixed-range volume profile and the Fibonacci pocket.

A swing high is a high with two hours of lower highs on each side. A swing low
is the mirror. The latest of each is the anchor. The caller can pass different
anchors. The profile uses whatever volume is already on the bars (the page maps
a proxy, because the index prints none).

This draws a picture. It does not place an order.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from . import creamer_read as cr
from . import nifty_chart as nchart

# 24 five-minute bars is two hours. A swing has to stand for that long on each side.
SWING_WING = 24
VALUE_AREA = 0.70
PROFILE_BINS = 40
PROFILE_WIDTH = 0.30


def _naive_ts(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def _prepare(bars: pd.DataFrame) -> pd.DataFrame | None:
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
    return _naive_ts(value).strftime("%d %b %H:%M")


def _fractal_indexes(values: np.ndarray, wing: int, kind: str) -> list[int]:
    found = []
    n = len(values)
    if wing < 1 or n < wing * 2 + 1:
        return found
    for i in range(wing, n - wing):
        price = values[i]
        left = values[i - wing:i]
        right = values[i + 1:i + wing + 1]
        if not (np.isfinite(price) and np.isfinite(left).all() and np.isfinite(right).all()):
            continue
        if kind == "high" and price > left.max() and price > right.max():
            found.append(i)
        elif kind == "low" and price < left.min() and price < right.min():
            found.append(i)
    return found


def _point(work: pd.DataFrame, i: int, column: str) -> dict:
    return {"price": round(float(work[column].iloc[i]), 2), "time": pd.Timestamp(work.index[i])}


def _last_extreme(work: pd.DataFrame, column: str, higher: bool) -> dict:
    values = work[column].to_numpy(dtype=float)
    target = np.nanmax(values) if higher else np.nanmin(values)
    hits = np.where(values == target)[0]
    return _point(work, int(hits[-1]), column)


def _fill_leg(work: pd.DataFrame, high, low):
    """When a two-hour swing is not confirmed yet, use the extreme of the leg."""
    if high is None:
        if low is not None:
            before = work.loc[:_naive_ts(low["time"])]
            high = _last_extreme(before if len(before) else work, "High", True)
        else:
            high = _last_extreme(work, "High", True)
    if low is None and high is not None:
        after = work.loc[_naive_ts(high["time"]):]
        low = _last_extreme(after if len(after) else work, "Low", False)
    return high, low


def swing_points(bars: pd.DataFrame, wing: int = SWING_WING) -> dict:
    """Latest confirmed swing high and swing low. `confirmed` is false on a short frame."""
    work = _prepare(bars)
    if work is None:
        return {"high": None, "low": None, "confirmed": False}
    high_at = _fractal_indexes(work["High"].to_numpy(dtype=float), wing, "high")
    low_at = _fractal_indexes(work["Low"].to_numpy(dtype=float), wing, "low")
    high = _point(work, high_at[-1], "High") if high_at else None
    low = _point(work, low_at[-1], "Low") if low_at else None
    confirmed = high is not None and low is not None
    if not confirmed:
        high, low = _fill_leg(work, high, low)
    return {"high": high, "low": low, "confirmed": confirmed}


def _apply_override(point, override: dict, side: str):
    price = override.get(f"{side}_price")
    when = override.get(f"{side}_time")
    if price is None and when is None:
        return point
    got = dict(point or {})
    if price is not None:
        got["price"] = round(float(price), 2)
    if when is not None:
        got["time"] = _naive_ts(when)
    if "price" not in got or "time" not in got:
        return None
    return got


def _zone(high: float, low: float, direction: str) -> dict:
    levels = cr.fib_levels(high, low, direction)
    edges = ((0.62, float(levels[0.62])), (0.886, float(levels[0.886])))
    prices = [price for _, price in edges]
    return {
        "name": "Premium" if direction == "down" else "Discount",
        "low": min(prices),
        "high": max(prices),
        "edges": edges,
    }


def resolve_anchors(bars: pd.DataFrame, override: dict | None = None, wing: int = SWING_WING) -> dict:
    """Detected swings, replaced by any price or time the caller supplies."""
    found = swing_points(bars, wing=wing)
    high, low = found["high"], found["low"]
    if override:
        high = _apply_override(high, override, "high")
        low = _apply_override(low, override, "low")
    direction = "down"
    if high and low and _naive_ts(high["time"]) > _naive_ts(low["time"]):
        direction = "up"
    zone = None
    if high and low and float(high["price"]) > float(low["price"]):
        zone = _zone(float(high["price"]), float(low["price"]), direction)
    return {
        "high": high, "low": low, "direction": direction, "zone": zone,
        "confirmed": bool(found["confirmed"]) and not override,
    }


def describe(anchors: dict | None) -> str:
    """One sentence a person can read under the chart."""
    if not anchors or not anchors.get("high") or not anchors.get("low") or not anchors.get("zone"):
        return "The swing is not on this chart yet."
    high, low, zone = anchors["high"], anchors["low"], anchors["zone"]
    return (
        f"Swing high {_px(high['price'])} at {_when(high['time'])}. "
        f"Swing low {_px(low['price'])} at {_when(low['time'])}. "
        f"{zone['name']} 0.62–0.886 is {_px(zone['low'])} to {_px(zone['high'])}."
    )


def default_window(bars: pd.DataFrame, anchors: dict | None) -> tuple[pd.Timestamp, pd.Timestamp]:
    """From the swing high to the latest bar. That is the fixed range until someone changes it."""
    work = _prepare(bars)
    if work is None:
        empty = pd.Timestamp("NaT")
        return empty, empty
    end = pd.Timestamp(work.index[-1])
    start = pd.Timestamp(work.index[0])
    high = (anchors or {}).get("high") or {}
    if high.get("time") is not None:
        start = _naive_ts(high["time"])
    if start < work.index[0] or start > end:
        start = pd.Timestamp(work.index[0])
    return start, end


def slice_range(bars: pd.DataFrame, start, end) -> pd.DataFrame:
    work = _prepare(bars)
    if work is None:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    start, end = _naive_ts(start), _naive_ts(end)
    if start > end:
        start, end = end, start
    return work.loc[(work.index >= start) & (work.index <= end)]


def fixed_profile(bars: pd.DataFrame, bins: int = PROFILE_BINS):
    """Volume by price for these bars. The value area is 70%."""
    if bars is None or len(bars) == 0:
        return nchart.volume_profile(
            pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"]),
            bins=bins, value_area=VALUE_AREA,
        )
    return nchart.volume_profile(bars, bins=bins, value_area=VALUE_AREA)


def _anchor_mark(fig, point, name: str, symbol: str, ay: int) -> None:
    if not point:
        return
    fig.add_trace(go.Scatter(
        x=[point["time"]], y=[point["price"]], mode="markers", name=name,
        marker=dict(symbol=symbol, size=13, color="#e9d5ff",
                    line=dict(width=1, color="#f8fafc")),
        showlegend=False, hovertemplate=f"{name} %{{y:,.2f}}<extra></extra>",
    ))
    fig.add_annotation(
        x=point["time"], y=point["price"],
        text=f"{name}  {_px(point['price'])}<br>{_when(point['time'])}",
        showarrow=True, arrowhead=2, arrowcolor="#c084fc", ax=28, ay=ay,
        font=dict(color="#e9d5ff", size=12), bgcolor="rgba(15,23,42,0.82)",
        borderpad=3,
    )


def figure(view: pd.DataFrame, anchors: dict | None, *, volume_label: str = "") -> go.Figure:
    """Candles, the fixed-range histogram, POC / VAH / VAL, and the Fibonacci anchors."""
    work = _prepare(view)
    label = volume_label.strip() or "not available"
    title = f"NIFTY 5-minute · Paper trading only<br>Volume: {label}"
    fig = go.Figure()
    if work is None or len(work) == 0:
        fig.update_layout(title=title, height=640)
        fig.add_annotation(text=nchart.CLOSING_LINE, xref="paper", yref="paper", x=0, y=-0.08,
                           showarrow=False, xanchor="left", font=dict(size=11, color="#94a3b8"))
        return fig

    fig.add_trace(go.Candlestick(
        x=work.index, open=work["Open"], high=work["High"], low=work["Low"], close=work["Close"],
        name="Nifty", showlegend=False,
        increasing_line_color=nchart.UP, decreasing_line_color=nchart.DOWN,
        increasing_fillcolor=nchart.UP, decreasing_fillcolor=nchart.DOWN,
    ))
    profile = fixed_profile(work)
    x0, x1 = work.index[0], work.index[-1]
    if x1 == x0:
        x1 = x0 + pd.Timedelta(minutes=5)
    shapes = []
    zone = (anchors or {}).get("zone")
    if zone:
        band = "rgba(239,68,68,0.16)" if zone["name"] == "Premium" else "rgba(34,197,94,0.16)"
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1, y0=zone["low"], y1=zone["high"],
            fillcolor=band, line=dict(width=0), layer="below",
        ))
    shapes.extend(nchart._rect_shapes(
        nchart.fixed_profile_rects(profile, x0, x1, PROFILE_WIDTH),
        nchart.BUY_FIXED, nchart.SELL_FIXED,
    ))
    fig.update_layout(shapes=shapes)

    def _hline(price, text, color, dash):
        if price is None or not np.isfinite(price):
            return
        fig.add_hline(y=float(price), line=dict(color=color, width=1.4, dash=dash),
                      annotation_text=text, annotation_position="right",
                      annotation_font_color=color, annotation_font_size=12)

    if np.isfinite(profile.poc):
        _hline(profile.poc, f"POC  {_px(profile.poc)}", "#fbbf24", "solid")
        _hline(profile.vah, f"VAH  {_px(profile.vah)}", "#a78bfa", "dash")
        _hline(profile.val, f"VAL  {_px(profile.val)}", "#a78bfa", "dash")
    else:
        fig.add_annotation(
            text="No volume in this range", xref="paper", yref="paper", x=0.01, y=0.98,
            showarrow=False, xanchor="left", font=dict(color="#fca5a5", size=12),
        )
    if zone:
        for ratio, price in zone["edges"]:
            fig.add_hline(y=float(price), line=dict(color="#e9d5ff", width=1, dash="dot"))
            fig.add_annotation(
                xref="paper", x=0.0, xanchor="left", y=float(price), yref="y",
                text=f"{ratio:g}  {_px(price)}", showarrow=False,
                font=dict(color="#e9d5ff", size=12), bgcolor="rgba(15,23,42,0.72)",
            )
        fig.add_annotation(
            xref="paper", x=0.99, xanchor="right", y=(zone["low"] + zone["high"]) / 2, yref="y",
            text=f"{zone['name']} 0.62–0.886", showarrow=False,
            font=dict(color="#fecaca" if zone["name"] == "Premium" else "#bbf7d0", size=12),
            bgcolor="rgba(15,23,42,0.72)",
        )
    _anchor_mark(fig, (anchors or {}).get("high"), "Swing high", "diamond", -42)
    _anchor_mark(fig, (anchors or {}).get("low"), "Swing low", "diamond", 42)

    levels = [float(work["Low"].min()), float(work["High"].max())]
    for point in ((anchors or {}).get("high"), (anchors or {}).get("low")):
        if point:
            levels.append(float(point["price"]))
    if zone:
        levels.extend([zone["low"], zone["high"]])
    for price in (profile.poc, profile.vah, profile.val):
        if price is not None and np.isfinite(price):
            levels.append(float(price))
    pad = max((max(levels) - min(levels)) * 0.12, 8.0)
    fig.add_annotation(
        text=nchart.CLOSING_LINE, xref="paper", yref="paper", x=0, y=-0.14,
        showarrow=False, xanchor="left", font=dict(size=11, color="#94a3b8"),
    )
    fig.update_layout(
        title=dict(text=title, font=dict(size=16)),
        height=720, xaxis_rangeslider_visible=False,
        margin=dict(l=8, r=148, t=78, b=78),
        yaxis=dict(range=[min(levels) - pad, max(levels) + pad]),
        uirevision="creamer-five",
    )
    fig.update_xaxes(tickformat="%d %b %H:%M")
    return fig
