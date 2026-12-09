"""Snapshot of the conditions at a paper trade's entry, and the monthly review of those snapshots.

Nothing here chooses a trade, a size, or an exit. The paper bot keeps its current rules.
Risk limits (1% per trade, and the stops) are not a suggestion.

Paper trading only. Not investment advice.
"""
from __future__ import annotations

import calendar
import json

import numpy as np
import pandas as pd

from . import final2_trend, technicals

MIN_BUCKET = 15
JOURNAL_TABLE = "paper_entry_journal"
RULE_NOTE = (
    "This review only suggests what to look at. A rule changes only after a backtest on data it has not seen, "
    "then a paper-trading period, and only if you approve it. Risk limits never change: 1% of the book per trade, "
    "and the stops. This page does not change what the bot trades. Paper trading only. Not investment advice."
)
LESSON_THIN = (
    "Not enough trades yet to name a best or worst group. A group needs at least 15 closed trades."
)
OPTIONAL_KEYS = ("final2_trend_ok", "final2_trend_note", "entry_context")

_IST = "Asia/Kolkata"


def _num(value, places=2):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(number):
        return None
    return round(number, places)


def _as_date(value):
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return None
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_convert(_IST).tz_localize(None)
    return ts.normalize()


def _naive_index(index) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(pd.to_datetime(index))
    if idx.tz is not None:
        idx = idx.tz_convert(_IST).tz_localize(None)
    return idx.normalize()


def _bars(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or len(getattr(df, "index", [])) == 0:
        return None
    out = df.copy()
    out.index = _naive_index(out.index)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    for col in ("Open", "High", "Low", "Close", "Volume"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    return out


def _on_or_before(df: pd.DataFrame, day) -> pd.Timestamp | None:
    day = _as_date(day)
    if day is None or df is None:
        return None
    prev = df[df.index <= day]
    if prev.empty:
        return None
    return prev.index[-1]


def _entry_bar(df: pd.DataFrame, trade_date) -> pd.Timestamp | None:
    day = _as_date(trade_date)
    if day is None or df is None:
        return None
    nxt = df[df.index >= day]
    if nxt.empty:
        return None
    return nxt.index[0]


def _gap(df: pd.DataFrame | None, trade_date):
    """Open versus the previous close, in percent. None when that bar is not saved yet."""
    df = _bars(df)
    entry = _entry_bar(df, trade_date) if df is not None else None
    if entry is None:
        return None
    pos = df.index.get_loc(entry)
    if not isinstance(pos, (int, np.integer)) or pos < 1:
        return None
    prev = float(df["Close"].iloc[int(pos) - 1])
    opened = float(df["Open"].iloc[int(pos)])
    if not (prev > 0 and np.isfinite(opened) and np.isfinite(prev)):
        return None
    return round((opened / prev - 1.0) * 100, 4)


def _sectors(universe) -> dict:
    if isinstance(universe, dict):
        return {str(k): (None if v is None else str(v)) for k, v in universe.items()}
    if universe is None:
        try:
            from . import data
            universe = data.load_universe()
        except Exception:
            return {}
    if isinstance(universe, pd.DataFrame) and {"symbol", "industry"} <= set(universe.columns):
        return {str(s): (None if pd.isna(ind) else str(ind))
                for s, ind in zip(universe["symbol"], universe["industry"])}
    return {}


def prepare(prices, market=None, universe=None, *, load_market: bool = True) -> dict:
    """Shared Nifty phase, relative-strength panel and sector map for a batch of trades."""
    if market is None and load_market:
        try:
            market = final2_trend.load_saved_market()
        except Exception:
            market = None
    regime = None
    if market:
        try:
            vix = market[1] if len(market) > 1 else None
            regime = final2_trend.regime_frame(market[0], vix)
        except Exception:
            regime = None
    try:
        feats = technicals.market_features(prices) if prices else {}
    except Exception:
        feats = {}
    return {"feats": feats or {}, "regime": regime, "sectors": _sectors(universe)}


def _rs_rank(pack, symbol, day, rs_pct):
    frame = (pack or {}).get("feats", {}).get(symbol)
    if frame is not None and "rs_pct" in getattr(frame, "columns", []):
        f = frame.copy()
        f.index = _naive_index(f.index)
        f = f[~f.index.duplicated(keep="last")]
        if day in f.index and pd.notna(f.loc[day, "rs_pct"]):
            return _num(float(f.loc[day, "rs_pct"]) * 100, 1)
    number = _num(rs_pct, 4)
    if number is None:
        return None
    if number <= 1:
        number *= 100
    return round(number, 1)


def _market_row(regime, day):
    if regime is None or len(regime) == 0:
        return None, None
    aligned = regime.copy()
    aligned.index = _naive_index(aligned.index)
    aligned = aligned[~aligned.index.duplicated(keep="last")].sort_index()
    prev = aligned[aligned.index <= day]
    if prev.empty:
        return None, None
    row = prev.iloc[-1]
    phase = row["regime"] if "regime" in aligned.columns else None
    phase = None if pd.isna(phase) else str(phase)
    vix = _num(row["vix"], 2) if "vix" in aligned.columns else None
    return phase, vix


def build(symbol, prices, *, trade_date, signal_date=None, book=None, strategy=None,
          pack=None, rs_pct=None, require_price: bool = False) -> dict | None:
    """Conditions for one trade. Indicators use the signal day when we have it, else the entry day."""
    trade_day = _as_date(trade_date)
    stock = _bars((prices or {}).get(symbol))
    indicator_day = _on_or_before(stock, signal_date if signal_date is not None else trade_date)
    if indicator_day is None and require_price:
        return None
    weekday = calendar.day_name[trade_day.weekday()] if trade_day is not None else None
    ctx = {
        "book": book,
        "strategy": strategy,
        "symbol": symbol,
        "entry_date": trade_day.date().isoformat() if trade_day is not None else None,
        "indicator_date": indicator_day.date().isoformat() if indicator_day is not None else None,
        "weekday": weekday,
        "sector": (pack or {}).get("sectors", {}).get(str(symbol)),
        "nifty_phase": None,
        "india_vix": None,
        "final2_trend_ok": None,
        "final2_trend_reason": None,
        "final2_trend": None,
        "close": None,
        "above_dma20": None,
        "above_dma50": None,
        "above_dma200": None,
        "dma20": None,
        "dma50": None,
        "dma200": None,
        "rsi2": None,
        "rsi14": None,
        "atr_pct": None,
        "volume_vs_20d": None,
        "rs_rank": None,
        "gap_at_open": _gap(stock, trade_date) if stock is not None else None,
    }
    regime = (pack or {}).get("regime")
    phase, vix = _market_row(regime, indicator_day or trade_day) if (indicator_day is not None or trade_day is not None) else (None, None)
    ctx["nifty_phase"] = phase
    ctx["india_vix"] = vix
    if stock is not None and indicator_day is not None and regime is not None:
        try:
            tag = final2_trend.tag_on(stock, regime, indicator_day)
            ctx["final2_trend_ok"] = tag.ok
            ctx["final2_trend_reason"] = tag.reason
            ctx["final2_trend"] = tag.label
        except Exception:
            pass
    elif regime is None:
        ctx["final2_trend"] = final2_trend.UNKNOWN
        ctx["final2_trend_reason"] = final2_trend.REASON_NO_MKT
    if stock is None or indicator_day is None:
        return ctx
    close = stock["Close"]
    px = float(close.loc[indicator_day])
    ctx["close"] = _num(px, 2)
    for n, key, flag in ((20, "dma20", "above_dma20"), (50, "dma50", "above_dma50"), (200, "dma200", "above_dma200")):
        avg = technicals.sma(close, n).loc[indicator_day]
        ctx[key] = _num(avg, 2)
        ctx[flag] = None if ctx[key] is None or not np.isfinite(px) else bool(px > float(avg))
    ctx["rsi2"] = _num(technicals.rsi(close, 2).loc[indicator_day], 2)
    ctx["rsi14"] = _num(technicals.rsi(close, 14).loc[indicator_day], 2)
    atr = technicals.atr(stock).loc[indicator_day]
    if np.isfinite(px) and px != 0 and pd.notna(atr):
        ctx["atr_pct"] = _num(float(atr) / px * 100, 2)
    vol = stock["Volume"] if "Volume" in stock.columns else None
    if vol is not None:
        base = vol.rolling(20).mean().loc[indicator_day]
        now = vol.loc[indicator_day]
        if pd.notna(base) and float(base) > 0 and pd.notna(now):
            ctx["volume_vs_20d"] = _num(float(now) / float(base), 3)
    ctx["rs_rank"] = _rs_rank(pack, symbol, indicator_day, rs_pct)
    return ctx


def apply(row: dict, pack, prices, signal_date, trade_date, rs_pct=None) -> dict:
    """Add entry_context to a planned trade. Leaves size, stop and dates alone."""
    try:
        ctx = build(row.get("symbol"), prices, trade_date=trade_date, signal_date=signal_date,
                    book=row.get("book"), strategy=row.get("setup"), pack=pack, rs_pct=rs_pct)
    except Exception:
        return row
    if not ctx:
        return row
    row["entry_context"] = ctx
    if final2_trend.STORED_OK not in row and ctx.get("final2_trend_ok") is not None:
        row[final2_trend.STORED_OK] = bool(ctx["final2_trend_ok"])
        row[final2_trend.STORED_NOTE] = ctx.get("final2_trend_reason") or ""
    return row


def _ctx(row) -> dict | None:
    raw = row.get("entry_context")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict) or not raw:
        return None
    return raw


def work_token(trades) -> tuple:
    """Identity of the rows that still need a snapshot or an open-gap. Used to avoid repeat work."""
    out = []
    for trade in trades or []:
        ctx = _ctx(trade) if isinstance(trade, dict) else None
        gap = None if ctx is None else ctx.get("gap_at_open")
        out.append((trade.get("id") if isinstance(trade, dict) else None, ctx is not None, gap))
    return tuple(out)


def backfill_rows(trades, prices, universe=None, market=None) -> dict:
    """Snapshots for trades that have none, and the open-gap once that bar exists.

    A trade with no price bar on or before the entry date is left out.
    """
    pending = []
    for trade in trades or []:
        if not isinstance(trade, dict) or trade.get("id") is None:
            continue
        current = _ctx(trade)
        if current is None or current.get("gap_at_open") is None:
            pending.append(trade)
    if not pending:
        return {"updates": [], "filled": 0, "left_out": 0, "left_out_symbols": []}
    pack = prepare(prices, market=market, universe=universe, load_market=market is None)
    updates, left = [], []
    for trade in pending:
        current = _ctx(trade)
        symbol = trade.get("symbol")
        if current is None:
            built = build(symbol, prices, trade_date=trade.get("trade_date"), signal_date=None,
                          book=trade.get("book"), strategy=trade.get("setup"), pack=pack, require_price=True)
            if built is None:
                left.append(symbol)
            else:
                updates.append({"id": trade["id"], "entry_context": built})
            continue
        if current.get("gap_at_open") is None:
            gap = _gap((prices or {}).get(symbol), trade.get("trade_date"))
            if gap is not None:
                merged = dict(current)
                merged["gap_at_open"] = gap
                updates.append({"id": trade["id"], "entry_context": merged})
    return {"updates": updates, "filled": len(updates), "left_out": len(left), "left_out_symbols": left}


def apply_memory(trades, updates) -> None:
    """Copy newly built snapshots onto the in-memory rows for this page view."""
    by = {item["id"]: item["entry_context"] for item in updates or []}
    for trade in trades or []:
        if trade.get("id") in by:
            trade["entry_context"] = by[trade["id"]]


def with_results(trades, scored) -> list[dict]:
    """Overlay the scorer's status, P&L and exit date onto the trade rows."""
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
            row["exit_date"] = scored_row.get("exit_date")
        out.append(row)
    return out


def months(rows) -> list[str]:
    """YYYY-MM values for closed trades, newest first."""
    found = set()
    for row in rows or []:
        if row.get("status") not in final2_trend.CLOSED:
            continue
        day = _as_date(row.get("exit_date"))
        if day is not None:
            found.add(f"{day.year:04d}-{day.month:02d}")
    return sorted(found, reverse=True)


def _problem(exc: BaseException) -> str | None:
    """Classify a journal storage error. None means it is not a journal-table problem."""
    text = str(exc).lower()
    if "append-only" in text or "update blocked" in text or "p0001" in text:
        return "blocked"
    missing = ("schema cache" in text or "could not find" in text or "pgrst205" in text
               or "does not exist" in text or "404" in text)
    if JOURNAL_TABLE in text and missing:
        return "missing"
    if "relation" in text and "paper_entry_journal" in text:
        return "missing"
    return None


def _as_context(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw if isinstance(raw, dict) and raw else None


def load_journal(client) -> tuple[dict, str]:
    """{trade_id: snapshot} from the journal table. Never updates anything."""
    try:
        rows = client.select(JOURNAL_TABLE, {"select": "trade_id,entry_context"})
    except Exception as exc:
        kind = _problem(exc)
        return {}, kind or "error"
    out = {}
    for row in rows or []:
        try:
            trade_id = int(row["trade_id"])
        except (KeyError, TypeError, ValueError):
            continue
        ctx = _as_context(row.get("entry_context"))
        if ctx:
            out[trade_id] = ctx
    return out, "ok"


def overlay_journal(trades, journal: dict) -> None:
    """Use the journal snapshot on the in-memory row. Does not write to the trade table."""
    for trade in trades or []:
        try:
            trade_id = int(trade["id"]) if trade.get("id") is not None else None
        except (TypeError, ValueError):
            trade_id = None
        ctx = journal.get(trade_id) if trade_id is not None else None
        if not ctx:
            continue
        trade["entry_context"] = ctx
        if trade.get(final2_trend.STORED_OK) is None and ctx.get("final2_trend_ok") is not None:
            trade[final2_trend.STORED_OK] = ctx["final2_trend_ok"]
            trade[final2_trend.STORED_NOTE] = ctx.get("final2_trend_reason") or ""


def save_journal(client, updates) -> str:
    """Insert snapshots into the journal table. Never updates paper_trades or the idea book.

    A later gap fill is an upsert on this table only. Returns 'ok', 'missing', 'blocked', 'empty', or 'error'.
    """
    if not updates:
        return "empty"
    rows = []
    for item in updates:
        try:
            trade_id = int(item["id"])
        except (KeyError, TypeError, ValueError):
            continue
        ctx = item.get("entry_context")
        if not isinstance(ctx, dict):
            continue
        rows.append({"trade_id": trade_id, "entry_context": ctx})
    if not rows:
        return "empty"
    try:
        client.insert(JOURNAL_TABLE, rows, upsert_on="trade_id")
    except Exception as exc:
        return _problem(exc) or "error"
    return "ok"


def store_inserted(client, planned, stored) -> str:
    """After a successful paper_trades INSERT, copy each snapshot into the journal. Failures are ignored."""
    by_key = {}
    for row in stored or []:
        if isinstance(row, dict):
            by_key[(str(row.get("book")), str(row.get("trade_date")), row.get("symbol"))] = row
    updates = []
    for row in planned or []:
        ctx = row.get("entry_context") if isinstance(row, dict) else None
        if not isinstance(ctx, dict):
            continue
        saved = by_key.get((str(row.get("book")), str(row.get("trade_date")), row.get("symbol")))
        trade_id = (saved or {}).get("id", row.get("id"))
        if trade_id is None:
            continue
        updates.append({"id": trade_id, "entry_context": ctx})
    try:
        return save_journal(client, updates)
    except Exception as exc:
        return _problem(exc) or "error"


def remember(client, trades, prices) -> dict:
    """Fill missing snapshots in memory and insert them into the journal table.

    Does not update paper_trades or the idea book. Never raises: a missing journal table
    leaves the visit with in-memory snapshots only.
    """
    journal, status = load_journal(client)
    if status == "ok":
        overlay_journal(trades, journal)
    report = backfill_rows(trades, prices)
    apply_memory(trades, report["updates"])
    if status == "missing":
        report["saved"] = "missing"
        return report
    if status == "blocked":
        report["saved"] = "blocked"
        return report
    if status == "error":
        report["saved"] = "error"
        return report
    report["saved"] = save_journal(client, report["updates"])
    return report


def _vix_bucket(value):
    number = _num(value, 4)
    if number is None:
        return None
    if number < 15:
        return "VIX under 15"
    if number <= 20:
        return "VIX 15 to 20"
    return "VIX over 20"


def _rsi_bucket(value, name, edges):
    number = _num(value, 4)
    if number is None:
        return None
    low, mid = edges
    if number < low:
        return f"{name} under {low:g}"
    if number < mid:
        return f"{name} {low:g} to {mid:g}"
    if name == "RSI(14)" and number < 70:
        return f"{name} {mid:g} to 70"
    if name == "RSI(2)" and number < 50:
        return f"{name} {mid:g} to 50"
    return f"{name} over {70 if name == 'RSI(14)' else 50}"


def _buckets_for(ctx: dict) -> list[str]:
    names = []
    vix = _vix_bucket(ctx.get("india_vix"))
    if vix:
        names.append(vix)
    trend = ctx.get("final2_trend_ok")
    if trend is True:
        names.append("Final2 trend OK")
    elif trend is False:
        names.append("Final2 trend not OK")
    for key, above, below in (
        ("above_dma20", "Above 20-DMA", "Below 20-DMA"),
        ("above_dma50", "Above 50-DMA", "Below 50-DMA"),
        ("above_dma200", "Above 200-DMA", "Below 200-DMA"),
    ):
        if key not in ctx or ctx.get(key) is None:
            continue
        names.append(above if ctx[key] else below)
    rsi14 = _rsi_bucket(ctx.get("rsi14"), "RSI(14)", (30, 50))
    rsi2 = _rsi_bucket(ctx.get("rsi2"), "RSI(2)", (5, 20))
    if rsi14:
        names.append(rsi14)
    if rsi2:
        names.append(rsi2)
    sector = ctx.get("sector")
    if sector:
        names.append(str(sector))
    weekday = ctx.get("weekday")
    if weekday:
        names.append(str(weekday))
    return names


def _pack(name, pnls: list[float]) -> dict:
    wins = sum(1 for p in pnls if p > 0)
    total = float(sum(pnls))
    count = len(pnls)
    return {
        "name": name,
        "count": count,
        "wins": wins,
        "win_rate": (wins / count) if count else None,
        "pnl": total,
        "avg_pnl": (total / count) if count else None,
        "note": "not enough trades yet" if count < MIN_BUCKET else "",
    }


def review(rows, month: str | None = None) -> dict:
    """Win rate and P&L overall, then by entry-condition bucket.

    `month` is 'YYYY-MM'. None means all closed trades. Open trades are left out.
    Buckets under 15 trades are shown but not treated as a lesson.
    """
    closed = []
    for row in rows or []:
        if row.get("status") not in final2_trend.CLOSED:
            continue
        if month is not None:
            stamp = _as_date(row.get("exit_date"))
            if stamp is None or f"{stamp.year:04d}-{stamp.month:02d}" != month:
                continue
        closed.append(row)
    pnls = [_num(r.get("net_pnl"), 4) or 0.0 for r in closed]
    wins = sum(1 for p in pnls if p > 0)
    total = float(sum(pnls))
    count = len(closed)
    groups: dict[str, list[float]] = {}
    left_out = 0
    useful = ("india_vix", "final2_trend_ok", "above_dma200", "above_dma50", "above_dma20",
              "rsi14", "rsi2", "sector", "weekday")
    for row, pnl in zip(closed, pnls):
        ctx = _ctx(row)
        if ctx is None or not any(ctx.get(k) is not None for k in useful):
            left_out += 1
            continue
        for name in _buckets_for(ctx):
            groups.setdefault(name, []).append(pnl)
    buckets = [_pack(name, vals) for name, vals in groups.items()]
    buckets.sort(key=lambda b: (-b["count"], b["name"]))
    qualified = [b for b in buckets if b["count"] >= MIN_BUCKET]
    qualified.sort(key=lambda b: (b["avg_pnl"], b["win_rate"] if b["win_rate"] is not None else 0, b["name"]))
    if len(qualified) < 2:
        worst, best = [], []
        lesson = LESSON_THIN
    else:
        keep = min(3, len(qualified) // 2)
        worst = qualified[:keep]
        best = list(reversed(qualified[-keep:]))
        lesson = " ".join(
            [_line("Weakest", b) for b in worst] + [_line("Strongest", b) for b in best]
        )
    return {
        "overall": {
            "count": count,
            "wins": wins,
            "win_rate": (wins / count) if count else None,
            "pnl": total,
            "avg_pnl": (total / count) if count else None,
        },
        "buckets": buckets,
        "worst": worst,
        "best": best,
        "lesson": lesson,
        "left_out": left_out,
        "month": month,
    }


def _line(kind: str, bucket: dict) -> str:
    rate = "—" if bucket["win_rate"] is None else f"{bucket['win_rate']:.0%}"
    return (f"{kind}: {bucket['name']} — {bucket['count']} trades, {rate} winners, "
            f"average P&L {_inr(bucket['avg_pnl'])}.")


def _inr(number) -> str:
    value = _num(number, 0)
    if value is None:
        return "—"
    sign = "+" if value >= 0 else "−"
    return f"{sign}₹{abs(value):,.0f}"


def render_review(result: dict) -> None:
    """Draw the monthly review. The caller has already chosen the month."""
    import streamlit as st

    overall = result["overall"]
    rate = "—" if overall["win_rate"] is None else f"{overall['win_rate']:.0%}"
    cols = st.columns(3)
    cols[0].metric("Closed trades", f"{overall['count']}")
    cols[1].metric("Win rate", rate)
    cols[2].metric("P&L", _inr(overall["pnl"]))
    if result["left_out"]:
        st.caption(f"{result['left_out']} closed trades have no entry snapshot and are left out of the groups below.")
    if result["worst"] or result["best"]:
        st.subheader("What stands out")
        for bucket in result["worst"]:
            st.warning(_line("Weakest", bucket))
        for bucket in result["best"]:
            st.success(_line("Strongest", bucket))
    else:
        st.info(result["lesson"])
    st.subheader("By entry condition")
    if not result["buckets"]:
        st.caption("No grouped conditions yet.")
        return
    frame = pd.DataFrame(result["buckets"])
    frame["win_rate"] = frame["win_rate"].apply(lambda v: None if v is None or pd.isna(v) else v)
    show = frame.rename(columns={"name": "Condition", "count": "Trades", "win_rate": "Win rate",
                                 "avg_pnl": "Average P&L ₹", "note": "Read"})
    st.dataframe(show[["Condition", "Trades", "Win rate", "Average P&L ₹", "Read"]], hide_index=True,
                 width="stretch",
                 column_config={"Win rate": st.column_config.NumberColumn(format="percent"),
                                "Average P&L ₹": st.column_config.NumberColumn(format="%.0f"),
                                "Trades": st.column_config.NumberColumn(format="%d")})
