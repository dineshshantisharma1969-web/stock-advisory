"""Final2 trend tag: the regime + 200-DMA gate, with the k-NN filter left out.

Expected regimes and gates were checked against the Final2 Python port
(regime_frame and features()['gate']) on this same fixture:
  2025-12-03 STRONG_UP, ADX 95.94761883056348, rising stock gate True, falling stock gate False
  2025-12-04 WEAK_UP_RANGE, rising stock gate True
  2026-01-12 DOWN, rising stock gate False
  VIX 25 on 2025-12-03 is PANIC; VIX 24.999 stays STRONG_UP
"""
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from core import final2_trend, forward, technicals

STRONG = "2025-12-03"
WEAK = "2025-12-04"
DOWN = "2026-01-12"


def bundle():
    """280 business days: a steady climb, then a drop through the 200-day average."""
    n = 280
    idx = pd.bdate_range("2025-01-01", periods=n)
    close = np.empty(n)
    close[0] = 20000.0
    for i in range(1, 240):
        close[i] = close[i - 1] * 1.003
    for i in range(240, n):
        close[i] = close[i - 1] * 0.985
    nifty = pd.DataFrame({
        "Open": np.r_[close[0], close[:-1]],
        "High": close * 1.008,
        "Low": close * 0.996,
        "Close": close,
        "Volume": np.ones(n),
    }, index=idx)
    vix = pd.Series(14.0, index=idx)

    def stock(mult):
        c = np.empty(n)
        c[0] = 100.0
        for i in range(1, n):
            c[i] = c[i - 1] * mult
        return pd.DataFrame({
            "Open": np.r_[c[0], c[:-1]],
            "High": c * 1.01,
            "Low": c * 0.99,
            "Close": c,
            "Volume": np.ones(n),
        }, index=idx)

    return nifty, vix, stock(1.002), stock(0.998)


def test_regime_matches_final2_on_the_sample_dates():
    nifty, vix, above, _below = bundle()
    reg = final2_trend.regime_frame(nifty, vix)
    assert reg["regime"].value_counts().to_dict() == {
        "WARMUP": 199, "STRONG_UP": 42, "WEAK_UP_RANGE": 15, "DOWN": 24,
    }
    assert reg.loc[STRONG, "regime"] == "STRONG_UP"
    assert reg.loc[WEAK, "regime"] == "WEAK_UP_RANGE"
    assert reg.loc[DOWN, "regime"] == "DOWN"
    assert reg.loc["2025-10-06", "regime"] == "WARMUP"
    assert reg.loc["2025-10-07", "regime"] == "STRONG_UP"
    assert float(reg.loc[STRONG, "adx"]) == pytest.approx(95.94761883056348)
    assert float(reg.loc[STRONG, "n200"]) == pytest.approx(30919.66689142492)


def test_vix_25_is_panic_and_just_under_is_still_an_up_phase():
    nifty, vix, above, _below = bundle()
    hot = vix.copy()
    hot.loc[pd.Timestamp(STRONG)] = 25.0
    assert final2_trend.regime_frame(nifty, hot).loc[STRONG, "regime"] == "PANIC"
    warm = vix.copy()
    warm.loc[pd.Timestamp(STRONG)] = 24.999
    assert final2_trend.regime_frame(nifty, warm).loc[STRONG, "regime"] == "STRONG_UP"
    tag = final2_trend.tag_on(above, final2_trend.regime_frame(nifty, hot), STRONG)
    assert tag.ok is False and tag.label == "Final2 trend not OK" and tag.reason == "VIX high"


def test_gate_is_up_phase_calm_vix_and_above_200dma_without_a_knn_input():
    nifty, vix, above, below = bundle()
    reg = final2_trend.regime_frame(nifty, vix)
    ok = final2_trend.tag_on(above, reg, STRONG)
    weak = final2_trend.tag_on(above, reg, WEAK)
    assert ok.ok is True and ok.label == "Final2 trend OK"
    assert ok.reason == "NIFTY in an up phase, VIX calm, above 200-DMA"
    assert weak.ok is True and weak.label == "Final2 trend OK"
    under = final2_trend.tag_on(below, reg, STRONG)
    assert under.ok is False and under.reason == "below 200-DMA"
    down = final2_trend.tag_on(above, reg, DOWN)
    assert down.ok is False and down.reason == "NIFTY not in up phase"
    # The tag function has no prediction input. A negative k-NN score cannot change it.
    assert "pred" not in final2_trend.tag_on.__code__.co_varnames


def test_vix_high_wins_when_the_phase_is_also_down():
    nifty, vix, above, _below = bundle()
    hot = vix.copy()
    hot.loc[pd.Timestamp(DOWN)] = 30.0
    tag = final2_trend.tag_on(above, final2_trend.regime_frame(nifty, hot), DOWN)
    assert tag.ok is False and tag.reason == "VIX high"


def test_a_missing_nifty_bar_uses_the_previous_phase():
    nifty, vix, above, _below = bundle()
    day = pd.Timestamp(STRONG)
    reg = final2_trend.regime_frame(nifty.drop(day), vix.drop(day))
    tag = final2_trend.tag_on(above, reg, day)
    assert tag.ok is True and tag.label == "Final2 trend OK"


def test_warmup_is_unknown_so_it_is_not_stored_as_not_ok():
    nifty, vix, above, _below = bundle()
    tag = final2_trend.tag_on(above, final2_trend.regime_frame(nifty, vix), "2025-10-06")
    assert tag.ok is None and tag.label == "Final2 trend unknown"
    assert tag.reason == "not enough NIFTY history"


def test_unknown_when_nifty_history_is_missing():
    _nifty, _vix, above, _below = bundle()
    tag = final2_trend.tag_on(above, None, STRONG)
    assert tag.ok is None and tag.label == "Final2 trend unknown"
    assert tag.reason == "NIFTY history not loaded"


def test_label_rows_tags_only_long_pullback_setups():
    nifty, vix, above, _below = bundle()
    sig = pd.DataFrame([
        {"date": pd.Timestamp(STRONG).date(), "symbol": "UP", "setup": "RSI pullback in trend", "side": "long"},
        {"date": pd.Timestamp(STRONG).date(), "symbol": "UP", "setup": "RSI pullback in trend", "side": "short"},
        {"date": pd.Timestamp(STRONG).date(), "symbol": "UP", "setup": "MACD crossover with 200-DMA trend", "side": "long"},
        {"date": pd.Timestamp(DOWN).date(), "symbol": "UP", "setup": "RSI pullback + market regime", "side": "long"},
    ])
    out = final2_trend.label_rows(sig, {"UP": above}, (nifty, vix))
    assert list(out["Final2 trend"]) == [
        "Final2 trend OK", "", "", "Final2 trend not OK",
    ]
    assert list(out["Why"])[0] == "NIFTY in an up phase, VIX calm, above 200-DMA"
    assert list(out["Why"])[3] == "NIFTY not in up phase"
    assert final2_trend.PULLBACK_SETUPS <= set(technicals.SETUPS)


def test_pullback_book_still_takes_a_not_ok_dip_at_the_same_size(monkeypatch):
    monkeypatch.setattr(final2_trend, "load_saved_market", lambda: None)
    up = [100 + i * 0.2 for i in range(250)]
    idx = pd.bdate_range(end="2026-11-12", periods=253)
    c = pd.Series(up + [148, 146, 144], index=idx, dtype=float)
    prices = {"DIP": pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1})}
    n = len(idx)
    climb = np.empty(n)
    climb[0] = 20000.0
    for i in range(1, n):
        climb[i] = climb[i - 1] * 1.003
    nifty = pd.DataFrame({
        "Open": np.r_[climb[0], climb[:-1]], "High": climb * 1.008,
        "Low": climb * 0.996, "Close": climb,
    }, index=idx)
    calm, hot = pd.Series(14.0, index=idx), pd.Series(30.0, index=idx)
    now = datetime(2026, 11, 12, 20, 0, tzinfo=forward.IST)
    plain = forward.dip_plan(prices, [], ["DIP"], now=now)
    ok = forward.dip_plan(prices, [], ["DIP"], now=now, trend=(nifty, calm))
    bad = forward.dip_plan(prices, [], ["DIP"], now=now, trend=(nifty, hot))
    assert [r["symbol"] for r in plain] == ["DIP"]
    assert ok[0]["symbol"] == bad[0]["symbol"] == "DIP"
    assert plain[0]["qty"] == ok[0]["qty"] == bad[0]["qty"]
    assert plain[0]["stop"] == ok[0]["stop"] == bad[0]["stop"]
    assert plain[0]["entry"] == ok[0]["entry"] == bad[0]["entry"]
    assert plain[0]["trade_date"] == ok[0]["trade_date"] == bad[0]["trade_date"]
    assert "final2_trend_ok" not in plain[0]
    assert ok[0]["final2_trend_ok"] is True
    assert bad[0]["final2_trend_ok"] is False and bad[0]["final2_trend_note"] == "VIX high"


def test_write_drops_the_tag_when_the_column_is_missing_and_still_saves_the_trade():
    class DB:
        def __init__(self):
            self.saved = []

        def insert(self, table, rows, upsert_on=None):
            if any("final2_trend_ok" in r for r in rows):
                raise RuntimeError(
                    "Could not find the 'final2_trend_ok' column of 'paper_trades' in the schema cache")
            self.saved.extend(rows)
            return rows

    row = {"book": "fwd-dip", "trade_date": "2026-11-13", "symbol": "DIP", "qty": 10,
           "final2_trend_ok": False, "final2_trend_note": "VIX high"}
    db = DB()
    written = forward._write(db, [row], [])
    assert written[0]["final2_trend_ok"] is False
    assert db.saved[0]["symbol"] == "DIP" and db.saved[0]["qty"] == 10
    assert "final2_trend_ok" not in db.saved[0] and "final2_trend_note" not in db.saved[0]


def test_write_does_not_hide_other_insert_errors():
    class DB:
        def insert(self, table, rows, upsert_on=None):
            raise RuntimeError("connection reset")

    with pytest.raises(RuntimeError, match="connection reset"):
        forward._write(DB(), [{"book": "fwd-dip", "trade_date": "2026-11-13", "symbol": "DIP",
                               "final2_trend_ok": True, "final2_trend_note": "ok"}], [])


def test_split_counts_win_rate_and_pnl_only_for_tagged_pullback_trades():
    rows = [
        {"id": 1, "book": "fwd-dip", "final2_trend_ok": True, "status": "exit signal", "net_pnl": 4000.0},
        {"id": 2, "book": "fwd-dip", "final2_trend_ok": True, "status": "stop", "net_pnl": -1000.0},
        {"id": 3, "book": "fwd-dip", "final2_trend_ok": True, "status": "open", "net_pnl": 500.0},
        {"id": 4, "book": "fwd-dip", "final2_trend_ok": False, "status": "stop", "net_pnl": -2000.0},
        {"id": 5, "book": "fwd-dip", "final2_trend_ok": None, "status": "target", "net_pnl": 99999.0},
        {"id": 6, "book": "fwd-momentum", "final2_trend_ok": True, "status": "target", "net_pnl": 8000.0},
    ]
    s = final2_trend.split_trades(rows)
    assert s["stored"] is True and s["tagged"] == 4
    assert s["ok"]["count"] == 3 and s["ok"]["closed"] == 2 and s["ok"]["wins"] == 1
    assert s["ok"]["win_rate"] == pytest.approx(0.5)
    assert s["ok"]["pnl"] == pytest.approx(3500.0)          # 4000 - 1000 + 500 open
    assert s["not_ok"]["count"] == 1 and s["not_ok"]["wins"] == 0
    assert s["not_ok"]["pnl"] == pytest.approx(-2000.0)
    assert final2_trend.split_trades([{"book": "fwd-dip", "status": "stop", "net_pnl": 1}])["stored"] is False


def test_version_label_is_v29():
    from core import config
    assert config.APP_VERSION.endswith("v29.10")
