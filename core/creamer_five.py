"""5-minute Nifty picture: a fixed-range volume profile and the Fibonacci pocket.

A swing high is a high with two hours of lower highs on each side. A swing low
is the mirror. The latest of each is the anchor. The caller can pass different
anchors. The profile uses whatever volume is already on the bars (the page maps
a proxy, because the index prints none).

This draws a picture. It does not place an order.
"""
from __future__ import annotations

from datetime import datetime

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


def fib_bands(high: float, low: float) -> dict:
    """Both pockets of one swing. Premium is 0.62–0.886 up from the low.

    Discount is the same ratios measured down from the high. A later session
    must not be fed in here: the caller cuts the bars at the previous close.
    """
    high, low = float(high), float(low)
    span = high - low
    return {
        "premium_low": low + 0.62 * span,
        "premium_high": low + 0.886 * span,
        "discount_high": high - 0.62 * span,
        "discount_low": high - 0.886 * span,
    }


def bars_on_the_chart(bars: pd.DataFrame):
    """Every bar loaded, including the session that is trading now."""
    work = _prepare(bars)
    if work is None or len(work) == 0:
        return None, None
    return pd.Timestamp(work.index[-1]).date(), work


def _swing_for_zones(prior: pd.DataFrame, wing: int):
    """The latest swing high on these bars, and the lowest low after it.

    A new low on the current session counts immediately.
    """
    swing = swing_points(prior, wing=wing)
    high, low = swing.get("high"), swing.get("low")
    if not high:
        return None, None
    after = prior.loc[_naive_ts(high["time"]):]
    if after.empty:
        return high, low
    values = after["Low"].to_numpy(dtype=float)
    spot = int(np.where(values == np.nanmin(values))[0][-1])
    return high, _point(after, spot, "Low")


def zones_as_of_previous_close(bars: pd.DataFrame, wing: int = SWING_WING, now: datetime | None = None) -> dict | None:
    """Premium and discount from the prices on the chart, including today.

    `now` is accepted so older callers still run. It does not swap in the
    previous day's close.
    """
    del now
    as_of, prior = bars_on_the_chart(bars)
    if as_of is None or prior is None:
        return None
    high, low = _swing_for_zones(prior, wing)
    if not high or not low or float(high["price"]) <= float(low["price"]):
        return None
    edges = fib_bands(high["price"], low["price"])
    return {
        **edges,
        "as_of": as_of,
        "caption": f"Zones from {as_of.strftime('%d %b %Y')} prices",
        "high": high,
        "low": low,
    }


def zones_from_prices(high: float, low: float, high_time=None, low_time=None) -> dict | None:
    """Both pockets from a swing the user typed."""
    high, low = float(high), float(low)
    if not high > low:
        return None
    edges = fib_bands(high, low)

    def _point_at(price, when):
        return {"price": round(float(price), 2), "time": None if when is None else _naive_ts(when)}

    return {
        **edges,
        "as_of": None,
        "caption": "Zones measured from the swing typed above.",
        "high": _point_at(high, high_time),
        "low": _point_at(low, low_time),
    }


def rotated_short(bar, zones: dict) -> bool:
    """Buyers ran into premium, sellers absorbed them, and the candle rotated down."""
    if zones is None or not cr.buyers_failed(bar):
        return False
    high = float(bar["High"])
    return high >= float(zones["premium_low"])


def rotated_long(bar, zones: dict) -> bool:
    """Sellers ran into discount, buyers absorbed them, and the candle rotated up."""
    if zones is None or not cr.sellers_failed(bar):
        return False
    low = float(bar["Low"])
    return low <= float(zones["discount_high"])


def _with_the_move(side: str, prefix: pd.DataFrame, when) -> bool:
    """True when the extreme is already behind this bar, so the rotation is going with the move."""
    when = pd.Timestamp(when)
    if side == "long":
        return pd.Timestamp(prefix["Low"].idxmin()) < when
    return pd.Timestamp(prefix["High"].idxmax()) < when


def _stopped(trade: dict, bar) -> bool:
    if trade["side"] == "long":
        return float(bar["Low"]) <= float(trade["stop"])
    return float(bar["High"]) >= float(trade["stop"])


def session_trades(bars: pd.DataFrame, wing: int = SWING_WING) -> list[dict]:
    """Rotation trades on the session, judged with the zone that existed at that bar.

    A stopped trade frees that side for the next rotation. Nothing is sent as an order.
    """
    work = _prepare(bars)
    if work is None or len(work) == 0:
        return []
    session_day = pd.Timestamp(work.index[-1]).date()
    found = []
    open_side = {"long": None, "short": None}
    for ts, bar in work.iterrows():
        for side, trade in list(open_side.items()):
            if trade is not None and not trade["stopped"] and _stopped(trade, bar):
                trade["stopped"] = True
                open_side[side] = None
        if pd.Timestamp(ts).date() != session_day:
            continue
        prefix = work.loc[:ts]
        zones = zones_as_of_previous_close(prefix, wing=wing)
        if zones is None:
            continue
        if open_side["short"] is None and rotated_short(bar, zones):
            entry = round(float(bar["Close"]), 2)
            stop = round(cr._beyond(float(bar["High"]), "short"), 2)
            trade = {
                "side": "short",
                "time": pd.Timestamp(ts),
                "entry": entry,
                "stop": stop,
                "qty": cr._size(entry, stop),
                "stopped": False,
                "with_trend": _with_the_move("short", prefix, ts),
                "reason": "Buyers absorbed in premium, clear rotation down",
            }
            found.append(trade)
            open_side["short"] = trade
        elif open_side["long"] is None and rotated_long(bar, zones):
            entry = round(float(bar["Close"]), 2)
            stop = round(cr._beyond(float(bar["Low"]), "long"), 2)
            trade = {
                "side": "long",
                "time": pd.Timestamp(ts),
                "entry": entry,
                "stop": stop,
                "qty": cr._size(entry, stop),
                "stopped": False,
                "with_trend": _with_the_move("long", prefix, ts),
                "reason": "Sellers absorbed in discount, clear rotation up",
            }
            found.append(trade)
            open_side["long"] = trade
    return found


# The morning read. The code below follows these lines.
STRATEGY = (
    "The zone on a candle is the premium and discount from the prices already printed. A later bar does not rewrite it.",
    "In premium, buyers absorbed and a rotation down is a short. In discount, sellers absorbed and a rotation up is a long.",
    "If the stop is hit, that side is free and the next rotation can be taken.",
    "Long gamma takes the fade. Short gamma takes the rotation only when the extreme is already behind the candle. A missing rotation does not mean GEX is negative.",
    "If the option chain was not read, no trade is taken. Nothing is sent to a broker.",
)

ZONE_BOOK = "fwd-creamer-zone"
ZONE_SETUP = "Two 5-minute candles inside the Chris zone"


def _inside(price: float, low: float, high: float) -> bool:
    return float(low) <= float(price) <= float(high)


def zone_candle_calls(bars: pd.DataFrame, wing: int = SWING_WING) -> list[dict]:
    """Paper calls from two same-colour 5-minute candles inside a Chris zone.

    Two green candles whose second close is inside discount are a long.
    Two red candles whose second close is inside premium are a short.
    A doji is neither colour. This does not replace the absorption trades.
    """
    work = _prepare(bars)
    if work is None or len(work) < 2:
        return []
    session_day = pd.Timestamp(work.index[-1]).date()
    session = work[pd.DatetimeIndex(work.index).date == session_day]
    if len(session) < 2:
        return []
    out = []
    rows = list(session.iterrows())
    for i in range(1, len(rows)):
        _, first = rows[i - 1]
        when, second = rows[i]
        zones = zones_as_of_previous_close(work.loc[:when], wing=wing)
        if zones is None:
            continue
        o0, c0 = float(first["Open"]), float(first["Close"])
        o1, c1 = float(second["Open"]), float(second["Close"])
        green = c0 > o0 and c1 > o1
        red = c0 < o0 and c1 < o1
        if green and _inside(c1, zones["discount_low"], zones["discount_high"]):
            side, zone = "long", "discount"
            extreme = min(float(first["Low"]), float(second["Low"]))
            reason = "Two green candles closed inside discount"
        elif red and _inside(c1, zones["premium_low"], zones["premium_high"]):
            side, zone = "short", "premium"
            extreme = max(float(first["High"]), float(second["High"]))
            reason = "Two red candles closed inside premium"
        else:
            continue
        entry = round(c1, 2)
        stop = round(cr._beyond(extreme, side), 2)
        out.append({
            "side": side,
            "time": pd.Timestamp(when),
            "entry": entry,
            "stop": stop,
            "qty": cr._size(entry, stop),
            "stopped": False,
            "with_trend": _with_the_move(side, work.loc[:when], when),
            "reason": reason,
            "zone": zone,
        })
    return out


def latest_zone_call(bars: pd.DataFrame, wing: int = SWING_WING) -> dict | None:
    """The call on the last bar, if that bar is the second candle of a pair."""
    calls = zone_candle_calls(bars, wing=wing)
    work = _prepare(bars)
    if not calls or work is None or len(work) == 0:
        return None
    last = calls[-1]
    if pd.Timestamp(last["time"]) != pd.Timestamp(work.index[-1]):
        return None
    return last


def take_zone_call(client, call: dict) -> str:
    """Append one paper trade. Returns saved, already, or no-store. No broker order."""
    if client is None or call is None:
        return "no-store"
    from . import forward
    day = pd.Timestamp(call["time"]).date().isoformat()
    existing = client.select("paper_trades", {"order": "id.asc"}) or []
    for row in existing:
        if (row.get("book") == ZONE_BOOK and str(row.get("trade_date")) == day
                and row.get("symbol") == "NIFTY" and row.get("side") == call["side"]):
            return "already"
    risk = abs(float(call["entry"]) - float(call["stop"]))
    if call["side"] == "long":
        target = round(float(call["entry"]) + risk, 2)
    else:
        target = round(float(call["entry"]) - risk, 2)
    forward._write(client, [{
        "trade_date": day,
        "book": ZONE_BOOK,
        "symbol": "NIFTY",
        "segment": "fno",
        "side": call["side"],
        "entry_type": "close",
        "entry": call["entry"],
        "stop": call["stop"],
        "target": target,
        "qty": int(call["qty"]),
        "horizon_days": 1,
        "exit_rule": "zone-two-candle",
        "setup": ZONE_SETUP,
        "grade": "forward test",
        "rationale": call["reason"],
    }], existing)
    return "saved"


def morning_call(setups: list | None, gex_net: float | None) -> dict:
    """Long gamma fades. Short gamma takes the rotation that is already going with the move.

    A stopped trade is not taken. No rotation does not assign a sign to GEX.
    A missing chain skips the trade.
    """
    rows = [row for row in (setups or []) if isinstance(row, dict) and row.get("time") is not None and not row.get("stopped")]
    if not rows:
        return {
            "take": False,
            "setup": None,
            "line": "No rotation in a zone. No trade. That does not say GEX is negative.",
        }
    latest = max(rows, key=lambda row: pd.Timestamp(row["time"]))
    side = "short" if latest.get("side") == "short" else "long"
    if gex_net is None:
        return {
            "take": False,
            "setup": latest,
            "line": "The option chain was not read, so no trade is taken.",
        }
    reason = latest.get("reason") or ""
    if float(gex_net) > 0:
        return {
            "take": True,
            "setup": latest,
            "line": f"Long gamma. Take the paper {side}. {reason}".strip(),
        }
    if float(gex_net) < 0 and latest.get("with_trend"):
        return {
            "take": True,
            "setup": latest,
            "line": f"Short gamma. Take the paper {side}. The move is already underway. {reason}".strip(),
        }
    if float(gex_net) < 0:
        return {
            "take": False,
            "setup": latest,
            "line": f"Short gamma. The {side} is a fade, and it is not taken.",
        }
    return {"take": False, "setup": latest, "line": "GEX is flat. No trade."}


def half_hour_board(bars: pd.DataFrame, gex_net: float | None, wing: int = SWING_WING) -> list[dict]:
    """The morning strategy at each half-hour from 9:15 IST, using only bars printed by then."""
    work = _prepare(bars)
    if work is None or len(work) == 0:
        return []
    day = pd.Timestamp(work.index[-1]).date()
    session = work[pd.DatetimeIndex(work.index).date == day]
    if session.empty:
        return []
    mark = pd.Timestamp(day) + pd.Timedelta(hours=9, minutes=15)
    last = pd.Timestamp(session.index[-1])
    rows = []
    while mark <= last:
        prefix = work.loc[:mark]
        if len(prefix) and pd.Timestamp(prefix.index[-1]).date() == day:
            trades = session_trades(prefix, wing=wing)
            call = latest_zone_call(prefix, wing=wing)
            decision = morning_call(list(trades) + ([call] if call else []), gex_net)
            setup = decision["setup"]
            rows.append({
                "time": mark,
                "take": decision["take"],
                "side": "" if setup is None else setup.get("side") or "",
                "entry": None if setup is None else setup.get("entry"),
                "line": decision["line"],
            })
        mark += pd.Timedelta(minutes=30)
    return rows


def zone_table(zones: dict) -> pd.DataFrame:
    order = (
        ("Premium high", "premium_high"),
        ("Premium low", "premium_low"),
        ("Discount high", "discount_high"),
        ("Discount low", "discount_low"),
    )
    return pd.DataFrame([{"Zone": name, "Price": _px(zones[key])} for name, key in order])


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


def _right_ticks(lo: float, hi: float, zones: dict | None, ref_zones: dict | None = None):
    """Axis labels. Zone edges carry their name so the price sits on the right axis."""
    if not zones and not ref_zones:
        return None, None
    named = []
    if zones:
        named.extend([
            (float(zones["premium_high"]), f"Premium high  {_px(zones['premium_high'])}"),
            (float(zones["premium_low"]), f"Premium low  {_px(zones['premium_low'])}"),
            (float(zones["discount_high"]), f"Discount high  {_px(zones['discount_high'])}"),
            (float(zones["discount_low"]), f"Discount low  {_px(zones['discount_low'])}"),
        ])
    if ref_zones:
        named.extend([
            (float(ref_zones["premium_high"]), f"Prev premium high  {_px(ref_zones['premium_high'])}"),
            (float(ref_zones["premium_low"]), f"Prev premium low  {_px(ref_zones['premium_low'])}"),
            (float(ref_zones["discount_high"]), f"Prev discount high  {_px(ref_zones['discount_high'])}"),
            (float(ref_zones["discount_low"]), f"Prev discount low  {_px(ref_zones['discount_low'])}"),
        ])
    span = max(hi - lo, 1.0)
    gap = span * 0.035
    ticks = []
    for value in np.linspace(lo, hi, 6):
        if any(abs(float(value) - price) < gap for price, _ in named):
            continue
        ticks.append((float(value), _px(value)))
    ticks.extend(named)
    ticks.sort(key=lambda item: item[0])
    return [item[0] for item in ticks], [item[1] for item in ticks]


def _trade_mark(fig, trade: dict) -> None:
    short = trade["side"] == "short"
    name = "Paper short" if short else "Paper long"
    fig.add_trace(go.Scatter(
        x=[trade["time"]], y=[trade["entry"]], mode="markers", name=name,
        marker=dict(symbol="triangle-down" if short else "triangle-up", size=14,
                    color="#ef4444" if short else "#22c55e",
                    line=dict(width=1, color="#f8fafc")),
        showlegend=False,
        hovertemplate=f"{name} %{{y:,.2f}}<extra></extra>",
    ))
    fig.add_annotation(
        x=trade["time"], y=trade["entry"],
        text=f"{name}  {trade['entry']:,.2f}<br>{_when(trade['time'])}",
        showarrow=True, arrowhead=2, arrowcolor="#ef4444" if short else "#22c55e",
        ax=36, ay=48 if short else -48,
        font=dict(color="#fecaca" if short else "#bbf7d0", size=12),
        bgcolor="rgba(15,23,42,0.85)", borderpad=3,
    )


def figure(view: pd.DataFrame, anchors: dict | None, *, volume_label: str = "",
           zones: dict | None = None, trades: list | None = None,
           ref_zones: dict | None = None) -> go.Figure:
    """Candles, the fixed-range histogram, POC / VAH / VAL, and the Fibonacci zones.

    Trade marks are accepted so older callers still run. They are not drawn.
    """
    del trades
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
    # A passed zone pair is the previous close (or a typed swing). Do not also
    # shade the live swing, or today's candles would move the bands.
    zone = None if zones else (anchors or {}).get("zone")
    if zone:
        band = "rgba(128,0,0,0.38)" if zone["name"] == "Premium" else "rgba(0,128,0,0.32)"
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1, y0=zone["low"], y1=zone["high"],
            fillcolor=band, line=dict(width=0), layer="below",
        ))
    live_kind = (zones or {}).get("kind") == "live" or (zones or {}).get("kind") == "previous"
    prem_fill = "rgba(128,0,0,0.38)" if live_kind or zones else "rgba(128,0,0,0.38)"
    disc_fill = "rgba(0,128,0,0.32)"
    if ref_zones:
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1,
            y0=ref_zones["premium_low"], y1=ref_zones["premium_high"],
            fillcolor="rgba(128,0,0,0.10)", line=dict(color="#800000", width=1, dash="dot"), layer="below",
        ))
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1,
            y0=ref_zones["discount_low"], y1=ref_zones["discount_high"],
            fillcolor="rgba(0,128,0,0.10)", line=dict(color="#008000", width=1, dash="dot"), layer="below",
        ))
    if zones:
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1,
            y0=zones["premium_low"], y1=zones["premium_high"],
            fillcolor=prem_fill, line=dict(color="#800000", width=1), layer="below",
        ))
        shapes.append(dict(
            type="rect", xref="x", yref="y", x0=x0, x1=x1,
            y0=zones["discount_low"], y1=zones["discount_high"],
            fillcolor=disc_fill, line=dict(color="#008000", width=1), layer="below",
        ))
    shapes.extend(nchart._rect_shapes(
        nchart.fixed_profile_rects(profile, x0, x1, PROFILE_WIDTH),
        nchart.BUY_FIXED, nchart.SELL_FIXED,
    ))
    fig.update_layout(shapes=shapes)

    def _hline(price, text, color, dash):
        if price is None or not np.isfinite(price):
            return
        fig.add_hline(y=float(price), line=dict(color=color, width=1.4, dash=dash))
        if zones:
            # Zone names use the right axis. These sit on the left, over the profile.
            fig.add_annotation(
                xref="paper", x=0.012, xanchor="left", y=float(price), yref="y",
                text=text, showarrow=False, font=dict(color=color, size=12),
                bgcolor="rgba(15,23,42,0.75)",
            )
        else:
            fig.add_annotation(
                xref="paper", x=1.0, xanchor="right", y=float(price), yref="y",
                text=text, showarrow=False, font=dict(color=color, size=12),
            )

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
    if zones:
        edge_lines = (
            ("premium_high", "#800000"),
            ("premium_low", "#800000"),
            ("discount_high", "#008000"),
            ("discount_low", "#008000"),
        )
        for key, color in edge_lines:
            fig.add_hline(y=float(zones[key]), line=dict(color=color, width=1.3, dash="dot"))
        if ref_zones:
            for key in ("premium_high", "premium_low", "discount_high", "discount_low"):
                fig.add_hline(y=float(ref_zones[key]), line=dict(color="#94a3b8", width=1, dash="dash"))
            fig.add_annotation(
                xref="paper", x=0.01, xanchor="left", y=float(ref_zones["premium_high"]), yref="y",
                text="Previous session zones", showarrow=False,
                font=dict(color="#cbd5e1", size=11), bgcolor="rgba(15,23,42,0.72)",
            )
    mark_high = (zones or {}).get("high") if zones else None
    mark_low = (zones or {}).get("low") if zones else None
    if not mark_high:
        mark_high = (anchors or {}).get("high")
    if not mark_low:
        mark_low = (anchors or {}).get("low")
    _anchor_mark(fig, mark_high, "Swing high", "diamond", -42)
    _anchor_mark(fig, mark_low, "Swing low", "diamond", 42)
    levels = [float(work["Low"].min()), float(work["High"].max())]
    for point in (mark_high, mark_low):
        if point and point.get("price") is not None:
            levels.append(float(point["price"]))
    if zone:
        levels.extend([zone["low"], zone["high"]])
    if zones:
        levels.extend([
            float(zones["premium_high"]), float(zones["premium_low"]),
            float(zones["discount_high"]), float(zones["discount_low"]),
        ])
    if ref_zones:
        levels.extend([
            float(ref_zones["premium_high"]), float(ref_zones["premium_low"]),
            float(ref_zones["discount_high"]), float(ref_zones["discount_low"]),
        ])
    for price in (profile.poc, profile.vah, profile.val):
        if price is not None and np.isfinite(price):
            levels.append(float(price))
    pad = max((max(levels) - min(levels)) * 0.12, 8.0)
    y0, y1 = min(levels) - pad, max(levels) + pad
    if zones and zones.get("caption"):
        fig.add_annotation(
            text=zones["caption"], xref="paper", yref="paper", x=0, y=-0.08,
            showarrow=False, xanchor="left", font=dict(size=12, color="#e2e8f0"),
        )
    fig.add_annotation(
        text=nchart.CLOSING_LINE, xref="paper", yref="paper", x=0, y=-0.16,
        showarrow=False, xanchor="left", font=dict(size=11, color="#94a3b8"),
    )
    tickvals, ticktext = _right_ticks(y0, y1, zones, ref_zones)
    yaxis = dict(range=[y0, y1], side="right")
    if tickvals:
        yaxis.update(tickmode="array", tickvals=tickvals, ticktext=ticktext)
    fig.update_layout(
        title=dict(text=title, font=dict(size=16)),
        height=720, xaxis_rangeslider_visible=False,
        margin=dict(l=8, r=210 if zones else 148, t=78, b=96),
        yaxis=yaxis,
        uirevision="creamer-five",
    )
    fig.update_xaxes(tickformat="%d %b %H:%M")
    return fig
