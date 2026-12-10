"""One board of every open position: paper books, the condor, and the office laptop.

The rupee P&L on a paper trade is the same number the Paper trading page shows
(fill, 0.1% cost, and a Kotak live mark when the relay is fresh). This module
only reads. It never updates paper_trades or the idea book.

Paper trading only. Not investment advice.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import final2_trend, live, snapshot

IST = timezone(timedelta(hours=5, minutes=30))
STALE_MINUTES = 15
LAPTOP_TABLE = "laptop_positions"
LAPTOP_NOTE = (
    "Laptop positions are not set up yet. Run the SQL file sql/laptop_positions.sql once in Supabase. "
    "Your paper positions are still shown below."
)
LAPTOP_UNREADABLE = (
    "Laptop positions could not be read just now. Your paper positions are still shown below."
)

BOOK_LABELS = {
    "fwd-chris": "Chris swing — main test",
    "claude": "Main",
    "fwd-momentum": "Forward test Momentum",
    "fwd-dip": "Forward test Pullbacks",
    "fwd-condor": "Nifty weekly condor",
}
BOOK_ORDER = list(BOOK_LABELS)
CLOSED = {
    "target", "stop", "trail stop", "expired", "exit signal",
    "stop (squared off)", "trail stop (squared off)", "target (squared off)",
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
CHIPS = ("Near stop", "Stop at cost", "Above 1.5R — consider trailing", "Target hit", "OK")


@dataclass
class Position:
    book: str
    book_label: str
    symbol: str
    side: str
    qty: float
    entry_date: date | None
    entry: float | None
    price: float | None
    stop: float | None
    target: float | None
    unrealised_pnl: float | None
    unrealised_pct: float | None
    r_multiple: float | None
    days_held: int | None
    status: str
    final2: str | None
    pnl_today: float | None
    capital_at_risk: float
    source: str
    note: str | None = None
    indicators: tuple = ()


@dataclass
class BookSummary:
    book: str
    book_label: str
    open_count: int = 0
    open_pnl: float = 0.0
    open_pnl_today: float = 0.0
    booked_month: float = 0.0
    booked_all: float = 0.0
    capital_at_risk: float = 0.0


@dataclass
class Totals:
    open_pnl_today: float
    open_pnl: float
    booked_month: float
    booked_all: float
    open_count: int
    capital_at_risk: float


@dataclass
class PriceFeed:
    source: str
    banner: str | None
    as_of_text: str
    session: date | None
    prices: dict = field(default_factory=dict)
    prev_closes: dict = field(default_factory=dict)
    live_frame: pd.DataFrame = field(default_factory=pd.DataFrame)

    def price(self, symbol: str) -> float | None:
        return self.prices.get(symbol)

    def prev_close(self, symbol: str) -> float | None:
        return self.prev_closes.get(symbol)


@dataclass
class Board:
    positions: list
    totals: Totals
    books: list
    banner: str | None
    as_of_text: str
    laptop_note: str | None
    source: str
    demo: bool = False


def book_label(book) -> str:
    text = _text(book)
    if not text:
        return BOOK_LABELS["claude"]
    return BOOK_LABELS.get(text, text)


def market_hours(now: datetime | None = None) -> bool:
    """Weekdays 9:15–15:30 IST. Weekends are closed. A holiday still counts as the clock says."""
    now = _as_ist(now)
    if now.weekday() >= 5:
        return False
    return (9, 15) <= (now.hour, now.minute) <= (15, 30)


def unrealised(side, qty, entry, price, *, cost_per_side: float = 0.0):
    """(rupees, percent). Percent is the rupee result divided by entry value.

    An open trade is charged the entry-side cost only, matching the paper scorer.
    """
    qty_n, entry_n, price_n = _num(qty), _num(entry), _num(price)
    if qty_n is None or entry_n is None or price_n is None:
        return None, None
    sign = _sign(side)
    gross = (price_n - entry_n) * qty_n * sign
    rupees = gross - cost_per_side * entry_n * qty_n
    pct = rupees / (entry_n * qty_n) if entry_n and qty_n else None
    return rupees, pct


def r_multiple(side, price, entry, initial_stop, *, qty=None, initial_risk=None, risk_per_share=None):
    """Live R. Longs: (price − entry) / (entry − initial stop). Shorts flip both sides.

    When the initial stop equals the entry, use a stored initial risk (rupees, or
    rupees per share). None means the page should show an em dash.
    """
    price_n, entry_n = _num(price), _num(entry)
    if price_n is None or entry_n is None:
        return None
    long = _sign(side) > 0
    stop_n = _num(initial_stop)
    denom = None
    if stop_n is not None:
        gap = (entry_n - stop_n) if long else (stop_n - entry_n)
        if abs(gap) > 1e-9:
            denom = gap
    if denom is None:
        per = _num(risk_per_share)
        qty_n = _num(qty)
        risk_n = _num(initial_risk)
        if per is None and risk_n is not None and qty_n:
            per = risk_n / qty_n
        if per is None or per <= 0:
            return None
        denom = per
    numer = (price_n - entry_n) if long else (entry_n - price_n)
    return numer / denom


def capital_at_risk(side, qty, price, stop) -> float:
    """Quantity times the gap from the price to the stop, never below zero.

    Longs use price − stop. Shorts use stop − price. A price already through the
    stop contributes nothing.
    """
    qty_n, price_n, stop_n = _num(qty), _num(price), _num(stop)
    if qty_n is None or price_n is None or stop_n is None:
        return 0.0
    gap = (price_n - stop_n) if _sign(side) > 0 else (stop_n - price_n)
    return max(0.0, qty_n * gap)


def status_chip(side, price, entry, stop, target, *, initial_stop=None, initial_risk=None,
                qty=None, risk_per_share=None, fixed_target: bool = True) -> str:
    """One label: Target hit, Near stop, Above 1.5R, Stop at cost, or OK.

    Near stop means the price is within half the initial risk, or within 1% of the
    stop. A trailing or rule-based exit has no fixed target, so it is not "Target hit".
    """
    price_n, entry_n = _num(price), _num(entry)
    if price_n is None or entry_n is None:
        return "—"
    long = _sign(side) > 0
    target_n, stop_n = _num(target), _num(stop)
    if fixed_target and target_n is not None and ((long and price_n >= target_n) or (not long and price_n <= target_n)):
        return "Target hit"
    if _near_stop(long, price_n, entry_n, stop_n, _num(initial_stop), _num(initial_risk), _num(qty), _num(risk_per_share)):
        return "Near stop"
    r = r_multiple(side, price_n, entry_n, initial_stop if _num(initial_stop) is not None else stop_n,
                   qty=qty, initial_risk=initial_risk, risk_per_share=risk_per_share)
    if r is not None and r >= 1.5:
        return "Above 1.5R — consider trailing"
    if entry_n and stop_n is not None and abs(stop_n - entry_n) / abs(entry_n) <= 0.002:
        return "Stop at cost"
    return "OK"


def open_pnl_today(entry_date, session, entry, price, qty, side, unrealised_pnl, prev_close):
    """Move since the previous close. A position opened on the session contributes its whole open result."""
    session_d = _as_date(session)
    price_n, qty_n = _num(price), _num(qty)
    if session_d is None or price_n is None or qty_n is None:
        return None
    if _as_date(entry_date) == session_d:
        return _num(unrealised_pnl)
    base = _num(prev_close)
    if base is None:
        base = _num(entry)
    if base is None:
        return None
    return (price_n - base) * qty_n * _sign(side)


def resolve_prices(quotes, price_history, now) -> PriceFeed:
    """Kotak quotes when they are fresh enough, otherwise the latest daily close.

    During 9:15–15:30 IST a quote older than 15 minutes is stale. Outside those
    hours the last quote is kept and is not called "off".
    """
    now = _as_ist(now)
    frame = _normalise_quotes(quotes)
    newest = frame["updated_at"].max() if len(frame) else pd.NaT
    age = None
    if not pd.isna(newest):
        age = (pd.Timestamp(now).tz_convert("UTC") - pd.Timestamp(newest).tz_convert("UTC")).total_seconds() / 60.0
    fresh = age is not None and age <= STALE_MINUTES
    use_live = age is not None and (fresh or not market_hours(now))
    live_frame = frame
    if use_live and market_hours(now):
        cutoff = pd.Timestamp(now).tz_convert("UTC") - pd.Timedelta(minutes=STALE_MINUTES)
        live_frame = frame[frame["updated_at"] >= cutoff]
        if live_frame.empty:
            use_live = False
    closes = _daily_closes(price_history)
    if use_live:
        session = now.date()
        prices = {}
        for sym, row in live_frame.iterrows():
            ltp = _num(row.get("ltp"))
            if ltp is not None:
                prices[str(sym)] = ltp
        for sym, bars in closes.items():
            if sym not in prices and bars:
                prices[sym] = bars[-1][1]
        prevs = {sym: _close_before(bars, session) for sym, bars in closes.items()}
        when = pd.Timestamp(newest).tz_convert(IST).to_pydatetime()
        return PriceFeed("live", None, _as_of(when), session, prices, prevs, live_frame)

    session = max((bars[-1][0] for bars in closes.values() if bars), default=None)
    prices = {sym: bars[-1][1] for sym, bars in closes.items() if bars}
    prevs = {sym: _close_before(bars, session) for sym, bars in closes.items()} if session else {}
    banner = None
    if market_hours(now):
        banner = _stale_banner(session, None if pd.isna(newest) else pd.Timestamp(newest).tz_convert(IST).to_pydatetime())
    as_of = _as_of(datetime(session.year, session.month, session.day, 15, 30, tzinfo=IST)) if session else "Prices as of —"
    return PriceFeed("close", banner, as_of, session, prices, prevs, pd.DataFrame())


def fetch_laptop(client) -> tuple[list, str | None]:
    """Rows from laptop_positions, or a short note when the table has not been created."""
    try:
        rows = client.select(LAPTOP_TABLE, {"order": "entry_date.asc"})
    except Exception as exc:
        if _missing_table(exc):
            return [], LAPTOP_NOTE
        return [], LAPTOP_UNREADABLE
    return list(rows or []), None


def load(client, price_history, *, now=None, quotes=None) -> Board:
    """Read every book and build the board. A missing laptop table is a note, not a failure."""
    now = _as_ist(now)
    if quotes is None:
        quotes = _read_quotes(client)
    laptop, note = fetch_laptop(client)
    trades = client.select("paper_trades", {"order": "id.asc"})
    try:
        condor = client.select("condor_trades", {"order": "expiry.asc"})
    except Exception:
        condor = []
    return assemble(trades, laptop, condor, price_history or {}, quotes, now, laptop_note=note)


def assemble(trades, laptop_rows, condor_rows, price_history, quotes, now, laptop_note=None) -> Board:
    now = _as_ist(now)
    feed = resolve_prices(quotes, price_history or {}, now)
    scored = _score_paper(trades or [], price_history or {}, feed.live_frame if feed.source == "live" else None, now.date())
    positions: list[Position] = []
    booked: list[tuple] = []
    for rec in scored:
        status = _text(rec.get("status"))
        if status == "open":
            positions.append(_paper_position(rec, feed))
        elif status in CLOSED:
            booked.append((_book_key(rec.get("book")), _num(rec.get("net_pnl")) or 0.0, _as_date(rec.get("exit_date"))))
    for row in laptop_rows or []:
        state = _text(row.get("status")).lower()
        if state == "open":
            positions.append(_laptop_position(row, feed))
        elif state == "closed":
            booked.append((_book_key(row.get("book"), "Laptop"), _num(row.get("realised_pnl")) or 0.0,
                           _as_date(row.get("exit_date"))))
    for row in condor_rows or []:
        state = _text(row.get("status")).lower()
        if state == "open":
            positions.append(_condor_position(row, feed))
        elif state:
            booked.append(("fwd-condor", _num(row.get("pnl_rupees")) or 0.0, _as_date(row.get("exit_date"))))
    positions.sort(key=_position_key)
    return _finish(positions, booked, feed, now, laptop_note, demo=False)


def sample_board(now=None) -> Board:
    """Made-up trades so the page can be looked at with demo data on."""
    now = _as_ist(now)
    session = now.date()
    made = [
        _sample("claude", "RELIANCE", "long", 20, 2500, 2400, 2800, 2550, session - timedelta(days=6)),
        _sample("fwd-momentum", "HDFCBANK", "long", 10, 1000, 1000, 1300, 1100, session - timedelta(days=12),
                initial_stop=950),
        _sample("fwd-chris", "TCS", "long", 20, 3500, 3400, None, 3560, session - timedelta(days=3),
                indicators=("Supertrend up", "Above the 200-day average", "RSI 14: 58", "India VIX 14")),
        _sample("fwd-dip", "TATAMOTORS", "long", 40, 800, 790, 900, 794, session - timedelta(days=2),
                final2="Final2 trend OK"),
        _sample("Laptop swing", "SBIN", "long", 10, 800, 760, 900, 900, session - timedelta(days=9),
                source="laptop", note="Sample row, as the laptop would send it"),
        _sample("Laptop swing", "INFY", "long", 10, 500, 500, 800, 560, session - timedelta(days=4),
                initial_stop=400, source="laptop"),
        Position(
            book="fwd-condor", book_label=book_label("fwd-condor"), symbol="NIFTY", side="short", qty=65,
            entry_date=session - timedelta(days=4), entry=24500, price=None, stop=None, target=None,
            unrealised_pnl=650, unrealised_pct=None, r_multiple=0.25,
            days_held=4, status="OK", final2=None, pnl_today=120, capital_at_risk=2600,
            source="condor", note="Sample weekly condor. The open result is the option mark, not the index move.",
        ),
    ]
    for row in made:
        if row.entry_date is not None and row.source != "condor":
            row.days_held = max(0, (session - row.entry_date).days)
            if row.unrealised_pnl:
                row.pnl_today = round(row.unrealised_pnl * 0.25, 2)
    feed = PriceFeed("live", None, _as_of(now), session)
    made.sort(key=_position_key)
    board = _finish(made, [("claude", 4200.0, session - timedelta(days=3)),
                           ("fwd-momentum", 14450.0, session - timedelta(days=40))], feed, now, None, demo=True)
    return board


def inr(number, digits: int = 0, signed: bool = True) -> str:
    """Rupees. Signed profit figures get a plus; a risk figure stays unsigned."""
    n = _num(number)
    if n is None:
        return "—"
    if digits == 0:
        n = float(round(n))
    if signed:
        sign = "+" if n > 0 else ("−" if n < 0 else "")
    else:
        sign = "−" if n < 0 else ""
    return f"{sign}₹{abs(n):,.{digits}f}"


def pct_text(number) -> str:
    n = _num(number)
    return "—" if n is None else f"{n:+.1%}"


def r_text(number) -> str:
    n = _num(number)
    if n is None:
        return "—"
    sign = "+" if n > 0 else ("−" if n < 0 else "")
    return f"{sign}{abs(n):.1f}R"


def price_text(number) -> str:
    n = _num(number)
    return "—" if n is None else f"{n:,.2f}"


def pretty_date(value) -> str:
    day = _as_date(value)
    if day is None:
        return "—"
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def qty_text(number) -> str:
    n = _num(number)
    if n is None:
        return "—"
    if abs(n - round(n)) < 1e-6:
        return f"{int(round(n)):,}"
    return f"{n:,.2f}"


def days_text(number) -> str:
    n = _num(number)
    if n is None:
        return "—"
    n = int(n)
    return "1 day" if n == 1 else f"{n} days"


def chip_tone(status: str) -> str:
    return {
        "Near stop": "down",
        "Stop at cost": "mid",
        "Above 1.5R — consider trailing": "up",
        "Target hit": "up",
        "OK": "ok",
    }.get(status, "mid")


# ---------------------------------------------------------------- internals
def _sample(book, symbol, side, qty, entry, stop, target, price, entry_date, *,
            initial_stop=None, final2=None, source="sample", note=None, indicators=()) -> Position:
    initial = stop if initial_stop is None else initial_stop
    pnl, p = unrealised(side, qty, entry, price)
    r = r_multiple(side, price, entry, initial, qty=qty)
    chip = status_chip(side, price, entry, stop, target, initial_stop=initial, fixed_target=target is not None)
    held = None if entry_date is None else max(0, (entry_date - entry_date).days)
    return Position(
        book=book, book_label=book_label(book), symbol=symbol, side=_side_name(side), qty=float(qty),
        entry_date=entry_date, entry=float(entry), price=_num(price), stop=_num(stop), target=_num(target),
        unrealised_pnl=pnl, unrealised_pct=p, r_multiple=r, days_held=held, status=chip, final2=final2,
        pnl_today=pnl, capital_at_risk=capital_at_risk(side, qty, price, stop), source=source, note=note,
        indicators=tuple(indicators or ()),
    )


def _finish(positions, booked, feed: PriceFeed, now: datetime, laptop_note, demo: bool) -> Board:
    books: dict[str, BookSummary] = {}

    def bucket(key) -> BookSummary:
        key = key or "claude"
        if key not in books:
            books[key] = BookSummary(key, book_label(key))
        return books[key]

    for p in positions:
        b = bucket(p.book)
        b.open_count += 1
        b.open_pnl += p.unrealised_pnl or 0.0
        b.open_pnl_today += p.pnl_today or 0.0
        b.capital_at_risk += p.capital_at_risk or 0.0
    for key, pnl, exit_on in booked:
        b = bucket(key)
        b.booked_all += pnl
        if exit_on is not None and exit_on.year == now.year and exit_on.month == now.month:
            b.booked_month += pnl
    ordered = sorted(books.values(), key=lambda b: _book_sort(b.book, b.book_label))
    totals = Totals(
        open_pnl_today=sum(b.open_pnl_today for b in ordered),
        open_pnl=sum(b.open_pnl for b in ordered),
        booked_month=sum(b.booked_month for b in ordered),
        booked_all=sum(b.booked_all for b in ordered),
        open_count=sum(b.open_count for b in ordered),
        capital_at_risk=sum(b.capital_at_risk for b in ordered),
    )
    return Board(positions, totals, ordered, feed.banner, feed.as_of_text, laptop_note, feed.source, demo)


def _score_paper(trades, price_history, live_frame, today: date) -> list[dict]:
    rows = []
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("id") is None or not trade.get("symbol"):
            continue
        try:
            int(trade["id"])
        except (TypeError, ValueError):
            continue
        rows.append(trade)
    if not rows:
        return []
    by_id = {}
    for scored in snapshot.evaluate_paper(rows, price_history):
        try:
            by_id[int(scored["trade_id"])] = scored
        except (KeyError, TypeError, ValueError):
            continue
    merged = []
    for trade in rows:
        rec = dict(trade)
        scored = by_id.get(int(trade["id"]))
        if scored:
            for key, value in scored.items():
                rec[key] = value
        merged.append(rec)
    frame = pd.DataFrame(merged)
    if live_frame is not None and len(live_frame) and len(frame):
        try:
            marked = live.live_pnl(frame, live_frame, today=today)
        except Exception:
            marked = pd.DataFrame()
        if len(marked):
            frame.loc[marked.index, "net_pnl"] = marked["live_pnl"]
            frame.loc[marked.index, "exit"] = marked["live_exit"]
            frame.loc[marked.index, "fill"] = marked["live_fill"]
            frame.loc[marked.index, "status"] = marked["live_status"]
            newly = marked.index[marked["live_status"] != "open"]
            if len(newly):
                frame.loc[newly, "exit_date"] = today.isoformat()
    return frame.to_dict("records")


def _paper_position(rec: dict, feed: PriceFeed) -> Position:
    side = _side_name(rec.get("side"))
    qty = _num(rec.get("qty")) or 0.0
    entry = _num(rec.get("fill"))
    if entry is None:
        entry = _num(rec.get("entry"))
    symbol = str(rec.get("symbol"))
    price = feed.price(symbol)
    if price is None:
        price = _num(rec.get("exit"))
    initial_stop = _num(rec.get("stop"))
    current = _num(rec.get("stop_now"))
    if current is None:
        current = initial_stop
    target = _num(rec.get("target"))
    pnl = _num(rec.get("net_pnl"))
    pct = pnl / (entry * qty) if pnl is not None and entry and qty else None
    risk_total, risk_ps = _stored_risk(rec)
    entry_on = _as_date(rec.get("fill_date")) or _as_date(rec.get("trade_date"))
    fixed = _num(rec.get("trail_atr")) is None and not _text(rec.get("exit_rule"))
    return _position(
        _book_key(rec.get("book")), symbol, side, qty, entry_on, entry, price, current, target,
        pnl, pct, initial_stop, risk_total, risk_ps, feed, fixed, _final2(rec), "paper", None,
        _indicator_chips(rec),
    )


def _laptop_position(row: dict, feed: PriceFeed) -> Position:
    side = _side_name(row.get("side"))
    qty = _num(row.get("qty")) or 0.0
    entry = _num(row.get("entry"))
    symbol = str(row.get("symbol") or "")
    price = feed.price(symbol)
    stop = _num(row.get("stop"))
    target = _num(row.get("target"))
    pnl, pct = unrealised(side, qty, entry, price)
    risk_total, risk_ps = _stored_risk(row)
    return _position(
        _book_key(row.get("book"), "Laptop"), symbol, side, qty, _as_date(row.get("entry_date")),
        entry, price, stop, target, pnl, pct, stop, risk_total, risk_ps, feed,
        target is not None, _final2(row), "laptop", _text(row.get("note")) or None,
    )


def _condor_position(row: dict, feed: PriceFeed) -> Position:
    lot = _num(row.get("lot_size")) or 0.0
    points = _num(row.get("open_pnl_points")) or 0.0
    max_loss = _num(row.get("max_loss"))
    pnl = points * lot
    entry_on = _as_date(row.get("entry_date"))
    expiry = pretty_date(row.get("expiry"))
    note = f"Weekly condor, expiry {expiry}. Open result is the option mark, not the index move."
    if max_loss:
        note += f" Maximum loss {inr(max_loss * lot)}."
    chip = "Near stop" if max_loss and points <= -0.5 * max_loss else "OK"
    r = points / max_loss if max_loss else None
    held = None
    if entry_on and feed.session:
        held = max(0, (feed.session - entry_on).days)
    # The condor has no share price. A condor opened today contributes its whole open result.
    pnl_today = pnl if entry_on is not None and entry_on == feed.session else 0.0
    return Position(
        book="fwd-condor", book_label=book_label("fwd-condor"), symbol="NIFTY", side="short", qty=lot,
        entry_date=entry_on, entry=_num(row.get("spot")), price=None, stop=None, target=None,
        unrealised_pnl=pnl, unrealised_pct=None, r_multiple=r, days_held=held, status=chip, final2=None,
        pnl_today=pnl_today, capital_at_risk=(max_loss * lot) if max_loss else 0.0,
        source="condor", note=note,
    )


def _position(book, symbol, side, qty, entry_on, entry, price, stop, target, pnl, pct,
              initial_stop, risk_total, risk_ps, feed: PriceFeed, fixed, final2, source, note,
              indicators=()) -> Position:
    r = r_multiple(side, price, entry, initial_stop, qty=qty, initial_risk=risk_total, risk_per_share=risk_ps)
    chip = status_chip(side, price, entry, stop, target, initial_stop=initial_stop, initial_risk=risk_total,
                       qty=qty, risk_per_share=risk_ps, fixed_target=fixed)
    held = None
    if entry_on and feed.session:
        held = max(0, (feed.session - entry_on).days)
    today = open_pnl_today(entry_on, feed.session, entry, price, qty, side, pnl, feed.prev_close(symbol))
    return Position(
        book=book, book_label=book_label(book), symbol=symbol, side=side, qty=qty,
        entry_date=entry_on, entry=entry, price=price, stop=stop, target=target,
        unrealised_pnl=pnl, unrealised_pct=pct, r_multiple=r, days_held=held, status=chip,
        final2=final2, pnl_today=today, capital_at_risk=capital_at_risk(side, qty, price, stop),
        source=source, note=note, indicators=tuple(indicators or ()),
    )


def _stored_risk(row: dict) -> tuple[float | None, float | None]:
    bag = {}
    ctx = row.get("entry_context")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except (TypeError, ValueError):
            ctx = None
    if isinstance(ctx, dict):
        bag.update(ctx)
    for key in ("initial_risk", "risk_per_share"):
        if _num(row.get(key)) is not None:
            bag[key] = row.get(key)
    return _num(bag.get("initial_risk")), _num(bag.get("risk_per_share"))


def _indicator_chips(row: dict) -> tuple:
    """Display-only readings stored on a Chris swing trade. Other books stay blank."""
    if _book_key(row.get("book")) != "fwd-chris":
        return ()
    try:
        from . import chris_swing
        return tuple(chris_swing.chips(row.get("entry_context")))
    except Exception:
        return ()


def _final2(row: dict) -> str | None:
    if "final2_trend_ok" not in row:
        return None
    label = final2_trend.stored_label(row.get("final2_trend_ok"))
    return None if label == "—" else label


def _near_stop(long, price, entry, stop, initial_stop, initial_risk, qty, risk_per_share) -> bool:
    if stop is None:
        return False
    distance = abs(price - stop)
    anchor = initial_stop if initial_stop is not None else stop
    risk = None
    if entry is not None and anchor is not None and abs(entry - anchor) > 1e-9:
        risk = abs(entry - anchor)
    elif risk_per_share is not None and risk_per_share > 0:
        risk = risk_per_share
    elif initial_risk is not None and qty:
        risk = initial_risk / qty
    if risk and distance <= 0.5 * risk + 1e-9:
        return True
    return bool(stop) and abs(distance / stop) <= 0.01 + 1e-12


def _daily_closes(price_history) -> dict[str, list[tuple[date, float]]]:
    out = {}
    for sym, px in (price_history or {}).items():
        bars = []
        if px is None or getattr(px, "empty", True):
            continue
        if "Close" not in getattr(px, "columns", []):
            continue
        for ts, close in zip(px.index, px["Close"]):
            c = _num(close)
            day = _as_date(ts)
            if c is None or day is None:
                continue
            bars.append((day, c))
        if bars:
            out[str(sym)] = bars
    return out


def _close_before(bars: list[tuple[date, float]], session: date | None) -> float | None:
    if session is None:
        return None
    prior = [close for day, close in bars if day < session]
    return prior[-1] if prior else None


def _normalise_quotes(quotes) -> pd.DataFrame:
    empty = pd.DataFrame(columns=["ltp", "updated_at"])
    if quotes is None:
        return empty
    frame = quotes.copy() if isinstance(quotes, pd.DataFrame) else pd.DataFrame(quotes)
    if frame.empty:
        return empty
    if "symbol" in frame.columns:
        frame = frame.set_index("symbol")
    if "ltp" not in frame.columns:
        return empty
    frame = frame.copy()
    frame["updated_at"] = pd.to_datetime(frame.get("updated_at"), utc=True, errors="coerce")
    frame["ltp"] = pd.to_numeric(frame["ltp"], errors="coerce")
    frame = frame[frame["ltp"].notna() & frame["updated_at"].notna()]
    frame = frame[~frame.index.duplicated(keep="last")]
    return frame


def _stale_banner(session: date | None, updated: datetime | None) -> str:
    if session is None:
        line = "Live prices off — no saved closing price yet."
    else:
        line = f"Live prices off — showing last close of {pretty_date(session)}"
    if updated is not None:
        if session is not None and updated.date() == session:
            line += f". Last live update {updated:%H:%M} IST."
        else:
            line += f". Last live update {pretty_date(updated.date())}, {updated:%H:%M} IST."
    elif session is not None:
        line += "."
    return line


def _as_of(when: datetime) -> str:
    when = _as_ist(when)
    return f"Prices as of {when.day} {MONTHS[when.month - 1]} {when.year}, {when:%H:%M} IST"


def _read_quotes(client) -> pd.DataFrame:
    try:
        return live.latest(client)
    except Exception:
        return pd.DataFrame()


def _missing_table(exc: BaseException) -> bool:
    text = str(exc).lower()
    if "laptop_positions" not in text:
        return False
    return any(part in text for part in (
        "schema cache", "could not find", "pgrst205", "does not exist", "404", "42p01", "relation"))


def _book_key(book, fallback: str = "claude") -> str:
    text = _text(book)
    return text or fallback


def _book_sort(book: str, label: str):
    try:
        rank = BOOK_ORDER.index(book)
    except ValueError:
        rank = len(BOOK_ORDER)
    return (rank, label, book)


def _position_key(p: Position):
    return (*_book_sort(p.book, p.book_label), p.symbol, p.entry_date or date.min)


def _sign(side) -> int:
    return -1 if _text(side).lower() == "short" else 1


def _side_name(side) -> str:
    return "short" if _sign(side) < 0 else "long"


def _text(value) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _as_ist(now) -> datetime:
    if now is None:
        now = datetime.now(IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    return now.astimezone(IST)


def _as_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(IST).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, pd.Timestamp):
        if value.tzinfo is not None:
            value = value.tz_convert(IST)
        return value.date()
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
