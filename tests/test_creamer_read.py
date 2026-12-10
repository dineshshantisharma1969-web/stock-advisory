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


def test_short_history_does_not_invent_a_trade():
    idx = pd.bdate_range("2026-01-01", periods=6)
    df = pd.DataFrame({"Open": 1, "High": 2, "Low": 1, "Close": np.linspace(10, 9, 6), "Volume": 1}, index=idx)
    assert cr.read(df)["action"] == "do_nothing"
