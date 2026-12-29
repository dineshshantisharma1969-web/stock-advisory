"""Christopher Creamer's volume-profile checklist. Research desk only.

Reads prices and draws the checklist. It does not place a trade and it does not
change the paper books. While the market is open the picture follows the live price.
"""
from datetime import datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import creamer_five as cfive
from core import creamer_live as clive
from core import creamer_read as cr
from core import nifty_chart as nchart
from core import state

st.set_page_config(page_title="Volume profile read", page_icon="📊", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero(
    "Volume profile read",
    "Christopher Creamer's checklist from his world-championship video. "
    "Value first, then the place on the chart, then the footprint. The picture follows the live price.",
)

st.caption(f"Video: [{cr.VIDEO_TITLE}]({cr.VIDEO_URL}). "
           "He finished first in the July 2026 micro day-trading division. That month was his. "
           "This page does not repeat that result.")

which = st.radio("Which market", ["Nifty 50", "A stock"], horizontal=True)
symbol = ""
if which == "A stock":
    symbol = st.text_input("Symbol", value="RELIANCE", placeholder="RELIANCE").strip().upper()

frame = None
bundle = None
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


def _stock_tick(name: str):
    """Latest Kotak quote for one symbol, or None when the office relay is quiet."""
    from core import cloud
    from core import live as desk_live
    client = cloud.client()
    if client is None or not name:
        return None
    try:
        quotes = desk_live.quotes(client)
    except Exception:
        return None
    if quotes is None or quotes.empty or name not in quotes.index:
        return None
    row = quotes.loc[name]
    last = row.get("ltp")
    if last is None or pd.isna(last):
        return None
    last = float(last)

    def _px(field):
        value = row.get(field)
        return last if value is None or pd.isna(value) else float(value)

    volume = row.get("volume")
    return {
        "ts": row.get("updated_at") or datetime.now(nchart.IST),
        "open": _px("open"), "high": _px("high"), "low": _px("low"), "ltp": last,
        "volume": 0 if volume is None or pd.isna(volume) else float(volume),
    }


def _with_live(bars: pd.DataFrame, market: str, saved, offline: bool):
    """Today's candle replaced by the live price and volume, when a quote is arriving."""
    closed = not nchart.market_open(datetime.now(nchart.IST))
    if offline:
        return bars, "Closed" if closed else "Delayed"
    tick = None
    volume = 0
    kite_live = False
    if market == "Nifty 50":
        from core import kite
        from core import nifty_feed as live_feed
        tokens = (saved or {}).get("tokens") or {}
        snap = live_feed.snapshot()
        if not closed and state.is_admin():
            if kite.client() is not None:
                live_feed.ensure_live(tokens)
                if not snap.get("connected"):
                    live_feed.maybe_poll_kite(tokens)
            else:
                live_feed.maybe_poll_yahoo()
            snap = live_feed.snapshot()
        tick = snap.get("index")
        volume = snap.get("fut_cum") or 0
        kite_live = bool(snap.get("quote_live"))
    else:
        tick = _stock_tick(market)
        if tick:
            volume = tick.get("volume") or 0
            kite_live = True
    if tick is not None:
        bars = nchart.apply_daily_tick(bars, tick, volume)
    badge = nchart.status_badge(datetime.now(nchart.IST), kite_live, demo=offline)
    return bars, badge


_refresh = None if demo else timedelta(seconds=5)


@st.fragment(run_every=_refresh)
def _board(base, saved, market, name, offline, stock_name):
    now = datetime.now(nchart.IST)
    open_now = nchart.market_open(now)
    if st.session_state.get("_creamer_open") != open_now and st.session_state.get("_creamer_booted"):
        st.session_state["_creamer_open"] = open_now
        st.rerun()
    st.session_state["_creamer_open"] = open_now
    st.session_state["_creamer_booted"] = True
    key = stock_name if market == "A stock" else "Nifty 50"
    bars, badge = _with_live(base, key, saved, offline)
    tone = {"Live": "up", "Delayed": "mid", "Closed": "mid"}.get(badge, "mid")
    if offline and open_now:
        note = "Demo data does not move. Turn demo off to follow the live price."
    elif badge == "Live":
        note = "Live price and volume. The zones move every few seconds. No order is sent from here."
    elif badge == "Delayed":
        note = "Delayed price. The zones follow it. No order is sent from here."
    else:
        note = f"Market is closed. This chart follows the price from the open on {cr.next_open(bars.index[-1])}."
    st.markdown(state.pill(badge, tone) + f"&nbsp;&nbsp;{note}", unsafe_allow_html=True)
    _draw(bars, name)
    if market == "Nifty 50":
        from core import nifty_feed as five_feed
        five, source = five_feed.load_five_minute(offline)
        if not offline and open_now:
            snap = five_feed.snapshot()
            five = five_feed.stitch_five_minute(five, snap.get("index"), snap.get("fut_cum") or 0)
        _entry(bars, five, source)


def _draw(bars, name):
    reading = cr.read(bars)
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

    picture = cr.chart_map(bars)
    left, right = st.columns(2)
    left.metric("Last price", "—" if picture["price"] is None else f"{picture['price']:,.2f}")
    right.metric("Point of control", "—" if picture["poc"] is None else f"{picture['poc']:,.2f}")
    left, right = st.columns(2)
    left.metric("Value area low", "—" if picture["val"] is None else f"{picture['val']:,.2f}")
    right.metric("Value area high", "—" if picture["vah"] is None else f"{picture['vah']:,.2f}")

    view = bars.tail(18)
    fig = go.Figure(go.Candlestick(
        x=view.index, open=view["Open"], high=view["High"], low=view["Low"], close=view["Close"],
        name=name, increasing_line_color="#22c55e", decreasing_line_color="#ef4444"))
    low_line, high_line = picture["low"], picture["high"]
    val, poc, vah = picture["val"], picture["poc"], picture["vah"]
    if val and vah and low_line and high_line:
        floor = min(low_line, val) - (high_line - low_line) * 0.04
        fig.add_hrect(y0=floor, y1=val, fillcolor="rgba(34,197,94,0.16)", line_width=0,
                      annotation_text="Discount", annotation_position="left")
        fig.add_hrect(y0=val, y1=vah, fillcolor="rgba(250,204,21,0.18)", line_width=0,
                      annotation_text="Value", annotation_position="left")
        fig.add_hrect(y0=vah, y1=high_line + (high_line - low_line) * 0.04,
                      fillcolor="rgba(239,68,68,0.12)", line_width=0,
                      annotation_text="Premium", annotation_position="left")

    def _tag(level, text, color):
        fig.add_annotation(xref="paper", x=1.0, xanchor="left", y=level, yref="y",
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
    span = (high_line - low_line) if high_line and low_line and high_line > low_line else None
    if span:
        pad = span * 0.12
        bottom = min(x for x in (low_line, val, picture["price"]) if x)
        top = max(x for x in (high_line, vah, picture["price"]) if x)
        fig.update_yaxes(range=[bottom - pad, top + pad])
    fig.update_layout(height=560, title=f"{name} — discount under value, Fibonacci measured up from the low",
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


def _morning_gex():
    """The option-chain GEX, reused for 30 minutes so the page does not hammer the quote source."""
    import time
    cached = st.session_state.get("_nifty_gex_book")
    saved_at = st.session_state.get("_nifty_gex_at") or 0
    if isinstance(cached, dict) and time.time() - saved_at < 1800:
        return cached, ""
    from core import nifty_gex
    from core import nifty_oi
    if demo:
        try:
            from core import nifty_feed as demo_feed
            five, _ = demo_feed.load_five_minute(True)
            spot = float(five["Close"].iloc[-1]) if five is not None and len(five) else 23700.0
            snap = nifty_oi.sample_snapshot(spot)
            rows = [{**row, "ce_iv": row.get("ce_iv") or 14.0, "pe_iv": row.get("pe_iv") or 14.0}
                    for row in snap["rows"]]
            book = nifty_gex.gex_book(rows, snap["underlying"], "05-Jan-2027")
            book["source"] = "demo"
            st.session_state["_nifty_gex_book"] = book
            st.session_state["_nifty_gex_at"] = time.time()
            return book, ""
        except Exception as exc:
            return None, f"Demo open interest could not be built. ({exc})"
    try:
        book = nifty_gex.live()
    except Exception as exc:
        detail = str(exc).strip().splitlines()[0][:180]
        if detail.lower().startswith("kotak") or "consumer key" in detail.lower():
            return None, ("Kotak did not return live open interest, and NSE did not either. "
                          f"Open interest is information only. ({detail})")
        return None, nifty_oi.friendly_error(exc)
    st.session_state["_nifty_gex_book"] = book
    st.session_state["_nifty_gex_at"] = time.time()
    return book, ""


def _clock(value):
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts.to_pydatetime().replace(second=0, microsecond=0)


def _five_chart(five, source: str):
    """Fixed-range profile and the Fibonacci anchors. Display only."""
    st.markdown("**The 5-minute chart**")
    st.markdown(
        f'<p style="font-weight:700;font-size:1.05rem;margin:8px 0 6px 0">{nchart.OPENING_LINE}</p>',
        unsafe_allow_html=True,
    )
    st.write(
        "Volume at each price for the range you choose. "
        "Live premium and discount come from the latest confirmed 15-minute swing, using completed candles only. "
        "The index does not print volume, so the profile uses the proxy named on the chart. "
        "Nothing is sent."
    )
    if five is None or len(five) == 0:
        st.info("No 5-minute bars yet. During market hours the price comes from Yahoo ^NSEI and the volume from NIFTYBEES.")
        st.markdown(nchart.CLOSING_LINE)
        return
    now = datetime.now(nchart.IST)
    completed = clive.drop_forming_bar(five, now=now)
    if completed.empty:
        completed = clive.prepare(five)
    auto = st.checkbox(
        "Use the live 15-minute swings", value=True, key="creamer_five_auto",
        help="Turn this off to type the swing high and the swing low yourself.",
    )
    show_prev = st.checkbox(
        "Show previous-session zones for comparison", value=False, key="creamer_prev_zones",
        help="Frozen zones from sessions before today. Dashed and labelled Previous. They do not drive the signals.",
    )
    override = None
    found_live = clive.zones_as_of(completed)
    if not auto:
        high = (found_live or {}).get("high") or {"price": 0.0, "time": pd.Timestamp(five.index[-1])}
        low = (found_live or {}).get("low") or {"price": 0.0, "time": pd.Timestamp(five.index[-1])}
        left, right = st.columns(2)
        high_price = left.number_input("Swing high", value=float(high["price"]), step=0.05,
                                       format="%.2f", key="creamer_five_high_px")
        high_time = right.datetime_input("Swing high time", value=_clock(high["time"]),
                                         step=timedelta(minutes=5), key="creamer_five_high_time")
        left, right = st.columns(2)
        low_price = left.number_input("Swing low", value=float(low["price"]), step=0.05,
                                      format="%.2f", key="creamer_five_low_px")
        low_time = right.datetime_input("Swing low time", value=_clock(low["time"]),
                                        step=timedelta(minutes=5), key="creamer_five_low_time")
        override = {
            "high_price": high_price, "high_time": high_time,
            "low_price": low_price, "low_time": low_time,
        }
    anchors = cfive.resolve_anchors(completed if len(completed) else five, override)
    if auto:
        zones = found_live
    else:
        typed = cfive.zones_from_prices(high_price, low_price, high_time, low_time)
        zones = None
        if typed:
            zones = {
                **typed,
                "kind": "typed",
                "premium": [typed["premium_low"], typed["premium_high"]],
                "discount": [typed["discount_low"], typed["discount_high"]],
            }
    ref_zones = clive.previous_session_zones(completed) if show_prev else None
    session_bars = completed if len(completed) else five
    session_day = pd.Timestamp(session_bars.index[-1]).date()
    today_bars = session_bars[pd.DatetimeIndex(session_bars.index).date == session_day]
    start_at = pd.Timestamp(today_bars.index[0] if len(today_bars) else session_bars.index[0])
    end_at = pd.Timestamp(five.index[-1])
    left, right = st.columns(2)
    start = left.datetime_input("Profile start", value=_clock(start_at), step=timedelta(minutes=5),
                                key="creamer_five_start_session")
    end = right.datetime_input("Profile end", value=_clock(end_at), step=timedelta(minutes=5),
                               key="creamer_five_end_session")
    view = cfive.slice_range(five, start, end)
    hits = clive.session_triggers(completed)
    decision = clive.paper_signal(completed)
    chart_col, signal_col = st.columns([2.15, 1])
    with chart_col:
        if view.empty:
            st.info("No 5-minute bars between those times.")
        else:
            st.plotly_chart(
                cfive.figure(view, anchors, volume_label=source or "", zones=zones, ref_zones=ref_zones),
                width="stretch",
            )
    with signal_col:
        st.markdown("**Buy and sell signals**")
        st.caption("Chris Creamer is the F&O reading. Paper trading only.")
        for line in clive.signal_lines():
            st.write(line)
        if hits:
            for hit in hits:
                stamp = pd.Timestamp(hit["time"]).strftime("%H:%M")
                text = f"{hit['type']} at {stamp} IST, close {hit['close']:,.2f}. {hit['paper']}"
                if hit["side"] == "short":
                    st.error(text)
                else:
                    st.success(text)
        else:
            st.info("No PREMIUM_SELL, DISCOUNT_BUY or DISCOUNT_RECLAIM on today's completed candles.")
        if zones:
            st.metric("Live premium", f"{zones['premium_low']:,.2f} – {zones['premium_high']:,.2f}")
            st.metric("Live discount", f"{zones['discount_low']:,.2f} – {zones['discount_high']:,.2f}")
        if ref_zones:
            st.caption(
                f"Previous premium {ref_zones['premium_low']:,.2f}–{ref_zones['premium_high']:,.2f}. "
                f"Previous discount {ref_zones['discount_low']:,.2f}–{ref_zones['discount_high']:,.2f}."
            )
    gex_book, gex_error = _morning_gex()
    st.markdown("**Order flow and open interest — information only**")
    if gex_book is not None:
        from core import nifty_gex
        st.write(nifty_gex.report(gex_book))
        st.caption("This reading does not block a Creamer buy or sell.")
    else:
        st.caption((gex_error or "The option chain was not read.") + " Creamer signals still stand. Nothing is sent.")
    st.markdown("**Morning strategy**")
    for line in clive.signal_lines():
        st.write(line)
    st.markdown("**This morning**")
    if decision["take"]:
        setup = decision["setup"]
        st.success(decision["line"])
        paper_setup = {
            "side": setup["side"],
            "time": setup["time"],
            "entry": setup["entry"],
            "stop": round(setup["entry"] + (8 if setup["side"] == "short" else -8), 2),
            "qty": 1,
            "reason": setup["reason"],
        }
        if st.button("Take this paper trade", key="take_zone_call"):
            from core import cloud
            status = cfive.take_zone_call(cloud.client(), paper_setup)
            if status == "saved":
                st.success("Paper trade saved. No order was sent.")
            elif status == "already":
                st.info("This paper trade is already in the book.")
            else:
                st.warning("Supabase is not configured, so this call stays on the screen. Nothing was saved.")
    else:
        st.info(decision["line"])
    if hits:
        st.dataframe(pd.DataFrame([{
            "Time": pd.Timestamp(hit["time"]).strftime("%H:%M"),
            "Signal": hit["type"],
            "Side": "Buy put" if hit["side"] == "short" else "Buy call",
            "Close": f"{hit['close']:,.2f}",
            "Paper": hit["paper"],
        } for hit in hits]), hide_index=True, width="stretch")
    if zones:
        st.caption(zones["caption"])
        st.dataframe(cfive.zone_table(zones), hide_index=True, width="stretch")
        st.caption(
            f"Swing high {zones['swing_high']:,.2f} at {zones['swing_high_time']}. "
            f"Swing low {zones['swing_low']:,.2f} at {zones['swing_low_time']}."
        )
    elif auto:
        st.caption("A live zone needs a confirmed 15-minute swing high and swing low. Each swing needs three 15-minute bars on the right.")
    else:
        st.caption("Anchors typed in above. The band is measured from these two prices.")
        st.caption(cfive.describe(anchors))
    if ref_zones:
        st.caption(ref_zones["caption"] + " These dashed bands are for comparison only.")
        st.dataframe(cfive.zone_table(ref_zones), hide_index=True, width="stretch")
    st.caption(
        f"Volume: {source or 'not available'}. "
        "Green is volume from an up bar and red from a down bar. "
        "POC, VAH and VAL are 70% of the volume in the chosen range. "
        "Zones use completed 5-minute candles only."
    )
    st.markdown(nchart.CLOSING_LINE)


def _entry(daily, five, source: str):
    """Pass or fail for the agreed 5-minute rule. Display only."""
    st.markdown("**4. The 5-minute entry**")
    st.write(
        "Each candle is read with the zone that existed at that bar. "
        "In premium, buyers absorbed and a rotation down is a short. In discount, the mirror is a long. "
        "A stop frees the next rotation. Long gamma fades. Short gamma takes the move that is already underway. "
        "This is a paper reading. Nothing is sent."
    )
    _five_chart(five, source)
    if five is None or len(five) < 2:
        return
    last = five.iloc[-2:]
    stamp = pd.Timestamp(last.index[-1]).strftime("%d %b %H:%M")
    st.caption(f"Last two 5-minute candles, ending {stamp} IST.")
    result = cr.entry_check(daily, five)
    for title, pack in (("Long", result["long"]), ("Short", result["short"])):
        st.markdown(f"**{title}**")
        if pack["confirmed"]:
            st.success(cr.CONFIRMED)
            where = "just beyond the low where sellers failed" if pack["side"] == "long" else "just beyond the high where buyers failed"
            st.write(
                f"Suggested stop {pack['stop']:,.2f}, {where}. "
                f"Suggested size {pack['qty']:,} so a stop there loses ₹{pack['risk_rupees']:,} "
                f"(1% of the ₹20,00,000 book). Nothing is sent."
            )
        else:
            st.write("No entry.")
        for item in pack["checks"]:
            mark = state.pill("Pass", "up") if item["ok"] else state.pill("Fail", "down")
            st.markdown(f"{mark} **{item['name']}**  \n{item['detail']}", unsafe_allow_html=True)
    st.caption(
        "The chart picture is pine/creamer_two_green_pullback.pine. "
        "The TradingView backtest is pine/NSE_FnO_15m_Creamer_v1.pine. On a 15-minute chart, long Entry needs the Discount zone and short Entry needs the Premium zone. "
        "Neither script sends an order."
    )


_board(frame, bundle, which, label, demo, symbol)

with st.expander("What each piece means", expanded=False):
    st.markdown(
        "A **volume profile** counts how much business was done at each price. "
        "The **point of control** is the price with the most volume. "
        "The **value area** is where about 70% of that volume sat. "
        "Above it is **premium**. Below it is **discount**.\n\n"
        "From 9:15 am to 3:30 pm IST the last candle, and these lines, follow the live price and volume. "
        "A stock uses the office-PC quote when that relay is on. Nifty uses Zerodha when it is connected, "
        "otherwise a delayed quote.\n\n"
        "Live zones follow the latest confirmed 15-minute swing. "
        "PREMIUM_SELL, DISCOUNT_BUY and DISCOUNT_RECLAIM are paper signals. "
        "Order flow and open interest are shown for information and do not block those signals. "
        "The page does not send an order to a broker."
    )

st.warning(
    "Risk stays 1% of the book. He never adds to a losing trade. "
    "This page does not add size and does not place an order."
)
st.caption("Paper reading only. Not investment advice. His championship month is not a result you should expect.")
