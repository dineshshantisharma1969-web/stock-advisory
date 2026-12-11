"""My positions: open P&L, R, status chips, and a missing laptop table."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from core import income, live, snapshot
from core import positions as pos

IST = timezone(timedelta(hours=5, minutes=30))
OPEN = datetime(2026, 12, 10, 10, 30, tzinfo=IST)       # Thursday, market open
CLOSED = datetime(2026, 12, 10, 16, 0, tzinfo=IST)      # after the close
ROOT = Path(__file__).resolve().parents[1]


def bars(rows, start="2026-12-01"):
    idx = pd.bdate_range(start, periods=len(rows))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1)


def trade(**kw):
    t = {"id": 1, "trade_date": "2026-12-01", "symbol": "ABC", "book": "claude", "side": "long",
         "entry_type": "open", "entry": 100.0, "stop": 95.0, "target": 110.0, "qty": 100,
         "horizon_days": 20}
    t.update(kw)
    return t


def quotes(symbol, ltp, updated, extra=None):
    rows = [{"symbol": symbol, "ltp": ltp, "updated_at": updated}]
    rows.extend(extra or [])
    df = pd.DataFrame(rows)
    df["updated_at"] = pd.to_datetime(df["updated_at"], utc=True)
    return df.set_index("symbol")


def history():
    return {"ABC": bars([(100, 101, 99, 100), (100, 102, 99, 101), (101, 103, 100, 102),
                          (102, 104, 101, 103), (103, 105, 102, 104), (104, 106, 103, 105),
                          (105, 107, 104, 106)])}


# ---------------------------------------------------------------- calculations
def test_long_unrealised_pnl_percent_and_r():
    rupees, pct = pos.unrealised("long", 10, 100, 110)
    assert rupees == pytest.approx(100)
    assert pct == pytest.approx(0.10)
    assert pos.r_multiple("long", 110, 100, 95) == pytest.approx(2.0)


def test_short_unrealised_and_r_use_the_other_direction():
    rupees, pct = pos.unrealised("short", 10, 100, 90)
    assert rupees == pytest.approx(100)
    assert pct == pytest.approx(0.10)
    assert pos.r_multiple("short", 90, 100, 105) == pytest.approx(2.0)


def test_paper_cost_is_charged_once_on_an_open_trade():
    rupees, _ = pos.unrealised("long", 100, 100, 101, cost_per_side=0.001)
    assert rupees == pytest.approx(100 - 10)


def test_r_is_blank_when_the_stop_equals_the_entry_and_nothing_is_stored():
    assert pos.r_multiple("long", 110, 100, 100, qty=100) is None


def test_r_uses_stored_initial_risk_when_the_stop_equals_the_entry():
    # 500 rupees of risk on 100 shares is 5 points. A 10-point gain is 2R.
    assert pos.r_multiple("long", 110, 100, 100, qty=100, initial_risk=500) == pytest.approx(2.0)
    assert pos.r_multiple("short", 90, 100, 100, qty=50, initial_risk=250) == pytest.approx(2.0)


def test_r_reads_risk_per_share_when_that_is_what_was_stored():
    assert pos.r_multiple("long", 110, 100, 100, qty=100, risk_per_share=5) == pytest.approx(2.0)


def test_status_near_stop_within_half_r_or_one_percent_of_the_stop():
    # 4 points away on a 10-point initial risk is 0.4R, and more than 1% of the stop.
    assert pos.status_chip("long", 84, 100, 80, 130, initial_stop=90) == "Near stop"
    # 0.4 away on a wide stop is under 1% of the stop price.
    assert pos.status_chip("long", 95.4, 100, 95, 120, initial_stop=90) == "Near stop"
    # Exactly 0.5R still counts as near.
    assert pos.status_chip("long", 95, 100, 90, 120, initial_stop=90) == "Near stop"


def test_status_stop_at_cost_above_one_and_a_half_r_target_and_ok():
    # Breakeven stop, and the price is more than half an R away from it.
    assert pos.status_chip("long", 560, 500, 500, 800, initial_stop=400) == "Stop at cost"
    # Same kind of breakeven stop, but the gain is 2R: trailing is the message.
    assert pos.status_chip("long", 120, 100, 100, 200, initial_stop=90) == "Above 1.5R — consider trailing"
    # Exactly 1.5R (10 points of risk, 15 points of gain) is enough to suggest trailing.
    assert pos.status_chip("long", 115, 100, 90, 140, initial_stop=90) == "Above 1.5R — consider trailing"
    assert pos.status_chip("long", 103, 100, 90, 120, initial_stop=90) == "OK"
    assert pos.status_chip("long", 110, 100, 95, 110, initial_stop=95) == "Target hit"
    # A short through its target.
    assert pos.status_chip("short", 90, 100, 105, 90, initial_stop=105) == "Target hit"


def test_a_reference_target_on_a_trailing_trade_is_not_called_a_hit():
    assert pos.status_chip("long", 120, 100, 95, 110, initial_stop=95, fixed_target=False) == (
        "Above 1.5R — consider trailing")


def test_missing_price_has_no_status_chip():
    assert pos.status_chip("long", None, 100, 95, 110, initial_stop=95) == "—"


def test_capital_at_risk_is_the_gap_to_the_stop_and_clips_at_zero():
    assert pos.capital_at_risk("long", 10, 110, 100) == pytest.approx(100)
    assert pos.capital_at_risk("long", 10, 90, 100) == 0
    assert pos.capital_at_risk("short", 10, 90, 100) == pytest.approx(100)
    assert pos.capital_at_risk("short", 10, 110, 100) == 0


def test_open_pnl_today_is_the_move_since_the_previous_close():
    assert pos.open_pnl_today(datetime(2026, 12, 1).date(), datetime(2026, 12, 10).date(),
                              100, 103, 10, "long", 30, 100) == pytest.approx(30)
    assert pos.open_pnl_today(datetime(2026, 12, 1).date(), datetime(2026, 12, 10).date(),
                              100, 97, 10, "short", 30, 100) == pytest.approx(30)


def test_a_position_opened_today_counts_its_whole_open_result():
    assert pos.open_pnl_today(datetime(2026, 12, 10).date(), datetime(2026, 12, 10).date(),
                              100, 103, 10, "long", 28.5, 99) == pytest.approx(28.5)


def test_market_hours_are_weekdays_from_nine_fifteen_to_three_thirty():
    assert pos.market_hours(datetime(2026, 12, 10, 9, 15, tzinfo=IST))
    assert pos.market_hours(datetime(2026, 12, 10, 15, 30, tzinfo=IST))
    assert not pos.market_hours(datetime(2026, 12, 10, 9, 14, tzinfo=IST))
    assert not pos.market_hours(datetime(2026, 12, 10, 15, 31, tzinfo=IST))
    assert not pos.market_hours(datetime(2026, 12, 12, 11, 0, tzinfo=IST))   # Saturday


# ---------------------------------------------------------------- prices
def test_fresh_kotak_prices_are_used_during_market_hours():
    feed = pos.resolve_prices(quotes("ABC", 108, OPEN - timedelta(minutes=1)), history(), OPEN)
    assert feed.source == "live" and feed.banner is None
    assert feed.price("ABC") == 108
    assert feed.as_of_text.startswith("Prices as of ")
    assert "10:29 IST" in feed.as_of_text


def test_a_quote_fifteen_minutes_old_is_still_live():
    feed = pos.resolve_prices(quotes("ABC", 108, OPEN - timedelta(minutes=15)), history(), OPEN)
    assert feed.source == "live" and feed.banner is None


def test_stale_quotes_during_market_hours_fall_back_to_the_last_close():
    updated = OPEN - timedelta(minutes=15, seconds=30)
    feed = pos.resolve_prices(quotes("ABC", 108, updated), history(), OPEN)
    assert feed.source == "close"
    assert feed.price("ABC") == 106          # last close in the sample history
    assert feed.banner.startswith("Live prices off — showing last close of 9 Dec 2026")
    assert "10:14 IST" in feed.banner
    assert feed.as_of_text.startswith("Prices as of ")


def test_outside_market_hours_an_older_quote_is_not_called_off():
    feed = pos.resolve_prices(quotes("ABC", 108, CLOSED - timedelta(minutes=40)), history(), CLOSED)
    assert feed.source == "live" and feed.banner is None
    assert feed.price("ABC") == 108


def test_a_symbol_missing_from_a_live_feed_uses_its_last_close():
    feed = pos.resolve_prices(quotes("ABC", 108, OPEN - timedelta(minutes=1)),
                              {**history(), "XYZ": bars([(10, 11, 9, 10)])}, OPEN)
    assert feed.source == "live"
    assert feed.price("XYZ") == 10


# ---------------------------------------------------------------- the book
def test_open_paper_pnl_matches_the_paper_page_scorer():
    px = history()
    t = trade()
    scored = snapshot.evaluate_trade(t, px["ABC"])
    assert scored["status"] == "open"
    board = pos.assemble([t], [], [], px, pd.DataFrame(), CLOSED)
    got = board.positions[0]
    assert got.book_label == "Main"
    assert got.unrealised_pnl == pytest.approx(scored["net_pnl"])
    assert got.entry == pytest.approx(scored["fill"])
    assert board.totals.open_pnl == pytest.approx(scored["net_pnl"])
    assert board.totals.open_count == 1


def test_a_live_mark_matches_live_pnl_and_a_hit_stop_leaves_the_open_list():
    px = history()
    # Stop sits under every daily low, so only the live price can take it out.
    t = trade(stop=90.0, target=140.0)
    fresh = quotes("ABC", 108, OPEN - timedelta(minutes=1))
    board = pos.assemble([t], [], [], px, fresh, OPEN)
    scored = snapshot.evaluate_paper([t], px)
    frame = pd.DataFrame(scored).merge(pd.DataFrame([t]), left_on="trade_id", right_on="id")
    # live_pnl expects the trade columns; rebuild the frame the paper page merges.
    raw = pd.DataFrame([t])
    raw = raw.merge(pd.DataFrame(scored), left_on="id", right_on="trade_id")
    marked = live.live_pnl(raw, fresh, today=OPEN.date())
    assert len(board.positions) == 1
    assert board.positions[0].unrealised_pnl == pytest.approx(marked["live_pnl"].iloc[0])
    assert board.positions[0].price == 108

    stopped = quotes("ABC", 90, OPEN - timedelta(minutes=1))
    flat = pos.assemble([t], [], [], px, stopped, OPEN)
    assert flat.positions == []
    assert flat.totals.booked_all < 0
    assert flat.totals.booked_month == pytest.approx(flat.totals.booked_all)


def test_books_are_labelled_and_booked_pnl_splits_this_month_from_the_start():
    px = bars([(100, 112, 99, 110)], start="2026-11-02")          # hits the 110 target in November
    older = trade(id=1, trade_date="2026-11-02", symbol="OLD", book="fwd-momentum", target=110.0)
    held = trade(id=2, trade_date="2026-12-08", symbol="ABC", book="fwd-dip",
                 final2_trend_ok=True)
    prices = {"OLD": px, "ABC": history()["ABC"]}
    laptop = [
        {"book": "Laptop swing", "symbol": "TCS", "entry_date": "2026-12-01", "side": "long",
         "qty": 5, "entry": 1000, "stop": 1000, "target": 1200, "status": "open",
         "initial_risk": 250, "note": "office laptop"},
        {"book": "Laptop swing", "symbol": "INFY", "entry_date": "2026-11-01", "side": "short",
         "qty": 5, "entry": 1000, "stop": 1050, "target": 900, "status": "closed",
         "exit_date": "2026-12-02", "realised_pnl": 400},
    ]
    condor = [
        {"status": "open", "entry_date": "2026-12-03", "expiry": "2026-12-10", "spot": 24000,
         "lot_size": 65, "open_pnl_points": 10, "max_loss": 40, "credit": 30},
        {"status": "expired", "entry_date": "2026-11-20", "expiry": "2026-11-26", "spot": 23000,
         "lot_size": 65, "pnl_rupees": 1000, "exit_date": "2026-11-26", "max_loss": 40},
    ]
    q = quotes("ABC", 106, CLOSED - timedelta(minutes=20),
               extra=[{"symbol": "TCS", "ltp": 1100, "updated_at": CLOSED - timedelta(minutes=20)}])
    board = pos.assemble([older, held], laptop, condor, prices, q, CLOSED)

    labels = {p.symbol: p.book_label for p in board.positions}
    assert labels["ABC"] == "Forward test Pullbacks"
    assert labels["TCS"] == "Laptop swing"
    assert labels["NIFTY"] == "Nifty weekly condor"
    assert "OLD" not in labels and "INFY" not in labels

    held_row = next(p for p in board.positions if p.symbol == "ABC")
    assert held_row.final2 == "Final2 trend OK"
    tcs = next(p for p in board.positions if p.symbol == "TCS")
    assert tcs.r_multiple == pytest.approx(2.0)          # stop == entry, stored risk 250 on 5 shares
    assert tcs.status == "Above 1.5R — consider trailing"
    condor_row = next(p for p in board.positions if p.symbol == "NIFTY")
    assert condor_row.unrealised_pnl == pytest.approx(10 * 65)

    november = snapshot.evaluate_trade(older, px)
    assert board.totals.booked_all == pytest.approx(november["net_pnl"] + 400 + 1000)
    assert board.totals.booked_month == pytest.approx(400)       # only the December laptop close
    assert board.totals.open_count == 3
    assert {b.book_label for b in board.books} >= {
        "Forward test Momentum", "Forward test Pullbacks", "Laptop swing", "Nifty weekly condor"}
    momentum = next(b for b in board.books if b.book_label == "Forward test Momentum")
    assert momentum.open_count == 0
    assert momentum.booked_all == pytest.approx(november["net_pnl"])
    assert momentum.booked_month == 0


def test_known_book_keys_match_the_paper_books():
    from core import forward
    assert pos.book_label("claude") == "Main"
    assert pos.book_label(forward.BOOK) == "Forward test Momentum"
    assert pos.book_label(forward.DIP_BOOK) == "Forward test Pullbacks"
    assert pos.book_label(income.BOOK) == "Nifty weekly condor"
    assert pos.book_label("Laptop swing") == "Laptop swing"


def test_missing_laptop_table_keeps_the_paper_positions_and_does_not_write():
    px = history()

    class DB:
        def __init__(self):
            self.updates = []

        def select(self, table, params=None):
            if table == "laptop_positions":
                raise RuntimeError(
                    "PGRST205: Could not find the table 'public.laptop_positions' in the schema cache")
            if table == "paper_trades":
                return [trade()]
            if table == "condor_trades":
                return []
            raise AssertionError(table)

        def update(self, *args, **kwargs):
            self.updates.append(1)
            raise AssertionError("paper trades and ideas must not be updated")

        def insert(self, *args, **kwargs):
            raise AssertionError("this page only reads")

    db = DB()
    board = pos.load(db, px, now=CLOSED, quotes=pd.DataFrame())
    assert len(board.positions) == 1
    assert board.positions[0].symbol == "ABC"
    assert "sql/laptop_positions.sql" in board.laptop_note
    assert "Traceback" not in board.laptop_note
    assert "Error" not in board.laptop_note
    assert db.updates == []


def test_sample_board_totals_add_up_and_show_every_chip():
    board = pos.sample_board(OPEN)
    assert board.demo is True
    assert board.totals.open_count == len(board.positions) >= 4
    assert board.totals.open_pnl == pytest.approx(sum(p.unrealised_pnl or 0 for p in board.positions))
    assert board.totals.capital_at_risk == pytest.approx(sum(p.capital_at_risk for p in board.positions))
    assert {"Near stop", "Stop at cost", "Above 1.5R — consider trailing", "Target hit", "OK"} <= {
        p.status for p in board.positions}


def test_sql_creates_the_laptop_table_with_rls_and_does_not_touch_the_books():
    sql = (ROOT / "sql" / "laptop_positions.sql").read_text(encoding="utf-8").lower()
    assert "create table if not exists public.laptop_positions" in sql
    assert "primary key (book, symbol, entry_date)" in sql
    assert "enable row level security" in sql
    assert "status" in sql and "realised_pnl" in sql
    for banned in ("update public.paper_trades", "delete from public.paper_trades",
                   "update public.ideas", "delete from public.ideas"):
        assert banned not in sql


def test_the_page_sits_above_paper_trading_and_the_desk_links_to_it():
    home = (ROOT / "Home.py").read_text(encoding="utf-8")
    desk = home.split("Research desk", 1)[1].split("client_pages", 1)[0]
    assert "My positions" in desk and "19_My_Positions.py" in desk
    assert desk.index("My positions") < desk.index("Paper trading")
    page = (ROOT / "pages" / "19_My_Positions.py").read_text(encoding="utf-8")
    home_page = (ROOT / "pages" / "0_Desk_Home.py").read_text(encoding="utf-8")
    assert "st.fragment" in page and "run_every" in page
    assert "Open positions" in home_page and "19_My_Positions.py" in home_page


def test_profit_figures_are_signed_and_risk_is_not():
    assert pos.inr(4010) == "+₹4,010"
    assert pos.inr(-240) == "−₹240"
    assert pos.inr(8760, signed=False) == "₹8,760"


def test_version_label_is_v29_5():
    from core import config
    assert config.APP_VERSION.endswith("v29.11")
