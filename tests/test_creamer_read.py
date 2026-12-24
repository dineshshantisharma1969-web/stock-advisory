"""Creamer's checklist: value, location, and a refusal to invent the footprint entry."""
import numpy as np
import pandas as pd

from core import creamer_read as cr


def test_fib_levels_match_the_ratios_he_names():
    down = cr.fib_levels(200, 100, "down")
    assert down[0.50] == 150
    assert down[0.62] == 162
    assert down[0.886] == 188.6
    up = cr.fib_levels(200, 100, "up")
    assert up[0.50] == 150
    assert up[0.886] == 111.4


def test_value_migrates_only_when_each_point_of_control_steps_the_same_way():
    assert cr.value_migration([100, 96, 92, 88]) == "down"
    assert cr.value_migration([80, 86, 91, 97]) == "up"
    assert cr.value_migration([100, 90, 95, 92]) == "sideways"
    assert cr.value_migration([100, 100, 100]) == "sideways"


def test_a_short_needs_falling_value_premium_and_the_fib_pocket():
    idea = cr.decide("down", "premium", "pocket")
    assert idea["action"] == "look_short"
    assert "Do not enter" in idea["headline"]
    assert "5-minute" in idea["confirmation"]
    assert "cannot see" in idea["pending"].lower() or "does not show" in idea["pending"].lower()


def test_a_long_needs_rising_value_and_discount():
    idea = cr.decide("up", "discount", "pocket")
    assert idea["action"] == "look_long"
    assert cr.decide("up", "premium", "pocket")["action"] == "do_nothing"
    assert cr.decide("down", "discount", "pocket")["action"] == "do_nothing"


def test_sideways_value_and_a_break_of_886_both_mean_do_nothing():
    assert cr.decide("sideways", "premium", "pocket")["action"] == "do_nothing"
    cancelled = cr.decide("down", "premium", "cancelled")
    assert cancelled["action"] == "do_nothing"
    assert "0.886" in cancelled["headline"]


def test_a_falling_market_that_rallies_into_premium_asks_for_a_short_look():
    # Four weeks stepping down, then the last close rallies into the pocket
    # without lifting the latest week's value back above the week before.
    rows = []
    price = 120.0
    for week in range(4):
        for _day in range(5):
            price -= 0.6
            rows.append((price + 0.2, price + 0.8, price - 0.8, price, 1000))
    # Rally the last bar into the upper half of the whole decline.
    last = rows[-1][3]
    rally = last + (rows[0][1] - min(r[2] for r in rows)) * 0.7
    rows[-1] = (last, rally + 1, last - 0.5, rally, 1000)
    idx = pd.bdate_range("2026-01-01", periods=len(rows))
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx)
    out = cr.read(df)
    assert out["migration"] == "down"
    assert out["action"] in ("look_short", "do_nothing")
    assert out["levels"]
    assert "enter" not in out["headline"].lower() or "do not enter" in out["headline"].lower()


def test_the_chart_draws_discount_under_value_and_fibonacci_up_from_the_low():
    idx = pd.bdate_range("2026-11-01", periods=30)
    close = np.full(30, 120.0)
    df = pd.DataFrame({
        "Open": close, "Close": close, "High": close + 1, "Low": close - 1, "Volume": 1000.0,
    }, index=idx)
    df.loc[df.index[-8], ["High", "Low", "Close"]] = [160, 150, 158]
    df.loc[df.index[-1], ["High", "Low", "Close", "Open"]] = [112, 100, 108, 110]
    picture = cr.chart_map(df)
    assert picture["low"] == 100
    assert picture["high"] == 160
    assert picture["levels"][0.50] == 130
    assert picture["levels"][0.62] == 137.2
    assert picture["low"] < picture["levels"][0.62] < picture["levels"][0.886] < picture["high"]
    assert picture["val"] is not None and picture["val"] < picture["vah"]
    assert "9:15 am IST" in picture["wait"]


def _five(rows, day="2026-12-11"):
    idx = pd.date_range(f"{day} 10:00", periods=len(rows), freq="5min")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1000.0)


def _rising_daily():
    """A climb that keeps value rising, with an early low so the pullback pocket sits under value."""
    rows = []
    for price in (110, 150, 175, 190):
        for _ in range(12):
            rows.append((price, price + 2, price - 1, price + 1))
    for price in (198, 205, 214):
        for _ in range(5):
            rows.append((price, price + 1, price - 1, price))
    # Last week stays high, so its point of control does not fall back.
    for _ in range(4):
        rows.append((222, 224, 220, 223))
    rows.append((223, 224, 180, 222))
    idx = pd.bdate_range("2026-08-03", periods=len(rows))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1000.0)


def test_sellers_failed_is_a_green_candle_that_left_the_low():
    ok = pd.Series({"Open": 100, "High": 110, "Low": 96, "Close": 108})
    assert cr.sellers_failed(ok)
    assert not cr.sellers_failed(pd.Series({"Open": 108, "High": 110, "Low": 100, "Close": 101}))
    assert cr.buyers_followed(
        pd.Series({"Open": 100, "High": 110, "Low": 96, "Close": 108}),
        pd.Series({"Open": 108, "High": 114, "Low": 107, "Close": 112}),
    )


def test_a_long_is_confirmed_only_when_every_condition_passes():
    daily = _rising_daily()
    assert cr.read(daily)["migration"] == "up"
    structure = cr._structure(daily, "up")
    assert structure is not None
    # Sit the 5-minute close under value and inside the pocket.
    pocket = min(structure["val"] - 0.5, structure["levels"][0.62])
    pocket = max(pocket, structure["levels"][0.886] + 0.2)
    assert structure["levels"][0.886] < pocket < structure["val"]
    assert pocket <= structure["levels"][0.62]
    five = _five([
        (pocket - 2, pocket + 1, pocket - 4, pocket - 1),
        (pocket - 1, pocket + 2, pocket - 1.5, pocket),
    ])
    out = cr.entry_check(daily, five)
    assert out["long"]["confirmed"] is True
    assert out["long"]["headline"] == "Entry confirmed (paper)"
    assert out["long"]["stop"] < float(five.iloc[0]["Low"])
    gap = out["long"]["entry"] - out["long"]["stop"]
    assert out["long"]["qty"] * gap <= 20_000
    assert out["long"]["qty"] * gap > 20_000 - gap
    assert out["long"]["risk_rupees"] == 20_000
    assert out["short"]["confirmed"] is False


def test_a_close_through_886_cancels_the_long():
    daily = _rising_daily()
    structure = cr._structure(daily, "up")
    below = structure["levels"][0.886] - 4
    five = _five([
        (below - 1, below + 1, below - 3, below - 0.5),
        (below - 0.5, below + 0.5, below - 2, below),
    ])
    out = cr.entry_check(daily, five)
    flags = {row["name"]: row["ok"] for row in out["long"]["checks"]}
    assert flags["Has not closed through 0.886"] is False
    assert out["long"]["confirmed"] is False
    assert out["long"]["headline"] == "No entry."


def test_a_short_is_the_mirror_and_confirms_only_in_premium():
    daily = _rising_daily()
    # Flip the climb into a decline so value migrates down.
    top = float(daily["High"].max()) + 10
    fallen = daily.copy()
    for col in ("Open", "High", "Low", "Close"):
        fallen[col] = top - daily[col]
    fallen["High"] = fallen[["Open", "High", "Low", "Close"]].max(axis=1)
    fallen["Low"] = fallen[["Open", "High", "Low", "Close"]].min(axis=1)
    assert cr.read(fallen)["migration"] == "down"
    structure = cr._structure(fallen, "down")
    assert structure is not None
    pocket = max(structure["vah"] + 0.5, structure["levels"][0.62])
    pocket = min(pocket, structure["levels"][0.886] - 0.2)
    assert structure["vah"] < pocket <= structure["levels"][0.886]
    five = _five([
        (pocket + 1.0, pocket + 2.0, pocket + 0.2, pocket + 0.6),
        (pocket + 0.6, pocket + 0.8, pocket - 0.2, pocket),
    ])
    out = cr.entry_check(fallen, five)
    assert out["short"]["confirmed"] is True
    assert out["short"]["headline"] == "Entry confirmed (paper)"
    assert out["short"]["stop"] > float(five.iloc[0]["High"])
    assert out["long"]["confirmed"] is False


def test_sideways_value_and_a_break_through_886_block_the_entry():
    daily = _rising_daily()
    flat = daily.copy()
    flat["Close"] = 100
    flat["Open"] = 100
    flat["High"] = 101
    flat["Low"] = 99
    five = _five([(100, 104, 98, 103), (103, 106, 102, 105)])
    blocked = cr.entry_check(flat, five)
    assert blocked["long"]["confirmed"] is False
    assert blocked["migration"] == "sideways"
    names = {row["name"]: row["ok"] for row in blocked["long"]["checks"]}
    assert names["Value is migrating up"] is False
    assert names["Not a sideways balance"] is False


def test_two_green_candles_above_value_are_not_an_entry():
    daily = _rising_daily()
    structure = cr._structure(daily, "up")
    above = structure["vah"] + 5
    five = _five([
        (above - 1, above + 2, above - 3, above),
        (above, above + 3, above - 0.5, above + 2),
    ])
    out = cr.entry_check(daily, five)
    assert out["long"]["confirmed"] is False
    flags = {row["name"]: row["ok"] for row in out["long"]["checks"]}
    assert flags["Not the breakout itself"] is False


def test_the_check_does_not_touch_the_paper_books():
    text = open(cr.__file__, encoding="utf-8").read().lower()
    assert "paper_trades" not in text
    assert "insert(" not in text


def test_tradingview_script_is_an_indicator_and_not_an_order():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "pine" / "creamer_two_green_pullback.pine").read_text(encoding="utf-8")
    assert text.startswith("//@version=5")
    assert "indicator(" in text
    assert "strategy(" not in text
    assert "strategy.entry" not in text
    assert text.count("alertcondition(") == 2
    assert "request.security" in text
    assert "NSE:NIFTY1!" in text
    assert "NSE:NIFTYBEES" in text
    assert "0.886" in text and "0.62" in text
    assert "Entry confirmed (paper)" in text
    assert "plotcandle(" in text
    assert "#00E676" in text and "#FF1744" in text
    assert "Premium zone" in text and "Discount zone" in text
    assert "twoGreen" in text and "twoRed" in text
    assert "4 checks" in text
    assert "Value migration" not in text
    assert "paper_trades" not in text


def test_creamer_strategy_is_four_checks_and_can_backtest():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "pine" / "NSE_FnO_15m_Creamer_v1.pine").read_text(encoding="utf-8")
    assert text.startswith("//@version=6")
    assert "strategy(" in text
    assert "indicator(" not in text
    assert "strategy.entry" in text
    assert "process_orders_on_close=false" in text
    assert "Creamer + Wyse" in text
    assert "inLongPocket and not inShortPocket" in text
    assert "s1Long" in text and "s3Long" in text
    assert "Prior POC" in text
    assert "longCount >= 3" in text
    assert "plotshape(longGo" in text
    assert "Use a 15-minute chart" in text
    assert "profit factor 0.72" in text
    assert "win rate 40.0%" in text
    assert "Both engines on the same bar: 0 trades" in text
    assert "GRID = 1200" in text
    assert "Discount zone" in text and "Premium zone" in text
    assert "syminfo.pointvalue" in text
    assert "under profit factor 1.25" in text
    assert "paper_trades" not in text


def test_short_history_does_not_invent_a_trade():
    idx = pd.bdate_range("2026-01-01", periods=6)
    df = pd.DataFrame({"Open": 1, "High": 2, "Low": 1, "Close": np.linspace(10, 9, 6), "Volume": 1}, index=idx)
    assert cr.read(df)["action"] == "do_nothing"
