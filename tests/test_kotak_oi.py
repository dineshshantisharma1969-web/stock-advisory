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


class Chain:
    def __init__(self):
        self.asked = []

    def scrip_file(self, segment):
        if segment == "nse_cm":
            return pd.DataFrame({"pSymbol": ["26000"], "pTrdSymbol": ["Nifty 50"]})
        return pd.DataFrame({
            "pSymbol": ["11", "12", "13", "14"],
            "pTrdSymbol": ["NIFTY26DEC25900CE", "NIFTY26DEC25900PE", "NIFTY26DEC30000CE", "INFY26DEC1500CE"],
            "pSymbolName": ["NIFTY", "NIFTY", "NIFTY", "INFY"],
            "pInstType": ["OPTIDX", "OPTIDX", "OPTIDX", "OPTSTK"],
            "lLotSize": [65, 65, 65, 400],
            "pExpiryDate": ["2026-12-22", "2026-12-22", "2026-12-22", "2026-12-22"],
            "dStrikePrice": [2590000, 2590000, 3000000, 150000],
        })

    def quotes(self, pairs):
        self.asked.extend(pairs)
        if pairs and pairs[0][0] == "nse_cm":
            return [{"exchange_token": "26000", "ltp": 25900}]
        years = gex._years_left("22-Dec-2026", NOW)
        call = fno.bs_price(25900, 25900, years, config.RISK_FREE, 0.15, "CE")
        put = fno.bs_price(25900, 25900, years, config.RISK_FREE, 0.16, "PE")
        return [
            {"exchange_token": "11", "ltp": call, "oi": 1000},
            {"exchange_token": "12", "ltp": put, "open_interest": 800},
        ]


def test_a_kotak_strike_in_paise_becomes_the_rupee_strike():
    assert kotak_oi._strike(2590000) == 25900
    assert kotak_oi._strike(25900) == 25900
    assert kotak_oi._expiry("1734820200") == datetime.fromtimestamp(1734820200, IST).date()


def test_nifty_chain_uses_live_oi_and_skips_far_strikes():
    kc = Chain()
    chain = kotak_oi.nifty_chain(kc, now=NOW)
    tokens = [token for seg, token in kc.asked if seg == "nse_fo"]
    assert tokens == ["11", "12"]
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
    assert "live Kotak quote" in gex.report(book)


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
