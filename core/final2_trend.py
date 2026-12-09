"""Display-only Final2 trend tag for pullback (dip-buy) ideas.

The check is the one piece of NIFTY500 Adaptive v6 Final2 that the box study kept:
Nifty 50 is in an up phase (STRONG_UP or WEAK_UP_RANGE), India VIX is calm
(not the Final2 panic level), and the stock's close is above its 200-day average.

Indicator maths below is the Pine translation used in that study (RMA seeded with
an SMA, Wilder DMI, population standard deviation). The k-NN cash filter is left
out. Nothing here decides whether the paper bot takes a trade.

Paper trading only. Not investment advice.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

OK = "Final2 trend OK"
NOT_OK = "Final2 trend not OK"
UNKNOWN = "Final2 trend unknown"
REASON_OK = "NIFTY in an up phase, VIX calm, above 200-DMA"
REASON_VIX = "VIX high"
REASON_PHASE = "NIFTY not in up phase"
REASON_DMA = "below 200-DMA"
REASON_NO_MKT = "NIFTY history not loaded"
REASON_SHORT = "not enough price history"
REASON_WARMUP = "not enough NIFTY history"

STORED_OK = "final2_trend_ok"
STORED_NOTE = "final2_trend_note"
TAG_KEYS = (STORED_OK, STORED_NOTE)

# Same names as the Trading & F&O page. Long dip-buys only; shorts are not tagged.
PULLBACK_SETUPS = frozenset({
    "RSI pullback in trend",
    "RSI pullback + market regime",
})
UP_PHASES = frozenset({"STRONG_UP", "WEAK_UP_RANGE"})
DIP_BOOK = "fwd-dip"

# Final2 inputs used by the regime check. Panic is VIX >= 25, or 20-day realised
# vol >= 30% when the VIX print is missing. Strong-up needs ADX(14) >= 20.
_P = {"vixPanic": 25.0, "rvPanic": 30.0, "adxMin": 20.0}

CLOSED = frozenset({
    "target", "stop", "trail stop", "expired", "exit signal",
    "stop (squared off)", "trail stop (squared off)", "target (squared off)",
})

_IST = "Asia/Kolkata"


@dataclass(frozen=True)
class TrendTag:
    ok: bool | None
    label: str
    reason: str


def _naive_index(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_convert(_IST).tz_localize(None)
    return idx.normalize()


def _as_day(day) -> pd.Timestamp:
    ts = pd.Timestamp(day)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(_IST).tz_localize(None)
    return ts.normalize()


def _ohlc(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.index = _naive_index(out.index)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    for col in ("Open", "High", "Low", "Close"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out


def _close_series(vix) -> pd.Series:
    if isinstance(vix, pd.DataFrame):
        vix = vix["Close"] if "Close" in vix.columns else vix.iloc[:, 0]
    s = pd.Series(pd.to_numeric(vix, errors="coerce"), index=getattr(vix, "index", None))
    s.index = _naive_index(s.index)
    return s[~s.index.duplicated(keep="last")].sort_index().dropna()


# ---------------------------------------------------------------- Pine built-ins (same seeding as the Final2 port)
def _rma(x, n):
    """ta.rma: first value = SMA of the first n values, then alpha = 1/n."""
    x = np.asarray(x, float)
    out = np.full(len(x), np.nan)
    valid = np.where(~np.isnan(x))[0]
    if len(valid) < n:
        return out
    s = valid[0]
    if s + n > len(x):
        return out
    out[s + n - 1] = np.nanmean(x[s:s + n])
    a = 1.0 / n
    for i in range(s + n, len(x)):
        xi = x[i] if not np.isnan(x[i]) else 0.0
        out[i] = a * xi + (1 - a) * out[i - 1]
    return out


def _sma(x, n):
    return pd.Series(x).rolling(n).mean().to_numpy()


def _stdev(x, n):
    """ta.stdev is the population standard deviation."""
    return pd.Series(x).rolling(n).std(ddof=0).to_numpy()


def _true_range(h, l, c):
    pc = np.roll(c, 1)
    pc[0] = np.nan
    tr = np.nanmax(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)
    tr[0] = h[0] - l[0]
    return tr


def _atr(h, l, c, n=14):
    return _rma(_true_range(h, l, c), n)


def _dmi(h, l, c, n=14, sm=14):
    up = np.diff(h, prepend=np.nan)
    dn = -np.diff(l, prepend=np.nan)
    plus = np.where(np.isnan(up), np.nan, np.where((up > dn) & (up > 0), up, 0.0))
    minus = np.where(np.isnan(dn), np.nan, np.where((dn > up) & (dn > 0), dn, 0.0))
    trur = _rma(_true_range(h, l, c), n)
    pdi = 100 * _rma(plus, n) / trur
    mdi = 100 * _rma(minus, n) / trur
    s = pdi + mdi
    adx = 100 * _rma(np.abs(pdi - mdi) / np.where(s == 0, 1, s), sm)
    return pdi, mdi, adx


def regime_frame(nifty: pd.DataFrame, vix: pd.Series | None = None, p=None) -> pd.DataFrame:
    """Nifty phase at each daily close. Same rules as Final2's regime_frame."""
    p = _P if p is None else p
    nifty = _ohlc(nifty)
    if vix is not None:
        vix = _close_series(vix)
        if len(vix) == 0:
            vix = None
    h, l, c = (nifty[k].to_numpy(dtype=float) for k in ("High", "Low", "Close"))
    pdi, mdi, adx = _dmi(h, l, c)
    lr = np.log(c / np.roll(c, 1))
    lr[0] = np.nan
    rv = _stdev(lr, 20) * np.sqrt(252) * 100
    r = pd.DataFrame({
        "nC": c, "n20": _sma(c, 20), "n50": _sma(c, 50), "n200": _sma(c, 200),
        "adx": adx, "pdi": pdi, "mdi": mdi, "rv": rv,
    }, index=nifty.index)
    r["vix"] = vix.reindex(r.index).ffill() if vix is not None else np.nan
    panic = np.where(r.vix.isna(), (~r.rv.isna()) & (r.rv >= p["rvPanic"]), r.vix >= p["vixPanic"])
    down = (~r.n200.isna()) & (r.nC < r.n200)
    strong = ((~r.n200.isna()) & (r.nC > r.n20) & (r.nC > r.n50) & (r.n50 > r.n200)
              & (r.adx >= p["adxMin"]) & (r.pdi > r.mdi))
    reg = np.where(r.n200.isna(), "WARMUP", np.where(panic, "PANIC", np.where(
        down, "DOWN", np.where(strong, "STRONG_UP", "WEAK_UP_RANGE"))))
    r["regime"] = pd.Series(reg, index=r.index).astype(str)
    return r


def tag_on(stock, regime, day) -> TrendTag:
    """The gate on one stock on one day. `regime` is a regime_frame, or None."""
    if stock is None or regime is None or len(getattr(stock, "index", [])) == 0 or len(regime) == 0:
        return TrendTag(None, UNKNOWN, REASON_NO_MKT)
    if "regime" not in getattr(regime, "columns", []):
        return TrendTag(None, UNKNOWN, REASON_NO_MKT)
    stock = _ohlc(stock)
    aligned = regime.copy()
    aligned.index = _naive_index(aligned.index)
    aligned = aligned[~aligned.index.duplicated(keep="last")].sort_index()
    # Same join as request.security(..., gaps="off"): a stock session with no Nifty bar
    # keeps the previous phase. A phase that has not started yet counts as warmup.
    aligned = aligned.reindex(stock.index).ffill()
    aligned["regime"] = aligned["regime"].fillna("WARMUP")
    day = _as_day(day)
    if day not in stock.index:
        return TrendTag(None, UNKNOWN, REASON_NO_MKT)
    phase = str(aligned.loc[day, "regime"])
    # Warmup means the 200-day average is not available yet, not that the phase failed.
    # Leave the trade untagged so a short Nifty file is not stored as "not OK".
    if phase == "WARMUP":
        return TrendTag(None, UNKNOWN, REASON_WARMUP)
    if phase == "PANIC":
        return TrendTag(False, NOT_OK, REASON_VIX)
    if phase not in UP_PHASES:
        return TrendTag(False, NOT_OK, REASON_PHASE)
    c = stock["Close"].to_numpy(dtype=float)
    h = stock["High"].to_numpy(dtype=float) if "High" in stock.columns else c
    low = stock["Low"].to_numpy(dtype=float) if "Low" in stock.columns else c
    pos = stock.index.get_loc(day)
    if not isinstance(pos, (int, np.integer)):
        pos = int(np.flatnonzero(stock.index == day)[-1])
    sma200 = float(_sma(c, 200)[pos])
    atr_v = float(_atr(h, low, c, 14)[pos])
    if not np.isfinite(sma200) or not np.isfinite(atr_v):
        return TrendTag(False, NOT_OK, REASON_SHORT)
    if not (float(c[pos]) > sma200):
        return TrendTag(False, NOT_OK, REASON_DMA)
    return TrendTag(True, OK, REASON_OK)


def load_saved_market():
    """Nifty 50 daily bars and India VIX closes from the chart the desk already saves.

    Returns (nifty dataframe, vix series or None), or None when that file is missing.
    """
    try:
        from . import data
        bundle, _saved = data.load_cache("nifty_chart")
    except Exception:
        return None
    if not isinstance(bundle, dict):
        return None
    daily = bundle.get("daily")
    if not isinstance(daily, pd.DataFrame) or daily.empty:
        return None
    if not {"High", "Low", "Close"} <= set(daily.columns):
        return None
    vix = bundle.get("vix")
    if isinstance(vix, pd.DataFrame):
        vix = vix["Close"] if "Close" in vix.columns else vix.iloc[:, 0]
    if not isinstance(vix, pd.Series) or len(vix) == 0:
        vix = None
    return daily, vix


def label_rows(frame: pd.DataFrame, prices: dict, market, *,
               missing_reason: str = REASON_NO_MKT, setups=PULLBACK_SETUPS) -> pd.DataFrame:
    """Add 'Final2 trend' and 'Why' columns. Non-dip rows stay blank."""
    out = frame.copy() if frame is not None else pd.DataFrame()
    out["Final2 trend"] = ""
    out["Why"] = ""
    if out.empty:
        return out
    regime = None
    if market:
        try:
            regime = regime_frame(market[0], market[1] if len(market) > 1 else None)
        except Exception:
            regime = None
    has_setup = "setup" in out.columns
    has_side = "side" in out.columns
    for i, row in out.iterrows():
        if setups is not None:
            setup = row["setup"] if has_setup else None
            side = row["side"] if has_side else "long"
            if setup not in setups or side != "long":
                continue
        if regime is None:
            out.at[i, "Final2 trend"] = UNKNOWN
            out.at[i, "Why"] = missing_reason
            continue
        tag = tag_on((prices or {}).get(row["symbol"]), regime, row["date"])
        out.at[i, "Final2 trend"] = tag.label
        out.at[i, "Why"] = tag.reason
    return out


def fo_symbols() -> list[str]:
    """F&O names the paper bot uses: the Supabase list, then the local CSV."""
    try:
        from . import cloud
        client = cloud.client()
        if client is not None:
            syms = [str(r["symbol"]) for r in client.select("fo_lots") if r.get("symbol")]
            if syms:
                return syms
    except Exception:
        pass
    try:
        from . import fno
        return [str(s) for s in fno.load_lots()]
    except Exception:
        return []


def show_dip_picks(prices: dict, market, *, missing_reason: str = REASON_NO_MKT) -> None:
    """Today's dip-buy candidates with the tag. Does not place or hide a trade."""
    import streamlit as st

    from . import forward

    st.markdown("**Pullback picks (dip-buy)**")
    st.caption(
        "Paper trading only. These are the F&O names the paper bot looks at: above the 200-day average, "
        "with a 2-day RSI below 5, deepest dip first. Final2 trend OK means Nifty is in an up phase, "
        "India VIX is calm, and the stock closed above its 200-day average. "
        "The bot still places these trades under its current rules (at most 3 new names a day)."
    )
    syms = fo_symbols()
    if not syms:
        st.caption("No F&O list is loaded, so today's dip-buy list is empty. The tag still shows on RSI pullback rows above.")
        return
    try:
        picks = forward.dip_signals(prices, syms)
    except Exception as exc:
        st.caption(f"Dip-buy list could not be built ({type(exc).__name__}).")
        return
    if picks is None or len(picks) == 0:
        st.caption("No F&O stock is in a sharp dip above its 200-day average on the latest close.")
        return
    labelled = label_rows(picks, prices, market, missing_reason=missing_reason, setups=None)
    labelled = labelled.sort_values("rsi2")
    shown = labelled.head(15)
    cols = [c for c in ("symbol", "date", "rsi2", "entry", "Final2 trend", "Why") if c in shown.columns]
    st.dataframe(shown[cols], hide_index=True, width="stretch",
                 column_config={"rsi2": st.column_config.NumberColumn("RSI-2", format="%.1f"),
                                "entry": st.column_config.NumberColumn("Close", format="%.2f")})
    if len(labelled) > len(shown):
        st.caption(f"Showing the 15 deepest of {len(labelled)}.")


def _flag(value):
    """True / False / None from a stored cell. None means the trade was not tagged."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "t", "1", "yes"):
            return True
        if text in ("false", "f", "0", "no"):
            return False
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)) and value in (0, 1):
        return bool(value)
    return None


def _rupee(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if np.isfinite(number) else 0.0


def _bucket(rows: list[dict]) -> dict:
    closed = [r for r in rows if r.get("status") in CLOSED]
    opened = [r for r in rows if r.get("status") == "open"]
    wins = sum(1 for r in closed if _rupee(r.get("net_pnl")) > 0)
    closed_pnl = sum(_rupee(r.get("net_pnl")) for r in closed)
    open_pnl = sum(_rupee(r.get("net_pnl")) for r in opened)
    return {
        "count": len(rows), "closed": len(closed), "open": len(opened), "wins": wins,
        "win_rate": (wins / len(closed)) if closed else None,
        "pnl": closed_pnl + open_pnl, "closed_pnl": closed_pnl, "open_pnl": open_pnl,
    }


def split_trades(rows, book: str = DIP_BOOK) -> dict:
    """Count, win rate and P&L for tagged pullback trades. Untagged rows are left out."""
    rows = list(rows or [])
    stored = any(STORED_OK in r for r in rows)
    groups = {True: [], False: []}
    for row in rows:
        if row.get("book", book) != book or STORED_OK not in row:
            continue
        flag = _flag(row.get(STORED_OK))
        if flag is None:
            continue
        groups[flag].append(row)
    ok, bad = _bucket(groups[True]), _bucket(groups[False])
    return {"stored": stored, "tagged": ok["count"] + bad["count"], "ok": ok, "not_ok": bad}


def with_scores(trades, scored) -> list[dict]:
    """Copy trade rows and overlay status / net_pnl from the paper scorer."""
    by = {}
    for row in scored or []:
        try:
            by[int(row["trade_id"])] = row
        except (KeyError, TypeError, ValueError):
            continue
    out = []
    for trade in trades or []:
        row = dict(trade)
        try:
            scored_row = by.get(int(trade["id"])) if trade.get("id") is not None else None
        except (TypeError, ValueError):
            scored_row = None
        if scored_row:
            row["status"] = scored_row.get("status")
            row["net_pnl"] = scored_row.get("net_pnl")
        out.append(row)
    return out


def stored_label(value) -> str:
    flag = _flag(value)
    if flag is True:
        return OK
    if flag is False:
        return NOT_OK
    return "—"


def _inr(number: float) -> str:
    sign = "+" if number >= 0 else "−"
    return f"{sign}₹{abs(number):,.0f}"


def render_split(stats: dict) -> None:
    """The OK vs not-OK comparison on the Paper trading and End of day pages."""
    import streamlit as st

    st.subheader("Final2 trend tag on pullback trades")
    st.caption(
        "Paper trading only. Count, win rate and P&L cover pullback trades saved with this tag. "
        "Win rate uses closed trades. P&L adds open trades at the latest price on this page. "
        "Older pullback trades have no tag and stay out of both groups. "
        "The paper bot's entries, exits and position size stay on the rules it already uses."
    )
    if not stats.get("stored"):
        st.info(
            "The tag is not in the trade store yet. In the Supabase SQL editor, run sql/final2_trend.sql once "
            "(it only adds two empty columns). Until then the bot still places the same pullback trades, "
            "and the tag is shown on the ideas pages only."
        )
        return
    if not stats.get("tagged"):
        st.info("No pullback trade has been tagged yet. The next ones the bot places will carry the tag.")
        return
    cols = st.columns(2)
    for col, key, title in ((cols[0], "ok", OK), (cols[1], "not_ok", NOT_OK)):
        group = stats[key]
        rate = "—" if group["win_rate"] is None else f"{group['win_rate']:.0%}"
        col.metric(title, f"{group['count']} trades", f"{group['closed']} closed · win rate {rate}")
        extra = f" (open {_inr(group['open_pnl'])})" if group["open"] else ""
        col.write(f"P&L {_inr(group['pnl'])}{extra}")
