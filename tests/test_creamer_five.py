"""5-minute Creamer chart: fixed-range profile and Fibonacci swing anchors. No trades."""
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from core import creamer_five as cf
from core import nifty_chart as nchart


def _frame(n=90, start="2026-12-10 07:30", high_at=24, low_at=55):
    idx = pd.date_range(start, periods=n, freq="5min")
    high = np.full(n, 25900.0)
    low = np.full(n, 25800.0)
    open_ = np.full(n, 25840.0)
    close = np.full(n, 25850.0)
    high[high_at] = 26008.15
    low[high_at] = 25970.0
    close[high_at] = 25980.0
    low[low_at] = 25551.55
    high[low_at] = 25600.0
    open_[low_at] = 25620.0
    close[low_at] = 25580.0
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": np.full(n, 1000.0)},
        index=idx,
    )


def test_the_latest_two_hour_swing_is_not_the_highest_high_in_the_window():
    bars = _frame(n=100)
    # A later, lower high that still has two hours of quieter bars on each side.
    later = 70
    bars.iloc[later - 24:later, bars.columns.get_loc("High")] = 25850.0
    bars.iloc[later + 1:later + 25, bars.columns.get_loc("High")] = 25850.0
    bars.iloc[later, bars.columns.get_loc("High")] = 25950.0
    found = cf.swing_points(bars)
    assert found["confirmed"] is True
    assert found["high"]["price"] == pytest.approx(25950.0)
    assert found["high"]["time"] == bars.index[later]
    assert found["low"]["price"] == pytest.approx(25551.55)
    assert found["low"]["time"] == bars.index[55]


def test_known_anchors_rebuild_the_11_dec_premium_band():
    bars = _frame()
    high_time = datetime(2026, 12, 10, 9, 30)
    low_time = datetime(2026, 12, 11, 9, 15)
    anchors = cf.resolve_anchors(bars, {
        "high_price": 26008.15, "high_time": high_time,
        "low_price": 25551.55, "low_time": low_time,
    })
    assert anchors["direction"] == "down"
    assert anchors["zone"]["name"] == "Premium"
    assert anchors["zone"]["low"] == pytest.approx(25834.64, abs=0.01)
    assert anchors["zone"]["high"] == pytest.approx(25956.10, abs=0.01)
    text = cf.describe(anchors)
    assert "26,008.15" in text and "10 Dec 09:30" in text
    assert "25,551.55" in text and "11 Dec 09:15" in text
    assert "Premium" in text and "25,834.64" in text and "25,956.10" in text
    assert "0.62" in text and "0.886" in text


def test_an_up_swing_is_labelled_discount():
    bars = _frame()
    anchors = cf.resolve_anchors(bars, {
        "high_price": 200.0, "high_time": datetime(2026, 12, 11, 14, 0),
        "low_price": 100.0, "low_time": datetime(2026, 12, 11, 10, 0),
    })
    assert anchors["direction"] == "up"
    assert anchors["zone"]["name"] == "Discount"
    assert anchors["zone"]["low"] == pytest.approx(111.4)
    assert anchors["zone"]["high"] == pytest.approx(138.0)


def test_the_profile_window_defaults_to_the_swing_high_through_the_last_bar():
    bars = _frame()
    anchors = cf.resolve_anchors(bars)
    start, end = cf.default_window(bars, anchors)
    assert start == anchors["high"]["time"]
    assert end == bars.index[-1]
    view = cf.slice_range(bars, start, end)
    assert view.index[0] == start
    assert view.index[-1] == end
    assert len(cf.slice_range(bars, bars.index[10], bars.index[12])) == 3


def test_the_value_area_is_seventy_percent_of_the_chosen_range():
    bars = _frame(n=40, high_at=5, low_at=8)
    # wing is too wide for this short frame; the profile does not need a swing
    first = bars.iloc[:20].copy()
    second = bars.iloc[20:].copy()
    for col in ("Open", "High", "Low", "Close"):
        first[col] = 100
        second[col] = 200
    first["High"] = 101
    first["Low"] = 99
    second["High"] = 201
    second["Low"] = 199
    low_poc = cf.fixed_profile(first).poc
    high_poc = cf.fixed_profile(second).poc
    assert cf.fixed_profile(first).value_area == 0.70
    assert 99 <= low_poc <= 101
    assert 199 <= high_poc <= 201
    assert low_poc != pytest.approx(high_poc)


def _words(fig) -> str:
    parts = [fig.layout.title.text or ""]
    for ann in fig.layout.annotations:
        parts.append(ann.text or "")
    for trace in fig.data:
        if getattr(trace, "text", None) is not None:
            text = trace.text
            if isinstance(text, str):
                parts.append(text)
            else:
                parts.extend(str(item) for item in list(text) if item)
    return " ".join(parts)


def test_the_figure_draws_the_profile_the_anchors_and_the_band_and_no_trades():
    bars = _frame()
    anchors = cf.resolve_anchors(bars, {
        "high_price": 26008.15, "high_time": bars.index[24],
        "low_price": 25551.55, "low_time": bars.index[55],
    })
    start, end = cf.default_window(bars, anchors)
    view = cf.slice_range(bars, start, end)
    label = "NIFTYBEES (Yahoo), mapped to the 5-minute index"
    fig = cf.figure(view, anchors, volume_label=label)
    words = _words(fig)
    assert "Paper trading only" in words
    assert nchart.CLOSING_LINE in words
    assert label in words
    assert "POC" in words and "VAH" in words and "VAL" in words
    prof = cf.fixed_profile(view)
    assert f"{prof.poc:,.2f}" in words
    assert f"{prof.vah:,.2f}" in words
    assert f"{prof.val:,.2f}" in words
    assert "Swing high" in words and "26,008.15" in words
    assert "Swing low" in words and "25,551.55" in words
    assert "0.62" in words and "0.886" in words
    assert "Premium" in words and "25,834.64" in words and "25,956.10" in words
    fills = [s.fillcolor for s in fig.layout.shapes if s.type == "rect"]
    assert any(color and ("0,128,0" in color or "34,197,94" in color) for color in fills)
    assert any(color and ("128,0,0" in color or "239,68,68" in color) for color in fills)
    for banned in ("P&L", "Stop hit", "Short entry", "Target", "time exit"):
        assert banned not in words


def test_a_short_frame_does_not_invent_a_two_hour_swing():
    bars = _frame(n=10, high_at=3, low_at=6)
    found = cf.swing_points(bars)
    assert found["confirmed"] is False
    assert found["high"]["price"] == pytest.approx(26008.15)
    assert found["low"]["price"] == pytest.approx(25551.55)


def test_the_volume_profile_page_draws_this_chart_and_keeps_the_disclaimer():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "pages" / "21_Volume_Profile_Read.py").read_text(encoding="utf-8")
    assert "creamer_five" in page
    assert "OPENING_LINE" in page
    assert "CLOSING_LINE" in page
    assert "creamer_live" in page
    assert "drop_forming_bar" in page
    assert "take_zone_call" in page
    assert "PREMIUM_SELL" in page
    assert "kite.place" not in page
    assert "order(" not in page


def test_buyers_absorbed_in_premium_with_a_clear_rotation_is_a_short():
    zones = cf.fib_bands(26045.05, 25798.35)
    absorbed = pd.Series({"Open": 25989.15, "High": 26045.05, "Low": 25918.90, "Close": 25927.15})
    assert cf.rotated_short(absorbed, zones)
    green = pd.Series({"Open": 25900.0, "High": 26050.0, "Low": 25890.0, "Close": 26040.0})
    assert not cf.rotated_short(green, zones)
    below = pd.Series({"Open": 25850.0, "High": 25860.0, "Low": 25800.0, "Close": 25810.0})
    assert not cf.rotated_short(below, zones)


def test_a_later_low_does_not_rewrite_an_earlier_zone():
    idx = pd.date_range("2026-12-17 09:15", periods=12, freq="5min")
    open_ = np.full(12, 102.0)
    high = np.full(12, 110.0)
    low = np.full(12, 100.0)
    close = np.full(12, 105.0)
    # Red candle under the premium of a 100–110 swing. A later collapse would drag that premium down over it.
    open_[1], high[1], low[1], close[1] = 102.0, 103.0, 101.0, 100.5
    low[10] = 50.0
    high[10], open_[10], close[10] = 60.0, 55.0, 52.0
    bars = pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1000.0}, index=idx,
    )
    trades = cf.session_trades(bars, wing=2)
    assert all(row["time"] != idx[1] or row["side"] != "short" for row in trades)


def test_a_stopped_long_allows_the_next_rotation_up():
    idx = pd.date_range("2026-12-17 09:15", periods=6, freq="5min")
    # Bar 0 is a long. Bar 1 trades through its stop. Bar 3 rotates up again.
    rows = [
        (100.0, 110.0, 90.0, 108.0),
        (108.0, 109.0, 80.0, 82.0),
        (82.0, 84.0, 81.0, 83.0),
        (85.0, 100.0, 82.0, 98.0),
        (98.0, 99.0, 97.0, 98.5),
        (98.5, 101.0, 98.0, 100.0),
    ]
    bars = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1000.0)
    longs = [row for row in cf.session_trades(bars, wing=2) if row["side"] == "long"]
    assert len(longs) >= 2
    assert longs[0]["stopped"] is True
    assert longs[1]["time"] > longs[0]["time"]
    assert longs[1]["stopped"] is False


def test_the_monday_open_is_the_short_and_a_later_discount_rotation_is_the_long():
    idx = pd.date_range("2026-12-14 09:15", periods=40, freq="5min")
    open_ = np.full(40, 25900.0)
    high = np.full(40, 25920.0)
    low = np.full(40, 25880.0)
    close = np.full(40, 25900.0)
    open_[0], high[0], low[0], close[0] = 25989.15, 26045.05, 25918.90, 25927.15
    low[20] = 25798.35
    high[20], open_[20], close[20] = 25810.0, 25805.0, 25800.0
    # Sellers push under the open and the close rotates back up, inside discount.
    open_[30], high[30], low[30], close[30] = 25840.0, 25870.0, 25820.0, 25860.0
    bars = pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1000.0},
        index=idx,
    )
    trades = cf.session_trades(bars)
    assert [row["side"] for row in trades] == ["short", "long"]
    assert trades[0]["time"] == idx[0]
    assert trades[0]["entry"] == pytest.approx(25927.15)
    assert trades[0]["reason"] == "Buyers absorbed in premium, clear rotation down"
    assert trades[1]["time"] == idx[30]
    assert trades[1]["reason"] == "Sellers absorbed in discount, clear rotation up"


def test_each_half_hour_uses_only_the_bars_printed_by_then():
    idx = pd.date_range("2026-12-17 09:15", periods=12, freq="5min")
    rows = [(100.0, 110.0, 90.0, 108.0)] + [(108.0, 109.0, 107.0, 108.5)] * 11
    bars = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1000.0)
    board = cf.half_hour_board(bars, gex_net=1_000.0, wing=2)
    by_time = {pd.Timestamp(row["time"]): row for row in board}
    assert pd.Timestamp("2026-12-17 09:15") in by_time
    assert pd.Timestamp("2026-12-17 09:45") in by_time
    assert by_time[pd.Timestamp("2026-12-17 09:15")]["take"] is True
    assert by_time[pd.Timestamp("2026-12-17 09:15")]["side"] == "long"
    # A later collapse is not visible on the 9:15 row.
    bars.loc[idx[-1], ["Open", "High", "Low", "Close"]] = (50.0, 55.0, 40.0, 42.0)
    early = {pd.Timestamp(row["time"]): row for row in cf.half_hour_board(bars, gex_net=1_000.0, wing=2)}
    assert early[pd.Timestamp("2026-12-17 09:15")]["entry"] == by_time[pd.Timestamp("2026-12-17 09:15")]["entry"]


def test_the_revised_strategy_is_what_the_morning_follows():
    text = " ".join(cf.STRATEGY)
    assert "already printed" in text
    assert "stop is hit" in text
    assert "Long gamma" in text and "Short gamma" in text
    assert "does not mean GEX is negative" in text
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "pages" / "21_Volume_Profile_Read.py").read_text(encoding="utf-8")
    assert "Morning strategy" in page
    assert "PREMIUM_SELL" in page
    assert "information only" in page.lower()


def test_the_morning_takes_a_fade_only_when_gex_is_long():
    short = {"side": "short", "time": "2026-12-16 09:15", "reason": "Buyers absorbed in premium, clear rotation down"}
    assert cf.morning_call([], 1_000.0)["take"] is False
    assert "does not say GEX is negative" in cf.morning_call([], None)["line"]
    waiting = cf.morning_call([short], None)
    assert waiting["take"] is False
    assert "not read" in waiting["line"]
    taken = cf.morning_call([short], 1_000.0)
    assert taken["take"] is True
    assert taken["setup"]["side"] == "short"
    assert "Long gamma" in taken["line"]
    skipped = cf.morning_call([{**short, "with_trend": False}], -1_000.0)
    assert skipped["take"] is False
    assert "fade" in skipped["line"].lower()
    followed = cf.morning_call([{**short, "side": "long", "with_trend": True}], -1_000.0)
    assert followed["take"] is True
    assert "Short gamma" in followed["line"]


def test_both_zone_edges_are_the_062_and_0886_bands():
    high, low = 26008.15, 25551.55
    span = high - low
    edges = cf.fib_bands(high, low)
    assert edges["premium_low"] == pytest.approx(low + 0.62 * span)
    assert edges["premium_high"] == pytest.approx(low + 0.886 * span)
    assert edges["discount_high"] == pytest.approx(high - 0.62 * span)
    assert edges["discount_low"] == pytest.approx(high - 0.886 * span)
    assert edges["discount_low"] < edges["discount_high"] < edges["premium_low"] < edges["premium_high"]


def _two_sessions():
    """10 Dec has one swing, 200 down to 100. 11 Dec is a different market."""
    def session(day, high_px, low_px, base):
        idx = pd.date_range(f"{day} 09:15", periods=20, freq="5min")
        high = np.full(20, base + 2.0)
        low = np.full(20, base)
        open_ = np.full(20, base + 1.0)
        close = np.full(20, base + 1.0)
        high[5] = high_px
        low[5] = high_px - 4
        low[12] = low_px
        high[12] = low_px + 4
        return pd.DataFrame(
            {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": np.full(20, 1000.0)},
            index=idx,
        )
    return pd.concat([session("2026-12-10", 200.0, 100.0, 150.0), session("2026-12-11", 9002.0, 9000.0, 9000.0)])


def _ist(day, hour, minute):
    return datetime(2026, 12, day, hour, minute, tzinfo=nchart.IST)


def test_zones_use_the_session_on_the_chart():
    """A single finished session still builds the four edges."""
    one = _two_sessions().loc["2026-12-10"]
    zones = cf.zones_as_of_previous_close(one, wing=2, now=_ist(10, 11, 0))
    expect = cf.fib_bands(200.0, 100.0)
    assert zones["as_of"].isoformat() == "2026-12-10"
    assert zones["caption"] == "Zones from 10 Dec 2026 prices"
    for key in ("premium_high", "premium_low", "discount_high", "discount_low"):
        assert zones[key] == pytest.approx(expect[key])
    table = cf.zone_table(zones)
    assert list(table["Zone"]) == ["Premium high", "Premium low", "Discount high", "Discount low"]
    assert "162.00" in table.loc[table["Zone"] == "Premium low", "Price"].iloc[0]


def test_todays_low_moves_the_zone_while_the_market_is_open():
    idx = pd.date_range("2026-12-10 09:15", periods=20, freq="5min")
    high = np.full(20, 200.0)
    low = np.full(20, 190.0)
    high[8] = 220.0
    low[4] = 180.0
    low[18] = 100.0
    first = pd.DataFrame(
        {"Open": low + 2, "High": high, "Low": low, "Close": low + 2, "Volume": np.full(20, 500.0)},
        index=idx,
    )
    nxt = pd.date_range("2026-12-11 09:15", periods=20, freq="5min")
    second = pd.DataFrame(
        {"Open": 40.0, "High": 45.0, "Low": 40.0, "Close": 42.0, "Volume": 500.0},
        index=nxt,
    )
    zones = cf.zones_as_of_previous_close(pd.concat([first, second]), wing=2, now=_ist(11, 10, 0))
    expect = cf.fib_bands(220.0, 40.0)
    earlier = cf.fib_bands(220.0, 100.0)
    assert zones["as_of"].isoformat() == "2026-12-11"
    assert zones["caption"] == "Zones from 11 Dec 2026 prices"
    assert zones["low"]["price"] == pytest.approx(40.0)
    for key in ("premium_high", "premium_low", "discount_high", "discount_low"):
        assert zones[key] == pytest.approx(expect[key])
        assert zones[key] != pytest.approx(earlier[key])


def test_monday_uses_monday_prices_from_the_open():
    """The clock does not put the zones back on the previous day."""
    bars = _two_sessions()
    stamps = (_ist(11, 9, 0), _ist(11, 15, 29), _ist(11, 15, 31), _ist(12, 11, 0))
    found = [cf.zones_as_of_previous_close(bars, wing=2, now=stamp) for stamp in stamps]
    assert all(item["as_of"].isoformat() == "2026-12-11" for item in found)
    assert all(item["caption"] == "Zones from 11 Dec 2026 prices" for item in found)
    monday = pd.date_range("2026-12-14 09:15", periods=20, freq="5min")
    later = pd.DataFrame(
        {"Open": 50.0, "High": 55.0, "Low": 40.0, "Close": 48.0, "Volume": 1000.0},
        index=monday,
    )
    week = pd.concat([bars, later])
    early = cf.zones_as_of_previous_close(week, wing=2, now=datetime(2026, 12, 14, 9, 10, tzinfo=nchart.IST))
    assert early["as_of"].isoformat() == "2026-12-14"
    assert early["caption"] == "Zones from 14 Dec 2026 prices"
    assert early["low"]["price"] == pytest.approx(40.0)


def test_the_figure_marks_both_zone_edges_on_the_right_and_not_trades():
    bars = _frame()
    anchors = cf.resolve_anchors(bars)
    zones = cf.fib_bands(200.0, 100.0)
    zones.update({
        "as_of": datetime(2026, 12, 10).date(),
        "caption": "Zones from chart as of 10 Dec 2026 close",
        "high": {"price": 200.0, "time": bars.index[24]},
        "low": {"price": 100.0, "time": bars.index[55]},
    })
    fig = cf.figure(bars, anchors, volume_label="NIFTYBEES", zones=zones)
    words = _words(fig)
    ticktext = " ".join(str(item) for item in (fig.layout.yaxis.ticktext or []))
    shown = words + " " + ticktext
    for label in (
        "Premium high  188.60", "Premium low  162.00",
        "Discount high  138.00", "Discount low  111.40",
    ):
        assert label in shown
    assert "Zones from chart as of 10 Dec 2026 close" in words
    ticks = [float(v) for v in fig.layout.yaxis.tickvals]
    for price in (188.60, 162.00, 138.00, 111.40):
        assert any(abs(v - price) < 0.02 for v in ticks)
    bands = [
        (float(shape.y0), float(shape.y1), shape.fillcolor or "")
        for shape in fig.layout.shapes if shape.type == "rect"
    ]
    assert any(abs(y0 - 162) < 0.02 and abs(y1 - 188.6) < 0.02 and "128,0,0" in color for y0, y1, color in bands)
    assert any(abs(y0 - 111.4) < 0.02 and abs(y1 - 138) < 0.02 and "0,128,0" in color for y0, y1, color in bands)
    for banned in ("P&L", "Stop hit", "Short entry", "Target", "time exit"):
        assert banned not in shown


def _session(n=40):
    idx = pd.date_range("2026-12-15 09:15", periods=n, freq="5min")
    high = np.full(n, 25500.0)
    low = np.full(n, 25400.0)
    open_ = np.full(n, 25440.0)
    close = np.full(n, 25460.0)
    high[0], low[0], open_[0], close[0] = 26000.0, 25900.0, 25920.0, 25950.0
    high[8], low[8], open_[8], close[8] = 25100.0, 25000.0, 25080.0, 25040.0
    return idx, open_, high, low, close


def _bars(idx, open_, high, low, close):
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": 1000.0},
        index=idx,
    )


def test_two_green_closes_inside_discount_are_a_long():
    idx, open_, high, low, close = _session()
    open_[-2:], close[-2:] = [25140.0, 25160.0], [25180.0, 25220.0]
    high[-2:], low[-2:] = [25240.0, 25260.0], [25120.0, 25140.0]
    calls = cf.zone_candle_calls(_bars(idx, open_, high, low, close), wing=2)
    assert calls[-1]["side"] == "long"
    assert calls[-1]["zone"] == "discount"
    assert calls[-1]["entry"] == pytest.approx(25220.0)
    assert "discount" in calls[-1]["reason"]
    assert cf.latest_zone_call(_bars(idx, open_, high, low, close), wing=2)["side"] == "long"


def test_two_red_closes_inside_premium_are_a_short():
    idx, open_, high, low, close = _session()
    open_[-2:], close[-2:] = [25800.0, 25760.0], [25740.0, 25700.0]
    high[-2:], low[-2:] = [25820.0, 25780.0], [25720.0, 25680.0]
    calls = cf.zone_candle_calls(_bars(idx, open_, high, low, close), wing=2)
    assert calls[-1]["side"] == "short"
    assert calls[-1]["zone"] == "premium"
    assert calls[-1]["entry"] == pytest.approx(25700.0)


def test_two_green_closes_outside_discount_are_not_a_call():
    idx, open_, high, low, close = _session()
    open_[-2:], close[-2:] = [25480.0, 25490.0], [25500.0, 25510.0]
    calls = cf.zone_candle_calls(_bars(idx, open_, high, low, close), wing=2)
    assert all(row["side"] != "long" or row["time"] != idx[-1] for row in calls)
    assert cf.latest_zone_call(_bars(idx, open_, high, low, close), wing=2) is None


def test_a_green_candle_then_a_red_candle_is_not_a_call():
    idx, open_, high, low, close = _session()
    open_[-2:], close[-2:] = [25140.0, 25240.0], [25200.0, 25180.0]
    assert cf.latest_zone_call(_bars(idx, open_, high, low, close), wing=2) is None


class _Book:
    def __init__(self):
        self.rows = []

    def select(self, table, params=None):
        return list(self.rows)

    def insert(self, table, rows, upsert_on=None):
        saved = []
        for row in rows:
            copied = dict(row)
            copied["id"] = len(self.rows) + 1
            self.rows.append(copied)
            saved.append(copied)
        return saved


def test_taking_the_call_writes_one_paper_row_and_a_second_click_does_not():
    idx, open_, high, low, close = _session()
    open_[-2:], close[-2:] = [25140.0, 25160.0], [25180.0, 25220.0]
    call = cf.latest_zone_call(_bars(idx, open_, high, low, close), wing=2)
    book = _Book()
    assert cf.take_zone_call(None, call) == "no-store"
    assert cf.take_zone_call(book, call) == "saved"
    assert cf.take_zone_call(book, call) == "already"
    assert len(book.rows) == 1
    assert book.rows[0]["book"] == "fwd-creamer-zone"
    assert book.rows[0]["symbol"] == "NIFTY"
    assert book.rows[0]["side"] == "long"
    assert book.rows[0]["entry_type"] == "close"
