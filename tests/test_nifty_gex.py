"""Nifty GEX. The rupee figure is gamma * OI * lot * spot^2 * 1%."""
from datetime import datetime, timezone, timedelta

import pytest

from core import fno
from core import nifty_gex as gex

IST = timezone(timedelta(hours=5, minutes=30))


def test_call_gex_is_negative_and_put_gex_is_positive():
    spot, strike, years, iv, lot = 100.0, 100.0, 7 / 365, 0.20, 65
    gamma = fno.bs_greeks(spot, strike, years, 0.068, iv, "CE")["gamma"]
    scale = spot * spot * 0.01 * lot
    row = gex.strike_gex(spot, strike, call_oi=10, put_oi=4, call_iv=20, put_iv=20, years=years, lot=lot)
    assert row["call_gex"] == pytest.approx(-gamma * 10 * scale)
    assert row["put_gex"] == pytest.approx(gamma * 4 * scale)
    assert row["net_gex"] == pytest.approx(row["call_gex"] + row["put_gex"])


def test_a_missing_iv_adds_nothing():
    row = gex.strike_gex(100, 100, call_oi=10, put_oi=10, call_iv=0, put_iv=None, years=7 / 365)
    assert row["call_gex"] == 0
    assert row["put_gex"] == 0


def test_the_book_sums_the_chain_and_names_the_extremes():
    now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
    rows = [
        {"strike": 100, "ce_oi": 0, "pe_oi": 50, "ce_iv": 20, "pe_iv": 20},
        {"strike": 110, "ce_oi": 80, "pe_oi": 0, "ce_iv": 20, "pe_iv": 20},
    ]
    book = gex.gex_book(rows, spot=105, expiry="22-Dec-2026", now=now, lot=65)
    assert book["net_gex"] == pytest.approx(book["call_gex"] + book["put_gex"])
    assert book["call_gex"] < 0
    assert book["put_gex"] > 0
    assert book["positive_strike"] == 100
    assert book["negative_strike"] == 110
    assert book["stance"] == "short gamma" or book["stance"] == "long gamma"
    text = gex.report(book)
    assert "Nifty GEX" in text
    assert "Not investment advice" in text


def test_gamma_flip_is_between_a_positive_and_a_negative_strike():
    strikes = [
        {"strike": 100, "net_gex": 10.0},
        {"strike": 110, "net_gex": -30.0},
    ]
    # Walked from 110 down: start -30, then +10 makes the sum -20. No sign change
    # from the first step alone. Two strikes where the lower one overwhelms:
    strikes = [
        {"strike": 100, "net_gex": 50.0},
        {"strike": 110, "net_gex": -20.0},
    ]
    flip = gex._flip(strikes)
    assert flip is not None
    assert 100 < flip < 110
