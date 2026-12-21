"""Kotak Neo live Nifty open interest, turned into the rows the GEX book already reads."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from core import config
from core import fno
from core import kotak
from core import kotak_oi
from core import nifty_gex as gex

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=IST)


def _book_rows():
    return [
        {"strike": 100, "ce_oi": 0, "pe_oi": 50, "ce_iv": 20, "pe_iv": 20},
        {"strike": 110, "ce_oi": 80, "pe_oi": 0, "ce_iv": 20, "pe_iv": 20},
    ]


def _chain_body(call_ltp, put_ltp):
    return {
        "data": {
            "common_data": {"mktLot": "65", "unlSymbol": "NIFTY", "exSeg": "nse_fo", "expiryDt": "2026-12-22"},
            "call": [{
                "instrument": {"optionType": "CE", "strikePrice": "25900"},
                "quote": {"ltp": f"{call_ltp:.4f}"},
                "openInterest": {"current": 1000, "previous": 900, "change": 100},
            }],
            "put": [{
                "instrument": {"optionType": "PE", "strikePrice": "25900"},
                "quote": {"ltp": f"{put_ltp:.4f}"},
                "openInterest": {"current": 800, "previous": 700, "change": 100},
            }],
        }
    }


class Chain:
    def __init__(self):
        self.expiry = None
        self.count = None

    def scrip_file(self, segment):
        return pd.DataFrame({"pSymbol": ["26000"], "pTrdSymbol": ["Nifty 50"]})

    def quotes(self, pairs):
        assert pairs == [("nse_cm", "26000")]
        return [{"exchange_token": "26000", "ltp": 25900}]

    def expiries(self, exchange, underlying, instrument_type=None):
        assert exchange == "nse_fo" and underlying == "NIFTY"
        return {"expiries": ["2026-12-17", "2026-12-22"]}

    def option_chain(self, exchange, underlying, expiry=None, instrument_type=None, count=None):
        assert exchange == "nse_fo" and underlying == "NIFTY" and instrument_type == "option"
        self.expiry = expiry
        self.count = count
        years = gex._years_left("22-Dec-2026", NOW)
        call = fno.bs_price(25900, 25900, years, config.RISK_FREE, 0.15, "CE")
        put = fno.bs_price(25900, 25900, years, config.RISK_FREE, 0.16, "PE")
        return _chain_body(call, put)


def test_a_closed_expiry_is_skipped():
    assert kotak_oi._open_expiry(["2026-12-17", "2026-12-22"], NOW) == "2026-12-22"


def test_nifty_chain_reads_open_interest_from_the_option_chain():
    kc = Chain()
    chain = kotak_oi.nifty_chain(kc, now=NOW)
    assert kc.expiry == "2026-12-22"
    assert kc.count == kotak_oi.STRIKE_COUNT
    assert chain["source"] == "Kotak Neo"
    assert chain["underlying"] == 25900
    assert chain["expiry"] == "22-Dec-2026"
    assert chain["lot"] == 65
    row = chain["rows"][0]
    assert row["strike"] == 25900
    assert row["ce_oi"] == 1000
    assert row["pe_oi"] == 800
    assert row["ce_iv"] == pytest.approx(15, abs=0.5)
    assert row["pe_iv"] == pytest.approx(16, abs=0.5)
    book = kotak_oi.gex_from_chain(chain, now=NOW)
    assert book["source"] == "Kotak Neo"
    assert book["call_gex"] < 0
    assert book["put_gex"] > 0
    assert "Kotak Neo" in gex.report(book)
    assert "live Kotak option chain" in gex.report(book)


def test_live_uses_kotak_when_the_key_is_set(monkeypatch):
    monkeypatch.setattr(kotak, "configured", lambda: True)
    monkeypatch.setattr(kotak, "client", lambda: object())

    def chain(kc, now=None):
        return {
            "rows": _book_rows(), "underlying": 105, "expiry": "22-Dec-2099",
            "lot": 65, "source": "Kotak Neo", "timestamp": "18-Dec-2026 10:00:00",
        }

    monkeypatch.setattr(kotak_oi, "nifty_chain", chain)
    book = gex.live()
    assert book["source"] == "Kotak Neo"
    assert book["spot"] == 105


def test_live_falls_back_to_nse_when_kotak_fails(monkeypatch):
    monkeypatch.setattr(kotak, "configured", lambda: True)
    monkeypatch.setattr(kotak, "client", lambda: object())

    def chain(kc, now=None):
        raise RuntimeError("Kotak did not return a Nifty spot price")

    def fetch(expiry=None):
        return {
            "rows": _book_rows(), "underlying": 105, "expiry": "22-Dec-2099",
            "timestamp": "", "fetched_at": "", "expiries": ["22-Dec-2099"],
        }

    monkeypatch.setattr(kotak_oi, "nifty_chain", chain)
    monkeypatch.setattr(gex.oi, "fetch_nse", fetch)
    book = gex.live()
    assert book["source"] == "NSE"


def test_both_sources_failing_reports_kotak(monkeypatch):
    monkeypatch.setattr(kotak, "configured", lambda: True)
    monkeypatch.setattr(kotak, "client", lambda: object())

    def chain(kc, now=None):
        raise RuntimeError("Kotak did not return a Nifty spot price")

    def fetch(expiry=None):
        raise TimeoutError("NSE took too long")

    monkeypatch.setattr(kotak_oi, "nifty_chain", chain)
    monkeypatch.setattr(gex.oi, "fetch_nse", fetch)
    with pytest.raises(RuntimeError, match="Kotak did not return"):
        gex.live()


def test_live_uses_nse_when_kotak_is_not_configured(monkeypatch):
    monkeypatch.setattr(kotak, "configured", lambda: False)

    def fetch(expiry=None):
        return {
            "rows": _book_rows(), "underlying": 105, "expiry": "22-Dec-2099",
            "timestamp": "", "fetched_at": "", "expiries": ["22-Dec-2099"],
        }

    monkeypatch.setattr(gex.oi, "fetch_nse", fetch)
    assert gex.live()["source"] == "NSE"
