"""Nifty option-chain maths: max pain, PCR, and the strikes with the most open interest.

Network access lives in `fetch_nse` and is optional. The page still renders when NSE
does not answer, using the last snapshot saved by `with_fallback`.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import plotly.graph_objects as go

IST = timezone(timedelta(hours=5, minutes=30))
CACHE_NAME = "nifty_oi"
UP = "#22c55e"
DOWN = "#ef4444"

PAGE_URL = "https://www.nseindia.com/option-chain"
CONTRACT_URL = "https://www.nseindia.com/api/option-chain-contract-info"
CHAIN_URL = "https://www.nseindia.com/api/option-chain-v3"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/option-chain",
}
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def _num(value, default=0.0):
    try:
        if value is None or value == "":
            raise ValueError
        return float(value)
    except (TypeError, ValueError):
        return default


def _legs(rows) -> list[tuple[float, float, float]]:
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or "strike" not in row:
            continue
        strike = _num(row.get("strike"), default=None)
        if strike is None:
            continue
        out.append((strike, max(0.0, _num(row.get("ce_oi"))), max(0.0, _num(row.get("pe_oi")))))
    return out


def pain_at(settlement, rows) -> float:
    """Intrinsic value option buyers would be owed if the index expired at `settlement`."""
    spot = float(settlement)
    total = 0.0
    for strike, call_oi, put_oi in _legs(rows):
        total += max(0.0, spot - strike) * call_oi
        total += max(0.0, strike - spot) * put_oi
    return total


def max_pain(rows):
    """Strike where the total intrinsic payout to call and put buyers is lowest.

    Only listed strikes are candidates. A tie goes to the lower strike.
    """
    legs = _legs(rows)
    if not legs or sum(call_oi + put_oi for _, call_oi, put_oi in legs) <= 0:
        return None
    best_strike = None
    best_pain = None
    for strike in sorted({leg[0] for leg in legs}):
        pain = pain_at(strike, rows)
        if best_pain is None or pain < best_pain - 1e-6:
            best_pain = pain
            best_strike = strike
    return best_strike


def put_call_ratio(rows):
    """Total put open interest divided by total call open interest."""
    call_oi = sum(max(0.0, _num(row.get("ce_oi"))) for row in rows or [] if isinstance(row, dict))
    put_oi = sum(max(0.0, _num(row.get("pe_oi"))) for row in rows or [] if isinstance(row, dict))
    if call_oi <= 0:
        return None
    return put_oi / call_oi


def pcr_tilt(ratio) -> str:
    if ratio is None:
        return "PCR is not available"
    if ratio >= 1.2:
        return "More puts than calls, so the chain leans toward support"
    if ratio <= 0.8:
        return "More calls than puts, so the chain leans toward resistance"
    return "Puts and calls are roughly balanced"


def top_walls(rows, n: int = 3) -> dict:
    """Heaviest call open interest (resistance) and put open interest (support)."""
    calls = [row for row in rows or [] if isinstance(row, dict) and _num(row.get("ce_oi")) > 0]
    puts = [row for row in rows or [] if isinstance(row, dict) and _num(row.get("pe_oi")) > 0]
    calls.sort(key=lambda row: (-_num(row.get("ce_oi")), _num(row.get("strike"))))
    puts.sort(key=lambda row: (-_num(row.get("pe_oi")), _num(row.get("strike"))))
    return {"calls": calls[:n], "puts": puts[:n]}


def fresh_writing(rows) -> dict:
    """Largest rise in call and put open interest. Unwinding (a fall) is not fresh writing."""
    calls = [row for row in rows or [] if isinstance(row, dict) and _num(row.get("ce_chg")) > 0]
    puts = [row for row in rows or [] if isinstance(row, dict) and _num(row.get("pe_chg")) > 0]
    call = max(calls, key=lambda row: (_num(row.get("ce_chg")), -_num(row.get("strike")))) if calls else None
    put = max(puts, key=lambda row: (_num(row.get("pe_chg")), -_num(row.get("strike")))) if puts else None
    return {"call": call, "put": put}


def summarise(rows, underlying=None) -> dict:
    pain = max_pain(rows)
    ratio = put_call_ratio(rows)
    distance = None
    if pain is not None and underlying is not None:
        distance = float(underlying) - float(pain)
    walls = top_walls(rows)
    fresh = fresh_writing(rows)
    return {
        "max_pain": pain,
        "distance": distance,
        "pcr": ratio,
        "tilt": pcr_tilt(ratio),
        "call_walls": walls["calls"],
        "put_walls": walls["puts"],
        "fresh_call": fresh["call"],
        "fresh_put": fresh["put"],
    }


def distance_label(underlying, pain) -> str:
    if underlying is None or pain is None:
        return "distance from the underlying is not available"
    points = float(underlying) - float(pain)
    if abs(points) < 0.5:
        return "at the underlying"
    side = "below" if points > 0 else "above"
    return f"{abs(points):,.0f} points {side} the underlying"


def _px(value) -> str:
    if value is None:
        return "—"
    return f"{float(value):,.0f}"


def note_sentence(summary, expiry: str = "", underlying=None, stale: bool = False) -> str:
    """One paragraph for the chart note. Empty when max pain cannot be calculated."""
    if not summary or summary.get("max_pain") is None:
        return ""
    calls = ", ".join(_px(row["strike"]) for row in summary.get("call_walls") or []) or "—"
    puts = ", ".join(_px(row["strike"]) for row in summary.get("put_walls") or []) or "—"
    when = f" ({expiry})" if expiry else ""
    source = "From the last saved option chain" if stale else "Option chain"
    ratio = summary.get("pcr")
    if ratio is None:
        pcr_bit = "PCR is not available."
    else:
        pcr_bit = f"PCR is {float(ratio):.2f}: {summary.get('tilt')}."
    return (
        f"{source}{when}: max pain is {_px(summary['max_pain'])}, "
        f"{distance_label(underlying, summary['max_pain'])}. "
        f"The heaviest call open interest is at {calls}. "
        f"The heaviest put open interest is at {puts}. "
        f"{pcr_bit}"
    )


def parse_expiry(text: str) -> date:
    day, month, year = str(text).strip().split("-")
    month_no = _MONTHS.get(month[:3].lower())
    if month_no is None:
        raise ValueError(f"bad expiry {text!r}")
    return date(int(year), month_no, int(day))


def parse_expiries(payload) -> list[str]:
    if not isinstance(payload, dict):
        return []
    raw = payload.get("expiryDates")
    if raw is None and isinstance(payload.get("records"), dict):
        raw = payload["records"].get("expiryDates")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        text = str(item).strip()
        if not text or text in out:
            continue
        try:
            parse_expiry(text)
        except ValueError:
            continue
        out.append(text)
    return out


def nearest_expiry(expiries, today: date | None = None) -> str | None:
    """Soonest expiry on or after `today`. That is the nearest weekly for Nifty."""
    today = today or datetime.now(IST).date()
    parsed = []
    for text in expiries or []:
        try:
            parsed.append((parse_expiry(text), str(text).strip()))
        except ValueError:
            continue
    parsed.sort()
    for expiry_date, text in parsed:
        if expiry_date >= today:
            return text
    return parsed[-1][1] if parsed else None


def _leg_change(leg: dict) -> float:
    for key in ("changeinOpenInterest", "changeInOpenInterest", "changeInOI"):
        if isinstance(leg, dict) and leg.get(key) is not None:
            return _num(leg.get(key))
    return 0.0


def parse_chain(payload) -> dict:
    """Normalise an option-chain-v3 body. Missing call or put legs count as zero."""
    records = payload.get("records") if isinstance(payload, dict) else None
    records = records if isinstance(records, dict) else {}
    rows = []
    for item in records.get("data") or []:
        if not isinstance(item, dict) or item.get("strikePrice") is None:
            continue
        call = item.get("CE") if isinstance(item.get("CE"), dict) else {}
        put = item.get("PE") if isinstance(item.get("PE"), dict) else {}
        rows.append({
            "strike": _num(item.get("strikePrice")),
            "ce_oi": max(0.0, _num(call.get("openInterest"))),
            "pe_oi": max(0.0, _num(put.get("openInterest"))),
            "ce_chg": _leg_change(call),
            "pe_chg": _leg_change(put),
            "ce_ltp": _num(call.get("lastPrice"), default=None),
            "pe_ltp": _num(put.get("lastPrice"), default=None),
            "ce_iv": _num(call.get("impliedVolatility"), default=None),
            "pe_iv": _num(put.get("impliedVolatility"), default=None),
        })
    rows.sort(key=lambda row: row["strike"])
    return {
        "rows": rows,
        "underlying": _num(records.get("underlyingValue"), default=None),
        "timestamp": str(records.get("timestamp") or "").strip(),
        "expiries": parse_expiries(records) or parse_expiries(payload if isinstance(payload, dict) else {}),
    }


def strikes_in_window(rows, underlying, span) -> list[dict]:
    """Strikes within `span` points of the at-the-money strike."""
    ordered = sorted((row for row in rows or [] if isinstance(row, dict) and row.get("strike") is not None),
                     key=lambda row: _num(row.get("strike")))
    if underlying is None or not ordered:
        return ordered
    center = min(ordered, key=lambda row: (abs(_num(row.get("strike")) - float(underlying)), _num(row.get("strike"))))
    limit = abs(float(span))
    mid = _num(center.get("strike"))
    return [row for row in ordered if abs(_num(row.get("strike")) - mid) <= limit + 1e-6]


def oi_figure(rows, underlying, max_pain_strike, span=1000) -> go.Figure:
    """Calls above zero, puts below, with today's change in open interest on the right axis."""
    shown = strikes_in_window(rows, underlying, span)
    fig = go.Figure()
    if not shown:
        fig.update_layout(height=360, title="No strikes in this window")
        return fig
    strikes = [row["strike"] for row in shown]
    fig.add_bar(
        x=strikes, y=[row["ce_oi"] for row in shown], name="Call OI", marker_color=UP,
        customdata=[[row["ce_oi"], row.get("ce_chg") or 0] for row in shown],
        hovertemplate="Strike %{x:,.0f}<br>Call OI %{customdata[0]:,.0f}<br>Change %{customdata[1]:+,.0f}<extra></extra>",
    )
    fig.add_bar(
        x=strikes, y=[-row["pe_oi"] for row in shown], name="Put OI", marker_color=DOWN,
        customdata=[[row["pe_oi"], row.get("pe_chg") or 0] for row in shown],
        hovertemplate="Strike %{x:,.0f}<br>Put OI %{customdata[0]:,.0f}<br>Change %{customdata[1]:+,.0f}<extra></extra>",
    )
    fig.add_scatter(
        x=strikes, y=[row.get("ce_chg") or 0 for row in shown], name="Call change",
        mode="lines+markers", yaxis="y2", line=dict(color="#86efac", width=1.6),
        marker=dict(size=5),
    )
    fig.add_scatter(
        x=strikes, y=[-(row.get("pe_chg") or 0) for row in shown], name="Put change",
        mode="lines+markers", yaxis="y2", line=dict(color="#fca5a5", width=1.6),
        marker=dict(size=5),
    )
    low, high = min(strikes), max(strikes)

    def _mark(value, color, label):
        if value is None:
            return
        try:
            x = float(value)
        except (TypeError, ValueError):
            return
        if x < low - 1 or x > high + 1:
            return
        fig.add_vline(x=x, line_width=1.4, line_dash="dash", line_color=color,
                      annotation_text=label, annotation_position="top")

    _mark(underlying, "#38bdf8", "Spot")
    _mark(max_pain_strike, "#fbbf24", "Max pain")
    fig.update_layout(
        height=480, barmode="relative",
        margin=dict(l=68, r=68, t=64, b=48),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        yaxis=dict(title="Open interest", zeroline=True, zerolinecolor="rgba(148,163,184,0.45)"),
        yaxis2=dict(title="Change in OI", overlaying="y", side="right", showgrid=False, zeroline=False),
        xaxis=dict(title="Strike", type="linear"),
        title=dict(text="Open interest by strike", x=0, yref="paper", y=1.0),
    )
    return fig


def friendly_error(exc: BaseException) -> str:
    detail = str(exc).strip().splitlines()[0][:160] if exc else ""
    text = ("NSE did not return the option chain just now. The exchange sometimes blocks "
            "cloud servers. The price chart is unchanged.")
    if detail:
        text += f" ({detail})"
    return text


def fetch_nse(expiry: str | None = None, session=None, today: date | None = None, timeout: float = 10) -> dict:
    """Cookie warmup on the option-chain page, then expiries and one expiry's chain.

    `timeout` is the budget for the whole call, so a blocked exchange cannot stall the page for long.
    """
    import time
    today = today or datetime.now(IST).date()
    deadline = time.monotonic() + float(timeout)

    def _timeout() -> float:
        left = deadline - time.monotonic()
        if left < 0.2:
            raise TimeoutError("NSE took too long to answer")
        return left

    own_session = session is None
    if own_session:
        import requests
        session = requests.Session()
        session.headers.update(HEADERS)
    page = session.get(PAGE_URL, timeout=_timeout())
    if getattr(page, "status_code", 200) >= 400:
        page.raise_for_status()
    info = session.get(CONTRACT_URL, params={"symbol": "NIFTY"}, timeout=_timeout(),
                       headers={"Accept": "application/json"})
    info.raise_for_status()
    expiries = parse_expiries(info.json())
    chosen = expiry or nearest_expiry(expiries, today)
    if not chosen:
        raise RuntimeError("NSE did not list any Nifty expiries")
    chain = session.get(
        CHAIN_URL,
        params={"type": "Indices", "symbol": "NIFTY", "expiry": chosen},
        timeout=_timeout(),
        headers={"Accept": "application/json"},
    )
    chain.raise_for_status()
    parsed = parse_chain(chain.json())
    if not parsed["rows"]:
        raise RuntimeError("NSE returned an empty option chain")
    listed = list(expiries)
    for item in parsed.get("expiries") or []:
        if item not in listed:
            listed.append(item)
    return {
        "ok": True,
        "stale": False,
        "demo": False,
        "error": "",
        "expiry": chosen,
        "expiries": listed,
        "rows": parsed["rows"],
        "underlying": parsed.get("underlying"),
        "timestamp": parsed.get("timestamp") or "",
        "fetched_at": datetime.now(IST).isoformat(timespec="seconds"),
    }


def _remember(snap: dict) -> None:
    from . import data
    prev, _ = data.load_cache(CACHE_NAME)
    blob = prev if isinstance(prev, dict) else {}
    chains = dict(blob.get("chains") or {})
    expiry = snap["expiry"]
    chains[expiry] = {
        "rows": snap["rows"],
        "underlying": snap.get("underlying"),
        "timestamp": snap.get("timestamp") or "",
        "fetched_at": snap.get("fetched_at"),
    }
    data.save_cache(CACHE_NAME, {
        "expiries": list(snap.get("expiries") or blob.get("expiries") or []),
        "chains": chains,
        "latest": expiry,
    })


def _recall(requested: str | None) -> dict | None:
    from . import data
    blob, _ = data.load_cache(CACHE_NAME)
    if not isinstance(blob, dict):
        return None
    chains = blob.get("chains") or {}
    expiries = list(blob.get("expiries") or chains.keys())
    key = requested or blob.get("latest")
    chain = chains.get(key) if key else None
    if not chain:
        if not expiries and not chains:
            return None
        return {"rows": [], "expiries": expiries, "expiry": requested, "underlying": None, "timestamp": ""}
    return {
        "rows": list(chain.get("rows") or []),
        "underlying": chain.get("underlying"),
        "timestamp": chain.get("timestamp") or "",
        "fetched_at": chain.get("fetched_at"),
        "expiry": key,
        "expiries": expiries,
    }


def with_fallback(live: dict | None, requested: str | None = None) -> dict:
    """Keep a good chain, and serve the last saved copy of that expiry when NSE fails."""
    live = dict(live or {})
    if live.get("ok") and live.get("rows"):
        try:
            _remember(live)
        except Exception:
            pass
        live["stale"] = False
        live.setdefault("error", "")
        return live
    saved = _recall(requested or live.get("expiry"))
    if saved and saved.get("rows"):
        saved["stale"] = True
        saved["ok"] = True
        saved["demo"] = False
        saved["error"] = live.get("error") or ""
        if live.get("expiries"):
            merged = list(saved.get("expiries") or [])
            for item in live["expiries"]:
                if item not in merged:
                    merged.append(item)
            saved["expiries"] = merged
        return saved
    return {
        "ok": False,
        "stale": False,
        "demo": False,
        "error": live.get("error") or "NSE did not return the option chain, and there is no saved copy yet.",
        "rows": [],
        "expiries": list(live.get("expiries") or (saved.get("expiries") if saved else []) or []),
        "expiry": requested or live.get("expiry"),
        "underlying": None,
        "timestamp": "",
    }


def sample_snapshot(underlying: float = 25900.0) -> dict:
    """A fixed chain around `underlying`, used when the page is in demo mode."""
    spot = int(round(float(underlying) / 100.0) * 100)
    rows = []
    for strike in range(spot - 1000, spot + 1001, 100):
        dist = strike - spot
        call_oi = 250_000 + max(0, 500_000 - abs(dist - 300) * 1200)
        put_oi = 220_000 + max(0, 500_000 - abs(dist + 300) * 1200)
        if strike == spot + 200:
            call_oi = 2_200_000
        elif strike == spot + 400:
            call_oi = 1_700_000
        elif strike == spot + 600:
            call_oi = 1_300_000
        if strike == spot - 200:
            put_oi = 2_400_000
        elif strike == spot - 400:
            put_oi = 1_900_000
        elif strike == spot - 600:
            put_oi = 1_400_000
        rows.append({
            "strike": float(strike),
            "ce_oi": float(call_oi),
            "pe_oi": float(put_oi),
            "ce_chg": float(180_000 if strike == spot + 200 else (15_000 if dist > 0 else -20_000)),
            "pe_chg": float(210_000 if strike == spot - 200 else (12_000 if dist < 0 else -15_000)),
        })
    expiry = "15-Dec-2026"
    return {
        "ok": True, "stale": False, "demo": True, "error": "",
        "expiry": expiry, "expiries": [expiry, "22-Dec-2026", "29-Dec-2026"],
        "rows": rows, "underlying": float(spot), "timestamp": "", "fetched_at": None,
    }


def format_timestamp(text: str) -> str:
    """NSE writes timestamps as 10-Dec-2026 15:30:00. Show the same clock style as the price chart."""
    raw = (text or "").strip()
    if not raw or "-" not in raw:
        return ""
    try:
        date_part, time_part = raw.split()
        parsed = parse_expiry(date_part)
        hour, minute = time_part.split(":")[:2]
        stamp = datetime(parsed.year, parsed.month, parsed.day, int(hour), int(minute))
    except (ValueError, IndexError):
        return raw
    hour12 = int(stamp.strftime("%I"))
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{stamp.day} {months[stamp.month - 1]} {stamp.year}, {hour12}:{stamp:%M} {stamp:%p} IST"
