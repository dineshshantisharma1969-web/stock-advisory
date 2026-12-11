"""Nifty chart: indicators, volume profile, analysis, market hours and live candles.

Numbers in the volume-profile tests are hand-worked from the bar ranges below.
"""
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from core import kite, technicals
from core import nifty_chart as n

IST = timezone(timedelta(hours=5, minutes=30))


def ohlc(rows, start="2026-01-05 09:15", freq="15min"):
    """rows: (open, high, low, close, volume). Default is one session of 15-minute bars."""
    idx = pd.date_range(start, periods=len(rows), freq=freq)
    df = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close", "Volume"], index=idx)
    return df.astype(float)


def frame_close(close, spread=1.0, volume=1000.0):
    close = np.asarray(close, dtype=float)
    idx = pd.bdate_range("2024-01-01", periods=len(close))
    return pd.DataFrame({
        "Open": close, "High": close + spread, "Low": close - spread, "Close": close, "Volume": volume,
    }, index=idx)


# ---------------------------------------------------------------- indicators
def test_supertrend_matches_direction_and_sits_on_the_right_side_of_price():
    up = frame_close(np.linspace(80, 160, 70))
    st = n.supertrend_frame(up)
    assert (st["trend"] == technicals.supertrend(up)).all()
    assert st["trend"].iloc[-1] == 1
    assert st["level"].iloc[-1] < up["Close"].iloc[-1]

    down = frame_close(np.r_[np.linspace(100, 140, 40), np.linspace(140, 70, 20)])
    st = n.supertrend_frame(down)
    assert (st["trend"] == technicals.supertrend(down)).all()
    assert st["trend"].iloc[-1] == -1
    assert st["level"].iloc[-1] > down["Close"].iloc[-1]


def test_swing_and_round_levels():
    high = np.full(21, 100.0)
    low = np.full(21, 99.0)
    high[10] = 120
    low[5] = 80
    idx = pd.bdate_range("2026-01-01", periods=21)
    df = pd.DataFrame({"Open": 100, "High": high, "Low": low, "Close": 100, "Volume": 1}, index=idx)
    swings = n.swing_levels(df, wing=2)
    assert 120 in swings["resistance"]
    assert 80 in swings["support"]
    sup, res = n.round_levels(24320, step=500, count=3)
    assert sup[:2] == [24000.0, 23500.0]
    assert res[:2] == [24500.0, 25000.0]


# ---------------------------------------------------------------- volume profile
def _five_bin_bars():
    # One bar per 1-point bin from 100 to 105. Buy when close >= open.
    # totals: 5, 50, 20, 15, 10. POC is the 50-lot bin.
    rows = [
        (100, 101, 100, 101, 5),
        (101, 102, 101, 102, 50),
        (102, 103, 102, 103, 20),
        (104, 104, 103, 103, 15),  # close < open → sell
        (104, 105, 104, 105, 10),
    ]
    return ohlc(rows)


def test_fixed_profile_poc_value_area_and_buy_sell_split():
    p = n.volume_profile(_five_bin_bars(), bins=5, value_area=0.70)
    assert [round(b.total) for b in p.bins] == [5, 50, 20, 15, 10]
    assert p.bins[1].buy == pytest.approx(50)
    assert p.bins[3].sell == pytest.approx(15) and p.bins[3].buy == pytest.approx(0)
    assert p.poc == pytest.approx(101.5)
    # 70% of 100 is 70. Start at 50, add the heavier side (20) and stop at 70.
    assert p.val == pytest.approx(101)
    assert p.vah == pytest.approx(103)


def test_equal_close_counts_as_up_volume():
    df = ohlc([(100, 101, 99, 100, 8)])
    p = n.volume_profile(df, bins=1, value_area=0.70)
    assert p.bins[0].buy == pytest.approx(8)
    assert p.bins[0].sell == pytest.approx(0)


def test_value_area_percent_widens_the_band():
    df = _five_bin_bars()
    narrow = n.volume_profile(df, bins=5, value_area=0.50)
    wide = n.volume_profile(df, bins=5, value_area=0.90)
    assert narrow.vah - narrow.val < wide.vah - wide.val


def test_equal_sides_are_both_added_to_the_value_area():
    # 20 | 30 | 20. 70% of 70 is 49, so the 30-lot POC must expand both ways.
    rows = [(100, 101, 100, 101, 20), (101, 102, 101, 102, 30), (102, 103, 102, 103, 20)]
    p = n.volume_profile(ohlc(rows), bins=3, value_area=0.70)
    assert p.val == pytest.approx(100) and p.vah == pytest.approx(103)


def test_session_profiles_and_weekly_grouping():
    a = _five_bin_bars()
    b = ohlc([(110, 112, 110, 112, 9), (112, 114, 111, 111, 9)], start="2026-01-12 09:15")
    bars = pd.concat([a, b])
    days = n.session_profiles(bars, freq="D", bins=5, value_area=0.70)
    assert len(days) == 2
    assert days[0]["poc"] == pytest.approx(101.5)
    same_week = pd.concat([a, ohlc([(110, 112, 110, 112, 9)], start="2026-01-06 09:15")])
    weeks = n.session_profiles(same_week, freq="W", bins=8, value_area=0.70)
    assert len(weeks) == 1


def test_developing_poc_ends_at_the_session_poc_and_moves():
    df = _five_bin_bars()
    dev = n.developing_value(df, bins=5, value_area=0.70, freq="D")
    assert dev["poc"].iloc[0] == pytest.approx(100.5)
    assert dev["poc"].iloc[-1] == pytest.approx(n.volume_profile(df, bins=5).poc)
    assert dev["vah"].iloc[-1] == pytest.approx(103)
    assert dev["val"].iloc[-1] == pytest.approx(101)


def test_hvn_and_lvn_mark_peaks_and_troughs_except_the_poc():
    totals = [10, 40, 5, 30, 8, 12, 50, 6]
    hvn, lvn = n.classify_nodes(totals, poc_index=6)
    assert hvn == [1, 3]
    assert lvn == [2, 4]


def test_naked_poc_stays_until_price_trades_back_through_it():
    day1 = _five_bin_bars()
    day2 = ohlc([(110, 112, 110, 112, 9), (112, 114, 111, 111, 9)], start="2026-01-12 09:15")
    open_levels = n.naked_pocs(pd.concat([day1, day2]), bins=5, freq="D")
    assert any(abs(x - 101.5) < 1e-6 for x in open_levels)
    day3 = ohlc([(102, 103, 101, 102, 4)], start="2026-01-13 09:15")
    closed = n.naked_pocs(pd.concat([day1, day2, day3]), bins=5, freq="D")
    assert not any(abs(x - 101.5) < 1e-6 for x in closed)


def test_profile_bars_anchor_to_the_left_and_the_longest_reaches_the_chosen_width():
    p = n.volume_profile(_five_bin_bars(), bins=5, value_area=0.70)
    rects = n.fixed_profile_rects(p, x_left=0, x_right=100, width_frac=0.38)
    assert rects and min(r["x0"] for r in rects) == 0
    span = {}
    for r in rects:
        span[r["y0"]] = span.get(r["y0"], 0) + (r["x1"] - r["x0"])
    assert max(span.values()) == pytest.approx(38)
    assert {r["side"] for r in rects} <= {"buy", "sell"}


def test_chart_uses_solid_green_up_and_red_down_and_a_left_profile():
    df = frame_close(np.linspace(100, 140, 80), spread=1.0, volume=1000)
    df.index = pd.RangeIndex(len(df))
    fig = n.build_figure(df, profile_bars=df, width_frac=0.38, show_sessions=False,
                         show_developing=False, show_sr=False, show_nodes=False, show_naked=False)
    candle = next(t for t in fig.data if t.type == "candlestick")
    assert candle.increasing.fillcolor == n.UP
    assert candle.decreasing.fillcolor == n.DOWN
    assert candle.increasing.line.color == n.UP
    assert candle.decreasing.line.color == n.DOWN
    widths = {}
    for s in fig.layout.shapes:
        if s.fillcolor and "0.40" in str(s.fillcolor):
            assert s.layer == "below"
            widths[s.y0] = widths.get(s.y0, 0) + (s.x1 - s.x0)
            assert s.x0 >= -1e-9
    assert widths
    assert max(widths.values()) == pytest.approx(0.38 * 79)


# ---------------------------------------------------------------- analysis
def test_analysis_is_rule_based_and_covers_the_required_points():
    daily = frame_close(np.linspace(20000, 25000, 80), spread=30, volume=1000)
    profile = n.Profile(
        bins=[], poc=24000, vah=24500, val=23500,
        hvn=[24200], lvn=[23800], value_area=0.70,
    )
    a = n.build_analysis(daily, profile, naked=[23000], vix_last=13.2,
                         volume_source="Nifty futures (NIFTY25DECFUT), mapped to the index price")
    text = a["text"]
    assert a["trend"] == "up"
    assert a["change_pts"] > 0 and a["change_pct"] > 0
    assert a["month_high"] >= a["price"] >= a["month_low"]
    assert a["bullish_trigger"] == a["resistances"][0] > a["price"]
    assert a["bearish_trigger"] == a["supports"][0] < a["price"]
    assert f"{a['change_pts']:+,.0f} points" in text
    assert f"{a['change_pct']:+.1f}%" in text
    assert f"high was {a['month_high']:,.0f}" in text
    assert f"low was {a['month_low']:,.0f}" in text
    for phrase in ("20 DMA", "50 DMA", "Supertrend", "RSI", "MACD",
                   "Bullish trigger", "Bearish trigger", "Base case",
                   "POC", "VAH", "VAL", "High-volume", "Low-volume", "Naked"):
        assert phrase in text
    assert "24,000" in text  # POC
    assert "Nifty futures" in text


def test_analysis_survives_a_short_history_and_missing_volume():
    daily = frame_close(np.linspace(100, 110, 10), spread=0.5, volume=0)
    a = n.build_analysis(daily, n.volume_profile(daily, bins=4), naked=[], vix_last=None, volume_source="")
    assert "not enough history" in a["text"].lower() or "50 DMA" in a["text"]
    assert "volume" in a["text"].lower()
    assert "Bullish trigger" in a["text"] and "Base case" in a["text"]


# ---------------------------------------------------------------- calendar, cache, live candles
def test_market_hours_weekends_and_holidays():
    assert n.market_open(datetime(2026, 12, 8, 9, 15, tzinfo=IST))
    assert n.market_open(datetime(2026, 12, 8, 15, 29, tzinfo=IST))
    assert not n.market_open(datetime(2026, 12, 8, 9, 14, tzinfo=IST))
    assert not n.market_open(datetime(2026, 12, 8, 15, 30, tzinfo=IST))
    assert not n.market_open(datetime(2026, 12, 12, 11, 0, tzinfo=IST))  # Saturday
    assert not n.market_open(datetime(2026, 1, 26, 11, 0, tzinfo=IST))  # Republic Day
    assert not n.market_open(datetime(2026, 1, 15, 11, 0, tzinfo=IST))  # election holiday


def test_expected_session_skips_weekends_and_holidays():
    assert n.expected_session(datetime(2026, 12, 8, 10, 0, tzinfo=IST)) == date(2026, 12, 7)
    assert n.expected_session(datetime(2026, 12, 8, 16, 0, tzinfo=IST)) == date(2026, 12, 8)
    assert n.expected_session(datetime(2026, 12, 12, 11, 0, tzinfo=IST)) == date(2026, 12, 11)
    assert n.expected_session(datetime(2026, 1, 26, 16, 0, tzinfo=IST)) == date(2026, 1, 23)
    assert n.expected_session(datetime(2026, 1, 15, 16, 0, tzinfo=IST)) == date(2026, 1, 14)
    assert n.expected_session(datetime(2026, 1, 16, 10, 0, tzinfo=IST)) == date(2026, 1, 14)
    assert n.cache_is_fresh(date(2026, 12, 7), datetime(2026, 12, 8, 10, 0, tzinfo=IST))
    assert not n.cache_is_fresh(date(2026, 12, 7), datetime(2026, 12, 8, 16, 0, tzinfo=IST))


def test_status_badge():
    now = datetime(2026, 12, 8, 10, 0, tzinfo=IST)
    closed = datetime(2026, 12, 8, 16, 0, tzinfo=IST)
    assert n.status_badge(now, kite_connected=True) == "Live"
    assert n.status_badge(now, kite_connected=False) == "Delayed"
    assert n.status_badge(now, kite_connected=True, demo=True) == "Delayed"
    assert n.status_badge(closed, kite_connected=True) == "Closed"


def test_index_volume_is_unreliable_and_proxy_keeps_the_index_price():
    assert n.volume_unreliable(pd.Series([0, 0, 0, 5]))
    assert not n.volume_unreliable(pd.Series([100, 120, 80]))
    idx = pd.date_range("2026-12-08 09:15", periods=2, freq="15min")
    index = pd.DataFrame({"Open": [100, 101], "High": [102, 103], "Low": [99, 100],
                          "Close": [101, 102], "Volume": [0, 0]}, index=idx)
    proxy = pd.DataFrame({"Open": [10, 10], "High": [11, 11], "Low": [9, 9],
                          "Close": [10, 10], "Volume": [5000, 7000]}, index=idx)
    mapped = n.map_proxy_volume(index, proxy)
    assert list(mapped["Close"]) == [101, 102]
    assert list(mapped["Volume"]) == [5000, 7000]


def test_futures_volume_does_not_dump_the_whole_day_into_the_first_tick():
    # Historical bar already has 1000. First snapshot of cumulative 5000 must not be added again.
    vol, prev = n.fold_futures_volume(bar_volume=1000, prev_cum=None, new_cum=5000, replace_daily=False)
    assert vol == 1000 and prev == 5000
    vol, prev = n.fold_futures_volume(bar_volume=vol, prev_cum=prev, new_cum=5060, replace_daily=False)
    assert vol == 1060 and prev == 5060
    # A fresh daily bar with no history takes the cumulative total once.
    daily, prev = n.fold_futures_volume(bar_volume=0, prev_cum=None, new_cum=8000, replace_daily=True)
    assert daily == 8000


def test_ticks_update_the_current_candle_then_roll():
    book = n.CandleBook()
    book.update(pd.Timestamp("2026-12-08 09:16"), 100, 5)
    book.update(pd.Timestamp("2026-12-08 09:18"), 104, 3)
    bars = book.frame(5)
    assert len(bars) == 1
    assert bars.iloc[0][["Open", "High", "Low", "Close", "Volume"]].tolist() == [100, 104, 100, 104, 8]
    assert bars.index[0] == pd.Timestamp("2026-12-08 09:15")
    book.update(pd.Timestamp("2026-12-08 09:21"), 103, 2)
    bars = book.frame(5)
    assert len(bars) == 2
    assert bars.index[-1] == pd.Timestamp("2026-12-08 09:20")
    assert bars.iloc[-1]["Open"] == 103 and bars.iloc[-1]["Volume"] == 2


def test_resample_groups_the_opening_five_minutes():
    idx = pd.to_datetime(["2026-12-08 09:15", "2026-12-08 09:16", "2026-12-08 09:19", "2026-12-08 09:20"])
    df = pd.DataFrame({"Open": [10, 11, 12, 20], "High": [11, 14, 13, 21], "Low": [9, 10, 11, 19],
                       "Close": [11, 12, 13, 21], "Volume": [1, 2, 3, 4]}, index=idx)
    out = n.resample_ohlcv(df, 5)
    assert list(out.index) == [pd.Timestamp("2026-12-08 09:15"), pd.Timestamp("2026-12-08 09:20")]
    assert out.iloc[0][["Open", "High", "Low", "Close", "Volume"]].tolist() == [10, 14, 9, 13, 6]


def test_daily_tick_replaces_todays_candle():
    hist = frame_close([100, 101, 102], volume=10)
    hist.index = pd.to_datetime(["2026-12-04", "2026-12-07", "2026-12-08"])
    tick = {"ts": pd.Timestamp("2026-12-08 10:00"), "open": 102, "high": 108, "low": 101, "ltp": 107, "prev_close": 101}
    out = n.apply_daily_tick(hist.iloc[:2], tick, volume=900)
    assert out.index[-1] == pd.Timestamp("2026-12-08")
    assert out.iloc[-1][["Open", "High", "Low", "Close", "Volume"]].tolist() == [102, 108, 101, 107, 900]


def test_ws_payload_parses_index_and_futures_packets():
    index = struct_index(256265, ltp=24500.55, high=24600, low=24400, open_=24450, close=24380, ts=1_700_000_000)
    fut = struct_quote(token=999001, ltp=24510, volume=32100, open_=24460, high=24610, low=24410, close=24390)
    ticks = n.parse_ws_payload(n.pack_ws([index, fut]))
    by_token = {t["instrument_token"]: t for t in ticks}
    assert by_token[256265]["last_price"] == pytest.approx(24500.55)
    assert by_token[256265]["ohlc"]["close"] == pytest.approx(24380)
    assert by_token[256265]["volume"] == 0
    assert by_token[999001]["volume"] == 32100
    assert by_token[999001]["last_price"] == pytest.approx(24510)


def struct_index(token, ltp, high, low, open_, close, ts):
    import struct
    return struct.pack(">8i", token, int(round(ltp * 100)), int(round(high * 100)), int(round(low * 100)),
                       int(round(open_ * 100)), int(round(close * 100)), 0, ts)


def struct_quote(token, ltp, volume, open_, high, low, close):
    import struct
    return struct.pack(">11i", token, int(round(ltp * 100)), 0, int(round(ltp * 100)), volume, 0, 0,
                       int(round(open_ * 100)), int(round(high * 100)), int(round(low * 100)), int(round(close * 100)))


def test_kite_candles_keep_the_intraday_clock_in_ist():
    class R:
        def __init__(self):
            self.status_code = 200
        def json(self):
            return {"status": "success", "data": {"candles": [
                ["2026-12-08T09:15:00+0530", 100, 110, 90, 105, 1000],
                ["2026-12-08T09:30:00+0530", 105, 112, 104, 108, 800],
            ]}}

    class S:
        def get(self, url, headers=None, params=None, timeout=None):
            assert "/historical/256265/15minute" in url
            return R()

    df = kite.KiteClient("k", "t", session=S()).candles(256265, date(2026, 12, 8), date(2026, 12, 8), "15minute")
    assert df.index[0] == pd.Timestamp("2026-12-08 09:15")
    assert list(df["Close"]) == [105.0, 108.0]
    assert df["Volume"].iloc[1] == 800


def test_nearest_nifty_future_and_date_chunks():
    inst = pd.DataFrame([
        {"instrument_token": 1, "tradingsymbol": "BANKNIFTY26JANFUT", "name": "BANKNIFTY",
         "instrument_type": "FUT", "expiry": "2026-01-27"},
        {"instrument_token": 2, "tradingsymbol": "NIFTY26JANFUT", "name": "NIFTY",
         "instrument_type": "FUT", "expiry": "2026-01-27"},
        {"instrument_token": 3, "tradingsymbol": "NIFTY25DECFUT", "name": "NIFTY",
         "instrument_type": "FUT", "expiry": "2025-12-30"},
    ])
    got = n.nearest_nifty_future(inst, date(2026, 1, 2))
    assert got["token"] == 2 and got["symbol"] == "NIFTY26JANFUT"
    chunks = n.date_chunks(date(2026, 1, 1), date(2026, 4, 10), 100)
    assert chunks[0] == (date(2026, 1, 1), date(2026, 4, 10)) or len(chunks) >= 1
    assert chunks[0][0] == date(2026, 1, 1) and chunks[-1][1] == date(2026, 4, 10)
    assert all(b >= a for a, b in chunks)


def test_required_lines_are_exact():
    assert n.OPENING_LINE == "Paper trading only."
    assert n.CLOSING_LINE == ("Not investment advice. Past performance doesn't guarantee results. "
                              "F&O carries high risk. Prices are delayed.")


def test_page_and_jobs_are_wired():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    page = (root / "pages" / "0_NIFTY_Chart.py").read_text(encoding="utf-8")
    home = (root / "Home.py").read_text(encoding="utf-8")
    bot = (root / "daily_bot.py").read_text(encoding="utf-8")
    refresh = (root / "refresh.py").read_text(encoding="utf-8")
    assert "n.OPENING_LINE" in page and "n.CLOSING_LINE" in page
    assert "NIFTY Chart" in home and "0_NIFTY_Chart.py" in home
    assert "refresh_saved" in bot and "refresh_saved" in refresh


def test_refresh_saved_keeps_the_last_good_bundle(monkeypatch, tmp_path):
    from core import cloud, config, data
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cloud, "client", lambda: None)
    daily = frame_close([100, 101, 102])
    bundle = {"daily": daily, "as_of": "2026-12-08", "volume_source": "test", "price_source": "test"}
    assert n.refresh_saved(fetch=lambda: bundle) is True
    loaded, _ = data.load_cache(n.CACHE_NAME)
    assert loaded["as_of"] == "2026-12-08"
    def _boom():
        raise RuntimeError("yahoo down")

    assert n.refresh_saved(fetch=_boom) is False
    loaded, _ = data.load_cache(n.CACHE_NAME)
    assert loaded["as_of"] == "2026-12-08"


def test_demo_nifty_bundle_has_a_daily_chart():
    from core import nifty_feed
    bundle = nifty_feed.demo_bundle()
    assert len(bundle["daily"]) >= 60
    assert {"Open", "High", "Low", "Close"} <= set(bundle["daily"].columns)


def test_demo_five_minute_shows_the_two_candle_pattern_without_a_download():
    from core import creamer_read as cr
    from core import nifty_feed
    bars, label = nifty_feed.load_five_minute(demo=True)
    assert "Demo" in label
    assert len(bars) >= 2
    assert cr.sellers_failed(bars.iloc[-2])
    assert cr.buyers_followed(bars.iloc[-2], bars.iloc[-1])


def test_a_live_tick_updates_the_5_minute_close_and_not_the_day_high():
    from core import nifty_feed
    bars, _ = nifty_feed.load_five_minute(demo=True)
    before = float(bars.iloc[-1]["High"])
    tick = {"ltp": float(bars.iloc[-1]["Close"]) + 3, "high": 99999, "low": 1,
            "ts": bars.index[-1] + pd.Timedelta(minutes=1)}
    out = nifty_feed.stitch_five_minute(bars, tick, volume=50)
    assert float(out.iloc[-1]["Close"]) == float(bars.iloc[-1]["Close"]) + 3
    assert float(out.iloc[-1]["High"]) == max(before, float(out.iloc[-1]["Close"]))
    assert float(out.iloc[-1]["High"]) < 99999


def test_the_volume_profile_page_only_displays_the_entry():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "pages" / "21_Volume_Profile_Read.py").read_text(encoding="utf-8")
    assert 'st.success(cr.CONFIRMED)' in page
    assert "paper_trades" not in page
    assert ".insert(" not in page
