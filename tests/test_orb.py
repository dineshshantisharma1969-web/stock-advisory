"""The 15-minute opening-range script is a TradingView strategy with the replay in the header."""
from pathlib import Path


def test_orb_strategy_is_ready_for_the_tradingview_tester():
    text = (Path(__file__).resolve().parents[1] / "pine" / "NSE_FnO_15m_ORB_v1.pine").read_text(encoding="utf-8")
    assert text.startswith("//@version=6")
    assert "strategy(" in text
    assert "indicator(" not in text
    assert "strategy.entry" in text
    assert "process_orders_on_close=false" in text
    assert "syminfo.pointvalue" in text
    assert "ORB 15m" in text
    assert "profit factor 0.97" in text
    assert "win rate 47.7%" in text
    assert "1 Jan 2025 to 31 Dec 2026" in text
    assert "under profit factor 1.25" in text
