"""Nifty prices for the chart page.

Zerodha Kite is used when today's access token is present (the same morning login as
the rest of the desk). Yahoo Finance is the fallback. Index candles do not carry
volume, so the profile uses Nifty futures volume, or NIFTYBEES if futures are missing.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from . import nifty_chart as n

log = logging.getLogger("nifty")

_LOCK = threading.Lock()
_HUB = {
    "index": None, "vix": None, "fut_cum": None, "prev_cum": None, "pending_vol": 0.0,
    "source": None, "ws": False, "updated": None, "error": None, "override": None,
    "book": n.CandleBook(), "thread": None, "stop": False, "tokens": {},
    "polls": {},
}


def _kite():
    try:
        from . import kite
        return kite.client()
    except Exception:
        return None


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        levels = [set(map(str, out.columns.get_level_values(i))) for i in range(out.columns.nlevels)]
        if "Close" in levels[0] or "close" in {x.lower() for x in levels[0]}:
            out.columns = out.columns.get_level_values(0)
        else:
            out.columns = out.columns.get_level_values(-1)
    out = out.rename(columns={c: str(c).title() for c in out.columns})
    if "Volume" not in out.columns:
        out["Volume"] = 0.0
    keep = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in out.columns]
    out = out[keep].apply(pd.to_numeric, errors="coerce").dropna(subset=["Close"])
    out.index = n._naive_ist(out.index)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _yf(symbol: str, period: str, interval: str) -> pd.DataFrame:
    import yfinance as yf
    raw = yf.download(symbol, period=period, interval=interval, auto_adjust=False,
                      progress=False, threads=False)
    return _normalize(raw)


def _session_bars(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    mins = df.index.hour * 60 + df.index.minute
    if (mins == 0).all():
        return df
    return df[(mins >= 9 * 60 + 15) & (mins <= 15 * 60 + 30)]


def _stamp(daily: pd.DataFrame, now: datetime) -> str:
    days = [pd.Timestamp(x).date() for x in daily.index]
    want = n.expected_session(now)
    done = [d for d in days if d <= want]
    return (done[-1] if done else days[-1]).isoformat()


def _bundle(daily, intraday, vix, volume_source, price_source, now, tokens=None, note="") -> dict:
    daily = _normalize(daily)
    intraday = _session_bars(_normalize(intraday)) if intraday is not None else pd.DataFrame()
    if isinstance(vix, pd.DataFrame):
        vix = vix["Close"] if "Close" in vix.columns else vix.iloc[:, 0]
    if vix is not None and len(vix):
        vix = pd.Series(pd.to_numeric(vix, errors="coerce").to_numpy(), index=n._naive_ist(vix.index)).dropna()
    return {
        "daily": daily, "intraday": intraday, "vix": vix if vix is not None else pd.Series(dtype=float),
        "volume_source": volume_source, "price_source": price_source,
        "as_of": _stamp(daily, now), "fetched_at": datetime.now(n.IST).isoformat(),
        "tokens": tokens or {"nifty": n.NIFTY_TOKEN, "vix": n.VIX_TOKEN, "fut": None, "fut_symbol": None},
        "note": note, "stale": False,
    }


def _attach_volume(index_bars: pd.DataFrame, proxy: pd.DataFrame | None, label: str):
    if proxy is None or proxy.empty or "Volume" not in proxy.columns:
        return index_bars, ""
    if not n.volume_unreliable(index_bars["Volume"] if "Volume" in index_bars else pd.Series(dtype=float)):
        return index_bars, "Nifty 50 index"
    mapped = n.map_proxy_volume(index_bars, proxy)
    if float(mapped["Volume"].sum()) <= 0:
        return index_bars, ""
    return mapped, label


def fetch_yahoo(now: datetime | None = None) -> dict:
    now = now or datetime.now(n.IST)
    daily = _yf("^NSEI", "2y", "1d")
    intra = _yf("^NSEI", "60d", "15m")
    bees = _yf("NIFTYBEES.NS", "60d", "15m")
    vix = _yf("^INDIAVIX", "2y", "1d")
    if daily.empty:
        raise RuntimeError("Yahoo did not return Nifty prices")
    intra, label = _attach_volume(intra if not intra.empty else daily, bees,
                                  "NIFTYBEES (Yahoo), mapped to the index price")
    if not label:
        label = "daily candles only — intraday volume was not available"
    vix_s = vix["Close"] if not vix.empty else pd.Series(dtype=float)
    return _bundle(daily, intra if not intra.empty else None, vix_s, label, "Yahoo Finance", now,
                   note="Delayed. Yahoo is used because Zerodha is not logged in.")


def _kite_bars(kc, token: int, start: date, end: date, interval: str) -> pd.DataFrame:
    from . import kite
    frames = []
    for a, b in n.date_chunks(start, end, n.KITE_MAX_DAYS.get(interval, 60)):
        df = kc.candles(token, a, b, interval)
        if len(df):
            frames.append(df)
        time.sleep(kite.HIST_PAUSE)
    if not frames:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    out = pd.concat(frames)
    return out[~out.index.duplicated(keep="last")].sort_index()


def _tokens(kc, today: date) -> dict:
    nse = kc.instruments("NSE")
    def _tok(frame, symbol):
        hit = frame[frame["tradingsymbol"].astype(str).str.upper() == symbol.upper()]
        return int(hit.iloc[0]["instrument_token"]) if len(hit) else None
    nifty = _tok(nse, "NIFTY 50") or n.NIFTY_TOKEN
    vix = _tok(nse, "INDIA VIX") or n.VIX_TOKEN
    bees = nse[(nse["tradingsymbol"].astype(str) == "NIFTYBEES") & (nse["instrument_type"].astype(str) == "EQ")]
    bees_token = int(bees.iloc[0]["instrument_token"]) if len(bees) else None
    fut = None
    try:
        fut = n.nearest_nifty_future(kc.instruments("NFO"), today)
    except Exception as exc:
        log.warning("Nifty futures list unavailable: %s", exc)
    return {"nifty": nifty, "vix": vix, "fut": None if not fut else fut["token"],
            "fut_symbol": None if not fut else fut["symbol"], "bees": bees_token}


def fetch_kite(kc, now: datetime | None = None) -> dict:
    now = now or datetime.now(n.IST)
    today = now.date()
    tokens = _tokens(kc, today)
    end = today
    daily = _kite_bars(kc, tokens["nifty"], end - timedelta(days=420), end, "day")
    intra = _kite_bars(kc, tokens["nifty"], end - timedelta(days=190), end, "15minute")
    vix = _kite_bars(kc, tokens["vix"], end - timedelta(days=420), end, "day")
    label = ""
    proxy = pd.DataFrame()
    if tokens["fut"]:
        proxy = _kite_bars(kc, tokens["fut"], end - timedelta(days=190), end, "15minute")
        label = f"Nifty futures ({tokens['fut_symbol']}), mapped to the index price"
    if (proxy.empty or n.volume_unreliable(proxy.get("Volume", pd.Series(dtype=float)))) and tokens.get("bees"):
        proxy = _kite_bars(kc, tokens["bees"], end - timedelta(days=190), end, "15minute")
        label = "NIFTYBEES, mapped to the index price"
    if daily.empty:
        raise RuntimeError("Kite did not return Nifty candles")
    base = intra if not intra.empty else daily
    base, used = _attach_volume(base, proxy, label)
    if not used:
        used = "daily candles only — futures and NIFTYBEES volume were not available"
    return _bundle(daily, base, vix["Close"] if len(vix) else pd.Series(dtype=float), used, "Zerodha Kite", now, tokens)


def fetch_bundle(now: datetime | None = None) -> dict:
    """Kite when the morning login is still valid, otherwise Yahoo."""
    now = now or datetime.now(n.IST)
    kc = _kite()
    if kc is not None:
        try:
            return fetch_kite(kc, now)
        except Exception as exc:
            log.warning("Kite Nifty history failed (%s); trying Yahoo", exc)
            bundle = fetch_yahoo(now)
            bundle["note"] = f"Zerodha did not answer ({exc}). Showing delayed Yahoo prices."
            bundle["price_source"] = "Yahoo Finance"
            return bundle
    return fetch_yahoo(now)


def _valid(bundle) -> bool:
    return isinstance(bundle, dict) and isinstance(bundle.get("daily"), pd.DataFrame) and len(bundle["daily"]) > 0


def load_for_page(demo: bool = False, now: datetime | None = None):
    """Saved copy if it is already up to date, otherwise one download. Failures keep the last good copy."""
    now = now or datetime.now(n.IST)
    if demo:
        bundle = demo_bundle(now)
        return bundle, False
    from . import data
    cached, _saved = data.load_cache(n.CACHE_NAME)
    fresh = False
    if _valid(cached):
        try:
            fresh = n.cache_is_fresh(date.fromisoformat(str(cached["as_of"])[:10]), now)
        except ValueError:
            fresh = False
        if fresh:
            return cached, bool(cached.get("stale"))
    try:
        bundle = fetch_bundle(now)
        if _valid(bundle):
            data.save_cache(n.CACHE_NAME, bundle)
            return bundle, False
    except Exception as exc:
        log.warning("Nifty download failed: %s", exc)
    if _valid(cached):
        cached = dict(cached)
        cached["stale"] = True
        return cached, True
    return None, True


def demo_bundle(now: datetime | None = None) -> dict:
    now = now or datetime.now(n.IST)
    idx = pd.bdate_range(end=pd.Timestamp(now.date()), periods=180)
    rng = np.random.default_rng(21)
    close = 24000 * np.exp(np.cumsum(rng.normal(0.0003, 0.008, len(idx))))
    daily = pd.DataFrame({
        "Open": np.r_[close[0], close[:-1]], "Close": close,
        "High": np.maximum(close, np.r_[close[0], close[:-1]]) + 40,
        "Low": np.minimum(close, np.r_[close[0], close[:-1]]) - 40,
        "Volume": rng.integers(80_000, 200_000, len(idx)),
    }, index=idx)
    intra_idx = pd.date_range(end=pd.Timestamp(now.date()) + pd.Timedelta(hours=15, minutes=15),
                              periods=25 * 10, freq="15min")
    mins = intra_idx.hour * 60 + intra_idx.minute
    intra_idx = intra_idx[(mins >= 9 * 60 + 15) & (mins <= 15 * 60 + 30)]
    step = rng.normal(0, 8, len(intra_idx))
    ic = float(close[-1]) + np.cumsum(step)
    intra = pd.DataFrame({
        "Open": ic, "High": ic + 12, "Low": ic - 12, "Close": ic,
        "Volume": rng.integers(1000, 8000, len(intra_idx)),
    }, index=intra_idx)
    vix = pd.Series(13 + np.cumsum(rng.normal(0, 0.05, len(idx))), index=idx)
    return _bundle(daily, intra, vix, "Demo volume (not real)", "Demo", now, note="Demo data, not the live market.")


def ensure_interval(bundle: dict, timeframe: str, demo: bool = False) -> pd.DataFrame | None:
    """5-minute or 1-minute history, cached on its own so the daily page stays quick."""
    if timeframe not in ("5m", "1m") or demo:
        return None
    from . import data
    name = f"{n.CACHE_NAME}_{timeframe}"
    cached, _ = data.load_cache(name)
    now = datetime.now(n.IST)
    if isinstance(cached, pd.DataFrame) and len(cached) and n.cache_is_fresh(pd.Timestamp(cached.index[-1]).date(), now):
        if not n.market_open(now):
            return cached
    kc = _kite()
    interval = "minute" if timeframe == "1m" else "5minute"
    days = 5 if timeframe == "1m" else 30
    try:
        if kc is not None and bundle.get("price_source") == "Zerodha Kite":
            token = (bundle.get("tokens") or {}).get("nifty") or n.NIFTY_TOKEN
            df = _kite_bars(kc, int(token), now.date() - timedelta(days=days), now.date(), interval)
        else:
            df = _yf("^NSEI", "5d" if timeframe == "1m" else "60d", "1m" if timeframe == "1m" else "5m")
        if len(df):
            data.save_cache(name, df)
            return df
    except Exception as exc:
        log.warning("%s history failed: %s", timeframe, exc)
    return cached if isinstance(cached, pd.DataFrame) else None


_FIVE_CACHE: dict = {"at": None, "frame": None, "label": ""}


def demo_five_minute(now: datetime | None = None) -> pd.DataFrame:
    """Synthetic 5-minute bars so the live Creamer zones can be opened without the market."""
    now = now or datetime.now(n.IST)
    day = pd.Timestamp(now.date())
    if day.weekday() >= 5:
        day -= pd.offsets.BDay(1)
    try:
        anchor = float(demo_bundle(now)["daily"]["Close"].iloc[-1])
    except Exception:
        anchor = 25000.0
    frames = []
    sessions = list(pd.bdate_range(end=day, periods=7))
    for n_day, session in enumerate(sessions):
        idx = pd.date_range(pd.Timestamp(session) + pd.Timedelta(hours=9, minutes=15), periods=75, freq="5min")
        mid = anchor - 36.0 + n_day * 6
        wave = np.sin(np.arange(75) / 3.0) * 7.0
        open_ = mid + wave
        close = mid + np.roll(wave, -1) + 1.5
        high = np.maximum(open_, close) + 6.0
        low = np.minimum(open_, close) - 6.0
        volume = 900.0 + (np.arange(75) % 8) * 180.0
        older = n_day < len(sessions) - 1
        swing_high = mid + (260.0 if older else 170.0)
        swing_low = mid - (240.0 if older else 165.0)
        high[18:21] = swing_high
        low[18:21] = swing_high - 16.0
        open_[18:21] = swing_high - 10.0
        close[18:21] = swing_high - 6.0
        volume[18:21] = 4200.0
        low[42:45] = swing_low
        high[42:45] = swing_low + 16.0
        open_[42:45] = swing_low + 10.0
        close[42:45] = swing_low + 6.0
        volume[42:45] = 3800.0
        frames.append(pd.DataFrame(
            {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume},
            index=idx,
        ))
    bars = pd.concat(frames)
    last = bars.index[-2:]
    mid = anchor
    bars.loc[last[0], ["Open", "High", "Low", "Close"]] = [mid - 8.0, mid + 4.0, mid - 22.0, mid]
    bars.loc[last[1], ["Open", "High", "Low", "Close"]] = [mid, mid + 12.0, mid - 4.0, mid + 8.0]
    return bars


def load_five_minute(demo: bool = False) -> tuple[pd.DataFrame, str]:
    """5-minute Nifty. Price from Yahoo ^NSEI, volume from NIFTYBEES, cached for a minute."""
    if demo:
        return demo_five_minute(), "Demo 5-minute bars (not the live market)"
    now = datetime.now(n.IST)
    cached = _FIVE_CACHE["frame"]
    if isinstance(cached, pd.DataFrame) and _FIVE_CACHE["at"] is not None:
        if (now - _FIVE_CACHE["at"]).total_seconds() < 60:
            return cached.copy(), _FIVE_CACHE["label"]
    try:
        price = _session_bars(_yf("^NSEI", "60d", "5m"))
        bees = _session_bars(_yf("NIFTYBEES.NS", "60d", "5m"))
        bars, label = _attach_volume(price, bees, "NIFTYBEES (Yahoo), mapped to the 5-minute index")
        if bars.empty:
            raise RuntimeError("Yahoo returned no 5-minute Nifty bars")
        label = label or "Yahoo ^NSEI 5-minute"
        _FIVE_CACHE.update(at=now, frame=bars, label=label)
        return bars.copy(), label
    except Exception as exc:
        log.warning("5-minute Nifty failed: %s", exc)
        if isinstance(cached, pd.DataFrame):
            return cached.copy(), f"{_FIVE_CACHE['label']} (last saved)"
        return pd.DataFrame(), ""


def stitch_five_minute(bars: pd.DataFrame, tick: dict | None, volume: float = 0) -> pd.DataFrame:
    """Fold the latest index price into the current 5-minute candle. The day's high is not used."""
    if bars is None or bars.empty or not tick or tick.get("ltp") is None:
        return bars
    ts = pd.Timestamp(tick.get("ts") or datetime.now(n.IST))
    bucket = n.floor_session(ts, 5)
    out = bars.copy()
    ltp = float(tick["ltp"])
    if bucket in out.index:
        out.loc[bucket, "High"] = max(float(out.loc[bucket, "High"]), ltp)
        out.loc[bucket, "Low"] = min(float(out.loc[bucket, "Low"]), ltp)
        out.loc[bucket, "Close"] = ltp
        if volume:
            out.loc[bucket, "Volume"] = float(volume)
    else:
        prev = float(out["Close"].iloc[-1])
        out.loc[bucket] = {
            "Open": prev, "High": max(prev, ltp), "Low": min(prev, ltp),
            "Close": ltp, "Volume": float(volume or 0),
        }
    return out.sort_index()


# ---------------------------------------------------------------- live
def snapshot() -> dict:
    with _LOCK:
        updated = _HUB["updated"]
        fresh = bool(updated) and (datetime.now(n.IST) - updated).total_seconds() < 30
        bars = _HUB["book"].frame(1).copy()
        override = None if _HUB["override"] is None else _HUB["override"].copy()
        return {
            "index": None if _HUB["index"] is None else dict(_HUB["index"]),
            "vix": _HUB["vix"], "fut_cum": _HUB["fut_cum"], "source": _HUB["source"] if fresh else None,
            "connected": bool(_HUB["ws"] and fresh and _HUB["source"] == "kite"),
            "quote_live": bool(fresh and _HUB["source"] == "kite"),
            "updated": updated, "error": _HUB["error"], "bars": bars, "override": override,
        }


def _touch(source: str):
    _HUB["source"] = source
    _HUB["updated"] = datetime.now(n.IST)


def _apply_tick(tick: dict, tokens: dict):
    token = int(tick.get("instrument_token") or 0)
    ts = tick.get("exchange_timestamp") or datetime.now(n.IST)
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(n.IST).tz_localize(None)
    ohlc = tick.get("ohlc") or {}
    with _LOCK:
        if token == int(tokens.get("nifty") or n.NIFTY_TOKEN):
            _HUB["index"] = {
                "ltp": float(tick["last_price"]),
                "open": float(ohlc.get("open") or tick["last_price"]),
                "high": float(ohlc.get("high") or tick["last_price"]),
                "low": float(ohlc.get("low") or tick["last_price"]),
                "prev_close": float(ohlc.get("close") or tick["last_price"]),
                "ts": ts,
            }
            _HUB["book"].update(ts, tick["last_price"], _HUB["pending_vol"])
            _HUB["pending_vol"] = 0.0
            _touch("kite")
        elif token == int(tokens.get("vix") or 0):
            _HUB["vix"] = float(tick["last_price"])
            _touch("kite")
        elif tokens.get("fut") and token == int(tokens["fut"]):
            new = float(tick.get("volume") or 0)
            prev = _HUB["prev_cum"]
            if prev is None:
                delta = 0.0
            else:
                delta = new - float(prev) if new >= float(prev) else new
            _HUB["prev_cum"] = new
            _HUB["fut_cum"] = new
            if delta and _HUB["index"]:
                _HUB["book"].add_volume(ts, delta)
            elif delta:
                _HUB["pending_vol"] += delta
            _touch("kite")


def ensure_live(tokens: dict | None) -> bool:
    """One shared Kite websocket for the whole app process. Safe to call on every refresh."""
    tokens = tokens or {}
    kc_ok = _kite() is not None
    if not kc_ok:
        return False
    with _LOCK:
        if _HUB["thread"] is not None and _HUB["thread"].is_alive():
            _HUB["tokens"] = tokens
            return True
        _HUB["tokens"] = tokens
        _HUB["stop"] = False

        def _run():
            try:
                import websocket
            except Exception as exc:
                with _LOCK:
                    _HUB["error"] = f"websocket client missing ({exc})"
                return
            from . import kite
            while not _HUB["stop"]:
                info = kite.session_info()
                api_key, _secret = kite.settings()
                if not (info and api_key):
                    with _LOCK:
                        _HUB["ws"] = False
                        _HUB["error"] = "Zerodha login has expired"
                    time.sleep(5)
                    continue
                ids = [int(tokens.get("nifty") or n.NIFTY_TOKEN), int(tokens.get("vix") or n.VIX_TOKEN)]
                if tokens.get("fut"):
                    ids.append(int(tokens["fut"]))
                url = f"wss://ws.kite.trade?api_key={api_key}&access_token={info['access_token']}"

                def on_open(ws):
                    ws.send(json.dumps({"a": "subscribe", "v": ids}))
                    ws.send(json.dumps({"a": "mode", "v": ["full", ids]}))
                    with _LOCK:
                        _HUB["ws"] = True
                        _HUB["error"] = None

                def on_message(ws, message):
                    if isinstance(message, (bytes, bytearray)):
                        for tick in n.parse_ws_payload(message):
                            _apply_tick(tick, tokens)

                def on_error(ws, error):
                    with _LOCK:
                        _HUB["ws"] = False
                        _HUB["error"] = str(error)[:180]

                def on_close(ws, *args):
                    with _LOCK:
                        _HUB["ws"] = False

                try:
                    websocket.WebSocketApp(url, on_open=on_open, on_message=on_message,
                                           on_error=on_error, on_close=on_close).run_forever(
                        ping_interval=20, ping_timeout=10)
                except Exception as exc:
                    with _LOCK:
                        _HUB["ws"] = False
                        _HUB["error"] = str(exc)[:180]
                time.sleep(3)

        thread = threading.Thread(target=_run, name="nifty-kite-ticker", daemon=True)
        _HUB["thread"] = thread
        thread.start()
        return True


def _throttled(key: str, seconds: float) -> bool:
    last = _HUB["polls"].get(key)
    if last and (time.monotonic() - last) < seconds:
        return False
    _HUB["polls"][key] = time.monotonic()
    return True


def maybe_poll_kite(tokens: dict | None) -> bool:
    """REST quote when the socket has not delivered a tick yet. Still Zerodha, so the badge stays Live."""
    if not _throttled("kite", 10):
        return False
    kc = _kite()
    if kc is None:
        return False
    tokens = tokens or {}
    keys = ["NSE:NIFTY 50", "NSE:INDIA VIX"]
    if tokens.get("fut_symbol"):
        keys.append(f"NFO:{tokens['fut_symbol']}")
    try:
        data = kc.quote(keys)
    except Exception as exc:
        with _LOCK:
            _HUB["error"] = str(exc)[:180]
        return False
    row = data.get("NSE:NIFTY 50") or data.get("NSE:NIFTY50") or {}
    if not row:
        return False
    ohlc = row.get("ohlc") or {}
    ts = datetime.now(n.IST).replace(tzinfo=None)
    with _LOCK:
        _HUB["index"] = {
            "ltp": float(row.get("last_price")),
            "open": float(ohlc.get("open") or row.get("last_price")),
            "high": float(ohlc.get("high") or row.get("last_price")),
            "low": float(ohlc.get("low") or row.get("last_price")),
            "prev_close": float(ohlc.get("close") or row.get("last_price")),
            "ts": pd.Timestamp(ts),
        }
        _HUB["book"].update(ts, row.get("last_price"), 0)
        vix = data.get("NSE:INDIA VIX") or {}
        if vix.get("last_price"):
            _HUB["vix"] = float(vix["last_price"])
        fut = data.get(f"NFO:{tokens.get('fut_symbol')}") if tokens.get("fut_symbol") else None
        if fut and fut.get("volume") is not None:
            _vol, prev = n.fold_futures_volume(0, _HUB["prev_cum"], fut.get("volume"), replace_daily=True)
            _HUB["prev_cum"] = prev
            _HUB["fut_cum"] = float(fut.get("volume") or 0)
        _touch("kite")
    return True


def maybe_poll_yahoo() -> bool:
    """1-minute Yahoo bars, at most every 20 seconds. Labelled delayed by the page."""
    if not _throttled("yahoo", 20):
        return False
    try:
        bars = _session_bars(_yf("^NSEI", "1d", "1m"))
        bees = _session_bars(_yf("NIFTYBEES.NS", "1d", "1m"))
        vix = _yf("^INDIAVIX", "5d", "1d")
    except Exception as exc:
        with _LOCK:
            _HUB["error"] = str(exc)[:180]
        return False
    if bars.empty:
        return False
    if not bees.empty:
        bars, _label = _attach_volume(bars, bees, "NIFTYBEES")
    last = bars.iloc[-1]
    prev = float(bars["Close"].iloc[0])
    # Yahoo's first 1-minute bar of the day is not the previous close; use the daily series when we can.
    ts = pd.Timestamp(bars.index[-1])
    with _LOCK:
        _HUB["override"] = bars
        _HUB["index"] = {
            "ltp": float(last["Close"]), "open": float(bars["Open"].iloc[0]),
            "high": float(bars["High"].max()), "low": float(bars["Low"].min()),
            "prev_close": prev, "ts": ts,
        }
        if len(vix):
            _HUB["vix"] = float(vix["Close"].iloc[-1])
        _touch("yahoo")
    return True
