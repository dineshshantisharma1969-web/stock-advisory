"""Live Chris Creamer zones from confirmed 15-minute swings. Paper trading only."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core import creamer_five as cf
from core import creamer_live as live
from core import nifty_chart as nchart

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parents[1]


def _session_index(day: str) -> pd.DatetimeIndex:
    return pd.date_range(f"{day} 09:15", f"{day} 15:25", freq="5min")


def _bars_from_15(day: str, highs, lows, opens=None, closes=None) -> pd.DataFrame:
    """Three identical 5-minute bars inside each 15-minute bar on the 09:15 grid."""
    idx = _session_index(day)
    n15 = len(highs)
    assert len(idx) == n15 * 3
    rows = []
    for i in range(n15):
        high = float(highs[i])
        low = float(lows[i])
        open_ = float(opens[i] if opens is not None else (high + low) / 2)
        close = float(closes[i] if closes is not None else (high + low) / 2)
        for _ in range(3):
            rows.append((open_, high, low, close, 1000.0))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx)


def _quiet_15(n=25, mid=25000.0):
    high = np.full(n, mid + 8.0)
    low = np.full(n, mid - 8.0)
    return high, low


def _swing_day(day: str, high_at: int, low_at: int, swing_high: float, swing_low: float, mid=25000.0):
    high, low = _quiet_15(mid=mid)
    high[high_at] = swing_high
    low[high_at] = swing_high - 12
    low[low_at] = swing_low
    high[low_at] = swing_low + 12
    return _bars_from_15(day, high, low)


def _history():
    """Two sessions. Day 1 prints a 15m swing high then a swing low. Day 2 is quieter."""
    day1 = _swing_day("2026-12-28", high_at=6, low_at=14, swing_high=25200.0, swing_low=24800.0)
    day2 = _swing_day("2026-12-29", high_at=8, low_at=16, swing_high=25120.0, swing_low=24880.0, mid=25000.0)
    return pd.concat([day1, day2])


def test_fib_bands_match_the_python_and_pine_ratios():
    bands = live.fib_bands(25200.0, 24800.0)
    span = 400.0
    assert bands["premium"] == [round(24800.0 + 0.62 * span, 2), round(24800.0 + 0.886 * span, 2)]
    assert bands["discount"] == [round(25200.0 - 0.886 * span, 2), round(25200.0 - 0.62 * span, 2)]
    edges = live.zone_edges(25200.0, 24800.0)
    assert edges["premium_low"] == bands["premium"][0]
    assert edges["premium_high"] == bands["premium"][1]
    assert edges["discount_low"] == bands["discount"][0]
    assert edges["discount_high"] == bands["discount"][1]


def test_a_15m_pivot_is_unknown_until_the_third_bar_to_its_right_has_closed():
    bars = _swing_day("2026-12-29", high_at=6, low_at=14, swing_high=25200.0, swing_low=24800.0)
    # Pivot high sits on the 10:45 15m bar (index 6). It is confirmed at the close of 11:30.
    before = bars[bars.index <= pd.Timestamp("2026-12-29 11:25")]
    after = bars[bars.index <= pd.Timestamp("2026-12-29 11:40")]
    pivots_before = live.confirmed_pivots(live.to_15m(before))
    pivots_after = live.confirmed_pivots(live.to_15m(after))
    assert not any(p["kind"] == "H" and p["price"] == pytest.approx(25200.0) for p in pivots_before)
    assert any(p["kind"] == "H" and p["price"] == pytest.approx(25200.0) for p in pivots_after)
    known = [p["known"] for p in pivots_after if p["kind"] == "H" and abs(p["price"] - 25200.0) < 1e-6][0]
    assert pd.Timestamp(known) == pd.Timestamp("2026-12-29 11:45")


def test_live_zones_use_the_latest_confirmed_15m_swings_across_sessions():
    bars = _history()
    zones = live.zones_as_of(bars)
    assert zones is not None
    assert zones["swing_high"] == pytest.approx(25120.0)
    assert zones["swing_low"] == pytest.approx(24880.0)
    expect = live.fib_bands(25120.0, 24880.0)
    assert zones["premium"] == expect["premium"]
    assert zones["discount"] == expect["discount"]
    assert zones["premium_low"] < zones["premium_high"]
    assert zones["discount_low"] < zones["discount_high"]


def test_a_forming_five_minute_bar_does_not_move_the_zones():
    bars = _history()
    last = bars.index[-1]
    spiked = bars.copy()
    spiked.loc[last, ["High", "Close"]] = [26000.0, 25990.0]
    now = last + pd.Timedelta(minutes=2)
    completed = live.drop_forming_bar(spiked, now=now)
    assert completed.index[-1] < last
    assert live.zones_as_of(completed)["swing_high"] == live.zones_as_of(live.drop_forming_bar(bars, now=now))["swing_high"]
    later = live.drop_forming_bar(spiked, now=last + pd.Timedelta(minutes=5))
    assert later.index[-1] == last


def test_previous_session_zones_ignore_todays_bars():
    bars = _history()
    today = bars[bars.index.strftime("%Y-%m-%d") == "2026-12-29"].copy()
    today["High"] = 26000.0
    today["Low"] = 24000.0
    mixed = pd.concat([bars[bars.index.strftime("%Y-%m-%d") == "2026-12-28"], today])
    prev = live.previous_session_zones(bars)
    live_now = live.zones_as_of(bars)
    frozen = live.zones_as_of(bars[bars.index.strftime("%Y-%m-%d") == "2026-12-28"])
    mutated_prev = live.previous_session_zones(mixed)
    assert prev["swing_high"] == pytest.approx(frozen["swing_high"])
    assert prev["swing_low"] == pytest.approx(frozen["swing_low"])
    assert mutated_prev["swing_high"] == pytest.approx(frozen["swing_high"])
    assert prev["caption"].lower().startswith("previous")
    assert live_now["caption"].lower().startswith("live")
    assert prev["premium"] != live_now["premium"] or prev["discount"] != live_now["discount"]


def _session_with_tail(rows_tail, day="2026-12-29"):
    bars = _history()
    session = bars[bars.index.strftime("%Y-%m-%d") == day]
    start = session.index[-len(rows_tail)]
    for i, row in enumerate(rows_tail):
        bars.loc[start + pd.Timedelta(minutes=5 * i), ["Open", "High", "Low", "Close"]] = row
    return bars


def test_two_red_closes_inside_premium_are_premium_sell():
    zones = live.zones_as_of(_history())
    mid = (zones["premium"][0] + zones["premium"][1]) / 2
    bars = _session_with_tail([
        (mid + 8, mid + 10, mid + 4, mid + 6),
        (mid + 6, mid + 7, mid + 1, mid + 2),
        (mid + 2, mid + 3, mid - 2, mid - 1),
    ])
    hits = live.session_triggers(bars)
    kinds = [row["type"] for row in hits]
    assert "PREMIUM_SELL" in kinds
    sell = [row for row in hits if row["type"] == "PREMIUM_SELL"][-1]
    assert sell["side"] == "short"
    assert "put" in sell["paper"].lower()
    assert sell["close"] == pytest.approx(mid - 1)


def test_two_green_closes_inside_discount_are_discount_buy():
    zones = live.zones_as_of(_history())
    mid = (zones["discount"][0] + zones["discount"][1]) / 2
    bars = _session_with_tail([
        (mid - 8, mid - 4, mid - 10, mid - 6),
        (mid - 6, mid - 1, mid - 7, mid - 2),
        (mid - 2, mid + 3, mid - 3, mid + 2),
    ])
    hits = live.session_triggers(bars)
    assert any(row["type"] == "DISCOUNT_BUY" for row in hits)
    buy = [row for row in hits if row["type"] == "DISCOUNT_BUY"][-1]
    assert buy["side"] == "long"
    assert "call" in buy["paper"].lower()


def test_discount_reclaim_needs_a_close_back_above_the_bottom_then_two_green_candles():
    zones = live.zones_as_of(_history())
    d_lo, d_hi = zones["discount"]
    mid = (d_lo + d_hi) / 2
    bars = _session_with_tail([
        (d_lo + 4, d_lo + 6, d_lo - 8, d_lo - 4),
        (d_lo - 3, mid, d_lo - 2, mid - 2),
        (mid - 2, mid + 2, mid - 4, mid),
        (mid, mid + 6, mid - 1, mid + 4),
    ])
    hits = live.session_triggers(bars)
    kinds = [row["type"] for row in hits]
    assert "DISCOUNT_RECLAIM" in kinds or "DISCOUNT_BUY" in kinds
    buy_side = [row for row in hits if row["type"] in ("DISCOUNT_BUY", "DISCOUNT_RECLAIM")]
    assert buy_side
    assert buy_side[0]["side"] == "long"


def test_each_side_fires_once_per_zone_per_day():
    zones = live.zones_as_of(_history())
    mid = (zones["premium"][0] + zones["premium"][1]) / 2
    bars = _session_with_tail([
        (mid + 10, mid + 12, mid + 6, mid + 8),
        (mid + 8, mid + 9, mid + 3, mid + 4),
        (mid + 4, mid + 5, mid, mid + 1),
        (mid + 1, mid + 2, mid - 3, mid - 2),
    ])
    sells = [row for row in live.session_triggers(bars) if row["type"] == "PREMIUM_SELL"]
    assert len(sells) == 1


def test_gex_and_order_flow_do_not_block_a_creamer_signal():
    zones = live.zones_as_of(_history())
    mid = (zones["discount"][0] + zones["discount"][1]) / 2
    bars = _session_with_tail([
        (mid - 8, mid - 4, mid - 10, mid - 6),
        (mid - 6, mid - 1, mid - 7, mid - 2),
        (mid - 2, mid + 3, mid - 3, mid + 2),
    ])
    blocked = live.paper_signal(bars, gex_net=-5_000.0, order_flow_ok=False)
    assert blocked["take"] is True
    assert blocked["setup"]["type"] in ("DISCOUNT_BUY", "DISCOUNT_RECLAIM")
    assert "gex" not in blocked["line"].lower() or "information" in blocked["line"].lower()


def test_the_live_figure_is_maroon_and_green_and_draws_no_trades():
    bars = _history()
    zones = live.zones_as_of(bars)
    prev = live.previous_session_zones(bars)
    fig = cf.figure(
        bars.tail(40), cf.resolve_anchors(bars), volume_label="synthetic",
        zones=zones, ref_zones=prev, trades=[{"side": "long", "time": bars.index[-1], "entry": 25000.0}],
    )
    words = []
    words.append(fig.layout.title.text or "")
    for ann in fig.layout.annotations:
        words.append(ann.text or "")
    ticktext = " ".join(str(item) for item in (fig.layout.yaxis.ticktext or []))
    shown = " ".join(words) + " " + ticktext
    for label in (
        f"Premium high  {zones['premium_high']:,.2f}",
        f"Premium low  {zones['premium_low']:,.2f}",
        f"Discount high  {zones['discount_high']:,.2f}",
        f"Discount low  {zones['discount_low']:,.2f}",
    ):
        assert label in shown
    fills = [s.fillcolor or "" for s in fig.layout.shapes if s.type == "rect"]
    assert any("128,0,0" in color or "128, 0, 0" in color for color in fills)
    assert any("0,128,0" in color or "0, 128, 0" in color or "34,197,94" in color for color in fills)
    assert "Paper long" not in shown and "Paper short" not in shown
    assert "POC" in shown
    assert "Prev premium high" in shown and "Prev discount low" in shown


def test_the_volume_profile_page_shows_live_zones_and_does_not_gate_on_gex():
    page = (ROOT / "pages" / "21_Volume_Profile_Read.py").read_text(encoding="utf-8")
    assert "creamer_live" in page
    assert "PREMIUM_SELL" in page
    assert "DISCOUNT_BUY" in page
    assert "DISCOUNT_RECLAIM" in page
    assert "previous" in page.lower()
    assert "drop_forming_bar" in page or "completed" in page.lower()
    assert "so no trade is taken" not in page.lower()
    assert "morning_call" not in page
    assert "kite.place" not in page
    assert "order(" not in page
    assert "trades=trades" not in page


def test_cash_swing_is_still_the_paper_book_and_gianluca_does_not_gate_creamer():
    from core import chris_swing
    assert chris_swing.BOOK == "fwd-chris"
    page = (ROOT / "pages" / "21_Volume_Profile_Read.py").read_text(encoding="utf-8")
    assert "gianluca" not in page.lower()
    assert "natenberg" not in page.lower()
    home = (ROOT / "Home.py").read_text(encoding="utf-8")
    assert "Volume profile read" in home
    paper = (ROOT / "pages" / "15_Paper_Trading.py").read_text(encoding="utf-8")
    assert "chris_swing" in paper


def test_demo_five_minute_has_enough_sessions_for_live_zones():
    from core import nifty_feed
    bars, label = nifty_feed.load_five_minute(demo=True)
    assert "Demo" in label
    zones = live.zones_as_of(bars)
    assert zones is not None
    assert zones["swing_high"] > zones["swing_low"]


def test_yahoo_five_minute_history_covers_prior_sessions():
    text = (ROOT / "core" / "nifty_feed.py").read_text(encoding="utf-8")
    assert '"60d"' in text or "'60d'" in text
    assert "5m" in text
