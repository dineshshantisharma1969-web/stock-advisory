"""Live Nifty gamma exposure (GEX) from the Kotak Neo option chain, or the NSE chain.

Dealers are assumed short calls and long puts, the usual index convention.
Call gamma is therefore negative and put gamma is positive. Each strike's
figure is the rupee exposure of a 1% move in the spot:

    gamma * open_interest * lot_size * spot * spot * 0.01

Gamma comes from Black-Scholes using the chain's own implied volatility.
Nifty's contract size is 65. Nothing here places an order.
"""
from __future__ import annotations

from datetime import datetime

from . import config
from . import fno
from . import nifty_oi as oi

NIFTY_LOT = 65


def _iv(value) -> float | None:
    """NSE prints implied volatility as a percent, such as 14.2. Below 5% is not a usable print."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    sigma = number / 100.0
    return sigma if sigma >= 0.05 else None


def expiry_close(expiry: str) -> datetime:
    day = oi.parse_expiry(expiry)
    return datetime(day.year, day.month, day.day, 15, 30, tzinfo=oi.IST)


def _years_left(expiry: str, now: datetime) -> float:
    """Year fraction until 15:30 IST on the expiry. A closed expiry is not given a fake day."""
    now = now if now.tzinfo else now.replace(tzinfo=oi.IST)
    seconds = (expiry_close(expiry) - now.astimezone(oi.IST)).total_seconds()
    return max(seconds, 0.0) / (365 * 24 * 3600)


def strike_gex(spot: float, strike: float, call_oi: float, put_oi: float, call_iv, put_iv,
               years: float, lot: int = NIFTY_LOT, rate: float = config.RISK_FREE) -> dict:
    """One strike. Missing or unusable IV contributes zero on that side."""
    scale = float(spot) * float(spot) * 0.01 * int(lot)

    def _side(oi_contracts, iv, kind: str) -> tuple[float, float]:
        sigma = _iv(iv)
        contracts = max(0.0, float(oi_contracts or 0))
        if sigma is None or contracts <= 0 or spot <= 0 or strike <= 0:
            return 0.0, 0.0
        gamma = fno.bs_greeks(spot, strike, years, rate, sigma, kind)["gamma"]
        if gamma != gamma:  # NaN
            return 0.0, 0.0
        sign = -1.0 if kind == "CE" else 1.0
        return float(gamma), sign * float(gamma) * contracts * scale

    call_gamma, call_gex = _side(call_oi, call_iv, "CE")
    put_gamma, put_gex = _side(put_oi, put_iv, "PE")
    return {
        "strike": float(strike),
        "call_gamma": call_gamma,
        "put_gamma": put_gamma,
        "call_gex": call_gex,
        "put_gex": put_gex,
        "net_gex": call_gex + put_gex,
    }


def gex_book(rows, spot: float, expiry: str, now: datetime | None = None, lot: int = NIFTY_LOT) -> dict:
    """Net dealer GEX for one expiry, plus the strike that carries the most of it."""
    now = now or datetime.now(oi.IST)
    years = _years_left(expiry, now)
    strikes = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("strike") is None:
            continue
        strikes.append(strike_gex(
            spot, float(row["strike"]), row.get("ce_oi") or 0, row.get("pe_oi") or 0,
            row.get("ce_iv"), row.get("pe_iv"), years, lot=lot,
        ))
    strikes.sort(key=lambda item: item["strike"])
    call = sum(item["call_gex"] for item in strikes)
    put = sum(item["put_gex"] for item in strikes)
    net = call + put
    positive = max(strikes, key=lambda item: item["net_gex"]) if strikes else None
    negative = min(strikes, key=lambda item: item["net_gex"]) if strikes else None
    return {
        "spot": float(spot),
        "expiry": expiry,
        "lot": int(lot),
        "years": years,
        "call_gex": call,
        "put_gex": put,
        "net_gex": net,
        "stance": "long gamma" if net > 0 else "short gamma" if net < 0 else "flat",
        "positive_strike": None if positive is None else positive["strike"],
        "negative_strike": None if negative is None else negative["strike"],
        "flip": _flip(strikes),
        "strikes": strikes,
    }


def _flip(strikes: list[dict]) -> float | None:
    """Strike where cumulative GEX, walked from the highest strike down, changes sign."""
    if len(strikes) < 2:
        return None
    running = 0.0
    previous = None
    for item in reversed(strikes):
        running += item["net_gex"]
        if previous is not None and previous["running"] == 0:
            return previous["strike"]
        if previous is not None and running * previous["running"] < 0:
            span = running - previous["running"]
            weight = abs(previous["running"] / span) if span else 0.0
            return previous["strike"] + weight * (item["strike"] - previous["strike"])
        previous = {"strike": item["strike"], "running": running}
    return None


def _open_expiry(chain: dict, now: datetime) -> str:
    """The expiry asked for, or the next one once 15:30 IST has passed."""
    chosen = chain["expiry"]
    now = now if now.tzinfo else now.replace(tzinfo=oi.IST)
    if now.astimezone(oi.IST) < expiry_close(chosen):
        return chosen
    for text in chain.get("expiries") or []:
        if text == chosen:
            continue
        try:
            if now.astimezone(oi.IST) < expiry_close(text):
                return text
        except ValueError:
            continue
    return chosen


def _nse_book(expiry: str | None, now: datetime, lot: int) -> dict:
    chain = oi.fetch_nse(expiry)
    chosen = expiry or _open_expiry(chain, now)
    if chosen != chain["expiry"]:
        chain = oi.fetch_nse(chosen)
    book = gex_book(chain["rows"], chain["underlying"], chain["expiry"], now=now, lot=lot)
    book["source"] = "NSE"
    book["timestamp"] = chain.get("timestamp") or ""
    book["fetched_at"] = chain.get("fetched_at") or ""
    return book


def live(expiry: str | None = None, lot: int = NIFTY_LOT) -> dict:
    """Kotak Neo open interest when the consumer key is set. NSE is the fallback."""
    now = datetime.now(oi.IST)
    kotak_error = None
    if expiry is None:
        from . import kotak
        if kotak.configured():
            try:
                from . import kotak_oi
                kc = kotak.client()
                if kc is None:
                    raise RuntimeError("Kotak consumer key is not set")
                chain = kotak_oi.nifty_chain(kc, now=now)
                return kotak_oi.gex_from_chain(chain, now=now)
            except Exception as exc:
                kotak_error = exc
    try:
        return _nse_book(expiry, now, lot)
    except Exception:
        if kotak_error is not None:
            raise kotak_error
        raise


def report(book: dict) -> str:
    """A few lines a person can read. Crores, so the rupee figure is not a wall of digits."""
    def _cr(value: float) -> str:
        return f"{value / 1e7:,.2f} cr"

    lines = [
        f"Nifty GEX  {book.get('source') or 'NSE'}  spot {book['spot']:,.2f}  expiry {book['expiry']}  lot {book['lot']}",
        f"Net {_cr(book['net_gex'])}  ({book['stance']})",
        f"Calls {_cr(book['call_gex'])}   Puts {_cr(book['put_gex'])}",
    ]
    if book.get("positive_strike") is not None:
        lines.append(f"Largest positive strike {book['positive_strike']:,.0f}")
    if book.get("negative_strike") is not None:
        lines.append(f"Largest negative strike {book['negative_strike']:,.0f}")
    if book.get("flip") is not None:
        lines.append(f"Gamma flip {book['flip']:,.2f}")
    if book.get("timestamp"):
        lines.append(f"Chain time {book['timestamp']}")
    if book.get("source") == "Kotak Neo":
        lines.append("Paper reading only. Not investment advice. Open interest is the live Kotak option chain.")
    else:
        lines.append("Paper reading only. Not investment advice. Prices and open interest are delayed.")
    return "\n".join(lines)
