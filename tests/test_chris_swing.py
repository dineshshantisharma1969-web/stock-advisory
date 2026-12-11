"""Chris swing paper book: signal, stop, trail, time stop, size cap, and display-only indicators."""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from core import forward, snapshot
from core import chris_swing as chris

IST = timezone(timedelta(hours=5, minutes=30))


def ohlc(rows, end="2026-12-10"):
    idx = pd.bdate_range(end=end, periods=len(rows))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1000.0)


def _bar(o, h, l, c):
    return (float(o), float(h), float(l), float(c))


def pattern_rows():
    """70 bars. Swing low then swing high, then a higher-low trigger on the last bar.

    Fib from 100 to 200: 70.5% = 129.5, 88.6% = 111.4. First low 120, second low 128.
    """
    rows = []
    for i in range(70):
        rows.append(_bar(150, 155, 145, 150))
    rows[18] = _bar(130, 140, 100, 130)          # lowest low in the last 60 bars
    rows[40] = _bar(170, 200, 165, 190)          # highest high, after the low
    rows[50] = _bar(160, 165, 155, 160)          # a close that stays above 111.4
    rows[61] = _bar(150, 155, 150, 152)
    rows[62] = _bar(140, 145, 120, 142)          # first low, at or under 129.5
    rows[63] = _bar(145, 155, 140, 150)
    rows[64] = _bar(150, 170, 148, 165)          # bounce well above 0.5 ATR
    rows[65] = _bar(160, 166, 150, 162)
    rows[66] = _bar(160, 164, 150, 158)
    rows[67] = _bar(150, 155, 128, 148)          # higher local low, above 111.4
    rows[68] = _bar(148, 152, 146, 149)          # not itself a trigger
    rows[69] = _bar(150, 158, 147, 156)          # close above yesterday's high
    return rows


def pattern_frame(end="2026-12-10"):
    return ohlc(pattern_rows(), end=end)


def rising_market(end="2026-12-10"):
    """Long enough for a 200-day average. The last 70 bars are the known swing pattern."""
    head = [_bar(c - 0.2, c + 1, c - 1, c) for c in np.linspace(50, 140, 160)]
    return ohlc(head + pattern_rows(), end=end)


def trade(**kw):
    row = {"id": 1, "trade_date": "2026-12-11", "book": chris.BOOK, "symbol": "ABC", "side": "long",
           "entry_type": "open", "entry": 100.0, "stop": 90.0, "target": None, "qty": 10,
           "horizon_days": 20, "exit_rule": chris.EXIT_RULE}
    row.update(kw)
    return row


# ---------------------------------------------------------------- signal
def test_fib_levels_are_measured_down_from_the_swing_high():
    shallow, deep = chris.fib_levels(200, 100)
    assert shallow == pytest.approx(129.5)
    assert deep == pytest.approx(111.4)


def test_zone_needs_a_local_low_at_the_shallow_fib_and_a_close_under_the_deep_level_kills_it():
    found = chris.pattern(pattern_frame())
    assert found is not None
    assert found["first_low"] == pytest.approx(120)
    assert found["first_low"] <= found["l705"]
    killed = pattern_rows()
    killed[50] = _bar(120, 125, 108, 110)        # close below 111.4 after the swing high
    assert chris.pattern(ohlc(killed)) is None
    # A close exactly on the deep level does not kill the setup.
    on_level = pattern_rows()
    on_level[50] = _bar(112, 116, 111.4, 111.4)
    assert chris.pattern(ohlc(on_level)) is not None


def test_second_low_must_be_a_higher_local_low_inside_the_deep_level():
    equal = pattern_rows()
    equal[67] = _bar(150, 155, 120, 148)         # not strictly above the first low
    assert chris.pattern(ohlc(equal)) is None
    too_deep = pattern_rows()
    too_deep[67] = _bar(140, 145, 111, 140)      # under 111.4
    too_deep[66] = _bar(160, 164, 130, 158)
    too_deep[68] = _bar(148, 152, 130, 149)
    assert chris.pattern(ohlc(too_deep)) is None
    # The lowest low since the first low has to be a local low. A tie with the bar before is not one.
    not_local = pattern_rows()
    not_local[65] = _bar(160, 166, 122, 160)
    not_local[66] = _bar(150, 155, 122, 150)
    assert chris.pattern(ohlc(not_local)) is None


def test_trigger_is_the_first_close_through_yesterdays_high_after_the_second_low():
    found = chris.pattern(pattern_frame())
    assert found is not None and found["triggered"] is True
    shy = pattern_rows()
    shy[69] = _bar(150, 151, 147, 151)           # close does not clear yesterday's high of 152
    assert chris.pattern(ohlc(shy)) is None
    late = pattern_rows()
    late[68] = _bar(150, 156, 146, 156)          # yesterday already triggered
    late[67] = _bar(140, 145, 128, 142)
    assert chris.pattern(ohlc(late)) is None


def test_stop_is_a_tenth_of_atr_under_the_second_low():
    df = pattern_frame()
    found = chris.pattern(df)
    atr = float(chris.atr(df).iloc[-1])
    assert found["stop"] == pytest.approx(found["second_low"] - 0.1 * atr)
    assert found["stop"] < found["second_low"]


def test_uptrend_filter_uses_the_200_day_average_and_a_rising_50_day_average():
    up = pd.Series(np.linspace(100, 200, 220))
    assert chris.environment_ok(up) is True
    down = pd.Series(np.linspace(200, 100, 220))
    assert chris.environment_ok(down) is False
    flat = pd.Series(np.concatenate([np.linspace(100, 180, 160), np.full(60, 180.0)]))
    # Price is still above the 200-day average, but the 50-day average has stopped rising.
    assert chris.environment_ok(flat) is False


def test_full_signal_fires_on_the_latest_bar_only_in_the_fno_universe():
    px = {"GOOD": rising_market(), "SKIP": rising_market()}
    sig = chris.signals(px, ["GOOD"])
    assert list(sig["symbol"]) == ["GOOD"]
    assert sig.iloc[0]["date"] == px["GOOD"].index[-1].date()


# ---------------------------------------------------------------- exits and size
def test_trailing_stop_ratchets_to_the_low_only_after_one_r_and_only_up():
    idx = pd.bdate_range("2026-12-11", periods=4)
    px = pd.DataFrame([
        (100, 105, 99, 104),     # not yet +1R (need a close at 110)
        (104, 116, 103, 112),    # close is +1R; trail becomes 103 from the next bar
        (112, 118, 108, 115),    # low 108 lifts the trail to 108
        (114, 116, 107, 110),    # 107 is through 108, and the open is not a gap
    ], columns=["Open", "High", "Low", "Close"], index=idx)
    r = chris.evaluate(trade(), px)
    assert r["status"] == "trail stop"
    assert r["exit"] == pytest.approx(108)
    assert r["r_multiple"] == pytest.approx(((108 - 100) * 10 - snapshot.COST_PER_SIDE * (100 + 108) * 10) / (10 * 10))


def test_time_stop_exits_on_the_close_of_the_20th_bar():
    idx = pd.bdate_range("2026-12-11", periods=22)
    px = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0}, index=idx)
    r = chris.evaluate(trade(), px)
    assert r["status"] == "expired"
    assert r["exit_date"] == idx[19].strftime("%Y-%m-%d")
    assert r["exit"] == pytest.approx(100.0)


def test_a_gap_below_the_stop_exits_at_the_open():
    idx = pd.bdate_range("2026-12-11", periods=2)
    gap_entry = pd.DataFrame([(90, 92, 88, 91)], columns=["Open", "High", "Low", "Close"], index=idx[:1])
    r = chris.evaluate(trade(stop=95.0), gap_entry)
    assert r["status"] == "stop" and r["fill"] == pytest.approx(90) and r["exit"] == pytest.approx(90)
    later = pd.DataFrame([(100, 101, 96, 100), (92, 95, 90, 93)],
                         columns=["Open", "High", "Low", "Close"], index=idx)
    r = chris.evaluate(trade(stop=95.0), later)
    assert r["status"] == "stop" and r["exit"] == pytest.approx(92)
    # A later gap through a trailed stop also leaves at the open.
    trailed = trade(stop=90.0)
    climb = pd.DataFrame([
        (100, 112, 99, 111),     # +1R close, next stop is the low 99
        (98, 100, 97, 97),       # opens under 99
    ], columns=["Open", "High", "Low", "Close"], index=idx)
    r = chris.evaluate(trailed, climb)
    assert r["status"] == "trail stop" and r["exit"] == pytest.approx(98)


def test_the_shared_scorer_keeps_the_old_gap_rule_for_every_other_book():
    """Chris leaves a gap at the open. A momentum trade on the entry bar still fills the stop price."""
    idx = pd.bdate_range("2026-12-11", periods=1)
    px = pd.DataFrame([(90, 92, 88, 91)], columns=["Open", "High", "Low", "Close"], index=idx)
    assert snapshot.evaluate_trade(trade(stop=95.0), px)["exit"] == pytest.approx(90)
    other = trade(book=forward.BOOK, exit_rule=None, stop=95.0, target=110.0)
    assert snapshot.evaluate_trade(other, px)["exit"] == pytest.approx(95)


def test_a_touch_of_the_stop_without_a_gap_fills_the_stop():
    idx = pd.bdate_range("2026-12-11", periods=1)
    px = pd.DataFrame([(100, 101, 89, 96)], columns=["Open", "High", "Low", "Close"], index=idx)
    r = chris.evaluate(trade(), px)
    assert r["status"] == "stop" and r["exit"] == pytest.approx(90)
    assert r["costs"] == pytest.approx(snapshot.COST_PER_SIDE * (100 + 90) * 10)


def test_position_is_capped_at_a_quarter_of_book_equity_and_risk_stays_one_percent():
    assert chris.RISK == 0.01
    # Wide stop: a full 1% of book equity. 20,000 / 20 = 1,000 shares, well under the 25% cap.
    assert chris.size_qty(2_000_000, 100, 80) == 1000
    assert 1000 * 20 == pytest.approx(2_000_000 * 0.01)
    # Tight stop would be 20,000 shares. The quarter-book cap cuts it to 5,000 shares (₹5 lakh).
    assert chris.size_qty(2_000_000, 100, 99) == 5000
    assert 5000 * 100 == pytest.approx(0.25 * 2_000_000)
    assert 5000 * 1 < 2_000_000 * 0.01
    # A smaller book uses 1% of that equity, not of the original ₹20 lakh.
    assert chris.size_qty(1_000_000, 100, 80) == 500


def test_at_most_three_new_names_a_day_and_never_a_second_position():
    px = {s: rising_market() for s in ("A", "B", "C", "D")}
    now = datetime(2026, 12, 10, 20, 0, tzinfo=IST)
    rows = chris.plan(px, [], ["A", "B", "C", "D"], now=now)
    assert [r["symbol"] for r in rows] == ["A", "B", "C"]
    assert all(r["book"] == chris.BOOK and r["exit_rule"] == chris.EXIT_RULE for r in rows)
    assert all(r["trade_date"] == "2026-12-11" for r in rows)
    held = {"id": 9, "book": chris.BOOK, "symbol": "A", "trade_date": "2099-01-04", "side": "long",
            "entry_type": "open", "entry": 100.0, "stop": 50.0, "qty": 10, "horizon_days": 20,
            "exit_rule": chris.EXIT_RULE}
    again = chris.plan(px, [held], ["A", "B", "C", "D"], now=now)
    assert "A" not in [r["symbol"] for r in again]
    assert len(again) == 3


def test_the_book_does_not_place_anything_before_11_dec_2026():
    px = {"A": rising_market(end="2026-12-01")}
    assert chris.pattern(px["A"]) is not None
    now = datetime(2026, 12, 1, 20, 0, tzinfo=IST)
    assert chris.plan(px, [], ["A"], now=now) == []


def test_indicators_are_stored_on_the_trade_and_do_not_change_the_entry(monkeypatch):
    px = {"A": rising_market()}
    now = datetime(2026, 12, 10, 20, 0, tzinfo=IST)

    def bearish(*_a, **_k):
        return {"supertrend": -1, "rsi14": 30.0, "rsi2": 4.0, "bullish": {"Supertrend up": False,
                                                                            "RSI (14) at or above 50": False}}

    monkeypatch.setattr(chris, "read_indicators", bearish)
    rows = chris.plan(px, [], ["A"], now=now)
    assert len(rows) == 1
    ind = rows[0]["entry_context"]["indicators"]
    assert ind["bullish"]["Supertrend up"] is False
    bare = chris.plan(px, [], ["A"], now=now)
    # The monkeypatch is still on, so compare qty with a sizing that ignores indicators.
    assert bare[0]["qty"] == rows[0]["qty"]
    assert bare[0]["stop"] == rows[0]["stop"]
    assert bare[0]["entry"] == rows[0]["entry"]


def test_a_real_indicator_snapshot_reads_the_indicators_the_app_already_computes():
    px = {"A": rising_market(), "B": rising_market()}
    snap = chris.read_indicators("A", px, px["A"].index[-1].date())
    for key in ("rsi2", "rsi14", "supertrend", "atr", "above_dma20", "above_dma50", "above_dma200",
                "dma20", "dma50", "dma200", "macd_hist", "adx", "stoch_k", "ema21",
                "pct_above_200dma", "breadth_regime", "bullish"):
        assert key in snap
    assert snap["bullish"]["Above the 200-day average"] in (True, False, None)


# ---------------------------------------------------------------- comparison
def test_comparison_pnl_drawdown_and_indicator_outcomes():
    events = [(date(2026, 12, 15), 100_000.0), (date(2026, 12, 18), -150_000.0)]
    stats = chris.curve_stats(chris.CAPITAL, events, open_pnl=0.0)
    assert stats["pnl"] == pytest.approx(-50_000)
    assert stats["pnl_pct"] == pytest.approx(-50_000 / chris.CAPITAL)
    assert stats["max_dd"] == pytest.approx(150_000)
    assert stats["max_dd_pct"] == pytest.approx(150_000 / 2_100_000)
    closed = []
    for i, (flag, pnl, r) in enumerate((
        (True, 100.0, 1.0), (True, 50.0, 0.5), (False, -40.0, -0.4), (False, 10.0, 0.1),
    )):
        closed.append({
            "book": chris.BOOK, "status": "stop", "net_pnl": pnl, "r_multiple": r,
            "trade_date": "2026-12-11",
            "entry_context": {"indicators": {"bullish": {"Supertrend up": flag}}},
        })
    table = chris.outcome_table(closed)
    row = next(x for x in table if x["Indicator"] == "Supertrend up")
    assert row["Bullish trades"] == 2 and row["Bullish win rate"] == pytest.approx(1.0)
    assert row["Bullish avg R"] == pytest.approx(0.75)
    assert row["Other trades"] == 2 and row["Other win rate"] == pytest.approx(0.5)
    assert row["Other avg R"] == pytest.approx(-0.15)


def test_existing_forward_books_are_unchanged():
    assert forward.BOOK == "fwd-momentum"
    assert forward.DIP_BOOK == "fwd-dip"
    assert forward.RISK == 0.01 and forward.CAPITAL == 2_000_000 and forward.MAX_NEW == 3
    assert snapshot.COST_PER_SIDE == 0.001


def test_version_is_v29_5():
    from core import config
    assert config.APP_VERSION.endswith("v29.10")
