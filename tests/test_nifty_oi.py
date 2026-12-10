"""Nifty option-chain maths. Pain figures below are hand-worked from the fixture."""
from datetime import date

import pytest

from core import nifty_oi as oi

# Three strikes. Call OI is heavy at 90, put OI is heavy at 110.
# Pain is the total intrinsic value payable to option buyers if the index expires there.
#   90:  calls 0; puts (100-90)*10 + (110-90)*80 = 100 + 1,600 = 1,700
#   100: calls (100-90)*50 = 500; puts (110-100)*80 = 800; total 1,300
#   110: calls (110-90)*50 + (110-100)*10 = 1,000 + 100 = 1,100; puts 0
FIXTURE = [
    {"strike": 90, "ce_oi": 50, "pe_oi": 5, "ce_chg": 100, "pe_chg": 1},
    {"strike": 100, "ce_oi": 10, "pe_oi": 10, "ce_chg": -20, "pe_chg": 40},
    {"strike": 110, "ce_oi": 5, "pe_oi": 80, "ce_chg": 5, "pe_chg": -10},
]


def test_max_pain_is_the_strike_with_the_lowest_intrinsic_payout():
    assert oi.max_pain(FIXTURE) == 110
    assert oi.pain_at(90, FIXTURE) == 1700
    assert oi.pain_at(100, FIXTURE) == 1300
    assert oi.pain_at(110, FIXTURE) == 1100


def test_max_pain_tie_uses_the_lower_strike():
    rows = [
        {"strike": 100, "ce_oi": 10, "pe_oi": 0},
        {"strike": 110, "ce_oi": 0, "pe_oi": 10},
    ]
    assert oi.pain_at(100, rows) == oi.pain_at(110, rows) == 100
    assert oi.max_pain(rows) == 100


def test_max_pain_is_missing_when_there_is_no_open_interest():
    assert oi.max_pain([]) is None
    assert oi.max_pain([{"strike": 100, "ce_oi": 0, "pe_oi": 0}]) is None


def test_pcr_is_total_put_oi_divided_by_total_call_oi():
    # puts 5+10+80 = 95, calls 50+10+5 = 65
    assert oi.put_call_ratio(FIXTURE) == pytest.approx(95 / 65)
    assert "support" in oi.pcr_tilt(95 / 65).lower()


def test_pcr_tilt_labels_the_three_bands():
    assert "support" in oi.pcr_tilt(1.2).lower()
    assert "resistance" in oi.pcr_tilt(0.8).lower()
    assert "balanced" in oi.pcr_tilt(1.0).lower()
    assert "balanced" in oi.pcr_tilt(1.19).lower()
    assert oi.put_call_ratio([{"strike": 100, "ce_oi": 0, "pe_oi": 10}]) is None
    assert "not available" in oi.pcr_tilt(None).lower()


def test_walls_and_fresh_writing_use_open_interest_and_its_change():
    walls = oi.top_walls(FIXTURE, n=3)
    assert [r["strike"] for r in walls["calls"]] == [90, 100, 110]
    assert [r["strike"] for r in walls["puts"]] == [110, 100, 90]
    fresh = oi.fresh_writing(FIXTURE)
    assert fresh["call"]["strike"] == 90 and fresh["call"]["ce_chg"] == 100
    assert fresh["put"]["strike"] == 100 and fresh["put"]["pe_chg"] == 40
    unwound = [{"strike": 100, "ce_oi": 5, "pe_oi": 5, "ce_chg": -3, "pe_chg": 0}]
    assert oi.fresh_writing(unwound)["call"] is None
    assert oi.fresh_writing(unwound)["put"] is None


def test_summary_reports_distance_from_the_underlying():
    summary = oi.summarise(FIXTURE, underlying=112)
    assert summary["max_pain"] == 110
    assert summary["distance"] == pytest.approx(2)
    assert "below" in oi.distance_label(112, 110)
    assert "above" in oi.distance_label(100, 110)
    assert "at the underlying" in oi.distance_label(110, 110)
    text = oi.note_sentence(summary, expiry="15-Dec-2026", underlying=112)
    assert "11,000" not in text
    assert "110" in text and "90" in text
    assert "PCR" in text and "support" in text.lower()


CHAIN = {
    "records": {
        "expiryDates": ["09-Dec-2026", "15-Dec-2026", "22-Dec-2026"],
        "timestamp": "10-Dec-2026 15:30:00",
        "underlyingValue": 112,
        "data": [
            {"strikePrice": 90, "CE": {"openInterest": 50, "changeinOpenInterest": 100, "lastPrice": 22},
             "PE": {"openInterest": 5, "changeinOpenInterest": 1, "lastPrice": 0.4}},
            {"strikePrice": 100, "CE": {"openInterest": 10, "changeinOpenInterest": -20},
             "PE": {"openInterest": 10, "changeinOpenInterest": 40}},
            {"strikePrice": 110, "expiryDate": "15-Dec-2026",
             "CE": {"openInterest": 5, "changeinOpenInterest": 5},
             "PE": {"openInterest": 80, "changeinOpenInterest": -10}},
        ],
    }
}


def test_parser_reads_the_v3_chain_and_nearest_expiry_is_the_next_one():
    parsed = oi.parse_chain(CHAIN)
    assert parsed["underlying"] == 112
    assert parsed["timestamp"] == "10-Dec-2026 15:30:00"
    assert [row["strike"] for row in parsed["rows"]] == [90, 100, 110]
    assert parsed["rows"][0]["ce_oi"] == 50 and parsed["rows"][2]["pe_oi"] == 80
    assert oi.max_pain(parsed["rows"]) == 110
    assert oi.put_call_ratio(parsed["rows"]) == pytest.approx(95 / 65)
    assert oi.parse_expiries(CHAIN) == ["09-Dec-2026", "15-Dec-2026", "22-Dec-2026"]
    assert oi.nearest_expiry(["09-Dec-2026", "22-Dec-2026", "15-Dec-2026"], date(2026, 12, 10)) == "15-Dec-2026"
    assert oi.nearest_expiry(["09-Dec-2026"], date(2026, 12, 10)) == "09-Dec-2026"


def test_fetch_warms_cookies_then_reads_expiries_and_the_chain():
    class Resp:
        def __init__(self, payload, status=200):
            self.status_code = status
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class Session:
        def __init__(self):
            self.calls = []

        def get(self, url, params=None, timeout=None, headers=None):
            self.calls.append((url, params))
            if url.endswith("/option-chain"):
                return Resp({"html": True})
            if "option-chain-contract-info" in url:
                assert params == {"symbol": "NIFTY"}
                return Resp({"expiryDates": ["09-Dec-2026", "15-Dec-2026", "22-Dec-2026"]})
            if "option-chain-v3" in url:
                assert params == {"type": "Indices", "symbol": "NIFTY", "expiry": "15-Dec-2026"}
                return Resp(CHAIN)
            raise AssertionError(url)

    session = Session()
    snap = oi.fetch_nse(session=session, today=date(2026, 12, 10))
    assert [url for url, _ in session.calls] == [
        "https://www.nseindia.com/option-chain",
        "https://www.nseindia.com/api/option-chain-contract-info",
        "https://www.nseindia.com/api/option-chain-v3",
    ]
    assert snap["ok"] is True and snap["expiry"] == "15-Dec-2026"
    assert snap["rows"][2]["pe_oi"] == 80
    assert oi.max_pain(snap["rows"]) == 110


def test_a_failed_fetch_falls_back_to_the_last_saved_chain(monkeypatch, tmp_path):
    from core import cloud, config, data
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(cloud, "client", lambda: None)
    live = oi.fetch_nse(session=_scripted_session(), today=date(2026, 12, 10))
    saved = oi.with_fallback(live, requested=None)
    assert saved["stale"] is False and saved["expiry"] == "15-Dec-2026"
    loaded, _ = data.load_cache(oi.CACHE_NAME)
    assert "15-Dec-2026" in loaded["chains"]

    failed = {"ok": False, "error": "NSE did not answer", "rows": [], "expiries": ["15-Dec-2026"]}
    fallback = oi.with_fallback(failed, requested="15-Dec-2026")
    assert fallback["stale"] is True and fallback["ok"] is True
    assert fallback["rows"][0]["ce_oi"] == 50
    assert "NSE did not answer" in fallback["error"]

    missing = oi.with_fallback({"ok": False, "error": "down", "rows": []}, requested="30-Dec-2026")
    assert missing["ok"] is False and missing["rows"] == []
    assert "30-Dec-2026" in (missing.get("expiries") or []) or missing["expiry"] == "30-Dec-2026"


def _scripted_session():
    class Resp:
        def __init__(self, payload, status=200):
            self.status_code = status
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    class Session:
        def get(self, url, params=None, timeout=None, headers=None):
            if url.endswith("/option-chain"):
                return Resp({})
            if "contract-info" in url:
                return Resp({"expiryDates": ["15-Dec-2026"]})
            return Resp(CHAIN)

    return Session()


def test_oi_chart_mirrors_puts_and_keeps_strikes_inside_the_window():
    rows = [
        {"strike": 90, "ce_oi": 50, "pe_oi": 5, "ce_chg": 1, "pe_chg": 2},
        {"strike": 100, "ce_oi": 10, "pe_oi": 10, "ce_chg": 3, "pe_chg": 4},
        {"strike": 110, "ce_oi": 5, "pe_oi": 80, "ce_chg": 0, "pe_chg": 6},
        {"strike": 400, "ce_oi": 9, "pe_oi": 9, "ce_chg": 1, "pe_chg": 1},
    ]
    shown = oi.strikes_in_window(rows, underlying=100, span=15)
    assert [row["strike"] for row in shown] == [90, 100, 110]
    fig = oi.oi_figure(rows, underlying=100, max_pain_strike=110, span=15)
    bars = [trace for trace in fig.data if trace.type == "bar"]
    assert len(bars) == 2
    call, put = bars
    assert list(call.y) == [50, 10, 5]
    assert list(put.y) == [-5, -10, -80]
    assert 400 not in list(call.x)
    texts = " ".join(str(ann.text) for ann in fig.layout.annotations)
    assert "Max pain" in texts and "Spot" in texts


def test_price_chart_draws_oi_lines_only_when_asked():
    import numpy as np
    import pandas as pd
    from core import nifty_chart as n

    close = np.linspace(100, 140, 80)
    idx = pd.bdate_range("2024-01-01", periods=len(close))
    df = pd.DataFrame({
        "Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000,
    }, index=idx)
    plain = n.build_figure(df, profile_bars=df, show_sessions=False, show_developing=False,
                           show_sr=False, show_nodes=False, show_naked=False)
    plain_text = " ".join(str(ann.text) for ann in plain.layout.annotations)
    assert "Max pain" not in plain_text
    marked = n.build_figure(df, profile_bars=df, show_sessions=False, show_developing=False,
                            show_sr=False, show_nodes=False, show_naked=False,
                            oi_levels={"max_pain": 120, "calls": [130], "puts": [110]})
    marked_text = " ".join(str(ann.text) for ann in marked.layout.annotations)
    assert "Max pain" in marked_text and "Call OI" in marked_text and "Put OI" in marked_text


def test_nifty_page_keeps_the_chart_and_adds_the_option_chain():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "pages" / "0_NIFTY_Chart.py").read_text(encoding="utf-8")
    assert "Option chain" in page
    assert 'key="nifty_oi_lines"' in page
    assert "n.OPENING_LINE" in page and "n.CLOSING_LINE" in page
    assert "oi_levels" in page
