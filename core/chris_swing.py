"""Paper book "fwd-chris": Chris swing, the main strategy under a forward test.

Daily bars, F&O names only (the same list the pullback book uses). The signal is the
prior close. The fill is the next session's open, same as the other forward-test books.
Risk is 1% of this book's equity. That percentage does not change. Indicators copied
onto the trade are for reading only: they never decide an entry, a size, or an exit.

Nothing here updates an old paper trade or an idea. New trades are appended.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import entry_context, final2_trend, forward, market, technicals

BOOK = "fwd-chris"
LABEL = "Chris swing — main strategy under test"
SETUP = "Chris swing (deep pullback, higher low)"
EXIT_RULE = "chris"
CAPITAL = 2_000_000
RISK = 0.01
MAX_NEW = 3
MAX_POSITION = 0.25
HOLD = 20
START = date(2026, 12, 11)
NOTE = "Forward paper test started 11 Dec 2026; review around 10 Mar 2027."
SWING_BARS = 60
RECENT_BARS = 10
FIB_SHALLOW = 0.705
FIB_DEEP = 0.886
BOUNCE_ATR = 0.5
STOP_ATR = 0.1

COMPARE = (
    (BOOK, LABEL),
    (forward.BOOK, "Forward test Momentum"),
    (forward.DIP_BOOK, "Forward test Pullbacks"),
)
CLOSED = {
    "target", "stop", "trail stop", "expired", "exit signal",
    "stop (squared off)", "trail stop (squared off)", "target (squared off)",
}


def fib_levels(high: float, low: float) -> tuple[float, float]:
    """Retracements measured down from the swing high. (70.5% level, 88.6% level)."""
    span = float(high) - float(low)
    return float(high) - FIB_SHALLOW * span, float(high) - FIB_DEEP * span


def atr(df: pd.DataFrame) -> pd.Series:
    return technicals.atr(df)


def environment_ok(close: pd.Series) -> bool:
    """Close above the 200-day average, and the 50-day average higher than five bars ago."""
    if close is None or len(close) < 200:
        return False
    dma200 = close.rolling(200).mean()
    dma50 = close.rolling(50).mean()
    last, slow, fast, prev = close.iloc[-1], dma200.iloc[-1], dma50.iloc[-1], dma50.iloc[-6]
    if not all(np.isfinite([last, slow, fast, prev])):
        return False
    return float(last) > float(slow) and float(fast) > float(prev)


def pattern(df: pd.DataFrame) -> dict | None:
    """The swing setup on the last bar, or None. Does not apply the trend filter."""
    if df is None or len(df) < SWING_BARS:
        return None
    high = df["High"].to_numpy(dtype=float)
    low = df["Low"].to_numpy(dtype=float)
    close = df["Close"].to_numpy(dtype=float)
    if not (np.isfinite(high).all() and np.isfinite(low).all() and np.isfinite(close).all()):
        return None
    n = len(df)
    base = n - SWING_BARS
    window_high = high[base:]
    window_low = low[base:]
    swing_high = float(window_high.max())
    swing_low = float(window_low.min())
    if not swing_high > swing_low:
        return None
    # Last print of each extreme. The low has to come before the high.
    high_at = base + int(np.where(window_high == swing_high)[0][-1])
    low_at = base + int(np.where(window_low == swing_low)[0][-1])
    if low_at >= high_at:
        return None
    l705, l886 = fib_levels(swing_high, swing_low)
    if np.any(close[high_at + 1:] < l886):
        return None
    start = max(high_at + 1, n - RECENT_BARS)
    firsts = []
    for j in range(start, n - 1):
        if j < 1:
            continue
        if low[j] < low[j - 1] and low[j] < low[j + 1] and low[j] <= l705:
            firsts.append(j)
    if not firsts:
        return None
    j1 = firsts[0]
    segment = list(range(j1 + 1, n - 1))
    if len(segment) < 2:
        return None
    floor = min(low[j] for j in segment)
    j2 = max(j for j in segment if low[j] == floor)
    if not (low[j2] < low[j2 - 1] and low[j2] < low[j2 + 1]):
        return None
    if not (low[j2] > low[j1] and low[j2] >= l886):
        return None
    if j2 <= j1 + 1:
        return None
    atr_now = float(technicals.atr(df).iloc[-1])
    if not (math.isfinite(atr_now) and atr_now > 0):
        return None
    if float(high[j1 + 1:j2].max()) < low[j1] + BOUNCE_ATR * atr_now:
        return None
    if not close[-1] > high[-2]:
        return None
    for k in range(j2 + 1, n - 1):
        if close[k] > high[k - 1]:
            return None
    stop = float(low[j2] - STOP_ATR * atr_now)
    entry = float(close[-1])
    if not stop < entry:
        return None
    stamp = pd.Timestamp(df.index[-1])
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("Asia/Kolkata").tz_localize(None)
    return {
        "date": stamp.date(), "entry": entry, "stop": stop, "atr": atr_now,
        "first_low": float(low[j1]), "second_low": float(low[j2]),
        "l705": l705, "l886": l886, "swing_high": swing_high, "swing_low": swing_low,
        "depth": float(low[j1] - l886), "triggered": True,
    }


def signals(prices: dict, fo_symbols) -> pd.DataFrame:
    """Latest-bar signals for the F&O names whose trend filter passes."""
    rows = []
    for sym in fo_symbols or []:
        df = (prices or {}).get(sym)
        if df is None or len(df) < 210:
            continue
        if not environment_ok(df["Close"]):
            continue
        found = pattern(df)
        if not found:
            continue
        rows.append({"symbol": sym, **found})
    return pd.DataFrame(rows)


def size_qty(equity: float, entry: float, stop: float) -> int:
    """Shares that risk 1% of book equity, and never more than a quarter of it."""
    risk_per_share = float(entry) - float(stop)
    if not (equity > 0 and entry > 0 and risk_per_share > 0):
        return 0
    qty = int(float(equity) * RISK // risk_per_share)
    cap = int((MAX_POSITION * float(equity)) // float(entry))
    return max(0, min(qty, cap))


def book_equity(existing, prices) -> float:
    """Starting capital plus this book's marked result. Other books are not included."""
    mine = [t for t in existing or [] if t.get("book") == BOOK and t.get("id") is not None]
    if not mine:
        return float(CAPITAL)
    from . import snapshot
    pnl = 0.0
    for row in snapshot.evaluate_paper(mine, prices or {}):
        if row.get("status") in ("pending", "no data", "not filled") or row.get("net_pnl") is None:
            continue
        pnl += float(row["net_pnl"])
    return float(CAPITAL) + pnl


def plan(prices: dict, existing: list[dict], fo_symbols, now: datetime | None = None,
         trend=None) -> list[dict]:
    """Today's new Chris swing trades. Pure: nothing is written."""
    sig = signals(prices, fo_symbols)
    if sig.empty:
        return []
    sig = sig.sort_values(["depth", "symbol"], kind="mergesort")
    equity = book_equity(existing, prices)
    held, exposure = forward._book_state(existing, BOOK, prices)
    try:
        pack = entry_context.prepare(prices, market=trend, load_market=trend is None)
    except Exception:
        pack = None
    out = []
    for r in sig.itertuples(index=False):
        if len(out) >= MAX_NEW:
            break
        trade_day = forward.order_date(r.date, now)
        if trade_day < START or not forward.is_fresh(r.date, trade_day) or r.symbol in held:
            continue
        entry = round(float(r.entry), 2)
        stop = round(float(r.stop), 2)
        risk_per_share = entry - stop
        qty = size_qty(equity, entry, stop)
        value = qty * entry
        if qty <= 0 or risk_per_share <= 0 or exposure + value > equity:
            continue
        exposure += value
        held.add(r.symbol)
        risk_rupees = qty * risk_per_share
        row = {
            "trade_date": trade_day.isoformat(), "book": BOOK, "symbol": r.symbol,
            "segment": "fno", "side": "long", "entry_type": "open",
            "entry": entry, "stop": stop,
            # No profit target. The number is only there so the row has a price column.
            "target": round(entry + 100 * risk_per_share, 2),
            "qty": qty, "horizon_days": HOLD, "exit_rule": EXIT_RULE,
            "setup": SETUP, "grade": "forward test",
            "rationale": (
                f"Signal {r.date}: uptrend, pullback into the 70.5% level ({r.l705:.2f}), "
                f"higher low {r.second_low:.2f} above the 88.6% level ({r.l886:.2f}), "
                f"close through the prior high. Stop {stop:.2f}. "
                f"Risk Rs {risk_rupees:,.0f} (1% of the book, capped at a quarter of the book). "
                f"No fixed target. Trail to the day's low after +1R. Leave after {HOLD} trading days."
            ),
        }
        out.append(_attach(row, prices, pack, r.date, trade_day, equity, risk_rupees, risk_per_share))
    return out


def run(client, prices: dict, now: datetime | None = None) -> list[dict]:
    """Plan and append today's trades. Safe to run twice."""
    forward.check_fresh(prices, now)
    existing = client.select("paper_trades", {"order": "id.asc"})
    symbols = [r["symbol"] for r in client.select("fo_lots")]
    return forward._write(client, plan(prices, existing, symbols, now=now), existing)


# ---------------------------------------------------------------- exits
def evaluate(t: dict, px: pd.DataFrame | None) -> dict:
    """Fill, stop, trail and time stop for one Chris swing trade.

    A gap through the stop leaves at the open, including the entry bar.
    After a close that is one R above the fill, the stop moves up to that day's low
    and only ratchets higher. The 20th trading bar is closed at its close.
    """
    from . import snapshot
    res = {"trade_id": int(t["id"]), "status": "pending", "fill": None, "fill_date": None, "exit": None,
           "exit_date": None, "gross_pnl": None, "costs": None, "net_pnl": None, "r_multiple": None,
           "stop_now": None}
    if px is None or px.empty:
        res["status"] = "no data"
        return res
    bars = px[px.index >= pd.Timestamp(t["trade_date"])]
    if bars.empty:
        return res
    first = bars.iloc[0]
    fill = float(first["Open"])
    if not math.isfinite(fill):
        res["status"] = "no data"
        return res
    stop = float(t["stop"])
    init_stop = stop
    qty = int(t["qty"])
    horizon = int(t.get("horizon_days") or HOLD)
    view = bars.head(horizon)
    r_unit = fill - init_stop
    status = "open"
    exit_px = float(view["Close"].iloc[-1])
    exit_d = None
    armed = False
    for j, (d, bar) in enumerate(view.iterrows()):
        opened = float(bar["Open"])
        if opened < stop:
            status = "trail stop" if stop != init_stop else "stop"
            exit_px, exit_d = opened, d
            break
        if float(bar["Low"]) <= stop:
            status = "trail stop" if stop != init_stop else "stop"
            exit_px, exit_d = stop, d
            break
        if j == horizon - 1:
            status, exit_px, exit_d = "expired", float(bar["Close"]), d
            break
        if r_unit > 0 and float(bar["Close"]) >= fill + r_unit:
            armed = True
        if armed:
            stop = max(stop, float(bar["Low"]))
    gross = (exit_px - fill) * qty
    costs = snapshot.COST_PER_SIDE * (fill + (exit_px if status != "open" else 0)) * qty
    risk = abs(float(t["entry"]) - init_stop) * qty
    res.update({
        "status": status, "fill": fill, "fill_date": bars.index[0].strftime("%Y-%m-%d"),
        "exit": exit_px, "exit_date": None if exit_d is None else pd.Timestamp(exit_d).strftime("%Y-%m-%d"),
        "gross_pnl": gross, "costs": costs, "net_pnl": gross - costs,
        "r_multiple": (gross - costs) / risk if risk else None,
        "stop_now": stop if status == "open" else None,
    })
    return res


# ---------------------------------------------------------------- indicators (display only)
def _num(value, places=2):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, places)


def _on_day(df: pd.DataFrame | None, day) -> pd.DataFrame | None:
    if df is None or len(df) == 0:
        return None
    out = df.copy()
    out.index = pd.DatetimeIndex(pd.to_datetime(out.index))
    if out.index.tz is not None:
        out.index = out.index.tz_convert("Asia/Kolkata").tz_localize(None)
    out.index = out.index.normalize()
    out = out[~out.index.duplicated(keep="last")].sort_index()
    if "Volume" not in out.columns:
        out["Volume"] = 1.0
    stamp = pd.Timestamp(day).tz_localize(None).normalize() if pd.Timestamp(day).tzinfo else pd.Timestamp(day).normalize()
    out = out[out.index <= stamp]
    return None if out.empty else out


def _bullish(snap: dict) -> dict:
    def num(key):
        return _num(snap.get(key), 6)

    def flag(key):
        value = snap.get(key)
        if value is None or (isinstance(value, float) and not math.isfinite(value)):
            return None
        return bool(value)

    rsi14, rsi2 = num("rsi14"), num("rsi2")
    trend = num("supertrend")
    hist, stoch, vix = num("macd_hist"), num("stoch_k"), num("india_vix")
    breadth = num("pct_above_200dma")
    phase = snap.get("nifty_phase")
    regime = snap.get("breadth_regime")
    return {
        "Final2 trend OK": flag("final2_trend_ok"),
        "RSI (14) at or above 50": None if rsi14 is None else rsi14 >= 50,
        "RSI (2) at or above 50": None if rsi2 is None else rsi2 >= 50,
        "Supertrend up": None if trend is None else trend > 0,
        "Above the 20-day average": flag("above_dma20"),
        "Above the 50-day average": flag("above_dma50"),
        "Above the 200-day average": flag("above_dma200"),
        "Above the 21-day average": flag("above_ema21"),
        "MACD above its signal": None if hist is None else hist > 0,
        "India VIX under 25": None if vix is None else vix < 25,
        "Breadth is risk-on": None if not regime else regime == "Risk-on",
        "Most stocks above the 200-day average": None if breadth is None else breadth >= 50,
        "Nifty in an up phase": None if not phase else phase in final2_trend.UP_PHASES,
        "Stochastic above 50": None if stoch is None else stoch >= 50,
    }


def read_indicators(symbol, prices, signal_date, pack=None, ctx=None) -> dict:
    """Every indicator the desk already computes, on the signal day. Never used to trade."""
    snap = {}
    frame = _on_day((prices or {}).get(symbol), signal_date)
    if frame is not None and len(frame) >= 20 and {"High", "Low", "Close"} <= set(frame.columns):
        ind = technicals.add_indicators(frame)
        last = ind.iloc[-1]
        close = float(last["Close"])
        snap["close"] = _num(close)
        for n, key, flag in ((20, "dma20", "above_dma20"), (50, "dma50", "above_dma50"),
                             (200, "dma200", "above_dma200")):
            snap[key] = _num(last.get(f"dma{n}"))
            snap[flag] = None if snap[key] is None else bool(close > snap[key])
        ema = _num(last.get("ema21"))
        snap["ema21"] = ema
        snap["above_ema21"] = None if ema is None else bool(close > ema)
        snap["rsi14"] = _num(last.get("rsi"))
        snap["rsi2"] = _num(technicals.rsi(frame["Close"], 2).iloc[-1])
        snap["atr"] = _num(last.get("atr"))
        snap["atr_pct"] = _num(snap["atr"] / close * 100) if snap.get("atr") and close else None
        trend = last.get("supertrend")
        snap["supertrend"] = None if pd.isna(trend) else int(trend)
        snap["macd"] = _num(last.get("macd"))
        snap["macd_signal"] = _num(last.get("signal"))
        snap["macd_hist"] = _num(last.get("hist"))
        snap["adx"] = _num(last.get("adx"))
        snap["stoch_k"] = _num(last.get("stoch_k"))
        snap["stoch_d"] = _num(last.get("stoch_d"))
        snap["bb_pct"] = _num(last.get("bb_pct"), 3)
        vol = last.get("vol20")
        now_vol = last.get("Volume")
        if pd.notna(vol) and float(vol) > 0 and pd.notna(now_vol):
            snap["volume_vs_20d"] = _num(float(now_vol) / float(vol), 3)
    if isinstance(ctx, dict):
        for key in ("india_vix", "nifty_phase", "final2_trend_ok", "final2_trend", "final2_trend_reason", "rs_rank"):
            if ctx.get(key) is not None and snap.get(key) is None:
                snap[key] = ctx.get(key)
    try:
        breadth = market.breadth(prices or {})
        if len(breadth):
            breadth = breadth.copy()
            breadth.index = pd.DatetimeIndex(pd.to_datetime(breadth.index)).tz_localize(None).normalize()
            stamp = pd.Timestamp(signal_date).normalize()
            prev = breadth[breadth.index <= stamp]
            if len(prev):
                row = prev.iloc[-1]
                regime, _why = market.breadth_regime(prev)
                snap["breadth_regime"] = regime
                snap["pct_above_50dma"] = _num(row.get("pct_above_50dma"), 1)
                snap["pct_above_200dma"] = _num(row.get("pct_above_200dma"), 1)
                snap["advances"] = _num(row.get("advances"), 0)
                snap["declines"] = _num(row.get("declines"), 0)
                snap["mcclellan"] = _num(row.get("mcclellan"), 1)
    except Exception:
        pass
    snap["bullish"] = _bullish(snap)
    return snap


def as_context(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _attach(row, prices, pack, signal_date, trade_date, equity, risk_rupees, risk_per_share) -> dict:
    """Copy the indicator snapshot onto the new row. Leaves entry, stop and size alone."""
    try:
        row = entry_context.apply(row, pack, prices, signal_date, trade_date)
    except Exception:
        pass
    ctx = dict(as_context(row.get("entry_context")))
    try:
        snap = read_indicators(row.get("symbol"), prices, signal_date, pack=pack, ctx=ctx)
    except Exception:
        snap = {"bullish": {}}
    ctx["indicators"] = snap
    ctx["book_equity"] = round(float(equity), 2)
    ctx["initial_risk"] = round(float(risk_rupees), 2)
    ctx["risk_per_share"] = round(float(risk_per_share), 4)
    row["entry_context"] = ctx
    return row


def chips(ctx) -> list[str]:
    """Short plain-English readings for one Chris swing row."""
    ctx = as_context(ctx)
    ind = as_context(ctx.get("indicators")) if "indicators" in ctx else ctx
    if not ind:
        return []
    out = []
    trend = ind.get("final2_trend")
    if trend:
        out.append(str(trend))
    elif ind.get("final2_trend_ok") is True:
        out.append("Final2 trend OK")
    elif ind.get("final2_trend_ok") is False:
        out.append("Final2 trend not OK")
    if ind.get("rsi14") is not None:
        out.append(f"RSI 14: {ind['rsi14']:.0f}")
    if ind.get("rsi2") is not None:
        out.append(f"RSI 2: {ind['rsi2']:.0f}")
    if ind.get("supertrend") == 1:
        out.append("Supertrend up")
    elif ind.get("supertrend") == -1:
        out.append("Supertrend down")
    for key, name in (("above_dma20", "20-day"), ("above_dma50", "50-day"), ("above_dma200", "200-day")):
        if ind.get(key) is True:
            out.append(f"Above the {name} average")
        elif ind.get(key) is False:
            out.append(f"Below the {name} average")
    if ind.get("atr") is not None:
        out.append(f"ATR {ind['atr']:.2f}")
    if ind.get("india_vix") is not None:
        out.append(f"India VIX {ind['india_vix']:.1f}")
    if ind.get("breadth_regime"):
        out.append(f"Breadth {ind['breadth_regime']}")
    if ind.get("nifty_phase"):
        out.append(f"Nifty {ind['nifty_phase']}")
    return out


def indicator_fields(ctx) -> dict:
    """Columns for the trade table. Missing readings stay blank."""
    ctx = as_context(ctx)
    ind = as_context(ctx.get("indicators")) if isinstance(ctx.get("indicators"), (dict, str)) else {}
    if not ind and ctx:
        ind = ctx

    def place(flag, above="Above", below="Below"):
        if flag is True:
            return above
        if flag is False:
            return below
        return None

    trend = ind.get("supertrend")
    return {
        "Final2 trend": ind.get("final2_trend") or (
            "OK" if ind.get("final2_trend_ok") is True else "Not OK" if ind.get("final2_trend_ok") is False else None),
        "RSI (2)": ind.get("rsi2"),
        "RSI (14)": ind.get("rsi14"),
        "Supertrend": "Up" if trend == 1 else "Down" if trend == -1 else None,
        "20-day average": place(ind.get("above_dma20")),
        "50-day average": place(ind.get("above_dma50")),
        "200-day average": place(ind.get("above_dma200")),
        "ATR": ind.get("atr"),
        "India VIX": ind.get("india_vix"),
        "Breadth": ind.get("breadth_regime"),
        "Nifty phase": ind.get("nifty_phase"),
    }


# ---------------------------------------------------------------- comparison
def _as_date(value):
    if value is None:
        return None
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(stamp):
        return None
    return stamp.date()


def curve_stats(capital: float, events, open_pnl: float = 0.0) -> dict:
    """P&L and peak-to-trough drawdown from closed results, then the open result."""
    equity = float(capital)
    peak = equity
    max_dd = 0.0
    max_dd_pct = 0.0
    series = [(START, equity)]
    by = {}
    for day, pnl in events or []:
        if day is None:
            continue
        by[day] = by.get(day, 0.0) + float(pnl)
    for day in sorted(by):
        equity += by[day]
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)
        if peak:
            max_dd_pct = max(max_dd_pct, dd / peak)
        series.append((day, equity))
    if open_pnl:
        equity += float(open_pnl)
        peak = max(peak, equity)
        dd = peak - equity
        max_dd = max(max_dd, dd)
        if peak:
            max_dd_pct = max(max_dd_pct, dd / peak)
        series[-1] = (series[-1][0], equity)
    pnl = equity - float(capital)
    return {"pnl": pnl, "pnl_pct": pnl / float(capital) if capital else None,
            "max_dd": max_dd, "max_dd_pct": max_dd_pct, "equity": series}


def _group(rows) -> tuple[int, float | None, float | None]:
    if not rows:
        return 0, None, None
    wins = sum(1 for row in rows if (row.get("net_pnl") or 0) > 0)
    rs = [float(row["r_multiple"]) for row in rows if row.get("r_multiple") is not None]
    avg = sum(rs) / len(rs) if rs else None
    return len(rows), wins / len(rows), avg


def outcome_table(trades) -> list[dict]:
    """Win rate and average R when each saved indicator was bullish, and when it was not."""
    closed = [row for row in trades or [] if row.get("status") in CLOSED or row.get("status") is None]
    names = list(_bullish({}).keys())
    # Prefer the names actually stored, in the standard order.
    stored = []
    for row in closed:
        flags = as_context(as_context(row.get("entry_context")).get("indicators")).get("bullish") or {}
        stored.extend(flags.keys())
    ordered = [name for name in names if name in stored] or names
    extra = [name for name in dict.fromkeys(stored) if name not in ordered]
    table = []
    for name in ordered + extra:
        bull, other = [], []
        for row in closed:
            flag = (as_context(as_context(row.get("entry_context")).get("indicators")).get("bullish") or {}).get(name)
            if flag is True:
                bull.append(row)
            elif flag is False:
                other.append(row)
        if not bull and not other:
            continue
        b_n, b_win, b_r = _group(bull)
        o_n, o_win, o_r = _group(other)
        table.append({
            "Indicator": name,
            "Bullish trades": b_n, "Bullish win rate": b_win, "Bullish avg R": b_r,
            "Other trades": o_n, "Other win rate": o_win, "Other avg R": o_r,
        })
    return table


def _open_risk(trade, scored) -> float:
    mark = scored.get("exit")
    stop = scored.get("stop_now")
    if stop is None:
        stop = trade.get("stop")
    try:
        return max(0.0, (float(mark) - float(stop)) * float(trade.get("qty") or 0))
    except (TypeError, ValueError):
        return 0.0


def comparison(trades, prices) -> dict:
    """Chris swing against Momentum and Pullbacks, from 11 Dec 2026 onward."""
    from . import snapshot
    usable = [row for row in trades or [] if isinstance(row, dict) and row.get("id") is not None]
    scored = {}
    for row in snapshot.evaluate_paper(usable, prices or {}):
        try:
            scored[int(row["trade_id"])] = row
        except (KeyError, TypeError, ValueError):
            continue
    reports, curve, chris_closed = [], [], []
    for key, label in COMPARE:
        mine = []
        for trade in trades or []:
            if trade.get("book") != key:
                continue
            day = _as_date(trade.get("trade_date"))
            if day is not None and day < START:
                continue
            mine.append(trade)
        events, closed_rows = [], []
        open_pnl = open_risk = 0.0
        n_trades = n_open = 0
        for trade in mine:
            try:
                row = scored.get(int(trade["id"])) if trade.get("id") is not None else None
            except (TypeError, ValueError):
                row = None
            if not row or row.get("status") in ("pending", "no data", "not filled"):
                continue
            n_trades += 1
            if row.get("status") == "open":
                n_open += 1
                open_pnl += row.get("net_pnl") or 0
                open_risk += _open_risk(trade, row)
            elif row.get("status") in CLOSED:
                events.append((_as_date(row.get("exit_date")) or _as_date(trade.get("trade_date")),
                               row.get("net_pnl") or 0))
                merged = dict(trade)
                merged.update(status=row.get("status"), net_pnl=row.get("net_pnl"), r_multiple=row.get("r_multiple"))
                closed_rows.append(merged)
        stats = curve_stats(CAPITAL, events, open_pnl)
        rs = [row["r_multiple"] for row in closed_rows if row.get("r_multiple") is not None]
        wins = [row for row in closed_rows if (row.get("net_pnl") or 0) > 0]
        reports.append({
            "key": key, "book": label, "pnl": stats["pnl"], "pnl_pct": stats["pnl_pct"],
            "trades": n_trades, "open": n_open,
            "win_rate": (len(wins) / len(closed_rows)) if closed_rows else None,
            "avg_r": (sum(rs) / len(rs)) if rs else None,
            "max_dd": stats["max_dd"], "max_dd_pct": stats["max_dd_pct"],
            "open_risk": open_risk, "equity": stats["equity"],
        })
        for day, value in stats["equity"]:
            curve.append({"date": day, "book": label, "equity": value})
        if key == BOOK:
            chris_closed = closed_rows
    return {"note": NOTE, "sample": False, "rows": reports, "curve": curve,
            "outcomes": outcome_table(chris_closed)}


def sample_comparison() -> dict:
    """Made-up figures so the comparison layout can be viewed in demo mode."""
    days = list(pd.bdate_range("2026-12-11", periods=8))
    shapes = {
        LABEL: [0, 8000, 6000, 22000, 15000, 28000, 36000, 42000],
        "Forward test Momentum": [0, -4000, 2000, 9000, 7000, 14000, 11000, 12000],
        "Forward test Pullbacks": [0, 3000, -2000, -6000, -9000, -4000, -11000, -8000],
    }
    rows, curve = [], []
    for key, label in COMPARE:
        path = shapes[label]
        equity = [(days[i].date(), CAPITAL + path[i]) for i in range(len(days))]
        peak = CAPITAL
        max_dd = max_dd_pct = 0.0
        for _day, value in equity:
            peak = max(peak, value)
            dd = peak - value
            max_dd = max(max_dd, dd)
            if peak:
                max_dd_pct = max(max_dd_pct, dd / peak)
        pnl = path[-1]
        rows.append({
            "key": key, "book": label, "pnl": float(pnl), "pnl_pct": pnl / CAPITAL,
            "trades": 6 if key == BOOK else 4, "open": 1,
            "win_rate": 0.67 if key == BOOK else (0.5 if key == forward.BOOK else 0.25),
            "avg_r": 0.45 if key == BOOK else (0.20 if key == forward.BOOK else -0.15),
            "max_dd": max_dd, "max_dd_pct": max_dd_pct,
            "open_risk": 40000.0 if key == BOOK else 20000.0,
            "equity": equity,
        })
        for day, value in equity:
            curve.append({"date": day, "book": label, "equity": value})
    outcomes = [
        {"Indicator": "Supertrend up", "Bullish trades": 4, "Bullish win rate": 0.75, "Bullish avg R": 0.80,
         "Other trades": 2, "Other win rate": 0.50, "Other avg R": -0.20},
        {"Indicator": "Above the 200-day average", "Bullish trades": 5, "Bullish win rate": 0.80,
         "Bullish avg R": 0.60, "Other trades": 1, "Other win rate": 0.0, "Other avg R": -0.40},
        {"Indicator": "India VIX under 25", "Bullish trades": 4, "Bullish win rate": 0.75, "Bullish avg R": 0.55,
         "Other trades": 2, "Other win rate": 0.50, "Other avg R": 0.10},
        {"Indicator": "Final2 trend OK", "Bullish trades": 3, "Bullish win rate": 0.67, "Bullish avg R": 0.70,
         "Other trades": 3, "Other win rate": 0.67, "Other avg R": 0.20},
    ]
    return {"note": NOTE, "sample": True, "rows": rows, "curve": curve, "outcomes": outcomes}


def rule_breaches(rows) -> list[str]:
    """Flag a Chris swing row that risks more than 1%, or more than a quarter of the book."""
    out = []
    per_day: dict = {}
    for row in rows or []:
        if hasattr(row, "to_dict") and not isinstance(row, dict):
            row = row.to_dict()
        day = str(row.get("trade_date"))
        per_day[day] = per_day.get(day, 0) + 1
        ctx = as_context(row.get("entry_context"))
        try:
            equity = float(ctx.get("book_equity") or CAPITAL)
            risk = abs(float(row["entry"]) - float(row["stop"])) * int(row["qty"])
            value = abs(float(row["entry"]) * int(row["qty"]))
        except (TypeError, ValueError, KeyError):
            continue
        if risk > equity * RISK * 1.0001 + 1:
            out.append(f"{row.get('symbol')} on {day} risks ₹{risk:,.0f}, above 1% of the book")
        if value > equity * MAX_POSITION * 1.0001 + 1:
            out.append(f"{row.get('symbol')} on {day} is ₹{value:,.0f}, above a quarter of the book")
    for day, count in per_day.items():
        if count > MAX_NEW:
            out.append(f"{day}: {count} new trades (limit {MAX_NEW})")
    return out
