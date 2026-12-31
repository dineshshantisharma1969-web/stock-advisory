"""Natenberg iron condor. Shows today's filters and the real-price replay.

The page does not place an order. Fills in the replay are NSE closing prices.
"""
from datetime import date, datetime

import pandas as pd
import streamlit as st
import yfinance as yf

from core import natenberg as nb
from core import state

st.set_page_config(page_title="Natenberg Condor", page_icon="📉", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero(
    "Natenberg iron condor",
    "Sell a Nifty iron condor only when India VIX is calm and richer than recent realized volatility. "
    "The replay uses NSE closing option prices.",
)

st.caption(
    "Signal on the previous close. Enter at today's close. "
    "Short strikes near 16 delta, wings 300 points, expiry closest to 14 days. "
    "Exit at 55% of the credit, at 1.85 times the credit, or with 2 days left."
)

replay = nb.REPLAY
c1, c2, c3, c4 = st.columns(4)
c1.metric("Real-price trades", replay["trades"])
c2.metric("Win rate", f"{replay['win_rate']:.1%}")
c3.metric("Profit factor", f"{replay['profit_factor']:.2f}")
c4.metric("Net", f"₹{replay['net']:,.0f}")
st.caption(
    f"{replay['window']}. Largest drop ₹{abs(replay['max_dd']):,.0f}. "
    f"2025: {replay['y2025_trades']} trades, profit factor {replay['y2025_pf']:.2f}, net ₹{replay['y2025_net']:,.0f}. "
    f"2026: {replay['y2026_trades']} trades, profit factor {replay['y2026_pf']:.2f}, net ₹{replay['y2026_net']:,.0f}. "
    f"Last 30% of trades: profit factor {replay['oos_pf']:.2f}, net ₹{replay['oos_net']:,.0f}."
)
st.warning(
    "The two-year result is a small profit. 2026 and the last 30% of trades lost money on real closing prices. "
    "A stop is checked at the close, so a gap can lose more than the Rs 15,000 sizing cap."
)


@st.cache_data(ttl=1800, show_spinner=False)
def _history():
    nifty = yf.download("^NSEI", period="2y", progress=False, auto_adjust=False)
    vix = yf.download("^INDIAVIX", period="2y", progress=False, auto_adjust=False)
    if isinstance(nifty.columns, pd.MultiIndex):
        nifty.columns = [c[0] for c in nifty.columns]
    if isinstance(vix.columns, pd.MultiIndex):
        vix.columns = [c[0] for c in vix.columns]
    if nifty.empty or vix.empty:
        return None
    idx = pd.to_datetime(nifty.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    frame = pd.DataFrame(index=idx)
    for col in ("High", "Low", "Close"):
        frame[col] = nifty[col].to_numpy()
    vix_close = vix["Close"].copy()
    vix_idx = pd.to_datetime(vix_close.index)
    if getattr(vix_idx, "tz", None) is not None:
        vix_idx = vix_idx.tz_localize(None)
    vix_close.index = vix_idx
    frame["VIX"] = vix_close.reindex(frame.index).ffill()
    return nb.prepare_market(frame)


@st.cache_data(ttl=1800, show_spinner=False)
def _chain(day_iso: str):
    loaded = nb.load_chain(date.fromisoformat(day_iso))
    if loaded is None:
        return None, None
    chain, lot = loaded
    return chain, lot


st.subheader("Latest session")
if demo:
    st.info("Demo data is on. The checklist needs live Nifty and India VIX closes.")
    st.stop()

market = _history()
if market is None or market.empty:
    st.error("Nifty or India VIX history could not be loaded.")
    st.stop()

day = market.index[-1]
prev = market.iloc[-2]
st.write(f"Session {day.date()}. Filters are read from {market.index[-2].date()}.")
notes = nb.filter_notes(prev)
for label, ok, value in notes:
    st.write(("Pass" if ok else "Fail") + f" — {label}: {value}")

if not nb.signal_on(market, day):
    st.info("No condor today. At least one filter failed on the previous close.")
    st.stop()

chain, lot = None, 65
try:
    chain, lot = _chain(str(day.date()))
except Exception as exc:
    st.caption(f"NSE option file was not read: {exc}")

if chain is None:
    st.info("The filters passed, but today's NSE option file is not available yet. Strikes are not priced.")
    st.stop()

ticket = nb.build_ticket(market, day, chain, lot or 65)
if not ticket.get("qty"):
    st.info(ticket.get("reason") or "The filters passed, but the condor could not be priced.")
    st.stop()

st.success("Filters passed. This is the condor from today's closing option prices.")
legs = ticket["legs"]
st.write(
    f"Expiry {ticket['expiry']} ({ticket['dte']} days). "
    f"Buy {int(legs['buy_put'])} PE, sell {int(legs['sell_put'])} PE, "
    f"sell {int(legs['sell_call'])} CE, buy {int(legs['buy_call'])} CE."
)
m1, m2, m3, m4 = st.columns(4)
m1.metric("Credit", f"{ticket['credit']:.2f}")
m2.metric("Target debit", f"{ticket['target']:.2f}")
m3.metric("Stop debit", f"{ticket['stop']:.2f}")
m4.metric("Lots", f"{ticket['lots']} × {ticket['lot']}")
st.caption(f"Stop risk used for sizing: ₹{ticket['risk_rs']:,.0f}. This page does not send an order.")
st.caption(f"Checked {datetime.now().strftime('%d %b %Y %H:%M')} UTC.")
