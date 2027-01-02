import numpy as np
import pandas as pd
import pytest

from core import cash_oneday as c


def _bars(close, start="2020-01-01", spread=1.0, volume=2_000_000):
    close = np.asarray(close, dtype=float)
    idx = pd.bdate_range(start, periods=len(close))
    high = close + spread
    low = close - spread
    open_ = close.copy()
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume}, index=idx)


def _uptrend(n=260, start=100.0, step=0.4):
    return start + step * np.arange(n)


def test_ibs_and_vwap_on_a_known_bar():
    df = _bars([100, 110], spread=0.0, volume=100)
    df.loc[df.index[-1], ["Open", "High", "Low", "Close", "Volume"]] = [100, 110, 90, 94, 100]
    x = c.prepare(df)
    assert x["ibs"].iloc[-1] == pytest.approx((94 - 90) / (110 - 90))
    # One bar cannot fill a 20-day VWAP.
    assert np.isnan(x["vwap20"].iloc[-1])


def test_nifty_regime_needs_200_sessions_and_ignores_the_future():
    close = np.r_[np.linspace(100, 80, 200), np.linspace(80, 140, 40)]
    nifty = _bars(close, spread=0.5)
    ok = c.nifty_regime(nifty)
    assert not bool(ok.iloc[150])
    assert bool(ok.iloc[-1])
    nifty2 = nifty.copy()
    nifty2.iloc[-1, nifty2.columns.get_loc("Close")] = 1.0
    ok2 = c.nifty_regime(nifty2)
    assert bool(ok2.iloc[-2]) == bool(ok.iloc[-2])


def _washout_frame():
    """A long rise, then one sharp down day that closes near the low."""
    close = list(_uptrend(240, 200, 0.5))
    df = _bars(close, spread=1.0, volume=3_000_000)
    # Build a steady tape, then force the last bar through the washout tests.
    last = df.index[-1]
    prev = float(df["Close"].iloc[-2])
    df.loc[last, "Open"] = prev
    df.loc[last, "High"] = prev + 0.5
    df.loc[last, "Low"] = prev - 12
    df.loc[last, "Close"] = prev - 11
    df.loc[last, "Volume"] = 4_000_000
    return df


def test_washout_is_a_signal_only_when_nifty_is_up():
    df = _washout_frame()
    nifty_up = _bars(_uptrend(len(df), 10000, 2), spread=5)
    nifty_dn = _bars(np.linspace(14000, 9000, len(df)), spread=5)
    x = c.prepare(df)
    up = c.signal_mask(x, c.nifty_regime(nifty_up))
    dn = c.signal_mask(x, c.nifty_regime(nifty_dn))
    assert bool(up.iloc[-1])
    assert not bool(dn.iloc[-1])
    # The same washout is not a signal if the share is cheaper than the liquidity floor allows.
    cheap = df.copy()
    cheap["Volume"] = 10
    assert not bool(c.signal_mask(c.prepare(cheap), c.nifty_regime(nifty_up)).iloc[-1])


def test_future_bar_does_not_change_an_earlier_signal():
    df = _washout_frame()
    nifty = _bars(_uptrend(len(df) + 1, 10000, 2), spread=5)
    before = bool(c.signal_mask(c.prepare(df), c.nifty_regime(nifty)).iloc[-1])
    nxt = df.iloc[[-1]].copy()
    nxt.index = [df.index[-1] + pd.Timedelta(days=1)]
    nxt.iloc[0] = [50, 80, 40, 45, 9_000_000]
    after = c.signal_mask(c.prepare(pd.concat([df, nxt])), c.nifty_regime(nifty))
    assert bool(after.iloc[-2]) == before


def test_one_day_trade_enters_next_open_and_exits_that_close():
    df = _washout_frame()
    # Next session: open 100, range stays above a wide stop, close 103.
    nxt = pd.DataFrame(
        {"Open": [100.0], "High": [104.0], "Low": [99.0], "Close": [103.0], "Volume": [3_000_000]},
        index=[df.index[-1] + pd.offsets.BDay(1)],
    )
    df = pd.concat([df, nxt])
    nifty = _bars(_uptrend(len(df), 10000, 2), spread=5)
    trades = c.backtest_symbol("TEST", df, c.nifty_regime(nifty), hold=1, stop_atr=1.5, cost=0.003)
    assert len(trades) == 1
    t = trades[0]
    assert t["entry"] == 100.0
    assert t["exit"] == 103.0
    assert t["reason"] == "time"
    assert t["bars"] == 1
    assert t["entry_date"] == nxt.index[0]
    assert t["ret"] == pytest.approx(103.0 / 100.0 - 1 - 0.003)
    assert t["stop"] == pytest.approx(100.0 - 1.5 * c.prepare(df)["atr"].iloc[-2])


def test_stop_on_the_entry_day_beats_the_close():
    df = _washout_frame()
    atr = float(c.prepare(df)["atr"].iloc[-1])
    entry = 100.0
    stop = entry - 1.5 * atr
    nxt = pd.DataFrame(
        {"Open": [entry], "High": [entry + 1], "Low": [stop - 1], "Close": [entry + 0.5], "Volume": [3_000_000]},
        index=[df.index[-1] + pd.offsets.BDay(1)],
    )
    df = pd.concat([df, nxt])
    nifty = _bars(_uptrend(len(df), 10000, 2), spread=5)
    trades = c.backtest_symbol("TEST", df, c.nifty_regime(nifty), hold=1, stop_atr=1.5, cost=0.0)
    assert len(trades) == 1
    assert trades[0]["reason"] == "stop"
    assert trades[0]["exit"] == pytest.approx(stop)
    assert trades[0]["ret"] < 0


def test_later_gap_through_the_stop_fills_at_the_open():
    df = _washout_frame()
    atr = float(c.prepare(df)["atr"].iloc[-1])
    entry = 100.0
    stop = entry - 1.5 * atr
    d1 = df.index[-1] + pd.offsets.BDay(1)
    d2 = d1 + pd.offsets.BDay(1)
    extra = pd.DataFrame(
        {"Open": [entry, stop - 2], "High": [entry + 1, stop - 1],
         "Low": [entry - 0.2, stop - 3], "Close": [entry + 0.4, stop - 2.5],
         "Volume": [3_000_000, 3_000_000]},
        index=[d1, d2],
    )
    df = pd.concat([df, extra])
    nifty = _bars(_uptrend(len(df), 10000, 2), spread=5)
    trades = c.backtest_symbol("TEST", df, c.nifty_regime(nifty), hold=2, stop_atr=1.5, cost=0.0)
    assert len(trades) == 1
    assert trades[0]["reason"] == "stop gap"
    assert trades[0]["exit"] == pytest.approx(stop - 2)


def test_daily_cap_keeps_the_three_most_oversold():
    rows = []
    day = pd.Timestamp("2024-06-03")
    for i, rsi in enumerate([12, 4, 9, 1]):
        rows.append({"symbol": f"S{i}", "entry_date": day, "exit_date": day, "rsi2": rsi,
                     "ret": 0.01, "r": 0.2, "bars": 1})
    capped = c.cap_daily(pd.DataFrame(rows), max_new=3)
    assert list(capped["symbol"]) == ["S3", "S1", "S2"]


def test_grade_rejects_a_losing_out_of_sample_result():
    assert c.grade({"trades": 40, "expectancy_r": -0.05, "profit_factor": 0.8}) == "C - do not publish"
    assert c.grade({"trades": 10, "expectancy_r": 1, "profit_factor": 3}) == "insufficient data"
