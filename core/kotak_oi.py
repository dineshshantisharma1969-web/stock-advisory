"""Live Nifty open interest from the Kotak Neo option chain.

The consumer key is the same read-only market-data key the desk already uses.
The chain returns each strike's open interest and last price. Implied
volatility is worked out from that price. Nothing here places an order.
"""
from __future__ import annotations

from datetime import date, datetime

from . import config
from . import fno
from . import kotak
from . import nifty_gex as gex
from . import nifty_oi as oi

STRIKE_COUNT = 80  # strikes around the spot. Kotak expects a multiple of 10.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _label(day: date) -> str:
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _iso_date(value) -> date | None:
    text = str(value or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    try:
        return oi.parse_expiry(text)
    except ValueError:
        return None


def _number(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _open_expiry(dates, now: datetime) -> str | None:
    """The first listed expiry whose 15:30 IST close is still ahead."""
    now = now if now.tzinfo else now.replace(tzinfo=oi.IST)
    now = now.astimezone(oi.IST)
    for text in dates or []:
        day = _iso_date(text)
        if day is not None and now < gex.expiry_close(_label(day)):
            return day.isoformat()
    return None


def _reject(raw: dict) -> None:
    if str(raw.get("stat", "")).lower() in ("not_ok", "not ok") or raw.get("Error"):
        detail = raw.get("emsg") or raw.get("Error") or raw.get("Exception") or "rejected"
        raise RuntimeError(f"Kotak option chain: {detail}")


def _leg_oi(leg: dict) -> float:
    block = leg.get("openInterest")
    if block is None:
        block = leg.get("oi")
    if isinstance(block, dict):
        value = block.get("current")
        if value in (None, ""):
            value = block.get("cur")
    else:
        value = block
    number = _number(value)
    return max(0.0, number) if number is not None else 0.0


def _leg_ltp(leg: dict) -> float | None:
    quote = leg.get("quote") or {}
    price = _number(quote.get("ltp"))
    return price if price and price > 0 else None


def _leg_strike(leg: dict) -> float | None:
    inst = leg.get("instrument") or leg.get("inst") or {}
    number = _number(inst.get("strikePrice") if inst.get("strikePrice") not in (None, "") else inst.get("strike"))
    return number if number and number > 0 else None


def chain_from_option_chain(raw: dict, spot: float, now: datetime) -> dict:
    """Rows the GEX book understands, from one Kotak option-chain response."""
    if not isinstance(raw, dict):
        raise RuntimeError("Kotak option chain was not a JSON object")
    _reject(raw)
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
    common = data.get("common_data") or {}
    expiry_day = _iso_date(common.get("expiryDt"))
    if expiry_day is None:
        raise RuntimeError("Kotak option chain did not name an expiry")
    years = gex._years_left(_label(expiry_day), now)
    rows: dict[float, dict] = {}
    for side, legs in (("ce", data.get("call") or []), ("pe", data.get("put") or [])):
        for leg in legs:
            if not isinstance(leg, dict):
                continue
            strike = _leg_strike(leg)
            if strike is None:
                continue
            row = rows.setdefault(strike, {
                "strike": strike, "ce_oi": 0.0, "pe_oi": 0.0, "ce_iv": None, "pe_iv": None,
            })
            row[f"{side}_oi"] = _leg_oi(leg)
            price = _leg_ltp(leg)
            kind = "CE" if side == "ce" else "PE"
            if price is not None:
                row[f"{side}_iv"] = _iv_percent(price, spot, strike, years, kind)
    lot = _number(common.get("mktLot"))
    return {
        "rows": [rows[k] for k in sorted(rows)],
        "underlying": float(spot),
        "expiry": _label(expiry_day),
        "lot": int(lot) if lot else gex.NIFTY_LOT,
        "source": "Kotak Neo",
        "timestamp": datetime.now(oi.IST).strftime("%d-%b-%Y %H:%M:%S"),
    }


def _iv_percent(price: float, spot: float, strike: float, years: float, kind: str) -> float | None:
    if years <= 0 or price <= 0 or spot <= 0:
        return None
    try:
        sigma = fno.implied_vol(price, spot, strike, years, config.RISK_FREE, kind)
    except Exception:
        return None
    if sigma != sigma or sigma < 0.05:
        return None
    return sigma * 100.0


def _index_spot(kc: kotak.KotakClient) -> float:
    cash = kc.scrip_file("nse_cm")
    names = cash["pTrdSymbol"].astype(str).str.strip().str.lower()
    nifty = cash[names.eq("nifty 50")]
    if nifty.empty:
        raise RuntimeError("Kotak scrip master has no Nifty 50 index")
    quotes = kc.quotes([("nse_cm", str(nifty.iloc[0]["pSymbol"]).strip())])
    for quote in quotes:
        price = _number(quote.get("ltp") if isinstance(quote, dict) else None)
        if price and price > 0:
            return price
    raise RuntimeError("Kotak did not return a Nifty spot price")


def nifty_chain(kc: kotak.KotakClient, now: datetime | None = None) -> dict:
    """Nearest open Nifty expiry, with live open interest from the option chain."""
    now = now or datetime.now(oi.IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=oi.IST)
    spot = _index_spot(kc)
    expiry = None
    try:
        listed = kc.expiries("nse_fo", "NIFTY", instrument_type="option")
        dates = listed.get("expiries") if isinstance(listed, dict) else None
        expiry = _open_expiry(dates, now)
    except Exception:
        expiry = None
    raw = kc.option_chain("nse_fo", "NIFTY", expiry=expiry, instrument_type="option", count=STRIKE_COUNT)
    chain = chain_from_option_chain(raw, spot, now)
    if not chain["rows"]:
        raise RuntimeError("Kotak returned no Nifty option chain")
    return chain


def gex_from_chain(chain: dict, now: datetime | None = None) -> dict:
    book = gex.gex_book(chain["rows"], chain["underlying"], chain["expiry"], now=now, lot=chain.get("lot") or gex.NIFTY_LOT)
    book["source"] = chain.get("source") or "Kotak Neo"
    book["timestamp"] = chain.get("timestamp") or ""
    book["fetched_at"] = datetime.now(oi.IST).isoformat(timespec="seconds")
    return book
