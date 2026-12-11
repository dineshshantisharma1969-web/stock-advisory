"""Entry-condition journal and the monthly 'what went wrong' buckets.

The snapshot is display and review only. It must not change which trades are taken.
"""
import calendar

import numpy as np
import pandas as pd
import pytest

from core import entry_context, final2_trend, forward, technicals


def _frame(close, volume=None, open_=None):
    c = pd.Series(close, dtype=float)
    idx = pd.bdate_range("2025-02-03", periods=len(c))
    c.index = idx
    op = c.shift(1).fillna(c.iloc[0]) if open_ is None else pd.Series(open_, index=idx, dtype=float)
    vol = pd.Series(100.0, index=idx) if volume is None else pd.Series(volume, index=idx, dtype=float)
    return pd.DataFrame({"Open": op, "High": np.maximum(op, c) * 1.01, "Low": np.minimum(op, c) * 0.99,
                         "Close": c, "Volume": vol})


def test_snapshot_records_the_signal_day_and_the_open_gap():
    n = 220
    close = 100 * (1.002 ** np.arange(n))
    stock = _frame(close)
    signal, entry = stock.index[-2], stock.index[-1]
    stock.loc[signal, "Volume"] = 200.0
    stock.loc[entry, "Open"] = float(stock.loc[signal, "Close"]) * 1.02
    # previous close for the gap is the signal close
    nifty = _frame(20000 * (1.003 ** np.arange(n)))
    vix = pd.Series(14.0, index=nifty.index)
    pack = entry_context.prepare({"UP": stock, "FLAT": _frame(np.full(n, 50.0))}, market=(nifty, vix),
                                  universe={"UP": "Banks"}, load_market=False)
    ctx = entry_context.build("UP", {"UP": stock}, trade_date=entry.date().isoformat(),
                              signal_date=signal.date(), book="fwd-dip", strategy="Pullback",
                              pack=pack, rs_pct=None)
    assert ctx["book"] == "fwd-dip" and ctx["strategy"] == "Pullback"
    assert ctx["sector"] == "Banks"
    assert ctx["weekday"] == calendar.day_name[entry.weekday()]
    assert ctx["indicator_date"] == signal.date().isoformat()
    assert ctx["gap_at_open"] == pytest.approx(2.0, rel=1e-6)
    assert ctx["above_dma200"] is True
    assert ctx["volume_vs_20d"] == pytest.approx(200 / ((19 * 100 + 200) / 20), rel=1e-3)
    assert ctx["rsi2"] == pytest.approx(float(technicals.rsi(stock["Close"], 2).loc[signal]), rel=1e-6)
    assert ctx["rsi14"] == pytest.approx(float(technicals.rsi(stock["Close"], 14).loc[signal]), rel=1e-6)
    atr = float(technicals.atr(stock).loc[signal])
    assert ctx["atr_pct"] == pytest.approx(atr / float(stock.loc[signal, "Close"]) * 100, abs=0.01)
    assert ctx["india_vix"] == pytest.approx(14.0)
    tag = final2_trend.tag_on(stock, pack["regime"], signal.date())
    assert ctx["final2_trend_ok"] is tag.ok
    assert ctx["final2_trend_reason"] == tag.reason
    assert ctx["nifty_phase"] in ("STRONG_UP", "WEAK_UP_RANGE", "DOWN", "PANIC", "WARMUP")
    assert ctx["rs_rank"] is not None and 0 <= ctx["rs_rank"] <= 100


def test_snapshot_without_a_price_bar_is_not_used_for_backfill():
    updates = entry_context.backfill_rows(
        [{"id": 7, "symbol": "GONE", "book": "claude", "setup": "Manual", "trade_date": "2026-12-01"}],
        prices={}, universe={}, market=None)
    assert updates["updates"] == []
    assert updates["left_out"] == 1 and "GONE" in updates["left_out_symbols"]


def test_backfill_fills_a_missing_snapshot_and_a_missing_gap_only():
    n = 30
    close = np.linspace(100, 130, n)
    stock = _frame(close)
    # force a known gap on the last bar
    stock.iloc[-2, stock.columns.get_loc("Close")] = 100.0
    stock.iloc[-1, stock.columns.get_loc("Open")] = 101.0
    day = stock.index[-1].date().isoformat()
    packed = entry_context.build("T", {"T": stock}, trade_date=day, signal_date=None,
                                 book="fwd-momentum", strategy="Momentum", pack={"feats": {}, "regime": None, "sectors": {}})
    assert packed["gap_at_open"] == pytest.approx(1.0, abs=0.05)
    partial = dict(packed)
    partial["gap_at_open"] = None
    rows = [
        {"id": 1, "symbol": "T", "book": "fwd-momentum", "setup": "Momentum", "trade_date": day},
        {"id": 2, "symbol": "T", "book": "fwd-momentum", "setup": "Momentum", "trade_date": day,
         "entry_context": partial},
    ]
    out = entry_context.backfill_rows(rows, {"T": stock}, universe={}, market=None)
    by = {u["id"]: u["entry_context"] for u in out["updates"]}
    assert 1 in by and by[1]["gap_at_open"] is not None
    assert by[2]["gap_at_open"] == pytest.approx(by[1]["gap_at_open"])
    assert by[2]["book"] == "fwd-momentum"  # the rest of the snapshot is kept


def test_buckets_need_15_trades_before_they_are_called_best_or_worst():
    def row(pnl, vix, trend, n=1):
        return [{"status": "exit signal", "net_pnl": pnl, "exit_date": "2026-11-20", "book": "fwd-dip",
                 "entry_context": {"india_vix": vix, "final2_trend_ok": trend, "above_dma200": True,
                                   "rsi14": 55, "rsi2": 4, "sector": "Banks", "weekday": "Monday"}}
                for _ in range(n)]

    rows = (row(-1000, 22, False, 15) + row(500, 12, True, 15) + row(-50, 16, True, 14)
            + [{"status": "exit signal", "net_pnl": 99999, "exit_date": "2026-11-20", "book": "fwd-dip"}])
    out = entry_context.review(rows, month="2026-11")
    assert out["overall"]["count"] == 15 + 15 + 14 + 1
    assert out["left_out"] == 1
    names = {b["name"] for b in out["worst"]} | {b["name"] for b in out["best"]}
    assert "VIX over 20" in names or any("VIX over 20" == b["name"] for b in out["worst"])
    assert all(b["count"] >= 15 for b in out["worst"] + out["best"])
    small = [b for b in out["buckets"] if b["count"] < 15]
    assert small and all(b["note"] == "not enough trades yet" for b in small)
    assert out["best"] and out["worst"]
    assert {b["name"] for b in out["best"]}.isdisjoint({b["name"] for b in out["worst"]})
    # a thin month has the numbers but no lesson
    thin = entry_context.review(row(100, 12, True, 10), month="2026-11")
    assert thin["worst"] == [] and thin["best"] == []
    assert "not enough trades yet" in thin["lesson"].lower()


def test_all_time_includes_every_closed_trade_and_skips_open_ones():
    rows = [
        {"status": "stop", "net_pnl": -10, "exit_date": "2026-10-01", "entry_context": {"india_vix": 12, "weekday": "Thursday"}},
        {"status": "open", "net_pnl": 5000, "exit_date": None, "entry_context": {"india_vix": 12, "weekday": "Thursday"}},
    ]
    out = entry_context.review(rows, month=None)
    assert out["overall"]["count"] == 1
    assert out["overall"]["pnl"] == pytest.approx(-10)


def test_review_note_says_rules_change_only_with_approval_and_risk_limits_stay():
    note = entry_context.RULE_NOTE.lower()
    assert "backtest" in note and "paper" in note and "approv" in note
    assert "1%" in entry_context.RULE_NOTE
    assert "stop" in note


def test_bot_books_keep_the_same_trade_and_store_the_snapshot():
    up = [100 + i * 0.2 for i in range(250)]
    idx = pd.bdate_range(end="2026-11-12", periods=253)
    c = pd.Series(up + [148, 146, 144], index=idx, dtype=float)
    prices = {"DIP": pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 100.0})}
    now = __import__("datetime").datetime(2026, 11, 12, 20, 0, tzinfo=forward.IST)
    n = len(idx)
    climb = np.empty(n)
    climb[0] = 20000.0
    for i in range(1, n):
        climb[i] = climb[i - 1] * 1.003
    nifty = pd.DataFrame({"Open": np.r_[climb[0], climb[:-1]], "High": climb * 1.008,
                          "Low": climb * 0.996, "Close": climb}, index=idx)
    base = forward.dip_plan(prices, [], ["DIP"], now=now)
    tagged = forward.dip_plan(prices, [], ["DIP"], now=now, trend=(nifty, pd.Series(14.0, index=idx)))
    assert base[0]["qty"] == tagged[0]["qty"] and base[0]["stop"] == tagged[0]["stop"]
    assert base[0]["symbol"] == "DIP"
    ctx = tagged[0]["entry_context"]
    assert ctx["book"] == forward.DIP_BOOK
    assert ctx["strategy"] == forward.DIP_SETUP
    assert ctx["final2_trend_ok"] is True
    assert ctx["rsi2"] is not None and ctx["above_dma200"] is True
    assert "entry_context" in base[0]


def test_write_drops_only_the_missing_journal_column():
    class DB:
        def __init__(self):
            self.saved = []

        def insert(self, table, rows, upsert_on=None):
            if any("entry_context" in r for r in rows):
                raise RuntimeError("Could not find the 'entry_context' column of 'paper_trades' in the schema cache")
            self.saved.extend(rows)
            return rows

    row = {"book": "fwd-momentum", "trade_date": "2026-11-13", "symbol": "T", "qty": 4,
           "final2_trend_ok": True, "final2_trend_note": "NIFTY in an up phase, VIX calm, above 200-DMA",
           "entry_context": {"weekday": "Friday"}}
    written = forward._write(DB(), [row], [])
    assert written[0]["entry_context"]["weekday"] == "Friday"
    saved = written  # return value keeps the plan; the db copy is what was inserted
    # re-read from the instance
    db_row = None

    class DB2(DB):
        pass

    db = DB()
    forward._write(db, [dict(row)], [])
    db_row = db.saved[0]
    assert "entry_context" not in db_row
    assert db_row["final2_trend_ok"] is True and db_row["qty"] == 4


def test_backfill_inserts_the_journal_and_does_not_update_paper_trades():
    idx = pd.bdate_range("2026-10-01", periods=30)
    close = pd.Series(range(100, 130), index=idx, dtype=float)
    stock = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 100.0})
    trade = {"id": 9, "symbol": "T", "book": "claude", "setup": "Manual",
             "trade_date": idx[-1].date().isoformat()}

    class DB:
        def __init__(self):
            self.updates = []
            self.inserts = []

        def select(self, table, params=None):
            assert table == "paper_entry_journal"
            return []

        def update(self, *args, **kwargs):
            self.updates.append((args, kwargs))
            raise RuntimeError('{"code":"P0001","message":"idea book is append-only: UPDATE blocked"}')

        def insert(self, table, rows, upsert_on=None):
            self.inserts.append((table, rows, upsert_on))
            return rows

    db = DB()
    report = entry_context.remember(db, [trade], {"T": stock})
    assert db.updates == []
    assert report["saved"] == "ok"
    assert db.inserts[0][0] == "paper_entry_journal" and db.inserts[0][2] == "trade_id"
    assert db.inserts[0][1][0]["trade_id"] == 9
    assert trade["entry_context"]["weekday"]


def test_missing_journal_table_is_not_an_error():
    class DB:
        def __init__(self):
            self.updates = []

        def select(self, table, params=None):
            raise RuntimeError(
                "PGRST205: Could not find the table 'public.paper_entry_journal' in the schema cache")

        def update(self, *args, **kwargs):
            self.updates.append(1)
            raise AssertionError("paper trades must not be updated")

        def insert(self, *args, **kwargs):
            raise AssertionError("missing table must not be written")

    db = DB()
    report = entry_context.remember(
        db, [{"id": 1, "symbol": "X", "trade_date": "2026-12-01", "book": "claude"}], {})
    assert report["saved"] == "missing" and db.updates == []


def test_version_is_v29_1():
    from core import config
    assert config.APP_VERSION.endswith("v29.11")
