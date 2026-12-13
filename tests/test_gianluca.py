"""Gianluca actual vs peripheral structure. A breakout is a body close, never a wick."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from core import gianluca as g
from core import nifty_chart as nchart


def _bars(rows, start="2026-12-07 09:15"):
    """rows: (open, high, low, close). One 15-minute bar each, naive IST."""
    idx = pd.date_range(start, periods=len(rows), freq="15min")
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).astype(float)
    return df.assign(Volume=1000.0)


def _up_then_wick_then_close():
    """Swing high of 110 at the third bar. A later wick pokes through. The body does not."""
    rows = [
        (100, 101, 99, 100),
        (100, 102, 99, 100),
        (100, 110, 99, 100),  # swing high
        (100, 103, 99, 100),
        (100, 104, 99, 100),
        (100, 112, 99, 100),  # wick above 110, close still 100
        (100, 108, 99, 100),
        (100, 115, 99, 114),  # body closes above 110
    ]
    return _bars(rows)


def _down_then_wick_then_close():
    rows = [
        (100, 101, 99, 100),
        (100, 101, 98, 100),
        (100, 101, 90, 100),  # swing low
        (100, 101, 97, 100),
        (100, 101, 96, 100),
        (100, 101, 88, 100),  # wick under 90, close still 100
        (100, 101, 95, 100),
        (100, 101, 85, 86),  # body closes below 90
    ]
    return _bars(rows)


def _three_up_breakouts():
    """Three separate body closes, each through the swing high before it."""
    rows = [
        (100, 101, 90, 100),
        (100, 102, 90, 100),
        (100, 110, 90, 100),  # swing high 110
        (100, 103, 90, 100),
        (100, 104, 90, 100),
        (100, 112, 90, 100),  # wick, not a break
        (100, 108, 90, 100),
        (100, 116, 90, 114),  # break 1, close 114 > 110. This high becomes the next swing.
        (100, 109, 90, 100),
        (100, 108, 90, 100),
        (100, 105, 90, 100),
        (100, 118, 90, 117),  # break 2, close 117 > 116
        (100, 110, 90, 100),
        (100, 109, 90, 100),
        (100, 112, 90, 100),
        (100, 120, 90, 119),  # break 3, close 119 > 118
    ]
    return _bars(rows)


def _up_then_down():
    rows = [
        (100, 101, 99, 100),
        (100, 102, 99, 100),
        (100, 110, 99, 100),
        (100, 103, 99, 100),
        (100, 104, 99, 100),
        (100, 112, 99, 100),
        (100, 108, 99, 100),
        (100, 115, 99, 114),  # up break of 110
        (100, 108, 98, 100),
        (100, 107, 97, 100),
        (100, 106, 96, 100),
        (100, 106, 80, 100),  # swing low 80
        (100, 106, 94, 100),
        (100, 106, 93, 100),
        (100, 106, 78, 100),  # wick under 80
        (100, 106, 70, 75),  # down break of 80
    ]
    return _bars(rows)


def _two_highs_cleared_by_one_close():
    rows = [
        (100, 100, 90, 100),
        (100, 101, 90, 100),
        (100, 110, 90, 100),  # earlier swing high
        (100, 102, 90, 100),
        (100, 103, 90, 100),
        (100, 104, 90, 100),
        (100, 120, 90, 100),  # later swing high
        (100, 105, 90, 100),
        (100, 106, 90, 100),
        (100, 132, 90, 130),  # one body close clears both
    ]
    return _bars(rows)


def test_body_close_above_a_swing_high_is_an_up_breakout():
    bars = _up_then_wick_then_close()
    found = g.body_breakouts(bars, wing=2)
    assert len(found) == 1
    event = found[0]
    assert event["direction"] == "up"
    assert event["level"] == pytest.approx(110)
    assert event["time"] == bars.index[7]
    assert event["close"] == pytest.approx(114)
    assert event["level_time"] == bars.index[2]


def test_a_wick_through_a_swing_high_is_not_a_breakout():
    bars = _up_then_wick_then_close().iloc[:7]
    highs = g.fractal_swings(bars, wing=2)["highs"]
    assert [h["price"] for h in highs] == pytest.approx([110])
    assert g.body_breakouts(bars, wing=2) == []
    # The poke is real: the high went through, the close did not.
    assert float(bars["High"].iloc[5]) > 110
    assert float(bars["Close"].iloc[5]) <= 110


def test_a_close_that_only_touches_the_level_is_not_a_breakout():
    bars = _up_then_wick_then_close().iloc[:7].copy()
    bars.iloc[6, bars.columns.get_loc("Close")] = 110
    bars.iloc[6, bars.columns.get_loc("High")] = 112
    assert float(bars["Close"].iloc[6]) == 110
    assert g.body_breakouts(bars, wing=2) == []
    beyond = bars.copy()
    beyond.iloc[6, beyond.columns.get_loc("Close")] = 110.05
    found = g.body_breakouts(beyond, wing=2)
    assert len(found) == 1 and found[0]["direction"] == "up" and found[0]["level"] == pytest.approx(110)


def test_body_close_below_a_swing_low_is_a_down_breakout():
    bars = _down_then_wick_then_close()
    found = g.body_breakouts(bars, wing=2)
    assert len(found) == 1
    event = found[0]
    assert event["direction"] == "down"
    assert event["level"] == pytest.approx(90)
    assert event["time"] == bars.index[7]
    assert event["close"] == pytest.approx(86)


def test_a_wick_through_a_swing_low_is_not_a_breakout():
    bars = _down_then_wick_then_close().iloc[:7]
    lows = g.fractal_swings(bars, wing=2)["lows"]
    assert [item["price"] for item in lows] == pytest.approx([90])
    assert g.body_breakouts(bars, wing=2) == []
    assert float(bars["Low"].iloc[5]) < 90
    assert float(bars["Close"].iloc[5]) >= 90


def test_one_candle_that_clears_two_highs_marks_the_later_level():
    bars = _two_highs_cleared_by_one_close()
    found = g.body_breakouts(bars, wing=2)
    assert len(found) == 1
    assert found[0]["direction"] == "up"
    assert found[0]["level"] == pytest.approx(120)
    assert found[0]["level_time"] == bars.index[6]
    assert found[0]["time"] == bars.index[9]


def test_actual_is_the_latest_breakout_and_peripheral_is_the_one_before():
    bars = _three_up_breakouts()
    reading = g.read(bars, wing=2)
    events = reading["breakouts"]
    assert len(events) == 3
    assert [e["level"] for e in events] == pytest.approx([110, 116, 118])
    assert reading["actual"]["level"] == pytest.approx(118)
    assert reading["actual"]["time"] == events[-1]["time"]
    assert reading["actual"]["direction"] == "up"
    assert reading["peripheral"]["level"] == pytest.approx(116)
    assert reading["peripheral"]["time"] == events[-2]["time"]
    assert reading["peripheral"]["time"] < reading["actual"]["time"]
    # The oldest break is neither label.
    assert reading["peripheral"]["level"] != pytest.approx(110)


def test_two_up_breakouts_read_confirmed_up():
    bars = _three_up_breakouts()
    reading = g.read(bars, wing=2)
    assert reading["actual"]["direction"] == "up"
    assert reading["peripheral"]["direction"] == "up"
    assert reading["agreement"] == "Confirmed up"


def test_two_down_breakouts_read_confirmed_down():
    rows = [
        (100, 110, 99, 100),
        (100, 110, 98, 100),
        (100, 110, 90, 100),
        (100, 110, 97, 100),
        (100, 110, 96, 100),
        (100, 110, 88, 100),
        (100, 110, 95, 100),
        (100, 110, 84, 86),  # body closes under 90; this low is the next swing
        (100, 110, 92, 100),
        (100, 110, 93, 100),
        (100, 110, 94, 100),
        (100, 110, 80, 82),  # body closes under 84
    ]
    reading = g.read(_bars(rows), wing=2)
    assert [e["level"] for e in reading["breakouts"]] == pytest.approx([90, 84])
    assert reading["actual"]["direction"] == "down"
    assert reading["peripheral"]["direction"] == "down"
    assert reading["agreement"] == "Confirmed down"


def test_opposite_breakouts_read_not_confirmed():
    bars = _up_then_down()
    reading = g.read(bars, wing=2)
    assert reading["peripheral"]["direction"] == "up"
    assert reading["actual"]["direction"] == "down"
    assert reading["actual"]["time"] > reading["peripheral"]["time"]
    assert reading["agreement"] == "Not confirmed - opposite directions"


def test_triggers_are_the_latest_swing_high_and_low():
    bars = _up_then_down()
    reading = g.read(bars, wing=2)
    assert reading["upside_trigger"] == pytest.approx(115)
    assert reading["downside_trigger"] == pytest.approx(80)
    assert "body close above" in reading["upside_text"]
    assert "115.00" in reading["upside_text"]
    assert "body close below" in reading["downside_text"]
    assert "80.00" in reading["downside_text"]


def test_last_five_sessions_drop_weekends_and_keep_the_newest():
    # Mon 7 Dec through Tue 15 Dec 2026, plus a Saturday that must not count.
    days = [
        datetime(2026, 12, 7),
        datetime(2026, 12, 8),
        datetime(2026, 12, 9),
        datetime(2026, 12, 10),
        datetime(2026, 12, 11),
        datetime(2026, 12, 12),  # Saturday
        datetime(2026, 12, 14),
        datetime(2026, 12, 15),
    ]
    frames = []
    for day in days:
        idx = pd.date_range(day.replace(hour=9, minute=15), periods=2, freq="15min")
        frames.append(pd.DataFrame(
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 1.0},
            index=idx,
        ))
    bars = pd.concat(frames)
    kept = g.last_sessions(bars, n=5)
    got = sorted({pd.Timestamp(ts).date() for ts in kept.index})
    assert got == [
        datetime(2026, 12, 9).date(),
        datetime(2026, 12, 10).date(),
        datetime(2026, 12, 11).date(),
        datetime(2026, 12, 14).date(),
        datetime(2026, 12, 15).date(),
    ]
    assert all(nchart.is_trading_day(day) for day in got)


def test_labels_name_direction_price_and_ist_time():
    bars = _three_up_breakouts()
    reading = g.read(bars, wing=2)
    actual = g.breakout_label("ACTUAL breakout", reading["actual"])
    peripheral = g.breakout_label("PERIPHERAL breakout", reading["peripheral"])
    assert actual.startswith("ACTUAL breakout")
    assert "up" in actual and "118.00" in actual and "IST" in actual
    assert peripheral.startswith("PERIPHERAL breakout")
    assert "116.00" in peripheral and "IST" in peripheral


def test_chart_draws_breakout_lines_zones_and_the_footer_without_trade_markers():
    bars = g.last_sessions(_three_up_breakouts(), n=5)
    reading = g.read(bars, wing=2)
    zones = {
        "premium_low": 112.0, "premium_high": 116.0,
        "discount_low": 92.0, "discount_high": 96.0,
    }
    fig = g.figure(bars, reading, zones=zones)
    text = " ".join(str(ann.text) for ann in fig.layout.annotations)
    assert "ACTUAL breakout" in text
    assert "PERIPHERAL breakout" in text
    anchors = {}
    for ann in fig.layout.annotations:
        label = str(ann.text)
        if label.startswith("ACTUAL"):
            anchors["actual"] = str(ann.xanchor)
        elif label.startswith("PERIPHERAL"):
            anchors["peripheral"] = str(ann.xanchor)
    assert anchors["actual"] == "right"
    assert anchors["peripheral"] == "left"
    actual_ann = next(ann for ann in fig.layout.annotations if str(ann.text).startswith("ACTUAL"))
    last_high = float(bars["High"].max())
    # The label leaves the last candles clear when the broken level is inside that session.
    assert float(actual_ann.y) > last_high
    assert "up" in text and "118.00" in text and "IST" in text
    assert g.FOOTER in text
    lowered = text.lower()
    for word in ("entry", "exit", "buy", "sell", "long", "short", "target", "stop"):
        assert word not in lowered
    fills = []
    for shape in fig.layout.shapes:
        fill = str(getattr(shape, "fillcolor", "") or "")
        if fill:
            fills.append(fill)
    assert any("128,0,0" in fill for fill in fills)
    assert any("34,197,94" in fill for fill in fills)
    names = [str(trace.name).lower() for trace in fig.data]
    assert not any(word in " ".join(names) for word in ("entry", "exit", "buy", "sell"))


def test_market_hours_refresh_is_sixty_seconds_and_stops_after_the_close():
    ist = timezone(timedelta(hours=5, minutes=30))
    # Friday 11 Dec 2026 is a trading day.
    noon = datetime(2026, 12, 11, 12, 0, tzinfo=ist)
    after = datetime(2026, 12, 11, 15, 30, tzinfo=ist)
    sunday = datetime(2026, 12, 13, 12, 0, tzinfo=ist)
    assert g.refresh_every(noon) == timedelta(seconds=60)
    assert g.refresh_every(after) is None
    assert g.refresh_every(sunday) is None


def test_the_breakout_page_is_on_the_desk_menu():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    home = (root / "Home.py").read_text(encoding="utf-8")
    page = (root / "pages" / "22_Gianluca_Breakouts.py").read_text(encoding="utf-8")
    nifty = (root / "pages" / "0_NIFTY_Chart.py").read_text(encoding="utf-8")
    assert 'page("pages/22_Gianluca_Breakouts.py", "Gianluca Breakouts"' in home
    assert "pages/22_Gianluca_Breakouts.py" in nifty
    assert "zones_as_of_previous_close" in page
    assert "g.FOOTER" in page and "g.CAPTION" in page
    assert "run_every" in page
    assert "entry" not in page.lower() and "exit" not in page.lower()


def test_footer_and_caption_are_the_agreed_sentences():
    assert g.FOOTER == (
        "Not investment advice; past performance doesn't guarantee results; "
        "F&O carries high risk; prices are delayed."
    )
    assert "rule-based reading of Gianluca" in g.CAPTION
