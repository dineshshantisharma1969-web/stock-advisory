"""Nifty 50 chart: candles, volume profile and a rule-based read of the tape."""
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from core import kite, nifty_chart as n
from core import nifty_feed as feed
from core import nifty_oi as oi
from core import state

st.set_page_config(page_title="NIFTY Chart", page_icon="📈", layout="wide")


@st.cache_data(ttl=180, show_spinner=False)
def _fetch_nifty_chain(expiry: str) -> dict:
    return oi.fetch_nse(None if not expiry else expiry)


def _option_snapshot(demo_mode: bool, underlying) -> dict:
    """Live NSE chain, the last saved copy, or a sample when demo mode is on. Never raises."""
    import time
    if demo_mode:
        try:
            return oi.sample_snapshot(underlying or 25900)
        except Exception:
            return {"ok": False, "rows": [], "expiries": [], "stale": False, "demo": True,
                    "error": "The sample option chain could not be built."}
    requested = st.session_state.get("nifty_oi_expiry") or ""
    force = st.session_state.pop("_nifty_oi_force", False)
    failed_at = st.session_state.get("_nifty_oi_failed_at")
    same_expiry = st.session_state.get("_nifty_oi_failed_key") == requested
    if not force and failed_at and same_expiry and time.time() - float(failed_at) < 60:
        live = {"ok": False, "error": st.session_state.get("_nifty_oi_failed_msg") or "",
                "rows": [], "expiries": []}
    else:
        try:
            live = _fetch_nifty_chain(requested)
            st.session_state.pop("_nifty_oi_failed_at", None)
        except Exception as exc:
            message = oi.friendly_error(exc)
            st.session_state["_nifty_oi_failed_at"] = time.time()
            st.session_state["_nifty_oi_failed_key"] = requested
            st.session_state["_nifty_oi_failed_msg"] = message
            live = {"ok": False, "error": message, "rows": [], "expiries": []}
    try:
        return oi.with_fallback(live, requested=requested or None)
    except Exception:
        return {"ok": False, "rows": [], "expiries": [], "stale": False,
                "error": "The option chain could not be loaded. The price chart is unchanged."}


demo = state.sidebar()
st.markdown(f'<p style="font-weight:700;font-size:1.05rem;margin:12px 0 10px 0">{n.OPENING_LINE}</p>',
            unsafe_allow_html=True)
state.hero(
    "NIFTY Chart",
    "Nifty 50, with the 20 and 50 DMA, Supertrend, and a volume profile. "
    "The note underneath is calculated from the prices — it is not written by hand.",
)
st.page_link("pages/21_Volume_Profile_Read.py", label="Volume profile read — where value is, and whether to do nothing", icon="📊")
try:
    from core import creamer_live as _live
    from core import nifty_feed as _five_feed
    _five, _ = _five_feed.load_five_minute(demo)
    _call = _live.latest_signal(_live.drop_forming_bar(_five))
except Exception:
    _call = None
if _call:
    st.success(
        f"{_call['type']} on the 5-minute chart. Close {_call['close']:,.2f}. "
        f"{_call['paper']} See Volume profile read."
    )
    st.page_link("pages/21_Volume_Profile_Read.py", label="Open the live Creamer zones", icon="🎯")
st.caption("Chris Creamer is the F&O reading. Cash swing stays on its own paper book. Gianluca is a chart reading and does not block Creamer.")
st.page_link("pages/22_Gianluca_Breakouts.py", label="Gianluca breakouts — actual and peripheral structure", icon="📐")

if not demo and state.is_admin():
    if kite.configured() and not kite.session_info():
        st.warning(
            "For prices that move during market hours, log in to Zerodha once each morning. "
            "The login lasts until 6:00 am. Until then this page uses delayed prices and still updates after the close."
        )
        if kite.login_url():
            st.link_button("Login to Kite", kite.login_url())
    elif not kite.configured():
        st.caption("Zerodha is not set up on this app, so prices are delayed. They still refresh after each trading day.")
    elif kite.session_info():
        st.caption("Zerodha is connected for today. During market hours the chart follows the live Nifty price.")

with st.spinner("Loading Nifty…"):
    bundle, stale = feed.load_for_page(demo)
if not bundle:
    st.error("Nifty prices could not be loaded, and there is no saved copy yet. Open this page again when you are online.")
    st.markdown(n.CLOSING_LINE)
    st.stop()

try:
    spot_hint = float(bundle["daily"]["Close"].iloc[-1])
except Exception:
    spot_hint = None
if demo:
    oi_snap = _option_snapshot(True, spot_hint)
else:
    with st.spinner("Loading option chain…"):
        oi_snap = _option_snapshot(False, spot_hint)

left, right = st.columns([1.3, 1])
tf = left.radio("Timeframe", ["Daily", "15m", "5m", "1m"], horizontal=True, key="nifty_tf")
range_key = "1M"
if tf == "Daily":
    range_key = right.radio("Range", ["1M", "3M", "6M"], horizontal=True, key="nifty_range", index=0)

extra = feed.ensure_interval(bundle, tf, demo=demo) if tf in ("5m", "1m") else None

opts = st.columns(5)
show_fixed = opts[0].toggle("Range profile", True, key="nifty_fixed")
show_sessions = opts[1].toggle("Session profiles", True, key="nifty_sessions")
show_dev = opts[2].toggle("Developing value", True, key="nifty_dev")
show_nodes = opts[3].toggle("HVN / LVN", True, key="nifty_nodes")
show_naked = opts[4].toggle("Naked POC", True, key="nifty_naked")
opts2 = st.columns(5)
show_dma = opts2[0].toggle("20 / 50 DMA", True, key="nifty_dma")
show_st = opts2[1].toggle("Supertrend", True, key="nifty_st")
show_sr = opts2[2].toggle("Swing levels", True, key="nifty_sr")
opts2[3].toggle("OI walls", False, key="nifty_oi_lines",
                help="Draw max pain and the heaviest call and put strikes on the price chart. Off until you turn it on.")
with st.expander("Profile settings"):
    bins = st.slider("Rows", 8, 80, 24, key="nifty_bins")
    va = st.slider("Value area %", 50, 90, 70, key="nifty_va")
    width_pct = st.slider("Profile width (% of the chart)", 20, 60, 38, key="nifty_width",
                          help="How far the busiest price level reaches in from the left. 38% is the usual look.")

# While the market is open the chart fragment redraws on its own. After the close it stays put.
_every = timedelta(seconds=5) if n.market_open(datetime.now(n.IST)) else None


def _clock(ts) -> str:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(n.IST).tz_localize(None)
    hour = int(ts.strftime("%I"))
    return f"{ts.day} {ts:%b %Y}, {hour}:{ts:%M} {ts:%p} IST"


@st.fragment(run_every=_every)
def _panel(bundle=bundle, extra=extra, demo=demo, stale=stale, oi_snap=oi_snap):
    now = datetime.now(n.IST)
    open_now = n.market_open(now)
    if st.session_state.get("_nifty_open") != open_now and st.session_state.get("_nifty_booted"):
        st.session_state["_nifty_open"] = open_now
        st.rerun()
    st.session_state["_nifty_open"] = open_now
    st.session_state["_nifty_booted"] = True

    snap = feed.snapshot()
    kite_live = False
    if open_now and not demo and state.is_admin():
        tokens = bundle.get("tokens") or {}
        if kite.client() is not None:
            feed.ensure_live(tokens)
            if not snap.get("connected"):
                feed.maybe_poll_kite(tokens)
            snap = feed.snapshot()
            kite_live = snap.get("source") == "kite" and snap.get("index") is not None
        else:
            feed.maybe_poll_yahoo()
            snap = feed.snapshot()

    badge = n.status_badge(now, kite_live, demo=demo)
    tone = {"Live": "up", "Delayed": "mid", "Closed": "mid"}[badge]
    updated = snap.get("updated") or now
    if badge == "Closed":
        status = f"Market closed, last close · {_clock(updated)}"
    elif badge == "Live":
        status = f"Live from Zerodha · {_clock(updated)}"
    else:
        status = f"Delayed prices · {_clock(updated)}"
    st.markdown(state.pill(badge, tone) + f"&nbsp;&nbsp;{status}", unsafe_allow_html=True)

    daily = bundle["daily"].copy()
    tick = snap.get("index")
    if tick is not None:
        tick_day = pd.Timestamp(tick["ts"])
        if tick_day.tzinfo is not None:
            tick_day = tick_day.tz_convert(n.IST).tz_localize(None)
        if tick_day.normalize() == pd.Timestamp(now.date()) or open_now:
            daily = n.apply_daily_tick(daily, tick, snap.get("fut_cum") or 0)

    tf_now = st.session_state.get("nifty_tf", "Daily")
    range_now = st.session_state.get("nifty_range", "1M")
    if tf_now == "Daily":
        candles = daily
        last_n = {"1M": 21, "3M": 63, "6M": 126}[range_now]
        session_freq = "W" if range_now in ("3M", "6M") else "D"
        profile_base = bundle.get("intraday")
        if not isinstance(profile_base, pd.DataFrame) or profile_base.empty:
            profile_base = daily
            profile_note = "The profile is built from daily candles (intraday history was not available)."
        else:
            profile_note = "The profile is built from 15-minute bars where those exist, and daily candles before that."
        if snap.get("override") is not None:
            profile_base = n.merge_bars(profile_base, snap["override"])
        elif isinstance(snap.get("bars"), pd.DataFrame) and len(snap["bars"]):
            profile_base = n.merge_bars(profile_base, n.resample_ohlcv(snap["bars"], 15))
    else:
        minutes = {"1m": 1, "5m": 5, "15m": 15}[tf_now]
        base = extra if tf_now in ("1m", "5m") and isinstance(extra, pd.DataFrame) and len(extra) else bundle.get("intraday")
        if not isinstance(base, pd.DataFrame) or base.empty:
            base = daily
        live = None
        if snap.get("override") is not None:
            live = snap["override"] if minutes == 1 else n.resample_ohlcv(snap["override"], minutes)
        elif isinstance(snap.get("bars"), pd.DataFrame) and len(snap["bars"]):
            live = snap["bars"] if minutes == 1 else n.resample_ohlcv(snap["bars"], minutes)
        candles = n.merge_bars(base, live)
        days = {"1m": 2, "5m": 10, "15m": 20}[tf_now]
        last_n = int((candles.index >= candles.index.max() - pd.Timedelta(days=days)).sum()) if len(candles) else None
        session_freq = "D"
        profile_base = candles
        profile_note = f"The profile is built from {tf_now} candles."

    if candles is None or len(candles) == 0:
        st.info("No candles for this timeframe yet.")
        return

    bins_now = int(st.session_state.get("nifty_bins", 24))
    va_now = int(st.session_state.get("nifty_va", 70)) / 100
    width_now = int(st.session_state.get("nifty_width", 38)) / 100
    view = n.enrich(candles)
    shown = view.iloc[-last_n:] if last_n else view
    last = float(shown["Close"].iloc[-1])
    if tick and tick.get("prev_close"):
        prev = float(tick["prev_close"])
    elif len(daily) > 1:
        prev = float(daily["Close"].iloc[-2])
    else:
        prev = last
    pts = last - prev
    pct = pts / prev * 100 if prev else 0
    vix_s = bundle.get("vix")
    vix_last = snap.get("vix")
    if vix_last is None and isinstance(vix_s, pd.Series) and len(vix_s):
        vix_last = float(vix_s.dropna().iloc[-1])

    m = st.columns(3)
    m[0].metric("Nifty 50", f"{last:,.0f}", f"{pts:+,.0f} ({pct:+.2f}%)")
    m[1].metric("20 DMA", n._px(shown["dma20"].iloc[-1]))
    m[2].metric("50 DMA", n._px(shown["dma50"].iloc[-1]))
    m = st.columns(3)
    m[0].metric("Supertrend", "Up" if shown["st_trend"].iloc[-1] > 0 else "Down", n._px(shown["st_level"].iloc[-1]))
    m[1].metric("RSI (14)", f"{shown['rsi'].iloc[-1]:.0f}" if pd.notna(shown["rsi"].iloc[-1]) else "—")
    m[2].metric("India VIX", f"{float(vix_last):.1f}" if vix_last is not None else "—")

    oi_summary = {}
    if isinstance(oi_snap, dict) and oi_snap.get("rows"):
        oi_summary = oi.summarise(oi_snap["rows"], oi_snap.get("underlying"))
    oi_levels = None
    if st.session_state.get("nifty_oi_lines") and oi_summary.get("max_pain") is not None:
        oi_levels = {
            "max_pain": oi_summary["max_pain"],
            "calls": [row["strike"] for row in oi_summary.get("call_walls") or []],
            "puts": [row["strike"] for row in oi_summary.get("put_walls") or []],
        }
    fig = n.build_figure(
        candles, profile_bars=profile_base, last_n=last_n, bins=bins_now, value_area=va_now,
        width_frac=width_now, session_freq=session_freq,
        show_dma=st.session_state.get("nifty_dma", True),
        show_supertrend=st.session_state.get("nifty_st", True),
        show_sr=st.session_state.get("nifty_sr", True),
        show_fixed=st.session_state.get("nifty_fixed", True),
        show_sessions=st.session_state.get("nifty_sessions", True),
        show_developing=st.session_state.get("nifty_dev", True),
        show_nodes=st.session_state.get("nifty_nodes", True),
        show_naked=st.session_state.get("nifty_naked", True),
        oi_levels=oi_levels,
    )
    st.plotly_chart(fig, width="stretch")

    as_of_ts = pd.Timestamp(shown.index[-1])
    if as_of_ts.hour == 0 and as_of_ts.minute == 0:
        as_of = f"Data as of {as_of_ts.day} {as_of_ts:%b %Y}"
    else:
        as_of = f"Data as of {_clock(as_of_ts)}"
    source = bundle.get("price_source") or ""
    volume = bundle.get("volume_source") or "volume not available"
    bits = [as_of, f"Prices: {source}", f"Volume: {volume}", profile_note]
    if stale or bundle.get("stale"):
        bits.append("Showing the last saved copy because the latest download did not succeed.")
    if demo:
        bits.append("Demo data, not the live market.")
    st.caption(" · ".join(bits))

    # The written note always uses the daily candles, so the one-month read stays stable on an intraday chart.
    prof_window = profile_base if isinstance(profile_base, pd.DataFrame) else shown
    shown_dt = n._dt_index(shown.index)
    if shown_dt is not None and isinstance(prof_window, pd.DataFrame) and len(prof_window):
        clipped = prof_window.copy()
        clipped.index = n._naive_ist(clipped.index)
        end = shown_dt.max() + pd.Timedelta(days=1)
        clipped = clipped[(clipped.index >= shown_dt.min()) & (clipped.index < end)]
        if len(clipped):
            prof_window = clipped
    prof = n.volume_profile(prof_window, bins=bins_now, value_area=va_now)
    naked = n.naked_pocs(prof_window, bins=bins_now, value_area=va_now, freq=session_freq)
    vix_for_note = float(vix_last) if vix_last is not None else None
    note = n.build_analysis(daily, prof, naked=naked, vix_last=vix_for_note, volume_source=volume)
    if oi_summary and isinstance(oi_snap, dict) and not oi_snap.get("demo"):
        sentence = oi.note_sentence(
            oi_summary, expiry=str(oi_snap.get("expiry") or ""),
            underlying=oi_snap.get("underlying"), stale=bool(oi_snap.get("stale")),
        )
        if sentence:
            note["text"] = note["text"] + "\n\n" + sentence
    st.subheader("What the chart is saying")
    if tf_now != "Daily":
        st.caption("This note is calculated from daily candles. The chart above is the intraday view.")
    st.markdown(note["text"])


_panel()


def _expiry_label(text: str) -> str:
    try:
        parsed = oi.parse_expiry(text)
    except ValueError:
        return str(text)
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{parsed.day} {months[parsed.month - 1]} {parsed.year}"


def _wall_frame(rows, oi_key, change_key) -> pd.DataFrame:
    return pd.DataFrame([{
        "Strike": f"{float(row['strike']):,.0f}",
        "Open interest": f"{float(row.get(oi_key) or 0):,.0f}",
        "Change today": f"{float(row.get(change_key) or 0):+,.0f}",
    } for row in rows])


def _render_option_chain(snap, demo_mode: bool) -> None:
    """Option chain under the price chart. A failure here leaves the chart above intact."""
    st.subheader("Option chain")
    snap = snap if isinstance(snap, dict) else {}
    try:
        _option_chain_body(snap, demo_mode)
    except Exception as exc:
        st.warning(oi.friendly_error(exc))


def _option_chain_body(snap, demo_mode: bool) -> None:
    if demo_mode or snap.get("demo"):
        st.caption("Sample chain for this layout. Not the live market.")
    elif snap.get("stale"):
        st.info("Showing the last saved option chain because NSE did not answer just now. "
                "The price chart above is unchanged.")
    elif not snap.get("rows"):
        st.warning(snap.get("error") or "NSE did not return the option chain, and there is no saved copy yet. "
                   "The price chart above is unchanged.")

    expiries = list(snap.get("expiries") or [])
    current = snap.get("expiry")
    picked = st.session_state.get("nifty_oi_expiry")
    if picked and picked not in expiries:
        expiries.insert(0, picked)
    elif current and current not in expiries:
        expiries.insert(0, current)
    head = st.columns([1.2, 1, 1])
    if expiries:
        if "nifty_oi_expiry" not in st.session_state:
            st.session_state["nifty_oi_expiry"] = current or expiries[0]
        head[0].selectbox("Expiry", expiries, key="nifty_oi_expiry",
                          format_func=_expiry_label)
    span = head[1].slider("Strikes around the market (± points)", 250, 2500, 1000, step=250,
                          key="nifty_oi_span")
    if not demo_mode and head[2].button("Reload chain", key="nifty_oi_reload"):
        _fetch_nifty_chain.clear()
        st.session_state["_nifty_oi_force"] = True
        st.session_state.pop("_nifty_oi_failed_at", None)
        st.rerun()
    if not snap.get("rows"):
        return

    summary = oi.summarise(snap.get("rows") or [], snap.get("underlying"))
    pain = summary.get("max_pain")
    ratio = summary.get("pcr")
    underlying = snap.get("underlying")
    tiles = st.columns(3)
    tiles[0].metric(
        "Max pain",
        f"{pain:,.0f}" if pain is not None else "—",
        oi.distance_label(underlying, pain) if pain is not None else None,
        delta_color="off",
    )
    tiles[1].metric("PCR (puts ÷ calls)", f"{ratio:.2f}" if ratio is not None else "—")
    tiles[2].metric("Underlying", f"{float(underlying):,.0f}" if underlying is not None else "—")
    st.caption(summary.get("tilt") or "")

    fig = oi.oi_figure(snap.get("rows") or [], underlying, pain, span=span)
    st.plotly_chart(fig, width="stretch")
    outside = (pain is not None and underlying is not None and abs(float(underlying) - float(pain)) > float(span))
    window_note = " Max pain is outside this window." if outside else ""
    st.caption("Calls are the bars above zero and puts are the bars below. "
               "The lines are today's change in open interest, on the right-hand scale. "
               "Spot and max pain are marked when they fall inside the window." + window_note)

    left, right = st.columns(2)
    left.markdown("**Resistance — three heaviest call strikes**")
    call_walls = summary.get("call_walls") or []
    if call_walls:
        left.dataframe(_wall_frame(call_walls, "ce_oi", "ce_chg"), hide_index=True, width="stretch")
    else:
        left.caption("No call open interest in this chain.")
    right.markdown("**Support — three heaviest put strikes**")
    put_walls = summary.get("put_walls") or []
    if put_walls:
        right.dataframe(_wall_frame(put_walls, "pe_oi", "pe_chg"), hide_index=True, width="stretch")
    else:
        right.caption("No put open interest in this chain.")

    fresh_call = summary.get("fresh_call")
    fresh_put = summary.get("fresh_put")
    call_text = ("No fresh call writing today." if not fresh_call else
                 f"Biggest fresh call writing: {float(fresh_call['strike']):,.0f} "
                 f"(open interest {float(fresh_call.get('ce_chg') or 0):+,.0f} today).")
    put_text = ("No fresh put writing today." if not fresh_put else
                f"Biggest fresh put writing: {float(fresh_put['strike']):,.0f} "
                f"(open interest {float(fresh_put.get('pe_chg') or 0):+,.0f} today).")
    st.markdown(call_text + " " + put_text)

    when = oi.format_timestamp(str(snap.get("timestamp") or ""))
    saved_at = snap.get("fetched_at")
    if not when and saved_at:
        when = str(saved_at)
    clock = f"Data as of {when}. " if when else ""
    st.caption(clock + "Option-chain data is delayed. " + n.OPENING_LINE + " " + n.CLOSING_LINE)


_render_option_chain(oi_snap, demo)
st.markdown(n.CLOSING_LINE)
