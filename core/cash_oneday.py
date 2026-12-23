"""One-day cash swing for NSE shares. Long only. Paper research, not an order.

The 15-minute F&O rules do not carry over to a cash share held for one day.
This rule uses the daily bar, buys the next open, and is flat by that session's close.

Signal, all on the closed daily bar:
  * Nifty 50 close is above its 200-day EMA.
  * The share close is above its 200-day EMA.
  * Close is below the 20-day rolling VWAP.
  * Low is at or under the Keltner lower band (EMA 20 minus 1.5 ATR).
  * RSI(2) is below 15 and the close sits in the bottom 30% of the day's range.
  * Close is at least Rs 50 and the 20-day median turnover is at least Rs 5 crore.

Trade:
  * Buy the next session's open. The signal close is not a fill.
  * Stop is 1.5 ATR below that fill. A gap through the stop on a later bar fills at the open.
  * If the stop is not hit, sell at the close of the entry session.
  * One open trade per share. Round-trip cost is 0.30%.

A same-entry overnight hold and the older multi-day SMA(5) exit are measured beside
this rule. They are comparisons, not extra entries.

Not investment advice.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import technicals

HOLD = 1
OVERNIGHT_HOLD = 2
STOP_ATR = 1.5
COST = 0.0030
MIN_PRICE = 50.0
MIN_TURNOVER = 50_000_000.0
MAX_NEW = 3
OOS_FRAC = 0.30
RSI_MAX = 15.0
IBS_MAX = 0.30
KELTNER_ATR = 1.5
VWAP_LEN = 20
EMA_TREND = 200

SETUP = "Cash one-day swing"


def _dates(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
    return idx.normalize()


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.index = _dates(out.index)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def nifty_regime(nifty: pd.DataFrame) -> pd.Series:
    """True on sessions where Nifty 50 closed above its 200-day EMA. Uses that day's close only."""
    x = _clean(nifty)
    ema = technicals.ema(x["Close"], EMA_TREND)
    ok = (x["Close"] > ema) & ema.notna() & (x.index >= x.index[min(EMA_TREND, len(x) - 1)])
    # EMA is defined from the first bar, but the 200-day regime is not trusted until 200 sessions exist.
    ok.iloc[:EMA_TREND] = False
    return ok


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    x = _clean(df)
    close, high, low, vol = x["Close"], x["High"], x["Low"], x["Volume"]
    x["ema20"] = technicals.ema(close, 20)
    x["ema200"] = technicals.ema(close, EMA_TREND)
    x["atr"] = technicals.atr(x)
    x["rsi2"] = technicals.rsi(close, 2)
    x["sma5"] = technicals.sma(close, 5)
    span = (high - low).replace(0, np.nan)
    x["ibs"] = (close - low) / span
    typical = (high + low + close) / 3.0
    weight = vol.where(vol > 0, (high - low).clip(lower=0.05))
    x["vwap20"] = (typical * weight).rolling(VWAP_LEN).sum() / weight.rolling(VWAP_LEN).sum()
    x["keltner_low"] = x["ema20"] - KELTNER_ATR * x["atr"]
    x["turnover20"] = (close * vol).rolling(20).median()
    return x


def signal_mask(x: pd.DataFrame, nifty_ok: pd.Series) -> pd.Series:
    regime = nifty_ok.reindex(x.index).fillna(False).astype(bool)
    warm = pd.Series(np.arange(len(x)) >= EMA_TREND, index=x.index)
    return (
        warm
        & regime
        & (x["Close"] > x["ema200"])
        & (x["Close"] < x["vwap20"])
        & (x["Low"] <= x["keltner_low"])
        & (x["rsi2"] < RSI_MAX)
        & (x["ibs"] < IBS_MAX)
        & (x["Close"] >= MIN_PRICE)
        & (x["turnover20"] >= MIN_TURNOVER)
        & (x["atr"] > 0)
    ).fillna(False)


def backtest_symbol(sym: str, df: pd.DataFrame, nifty_ok: pd.Series, hold: int = HOLD,
                    stop_atr: float = STOP_ATR, cost: float = COST,
                    exit_sma5: bool = False, max_hold: int | None = None) -> list[dict]:
    """Trades for one share. Signal on day t, fill at day t+1 open, no look-ahead."""
    if df is None or len(df) < EMA_TREND + 5:
        return []
    x = prepare(df)
    sig = signal_mask(x, nifty_ok).to_numpy(bool)
    o, h, l, c = (x[col].to_numpy(float) for col in ("Open", "High", "Low", "Close"))
    atr = x["atr"].to_numpy(float)
    sma5 = x["sma5"].to_numpy(float)
    rsi2 = x["rsi2"].to_numpy(float)
    idx = x.index
    limit = max_hold if max_hold is not None else hold
    trades = []
    i, n = EMA_TREND, len(x)
    while i < n - 1:
        if not sig[i] or not np.isfinite(atr[i]) or atr[i] <= 0:
            i += 1
            continue
        e = i + 1
        entry = o[e]
        if not np.isfinite(entry) or entry <= 0:
            i += 1
            continue
        stop = entry - stop_atr * atr[i]
        if not stop < entry:
            i += 1
            continue
        exit_px = exit_i = None
        reason = ""
        last = min(e + limit - 1, n - 1)
        unfinished = e + limit - 1 > n - 1
        for j in range(e, last + 1):
            if j > e and o[j] <= stop:
                exit_px, exit_i, reason = float(o[j]), j, "stop gap"
                break
            if l[j] <= stop:
                fill = float(o[j]) if o[j] <= stop else float(stop)
                exit_px, exit_i, reason = fill, j, "stop"
                break
            if exit_sma5 and np.isfinite(sma5[j]) and c[j] > sma5[j]:
                # Close above SMA(5) is known only at the close. Fill the next open.
                if j + 1 >= n:
                    unfinished = True
                    break
                exit_px, exit_i, reason = float(o[j + 1]), j + 1, "sma5"
                break
        if exit_px is None:
            if unfinished:
                break
            exit_px, exit_i, reason = float(c[last]), last, "time"
        gross = exit_px / entry - 1.0
        risk = (entry - stop) / entry
        net = gross - cost
        trades.append({
            "symbol": sym, "setup": SETUP, "side": "long",
            "signal_date": idx[i], "entry_date": idx[e], "exit_date": idx[exit_i],
            "entry": entry, "exit": exit_px, "stop": stop,
            "ret": net, "r": net / risk if risk else np.nan,
            "bars": int(exit_i - e + 1), "reason": reason, "rsi2": float(rsi2[i]),
        })
        i = exit_i + 1
    return trades


def run(prices: dict, nifty: pd.DataFrame, hold: int = HOLD, stop_atr: float = STOP_ATR,
        cost: float = COST, exit_sma5: bool = False, max_hold: int | None = None,
        progress=None) -> pd.DataFrame:
    regime = nifty_regime(nifty)
    rows = []
    items = list((prices or {}).items())
    for k, (sym, df) in enumerate(items):
        rows += backtest_symbol(sym, df, regime, hold=hold, stop_atr=stop_atr, cost=cost,
                                exit_sma5=exit_sma5, max_hold=max_hold)
        if progress:
            progress((k + 1) / max(len(items), 1))
    tr = pd.DataFrame(rows)
    if tr.empty:
        return tr
    return mark_sample(tr)


def mark_sample(tr: pd.DataFrame, oos_frac: float = OOS_FRAC) -> pd.DataFrame:
    out = tr.copy()
    cut = out["entry_date"].quantile(1 - oos_frac)
    out["sample"] = np.where(out["entry_date"] >= cut, "out-of-sample", "in-sample")
    out.attrs["cut"] = cut
    return out


def cap_daily(tr: pd.DataFrame, max_new: int = MAX_NEW) -> pd.DataFrame:
    """At most `max_new` new shares on an entry day, the most washed-out RSI(2) first."""
    if tr is None or tr.empty:
        return tr
    ordered = tr.sort_values(["entry_date", "rsi2", "symbol"], kind="mergesort")
    picked = ordered.groupby("entry_date", sort=False).head(max_new)
    return picked.reset_index(drop=True)


def stats(tr: pd.DataFrame) -> dict:
    if tr is None or tr.empty:
        return {"trades": 0}
    wins, losses = tr[tr["ret"] > 0], tr[tr["ret"] <= 0]
    curve = tr.sort_values("exit_date")["r"].cumsum()
    loss_sum = float(losses["ret"].sum()) if len(losses) else 0.0
    pf = float(wins["ret"].sum() / -loss_sum) if loss_sum < 0 else np.inf
    return {
        "trades": int(len(tr)),
        "win_rate": float(len(wins) / len(tr)),
        "avg_ret": float(tr["ret"].mean()),
        "expectancy_r": float(tr["r"].mean()),
        "profit_factor": pf,
        "avg_bars": float(tr["bars"].mean()),
        "max_dd_r": float((curve - curve.cummax()).min()) if len(curve) else 0.0,
    }


def grade(oos: dict, ins: dict | None = None) -> str:
    """Same bar the desk uses: 30 out-of-sample trades, expectancy above 0.2R, profit factor above 1.4,
    and the earlier period must also have made money."""
    if not oos or oos.get("trades", 0) < 30:
        return "insufficient data"
    consistent = ins is None or (ins.get("expectancy_r", 0) > 0 and ins.get("profit_factor", 0) > 1.0)
    if oos["expectancy_r"] > 0.2 and oos["profit_factor"] > 1.4:
        return "A - publishable" if consistent else "B - monitor (lost money in the earlier period)"
    if oos["expectancy_r"] > 0.05 and oos["profit_factor"] > 1.1:
        return "B - monitor"
    return "C - do not publish"


def summary(tr: pd.DataFrame) -> pd.DataFrame:
    rows = []
    if tr is None or tr.empty:
        return pd.DataFrame()
    ins = stats(tr[tr["sample"] == "in-sample"])
    oos = stats(tr[tr["sample"] == "out-of-sample"])
    label = grade(oos, ins)
    for sample, g in (("in-sample", tr[tr["sample"] == "in-sample"]),
                      ("out-of-sample", tr[tr["sample"] == "out-of-sample"]),
                      ("all", tr)):
        rows.append({"sample": sample, **stats(g), "grade": label})
    return pd.DataFrame(rows)


def scan(prices: dict, nifty: pd.DataFrame) -> pd.DataFrame:
    """Shares whose latest closed bar is a signal. The buy is the next session's open."""
    regime = nifty_regime(nifty)
    rows = []
    for sym, df in (prices or {}).items():
        if df is None or len(df) < EMA_TREND + 5:
            continue
        x = prepare(df)
        mask = signal_mask(x, regime)
        if not bool(mask.iloc[-1]):
            continue
        last = x.iloc[-1]
        rows.append({
            "symbol": sym,
            "signal_date": x.index[-1].date(),
            "close": float(last["Close"]),
            "rsi2": float(last["rsi2"]),
            "ibs": float(last["ibs"]),
            "atr": float(last["atr"]),
            "stop_ref": float(last["Close"] - STOP_ATR * last["atr"]),
            "turnover20": float(last["turnover20"]),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values(["rsi2", "symbol"], kind="mergesort").reset_index(drop=True)


def compare(prices: dict, nifty: pd.DataFrame, cost: float = COST, progress=None) -> dict:
    """The one-day rule, plus the overnight hold and the multi-day exit on the same entry."""
    one = run(prices, nifty, hold=HOLD, stop_atr=STOP_ATR, cost=cost, progress=progress)
    overnight = run(prices, nifty, hold=OVERNIGHT_HOLD, stop_atr=STOP_ATR, cost=cost)
    multi = run(prices, nifty, hold=15, stop_atr=3.0, cost=0.0025, exit_sma5=True, max_hold=15)
    return {
        "one_day": one,
        "one_day_capped": cap_daily(one) if len(one) else one,
        "overnight": overnight,
        "multi_day": multi,
    }
