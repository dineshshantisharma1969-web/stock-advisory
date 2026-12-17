"""Live Nifty option open interest from Kotak Neo quotes.

The consumer key is the same read-only market-data key the desk already uses.
Quotes carry the open interest and the last price. Implied volatility is
worked out from that price. Nothing here places an order.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

from . import config
from . import fno
from . import kotak
from . import nifty_gex as gex
from . import nifty_oi as oi

STRIKE_WINDOW = 1500  # points around the spot. Far strikes add little gamma.
BATCH = 40            # Kotak rejects a quote request of 50 or more.


def _expiry(value) -> date | None:
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return date.fromisoformat(text)
    if text.isdigit() and len(text) in (10, 13):
        seconds = int(text) / (1000 if len(text) == 13 else 1)
        return datetime.fromtimestamp(seconds, oi.IST).date()
    try:
        return oi.parse_expiry(text)
    except ValueError:
        return None


def _strike(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number / 100.0 if number >= 100_000 else number


def _kind(row) -> str | None:
    if "pOptionType" in row and pd.notna(row["pOptionType"]):
        text = str(row["pOptionType"]).strip().upper()
        if text in ("CE", "PE"):
            return text
    symbol = str(row.get("pTrdSymbol") or "").upper()
    if symbol.endswith("CE"):
        return "CE"
    if symbol.endswith("PE"):
        return "PE"
    return None


def nifty_contracts(frame: pd.DataFrame) -> pd.DataFrame:
    """Nifty index options from a Kotak nse_fo scrip master."""
    if frame is None or frame.empty:
        return pd.DataFrame()
    name = frame["pSymbolName"].astype(str).str.strip().str.upper()
    inst = frame["pInstType"].astype(str).str.upper()
    opts = frame[name.eq("NIFTY") & inst.str.startswith("OPT")].copy()
    if opts.empty:
        return opts
    opts["kind"] = opts.apply(_kind, axis=1)
    opts["strike"] = opts["dStrikePrice"].map(_strike) if "dStrikePrice" in opts.columns else None
    opts["expiry"] = opts["pExpiryDate"].map(_expiry) if "pExpiryDate" in opts.columns else None
    opts = opts[opts["kind"].notna() & opts["strike"].notna() & opts["expiry"].notna()]
    return opts


def _open_expiries(contracts: pd.DataFrame, now: datetime) -> list[date]:
    now = now if now.tzinfo else now.replace(tzinfo=oi.IST)
    today = now.astimezone(oi.IST).date()
    days = sorted({d for d in contracts["expiry"] if isinstance(d, date)})
    return [day for day in days if day > today or (day == today and now.astimezone(oi.IST) < gex.expiry_close(
        day.strftime("%d-%b-%Y")))]


def _quote_map(quotes: list[dict]) -> dict[str, dict]:
    out = {}
    for quote in quotes or []:
        if not isinstance(quote, dict):
            continue
        token = str(quote.get("exchange_token") or quote.get("tok") or "").strip()
        if token:
            out[token] = quote
    return out


def _oi(quote: dict) -> float:
    for key in ("oi", "open_interest", "openInterest", "opn_int"):
        if quote.get(key) not in (None, ""):
            try:
                return max(0.0, float(quote[key]))
            except (TypeError, ValueError):
                continue
    return 0.0


def _ltp(quote: dict) -> float | None:
    try:
        price = float(quote.get("ltp"))
    except (TypeError, ValueError):
        return None
    return price if price > 0 else None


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


def chain_from_quotes(contracts: pd.DataFrame, quotes: list[dict], spot: float, expiry: date,
                      now: datetime) -> dict:
    """Rows the GEX book understands: strike, call and put OI, and IV in percent."""
    by_token = _quote_map(quotes)
    chosen = contracts[contracts["expiry"] == expiry]
    years = gex._years_left(expiry.strftime("%d-%b-%Y"), now)
    rows = {}
    for contract in chosen.itertuples(index=False):
        token = str(getattr(contract, "pSymbol")).strip()
        quote = by_token.get(token)
        if quote is None:
            continue
        strike = float(contract.strike)
        row = rows.setdefault(strike, {
            "strike": strike, "ce_oi": 0.0, "pe_oi": 0.0, "ce_iv": None, "pe_iv": None,
        })
        side = "ce" if contract.kind == "CE" else "pe"
        row[f"{side}_oi"] = _oi(quote)
        ltp = _ltp(quote)
        if ltp is not None:
            row[f"{side}_iv"] = _iv_percent(ltp, spot, strike, years, contract.kind)
    ordered = [rows[k] for k in sorted(rows)]
    lot = 0
    if "lLotSize" in chosen.columns and len(chosen):
        try:
            lot = int(float(chosen["lLotSize"].dropna().iloc[0]))
        except (TypeError, ValueError, IndexError):
            lot = 0
    return {
        "rows": ordered,
        "underlying": float(spot),
        "expiry": expiry.strftime("%d-%b-%Y"),
        "lot": lot or gex.NIFTY_LOT,
        "source": "Kotak Neo",
        "timestamp": datetime.now(oi.IST).strftime("%d-%b-%Y %H:%M:%S"),
    }


def _batched(kc: kotak.KotakClient, pairs: list[tuple[str, str]]) -> list[dict]:
    out = []
    for start in range(0, len(pairs), BATCH):
        out.extend(kc.quotes(pairs[start:start + BATCH]))
    return out


def nifty_chain(kc: kotak.KotakClient, now: datetime | None = None) -> dict:
    """Nearest live Nifty expiry: spot, open interest and IV from Kotak quotes."""
    now = now or datetime.now(oi.IST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=oi.IST)
    cash = kc.scrip_file("nse_cm")
    names = cash["pTrdSymbol"].astype(str).str.strip().str.lower()
    nifty = cash[names.eq("nifty 50")]
    if nifty.empty:
        raise RuntimeError("Kotak scrip master has no Nifty 50 index")
    spot_quotes = kc.quotes([("nse_cm", str(nifty.iloc[0]["pSymbol"]).strip())])
    spot = None
    for quote in spot_quotes:
        spot = _ltp(quote)
        if spot:
            break
    if not spot:
        raise RuntimeError("Kotak did not return a Nifty spot price")
    contracts = nifty_contracts(kc.scrip_file("nse_fo"))
    expiries = _open_expiries(contracts, now)
    if not expiries:
        raise RuntimeError("Kotak scrip master has no open Nifty expiry")
    expiry = expiries[0]
    window = contracts[(contracts["expiry"] == expiry)
                       & (contracts["strike"].sub(spot).abs() <= STRIKE_WINDOW)]
    pairs = [("nse_fo", str(token).strip()) for token in window["pSymbol"]]
    chain = chain_from_quotes(window, _batched(kc, pairs), spot, expiry, now)
    if not chain["rows"]:
        raise RuntimeError("Kotak returned no Nifty option quotes")
    return chain


def gex_from_chain(chain: dict, now: datetime | None = None) -> dict:
    book = gex.gex_book(chain["rows"], chain["underlying"], chain["expiry"], now=now, lot=chain.get("lot") or gex.NIFTY_LOT)
    book["source"] = chain.get("source") or "Kotak Neo"
    book["timestamp"] = chain.get("timestamp") or ""
    book["fetched_at"] = datetime.now(oi.IST).isoformat(timespec="seconds")
    return book
