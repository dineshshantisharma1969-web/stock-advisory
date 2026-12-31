"""Natenberg C1 iron condor. Filters use the previous close. Fills use option prices."""
import math

import pandas as pd
import pytest

from core import natenberg as nb


def _market(rows):
    """rows: (date, high, low, close, vix). VIX is in index points, like 14.0."""
    idx = pd.to_datetime([r[0] for r in rows])
    return pd.DataFrame(
        {
            "High": [r[1] for r in rows],
            "Low": [r[2] for r in rows],
            "Close": [r[3] for r in rows],
            "VIX": [r[4] for r in rows],
        },
        index=idx,
    )


def _chain(day, expiry, spot, quotes):
    """quotes: list of (type, strike, price)."""
    return pd.DataFrame(
        {
            "date": [day] * len(quotes),
            "expiry": [expiry] * len(quotes),
            "type": [q[0] for q in quotes],
            "strike": [q[1] for q in quotes],
            "price": [q[2] for q in quotes],
            "spot": [spot] * len(quotes),
        }
    )


def test_entry_filters_use_the_previous_session():
    # Sideways closes, so ADX stays low and realized volatility stays under India VIX.
    rows = []
    price = 24000.0
    for i in range(40):
        day = pd.Timestamp("2025-01-01") + pd.Timedelta(days=i)
        price += 25 if i % 2 == 0 else -22
        rows.append((day.strftime("%Y-%m-%d"), price + 30, price - 30, price, 13.0))
    market = nb.prepare_market(_market(rows))
    last = market.index[-1]
    prev = market.index[-2]
    assert nb.filters_pass(market.loc[prev])
    # A VIX spike on the entry day itself must not create or cancel the signal.
    spiked = market.copy()
    spiked.loc[last, "VIX"] = 30.0
    assert nb.signal_on(spiked, last) == nb.signal_on(market, last)


def test_vix_outside_the_band_blocks_the_entry():
    row = pd.Series({"VIX": 9.0, "VIX_SMA20": 12.0, "RV20": 10.0, "ADX14": 18.0})
    assert not nb.filters_pass(row)
    row["VIX"] = 23.0
    assert not nb.filters_pass(row)


def test_short_strikes_sit_near_16_delta():
    spot, vix, dte = 25000.0, 0.14, 14
    strikes = nb.choose_strikes(spot, vix, dte)
    assert strikes["sell_put"] < spot < strikes["sell_call"]
    assert strikes["buy_put"] == strikes["sell_put"] - 300
    assert strikes["buy_call"] == strikes["sell_call"] + 300
    put_delta = abs(nb.delta(spot, strikes["sell_put"], dte / 365, vix * 1.10, "PE"))
    call_delta = abs(nb.delta(spot, strikes["sell_call"], dte / 365, vix * 0.96, "CE"))
    assert put_delta == pytest.approx(0.16, abs=0.04)
    assert call_delta == pytest.approx(0.16, abs=0.04)


def test_expiry_closest_to_fourteen_days_is_chosen():
    expiries = [
        pd.Timestamp("2025-06-12").date(),
        pd.Timestamp("2025-06-19").date(),
        pd.Timestamp("2025-06-26").date(),
        pd.Timestamp("2025-07-03").date(),
    ]
    chosen = nb.choose_expiry(pd.Timestamp("2025-06-10").date(), expiries)
    assert chosen == pd.Timestamp("2025-06-26").date()


def test_credit_comes_from_the_four_option_closes():
    chain = _chain(
        pd.Timestamp("2025-06-10").date(),
        pd.Timestamp("2025-06-26").date(),
        25000.0,
        [
            ("PE", 24400, 18.0),
            ("PE", 24700, 42.0),
            ("CE", 25300, 40.0),
            ("CE", 25600, 16.0),
        ],
    )
    legs = {"buy_put": 24400, "sell_put": 24700, "sell_call": 25300, "buy_call": 25600}
    assert nb.chain_credit(chain, pd.Timestamp("2025-06-26").date(), legs) == pytest.approx(48.0)


def test_missing_leg_has_no_credit():
    chain = _chain(
        pd.Timestamp("2025-06-10").date(),
        pd.Timestamp("2025-06-26").date(),
        25000.0,
        [("PE", 24700, 42.0), ("CE", 25300, 40.0), ("CE", 25600, 16.0)],
    )
    legs = {"buy_put": 24400, "sell_put": 24700, "sell_call": 25300, "buy_call": 25600}
    assert nb.chain_credit(chain, pd.Timestamp("2025-06-26").date(), legs) is None


def test_profit_exit_when_the_close_debit_falls_to_45_percent():
    trade = {"credit": 60.0, "stop": 111.0, "target": 27.0, "expiry": "2025-06-26"}
    decision = nb.exit_decision(trade, debit=26.0, dte=8)
    assert decision == "TARGET"


def test_stop_exit_when_the_close_debit_reaches_1_85_times_credit():
    trade = {"credit": 60.0, "stop": 111.0, "target": 27.0, "expiry": "2025-06-26"}
    assert nb.exit_decision(trade, debit=111.0, dte=8) == "STOP"


def test_time_exit_when_two_days_remain():
    trade = {"credit": 60.0, "stop": 111.0, "target": 27.0, "expiry": "2025-06-26"}
    assert nb.exit_decision(trade, debit=40.0, dte=2) == "TIME"
    assert nb.exit_decision(trade, debit=40.0, dte=6) is None


def test_one_lot_is_skipped_when_the_stop_risk_exceeds_15000():
    # Stop distance 1.85x credit minus credit = 0.85 * credit. 0.85 * 280 * 65 > 15000.
    sized = nb.size_trade(credit=280.0, lot=65)
    assert sized is None


def test_size_stays_inside_the_15000_risk_cap():
    sized = nb.size_trade(credit=60.0, lot=65)
    assert sized is not None
    assert sized["lots"] >= 1
    assert sized["risk_rs"] <= 15000
    assert sized["qty"] == sized["lots"] * 65


def test_round_trip_cost_charges_eight_orders():
    legs_in = (18.0, 42.0, 40.0, 16.0)
    legs_out = (8.0, 16.0, 15.0, 6.0)
    cost = nb.round_trip_cost(legs_in, legs_out, qty=65)
    # Eight brokerages of Rs 20, plus statutory charges and slippage, must exceed Rs 160.
    assert cost > 160
    assert cost < 5000


def test_delta_of_a_deep_call_is_near_one():
    assert nb.delta(25000, 20000, 14 / 365, 0.14, "CE") == pytest.approx(1.0, abs=0.02)
    assert math.isfinite(nb.price(25000, 25000, 14 / 365, 0.14, "CE"))
