"""Forward-test paper book: trades ONE strategy mechanically, so its live record cannot be cherry-picked.

Book "fwd-momentum" trades "Momentum leaders (RS top 10%, trailing stop)":
  - Signals are taken from the latest completed session only (the strategy's own rules, incl. the
    breadth filter: no trades while fewer than 50% of Nifty 500 stocks are above their 200 DMA).
  - At most 3 new trades a day, strongest relative strength first; no second position in a held stock.
  - Risk 1% of the book (Rs 20,000 on Rs 20 lakh) per trade; stop 3 x ATR below the signal close,
    then a 3 x ATR trailing stop; exit after 60 sessions at the latest. Entry at the next session's open.
  - Total open exposure capped at 100% of capital (cash book, no leverage).
Trades are appended to paper_trades (append-only, unique per book/day/stock) and scored like any other.

Book "fwd-dip" trades the pullback rule found in the Nov 2026 research (66% hit rate on 5 years, but a
fading edge - which is exactly why it is being forward-tested and not published):
  - F&O stocks only. Signal: close above the 200 DMA and 2-day RSI below 5 (a sharp dip in an uptrend).
  - Entry at the next session's open. Exit at the next open after the first close above the 5-day average,
    or after 10 sessions. Emergency stop 4 x ATR below the signal close.
  - At most 3 new trades a day, deepest dip (lowest RSI) first; risk 1% of the book per trade at the stop;
    total open exposure capped at 100% of capital. In real trading this is a stock-futures trade; the paper
    book sizes it in shares so that every trade risks the same amount.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone

import numpy as np
import pandas as pd

from . import entry_context, final2_trend, snapshot, technicals

BOOK = "fwd-momentum"
SETUP = "Momentum leaders (RS top 10%, trailing stop)"
CAPITAL = 2_000_000
RISK = 0.01
MAX_NEW = 3
MAX_EXPOSURE = 1.0
IST = timezone(timedelta(hours=5, minutes=30))


def next_session(after: date) -> date:
    d = after + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def order_date(signal_day: date, now: datetime | None = None) -> date:
    """The first session whose open is still in the future (exchange holidays are handled by the scorer,
    which fills at the first trading bar on/after this date)."""
    now = (now or datetime.now(timezone.utc)).astimezone(IST)
    d = next_session(signal_day)
    while datetime.combine(d, time(9, 15), IST) <= now:
        d = next_session(d)
    return d


MAX_SIGNAL_AGE = 2      # sessions between the signal day and the trade day (1 normally, 2 across a holiday)


class StalePrices(RuntimeError):
    pass


def is_fresh(signal_day: date, trade_day: date) -> bool:
    """A signal may only be traded at the very next session's open (one exchange holiday allowed)."""
    return int(np.busday_count(pd.Timestamp(signal_day).date(), pd.Timestamp(trade_day).date())) <= MAX_SIGNAL_AGE


def check_fresh(prices: dict, now: datetime | None = None) -> None:
    """Refuse to trade when the price refresh failed and the saved prices are days old: yesterday's 'latest
    session' would otherwise be traded again as if it were new."""
    last = max((df.index[-1] for df in prices.values() if len(df)), default=None)
    if last is None:
        return                                      # nothing loaded: the plans find no signals anyway
    last = pd.Timestamp(last).date()
    trade_day = order_date(last, now)
    if not is_fresh(last, trade_day):
        raise StalePrices(f"latest prices are of {last:%d %b %Y}, too old to trade on {trade_day:%d %b %Y} "
                          "- no new trades placed")


def _book_state(existing: list[dict], book: str, prices: dict) -> tuple[set, float]:
    """(stocks currently held or on order, rupee exposure) for one book."""
    mine = [t for t in existing if t.get("book") == book]
    live = {r["trade_id"] for r in snapshot.evaluate_paper(mine, prices) if r["status"] in ("open", "pending")}
    mine = [t for t in mine if t["id"] in live]
    return {t["symbol"] for t in mine}, sum(float(t["entry"]) * int(t["qty"]) for t in mine)


def _size(signals, book: str, existing: list[dict], prices: dict, stop_atr: float, now, make) -> list[dict]:
    """The books' shared rules: skip held stocks and stale signals, at most MAX_NEW a day, 1% risk at the
    stop, total exposure capped. `make(r, trade_date, qty, risk_per_share)` builds the trade row."""
    held, exposure = _book_state(existing, book, prices)
    out = []
    for r in signals.itertuples():
        if len(out) >= MAX_NEW:
            break
        trade_day = order_date(r.date, now)
        risk_per_share = stop_atr * float(r.atr)
        if r.symbol in held or not is_fresh(r.date, trade_day) or not (risk_per_share > 0 and math.isfinite(risk_per_share)):
            continue
        qty = int(CAPITAL * RISK // risk_per_share)
        value = qty * float(r.entry)
        if qty <= 0 or exposure + value > MAX_EXPOSURE * CAPITAL:
            continue
        exposure += value
        out.append(make(r, trade_day.isoformat(), qty, risk_per_share))
    return out


def _rejected_columns(exc: BaseException) -> list[str]:
    """Optional journal columns named in a PostgREST 'column not found' error."""
    text = str(exc).lower()
    named = [k for k in entry_context.OPTIONAL_KEYS if k in text]
    if any(k.startswith("final2_trend") for k in named):
        named = list(dict.fromkeys([*named, "final2_trend_ok", "final2_trend_note"]))
    return named


def _write(client, rows: list[dict], existing: list[dict]) -> list[dict]:
    """Append the planned trades, skipping any already written (safe to run twice).

    Rows may carry the Final2 tag and an entry_context snapshot. If a column is not
    in the table yet, that field is left off and the trade is still saved.
    """
    done = {(t["book"], str(t["trade_date"]), t["symbol"]) for t in existing}
    rows = [r for r in rows if (r["book"], r["trade_date"], r["symbol"]) not in done]
    if not rows:
        return rows
    payload = rows
    stored = None
    for _ in range(4):
        try:
            stored = client.insert("paper_trades", payload)
            break
        except Exception as exc:
            drop = _rejected_columns(exc)
            if not drop:
                raise
            nxt = [{k: v for k, v in r.items() if k not in drop} for r in payload]
            if nxt == payload:
                raise
            payload = nxt
    else:
        stored = client.insert("paper_trades", payload)
    entry_context.store_inserted(client, rows, stored if isinstance(stored, list) else None)
    return rows


def _trend_regime(trend):
    """regime_frame for a (nifty, vix) pair. None when the saved Nifty chart is missing.

    A failure here must not stop the pullback book: the tag is display-only.
    """
    try:
        if trend is None:
            trend = final2_trend.load_saved_market()
        if not trend:
            return None
        vix = trend[1] if len(trend) > 1 else None
        return final2_trend.regime_frame(trend[0], vix)
    except Exception:
        return None


def plan(prices: dict, existing: list[dict], now: datetime | None = None) -> list[dict]:
    """New trades for today, without writing anything (pure: easy to test)."""
    sig = technicals.scan(prices, [SETUP], lookback_days=1, allow_short=False)
    if sig.empty:
        return []
    ex = technicals.exit_rule(SETUP)
    pack = entry_context.prepare(prices)

    def make(r, trade_date, qty, risk_per_share):
        row = {
            "trade_date": trade_date, "book": BOOK, "symbol": r.symbol, "segment": "swing",
            "side": "long", "entry_type": "open", "entry": round(float(r.entry), 2),
            "stop": round(float(r.entry) - risk_per_share, 2), "target": round(float(r.entry) + 3 * risk_per_share, 2),
            "qty": qty, "horizon_days": int(ex["max_hold"]), "trail_atr": float(ex["atr_mult"]),
            "setup": SETUP, "grade": "forward test",
            "rationale": (f"Signal {r.date}: relative strength top {100 - 100 * float(r.rs_pct):.0f}% of Nifty 500, "
                          f"above 50 DMA, market breadth healthy. Risk Rs {qty * risk_per_share:,.0f} (1%). "
                          f"Exit: 3x ATR trailing stop, max 60 sessions."),
        }
        return entry_context.apply(row, pack, prices, r.date, trade_date, rs_pct=getattr(r, "rs_pct", None))
    return _size(sig.sort_values("rs_pct", ascending=False), BOOK, existing, prices, float(ex["atr_mult"]), now, make)


DIP_BOOK = "fwd-dip"
DIP_SETUP = "Pullback in uptrend (RSI-2 below 5, F&O stocks)"
DIP_RSI, DIP_STOP_ATR, DIP_HOLD = 5.0, 4.0, 10


def dip_signals(prices: dict, fo_symbols) -> pd.DataFrame:
    """Stocks whose LATEST bar is a pullback signal: close above the 200 DMA and RSI(2) below 5."""
    rows = []
    for sym in fo_symbols:
        df = prices.get(sym)
        if df is None or len(df) < 210:
            continue
        c = df["Close"]
        rsi2, dma200, atr = technicals.rsi(c, 2).iloc[-1], c.rolling(200).mean().iloc[-1], technicals.atr(df).iloc[-1]
        if c.iloc[-1] > dma200 and rsi2 < DIP_RSI and atr > 0 and math.isfinite(atr):
            rows.append({"date": df.index[-1].date(), "symbol": sym, "entry": float(c.iloc[-1]),
                         "atr": float(atr), "rsi2": float(rsi2)})
    return pd.DataFrame(rows)


def dip_plan(prices: dict, existing: list[dict], fo_symbols, now: datetime | None = None,
             trend=None) -> list[dict]:
    """Same trades as before. `trend` is an optional (nifty, vix) pair used only to label each row.

    The label is not a filter: a 'not OK' dip is still sized and written.
    """
    sig = dip_signals(prices, fo_symbols)
    if sig.empty:
        return []
    regime = _trend_regime(trend)
    pack = entry_context.prepare(prices, market=trend, load_market=trend is None)

    def make(r, trade_date, qty, risk_per_share):
        row = {
            "trade_date": trade_date, "book": DIP_BOOK, "symbol": r.symbol,
            "segment": "fno", "side": "long", "entry_type": "open", "entry": round(r.entry, 2),
            "stop": round(r.entry - risk_per_share, 2), "target": round(r.entry + risk_per_share, 2),
            "qty": qty, "horizon_days": DIP_HOLD, "exit_rule": "sma5", "setup": DIP_SETUP, "grade": "forward test",
            "rationale": (f"Signal {r.date}: above 200 DMA, 2-day RSI {r.rsi2:.1f}. Risk Rs {qty * risk_per_share:,.0f} "
                          f"(1%) at a 4x ATR emergency stop. Exit: next open after the first close above the "
                          f"5-day average, max {DIP_HOLD} sessions. Target shown is a reference only."),
        }
        if regime is not None:
            try:
                tag = final2_trend.tag_on(prices.get(r.symbol), regime, r.date)
            except Exception:
                tag = None
            if tag is not None and tag.ok is not None:
                row[final2_trend.STORED_OK] = bool(tag.ok)
                row[final2_trend.STORED_NOTE] = tag.reason
        return entry_context.apply(row, pack, prices, r.date, trade_date)
    return _size(sig.sort_values("rsi2"), DIP_BOOK, existing, prices, DIP_STOP_ATR, now, make)


def run_dip(client, prices: dict, now: datetime | None = None) -> list[dict]:
    """Plan and write today's pullback-book trades. Safe to run twice."""
    check_fresh(prices, now)
    existing = client.select("paper_trades", {"order": "id.asc"})
    return _write(client, dip_plan(prices, existing, [r["symbol"] for r in client.select("fo_lots")], now), existing)


def run(client, prices: dict, now: datetime | None = None) -> list[dict]:
    """Plan and write today's forward-test trades. Safe to run twice: duplicates are skipped."""
    check_fresh(prices, now)
    existing = client.select("paper_trades", {"order": "id.asc"})
    return _write(client, plan(prices, existing, now), existing)
