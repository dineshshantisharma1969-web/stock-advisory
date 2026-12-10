"""Christopher Creamer's volume-profile checklist. Research desk only.

Reads prices and draws the checklist. It does not place a trade and it does not
change the paper books.
"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import creamer_read as cr
from core import state

st.set_page_config(page_title="Volume profile read", page_icon="📊", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero(
    "Volume profile read",
    "Christopher Creamer's checklist from his world-championship video. "
    "Value first, then the place on the chart, then the footprint. Daily prices can do the first two.",
)

st.caption(f"Video: [{cr.VIDEO_TITLE}]({cr.VIDEO_URL}). "
           "He finished first in the July 2026 micro day-trading division. That month was his. "
           "This page does not repeat that result.")

which = st.radio("Which market", ["Nifty 50", "A stock"], horizontal=True)
symbol = ""
if which == "A stock":
    symbol = st.text_input("Symbol", value="RELIANCE", placeholder="RELIANCE").strip().upper()

frame = None
label = "Nifty 50"
if which == "Nifty 50":
    from core import nifty_feed as feed
    with st.spinner("Loading Nifty…"):
        bundle, _stale = feed.load_for_page(demo)
    daily = bundle.get("daily") if isinstance(bundle, dict) else None
    if isinstance(daily, pd.DataFrame) and len(daily):
        frame = daily
else:
    prices = state.load_prices(demo)
    frame = prices.get(symbol) if symbol else None
    label = symbol or "Stock"
    if frame is None and symbol:
        st.warning(f"{symbol} is not in the loaded prices. Check the spelling, or turn on demo data.")

if frame is None or len(frame) == 0:
    st.info("No prices yet. Turn on demo data in the sidebar, or refresh the live prices.")
    st.stop()

reading = cr.read(frame)
tone = {"look_short": "⚠️", "look_long": "✅", "do_nothing": "✋"}.get(reading["action"], "✋")
if reading["action"] == "do_nothing":
    st.warning(f"{tone} {reading['headline']}")
elif reading["action"] == "look_long":
    st.success(f"{tone} {reading['headline']}")
else:
    st.error(f"{tone} {reading['headline']}")

words = {
    "down": "Value is migrating down. The path of least resistance is lower, if price stays below old value.",
    "up": "Value is migrating up. The path of least resistance is higher, if price stays above old value.",
    "sideways": "Value is overlapping. He would not force a long or a short.",
    "unknown": "Not enough daily history to see where value is going.",
}
places = {
    "premium": "Price is above the value area. That is premium. He looks for shorts here, and only if value is falling.",
    "discount": "Price is below the value area. That is discount. He looks for longs here, and only if value is rising.",
    "inside value": "Price is inside the value area. That is the middle of where business was done. He waits.",
    "unknown": "The fixed-range profile could not be drawn.",
}
st.markdown("**1. Where value is going**")
st.write(words.get(reading["migration"], words["unknown"]))
st.markdown("**2. Where price is**")
if reading["migration"] == "sideways" and reading["place"] == "unknown":
    st.write("He draws the fixed-range profile only after value starts migrating. While the profiles overlap, he waits.")
else:
    st.write(places.get(reading["place"], places["unknown"]))
if reading["zone"] == "pocket":
    st.write("Price is also between his 0.62 and 0.886 Fibonacci levels. That is the area he marks.")
elif reading["zone"] == "cancelled":
    st.write("Price has gone through 0.886. He drops the idea.")
elif reading["zone"] == "outside":
    st.write("Price is not inside his 0.62 to 0.886 Fibonacci pocket.")
st.markdown("**3. The footprint, which this page cannot see**")
if reading.get("confirmation"):
    st.write(reading["confirmation"])
if reading.get("pending"):
    st.info(reading["pending"])

left, right = st.columns(2)
left.metric("Last close", "—" if reading["price"] is None else f"{reading['price']:,.2f}")
right.metric("Point of control", "—" if reading["poc"] is None else f"{reading['poc']:,.2f}")
left, right = st.columns(2)
left.metric("Value area low", "—" if reading["val"] is None else f"{reading['val']:,.2f}")
right.metric("Value area high", "—" if reading["vah"] is None else f"{reading['vah']:,.2f}")

picture = cr.chart_map(frame)
st.info(f"Wait for the open on {picture['wait'] or 'the next session'}. No buy or sell from this chart.")
view = frame.tail(40)
fig = go.Figure(go.Candlestick(
    x=view.index, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"],
    name=label, increasing_line_color="#22c55e", decreasing_line_color="#ef4444"))
low_line = picture["low"]
val, poc, vah = picture["val"], picture["poc"], picture["vah"]
high_line = picture["high"]
if val and vah and low_line and high_line:
    floor = min(low_line, val) - (high_line - low_line) * 0.04
    fig.add_hrect(y0=floor, y1=val, fillcolor="rgba(34,197,94,0.16)", line_width=0,
                  annotation_text="Discount", annotation_position="left")
    fig.add_hrect(y0=val, y1=vah, fillcolor="rgba(250,204,21,0.18)", line_width=0,
                  annotation_text="Value", annotation_position="left")
    fig.add_hrect(y0=vah, y1=high_line + (high_line - low_line) * 0.04, fillcolor="rgba(239,68,68,0.12)",
                  line_width=0, annotation_text="Premium", annotation_position="left")
def _tag(y, text, color):
    fig.add_annotation(xref="paper", x=1.0, xanchor="left", y=y, yref="y",
                       text=text, showarrow=False, font=dict(color=color, size=12), xshift=8)

if poc:
    fig.add_hline(y=poc, line_color="#38bdf8", line_width=2)
    _tag(poc, f"Point of control  {poc:,.0f}", "#7dd3fc")
for ratio, value in (picture.get("levels") or {}).items():
    fig.add_hline(y=value, line_dash="dot", line_color="#c084fc")
    _tag(value, f"Fib {ratio:g}   {value:,.0f}", "#e9d5ff")
if picture["price"]:
    fig.add_hline(y=picture["price"], line_color="#f8fafc", line_width=1)
    _tag(picture["price"], f"Close  {picture['price']:,.0f}", "#f8fafc")
fig.update_layout(height=560, title=f"{label} — value at the floor, Fibonacci measured up from the low",
                  xaxis_rangeslider_visible=False, margin=dict(l=8, r=168, t=48, b=10))
st.plotly_chart(fig, width="stretch")
rows = []
if val:
    rows.append(("Discount, under value", f"below {val:,.2f}"))
if val and vah:
    rows.append(("Value zone", f"{val:,.2f} to {vah:,.2f}"))
if poc:
    rows.append(("Point of control", f"{poc:,.2f}"))
for ratio, value in (picture.get("levels") or {}).items():
    rows.append((f"Fibonacci {ratio:g}", f"{value:,.2f}"))
if rows:
    st.dataframe(pd.DataFrame(rows, columns=["Line", "Price"]), hide_index=True, width="stretch")

with st.expander("What each piece means", expanded=False):
    st.markdown(
        "A **volume profile** counts how much business was done at each price. "
        "The **point of control** is the price with the most volume. "
        "The **value area** is where about 70% of that volume sat. "
        "Above it is **premium**. Below it is **discount**.\n\n"
        "He compares several profiles. If each week's heaviest price is lower than the week before, "
        "value is migrating down. If each is higher, value is migrating up. "
        "If they overlap, value is going sideways.\n\n"
        "He then draws one profile on the swing that started the move, and a **Fibonacci** "
        "from the same swing: 0.50, 0.62, 0.705, 0.788 and 0.886. "
        "He wants price in that upper pocket, and he walks away if it goes through 0.886.\n\n"
        "The entry itself is the **footprint**. For a short, buyers must hit the high and fail, "
        "and sellers must then follow through. For a long, sellers must fail at the low. "
        "If the aggressive side is rewarded, he skips the trade even when the location was right."
    )

st.warning(
    "Risk stays 1% of the book. He never adds to a losing trade. "
    "Adding size only after a winner has already paid for the risk is how he traded the competition, "
    "and he says that is not how a normal account should be run. This page does not add size and does not place an order."
)
st.caption("Paper reading only. Not investment advice. His championship month is not a result you should expect.")
