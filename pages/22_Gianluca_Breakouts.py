"""Gianluca breakouts: 15-minute Nifty, actual and peripheral structure.

The picture follows the live price during the cash session and stays on the
latest session after the close. It does not draw a trade.
"""
from datetime import datetime

import pandas as pd
import streamlit as st

from core import gianluca as g
from core import kite, nifty_chart as n
from core import nifty_feed as feed
from core import state

st.set_page_config(page_title="Gianluca Breakouts", page_icon="📐", layout="wide")


def _bar_clock(ts) -> str:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(n.IST).tz_localize(None)
    return f"{ts.day} {ts:%b %H:%M}"


def _clock(ts) -> str:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert(n.IST).tz_localize(None)
    hour = int(ts.strftime("%I"))
    return f"{ts.day} {ts:%b %Y}, {hour}:{ts:%M} {ts:%p} IST"


def _direction(event) -> str:
    if not event:
        return "—"
    return str(event["direction"])


def _fifteen(bundle, demo: bool):
    """Saved 15-minute bars, with the current candle folded in while the market is open."""
    base = bundle.get("intraday")
    if not isinstance(base, pd.DataFrame) or base.empty:
        return None, feed.snapshot()
    snap = feed.snapshot()
    open_now = n.market_open(datetime.now(n.IST))
    if open_now and not demo and state.is_admin():
        tokens = bundle.get("tokens") or {}
        if kite.client() is not None:
            feed.ensure_live(tokens)
            if not snap.get("connected"):
                feed.maybe_poll_kite(tokens)
        else:
            feed.maybe_poll_yahoo()
        snap = feed.snapshot()
    live = None
    if snap.get("override") is not None:
        live = n.resample_ohlcv(snap["override"], 15)
    elif isinstance(snap.get("bars"), pd.DataFrame) and len(snap["bars"]):
        live = n.resample_ohlcv(snap["bars"], 15)
    candles = n.merge_bars(base, live) if live is not None else base
    return candles, snap


def _chris_zones(demo: bool):
    """Previous session's premium and discount, the same zones the 5-minute chart freezes."""
    from core import creamer_five as cfive

    try:
        five, _label = feed.load_five_minute(demo)
    except Exception:
        return None
    if not isinstance(five, pd.DataFrame) or five.empty:
        return None
    try:
        return cfive.zones_as_of_previous_close(five)
    except Exception:
        return None


demo = state.sidebar()
st.markdown(
    f'<p style="font-weight:700;font-size:1.05rem;margin:12px 0 10px 0">{n.OPENING_LINE}</p>',
    unsafe_allow_html=True,
)
state.hero(
    "Gianluca Breakouts",
    "Nifty 50, 15-minute candles, the last five sessions. "
    "The latest candle that closes past a swing is the actual breakout. "
    "The one before it is the peripheral breakout.",
)
st.page_link("pages/0_NIFTY_Chart.py", label="NIFTY Chart", icon="📈")

if not demo and state.is_admin():
    if kite.configured() and not kite.session_info():
        st.caption("Zerodha is not connected this morning, so these candles are delayed. They still refresh after the close.")
    elif kite.session_info():
        st.caption("Zerodha is connected for today. During market hours this chart follows the live Nifty price.")

with st.spinner("Loading Nifty…"):
    bundle, stale = feed.load_for_page(demo)
if not bundle:
    st.error("Nifty prices could not be loaded, and there is no saved copy yet. Open this page again when you are online.")
    st.markdown(g.FOOTER)
    st.stop()

# While the market is open the chart redraws once a minute. After 15:30 IST it stays on the last session.
_every = g.refresh_every(datetime.now(n.IST))


@st.fragment(run_every=_every)
def _panel(bundle=bundle, demo=demo, stale=stale):
    now = datetime.now(n.IST)
    open_now = n.market_open(now)
    if st.session_state.get("_gianluca_open") != open_now and st.session_state.get("_gianluca_booted"):
        st.session_state["_gianluca_open"] = open_now
        st.rerun()
    st.session_state["_gianluca_open"] = open_now
    st.session_state["_gianluca_booted"] = True

    candles, snap = _fifteen(bundle, demo)
    if candles is None or len(candles) == 0:
        st.info("No 15-minute candles yet. Open this page again when Nifty prices have loaded.")
        st.markdown(g.FOOTER)
        return

    view = g.last_sessions(candles, n=g.SESSIONS)
    if view is None or len(view) == 0:
        st.info("No completed sessions in the 15-minute prices yet.")
        st.markdown(g.FOOTER)
        return

    kite_live = bool(
        open_now and not demo and snap.get("source") == "kite" and snap.get("index") is not None
    )
    badge = n.status_badge(now, kite_live, demo=demo)
    tone = {"Live": "up", "Delayed": "mid", "Closed": "mid"}[badge]
    updated = snap.get("updated") or view.index[-1]
    if badge == "Closed":
        status = f"Market closed, last close · {_clock(updated)}"
    elif badge == "Live":
        status = f"Live from Zerodha · {_clock(updated)}"
    else:
        status = f"Delayed prices · {_clock(updated)}"
    if stale:
        status += " · showing the last saved copy"
    st.markdown(state.pill(badge, tone) + f"&nbsp;&nbsp;{status}", unsafe_allow_html=True)

    reading = g.read(view, wing=g.WING)
    zones = _chris_zones(demo)
    last = float(view["Close"].iloc[-1])
    sessions = sorted({pd.Timestamp(ts).date() for ts in view.index})

    m1, m2, m3 = st.columns(3)
    m1.metric("Nifty 50", f"{last:,.2f}")
    m2.metric("Sessions on the chart", f"{len(sessions)}")
    m3.metric("Last bar", _bar_clock(view.index[-1]))

    with st.container(border=True):
        st.markdown("**Actual vs peripheral**")
        c1, c2, c3 = st.columns(3)
        c1.metric("Actual direction", _direction(reading["actual"]))
        c2.metric("Peripheral direction", _direction(reading["peripheral"]))
        c3.metric("Agreement", reading["agreement"] or "—")
        if reading["actual"]:
            st.write(g.breakout_label("ACTUAL breakout", reading["actual"]))
        else:
            st.write("No body-close breakout in these five sessions yet.")
        if reading["peripheral"]:
            st.write(g.breakout_label("PERIPHERAL breakout", reading["peripheral"]))
        if reading["agreement"] in ("Confirmed up", "Confirmed down"):
            st.success(reading["agreement"])
        elif reading["agreement"]:
            st.warning(reading["agreement"])
        else:
            st.info("Two body-close breakouts are needed before the directions can agree or conflict.")
        st.write(reading["upside_text"] or "No swing high on this window yet.")
        st.write(reading["downside_text"] or "No swing low on this window yet.")

    st.plotly_chart(g.figure(view, reading, zones=zones), width="stretch")
    st.caption(g.CAPTION)
    st.caption(
        "A swing high or low needs two bars on each side. "
        "A breakout counts only when the candle close is beyond that price. A wick does not count."
    )
    if zones and zones.get("caption"):
        st.caption(zones["caption"] + " Maroon is premium. Green is discount. The bands are reference only.")
    elif not demo:
        st.caption("Premium and discount zones are not on this chart yet. They come from the previous session once those 5-minute bars load.")


_panel()
