"""Research desk home (admin): regime, breadth, raw ideas and signals."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import data, final2_trend, ledger, market, state, technicals

st.set_page_config(page_title="Nifty 500 Research Desk", page_icon="📊", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero("Market command centre", "Value ideas, swing &amp; F&amp;O setups, breadth, flows and macro, with an auditable track record.")


def _chris_swing_banner(demo: bool) -> None:
    """Chris swing is the strategy under test. The other forward-test books are unchanged."""
    from core import chris_swing

    st.markdown("#### Chris swing — main strategy under test")
    st.info(chris_swing.NOTE)
    st.write(
        "Paper only, on a fresh ₹20 lakh. It buys an F&O stock that is already in an uptrend, "
        "after a deep pullback and a higher low. Each trade risks 1% of the book, with no fixed target. "
        "Forward test Momentum and Forward test Pullbacks keep running beside it, on their own rules."
    )
    if demo:
        st.caption("Demo data is on. The comparison uses sample figures so you can see the layout. They are not results.")
    st.page_link("pages/15_Paper_Trading.py", label="Strategy comparison — Chris swing, Momentum and Pullbacks", icon="🎮")
    st.page_link("pages/21_Volume_Profile_Read.py", label="Volume profile read — live Creamer zones and F&O signals", icon="📊")
    st.page_link("pages/22_Gianluca_Breakouts.py", label="Gianluca breakouts — chart reading, not an F&O gate", icon="📐")


_chris_swing_banner(demo)

state.quick_links([("pages/17_EOD_Summary.py", "🌇  End of day"), ("pages/4_Backtest.py", "🧪  Backtest"),
                   ("pages/15_Paper_Trading.py", "🎮  Paper trading"), ("pages/16_Market_Pulse.py", "🫀  Market pulse"),
                   ("pages/3_Trading_Ideas.py", "⚡  Trading & F&O"), ("pages/1_Fundamental_Ideas.py", "📈  Value ideas"),
                   ("pages/9_Q2_Results.py", "🧾  Q2 FY27 results")])


def _open_positions_summary(demo: bool) -> None:
    """Count and open P&L, with a link to the full page. Never blocks the rest of the desk."""
    from datetime import datetime

    from core import positions as _pos

    st.markdown("#### Open positions")
    try:
        if demo:
            board = _pos.sample_board()
            st.caption("Sample figures, because demo data is on.")
        else:
            from core import cloud
            client = cloud.client()
            if client is None:
                st.caption("Open positions are stored in Supabase, which is not connected.")
                st.page_link("pages/19_My_Positions.py", label="My positions", icon="📌")
                return
            board = _pos.load(client, state.load_prices(False), now=datetime.now(_pos.IST))
        a, b = st.columns(2)
        a.metric("Open positions", f"{board.totals.open_count}")
        b.metric("Total open P&L", _pos.inr(board.totals.open_pnl))
        st.page_link("pages/19_My_Positions.py", label="My positions — every open trade", icon="📌")
    except Exception:
        st.caption("Open positions could not be loaded.")
        st.page_link("pages/19_My_Positions.py", label="My positions", icon="📌")


_open_positions_summary(demo)

if not demo:
    from core import cloud as _cloud_h, live as _live_h
    if _cloud_h.client():
        st.markdown("#### 🖥️ Office PC today")
        _live_h.show_health(st, _cloud_h.client())
    st.markdown("#### 🤖 Daily step for Claude's paper book")
    if st.button("▶  Prepare data for Claude (backtest + snapshot)", type="primary", width="stretch"):
        run = getattr(state, "prepare_for_claude", None)
        if run is None:
            st.error("The app is still running old code. Use Manage app → ⋮ → Reboot app, then try again.")
        else:
            run()

if not demo:
    from core import cloud, live
    _c = cloud.client()
    if _c:
        try:
            _q = live.latest(_c)
            if len(_q):
                _when = _q["updated_at"].max().tz_convert(live.IST)
                _fresh = (pd.Timestamp.now(tz="UTC") - _q["updated_at"].max()).total_seconds() < 600
                st.markdown(f"#### {'🟢' if _fresh else '⚪'} Kotak prices · {_when:%d %b %H:%M}"
                            + ("" if _fresh else " (last update - relay not running now)"))
                _syms = [x for x in live.ticker_symbols(_c) if x in _q.index][:8]
                for _row in range(0, len(_syms), 4):
                    _cols = st.columns(4)
                    for _col, _s in zip(_cols, _syms[_row:_row + 4]):
                        _r = _q.loc[_s]
                        _ch = _r.get("change_pct")
                        _col.metric(_s, f"{_r['ltp']:,.2f}", f"{_ch:+.2f}%" if pd.notna(_ch) else None)
                with st.expander(f"All Kotak prices ({len(_q)} stocks)"):
                    _f = st.text_input("Search symbol", key="live_search").strip().upper()
                    _v = _q[_q.index.str.contains(_f, regex=False)] if _f else _q
                    st.dataframe(_v[["ltp", "change_pct", "open", "high", "low", "volume"]], width="stretch",
                                 column_config={"ltp": st.column_config.NumberColumn("Price", format="%.2f"),
                                                "change_pct": st.column_config.NumberColumn("Change %", format="%.2f"),
                                                "volume": st.column_config.NumberColumn(format="%.0f")})
            _st = live.status(_c)
            tone, line = live.describe_status(_st)
            with st.expander(("🟢 " if tone == "ok" else "⚪ ") + "Kotak live prices (office PC relay)", expanded=False):
                st.write(line)
                if _st.get("relay_ip"):
                    st.caption(f"Relay connects from internet address {_st['relay_ip']}.")
                with st.form("relay_pw"):
                    pw = st.text_input("Set relay passphrase (type the same phrase in relay_settings.ini on the PC)",
                                       type="password")
                    if st.form_submit_button("Save passphrase"):
                        try:
                            live.set_passphrase(_c, pw)
                            st.success("Saved. The office PC must use this exact phrase.")
                        except ValueError as e:
                            st.error(str(e))
                st.caption("Setup guide: relay/README.md in the app's GitHub folder. The relay only reads prices; "
                           "it never logs in to Kotak or places orders.")
        except Exception as e:
            state.report_error("Kotak live prices panel", e)

px = state.load_prices(demo)
if state.need_data(px):
    st.stop()

# ---- market regime
b = state.load_breadth(demo)
regime, why = market.breadth_regime(b)
last = b.iloc[-1]
c = st.columns(5)
c[0].metric("Market regime", regime, help=why)
c[1].metric("Advances / Declines", f"{int(last['advances'])} / {int(last['declines'])}")
c[2].metric("% above 200 DMA", f"{last['pct_above_200dma']:.0f}%",
            f"{last['pct_above_200dma'] - b['pct_above_200dma'].iloc[-6]:+.0f} pts (1w)")
c[3].metric("% above 50 DMA", f"{last['pct_above_50dma']:.0f}%",
            f"{last['pct_above_50dma'] - b['pct_above_50dma'].iloc[-6]:+.0f} pts (1w)")
c[4].metric("52w highs / lows", f"{int(last['new_52w_highs'])} / {int(last['new_52w_lows'])}")
st.info(f"**{regime}:** {why}")

left, right = st.columns(2)
with left:
    st.subheader("Top fundamental ideas")
    sc = state.load_screen(demo)
    if len(sc):
        top = sc[sc["verdict"] == "Strong idea"].head(10)
        st.dataframe(top[["symbol", "name", "industry", "score", "price", "dcf_upside", "pe", "peg", "roce"]],
                     hide_index=True, width="stretch",
                     column_config={"dcf_upside": st.column_config.NumberColumn("DCF upside", format="percent"),
                                    "roce": st.column_config.NumberColumn("ROCE", format="percent"),
                                    "price": st.column_config.NumberColumn(format="%.1f"),
                                    "pe": st.column_config.NumberColumn("PE", format="%.1f"),
                                    "peg": st.column_config.NumberColumn("PEG", format="%.2f")})
        st.page_link("pages/1_Fundamental_Ideas.py", label="All fundamental ideas →")
    else:
        st.write("No fundamentals loaded yet.")
_missing = ("Demo data, so the Final2 trend tag is left blank." if demo
            else final2_trend.REASON_NO_MKT)
try:
    _market = None if demo else final2_trend.load_saved_market()
except Exception:
    _market = None
with right:
    st.subheader("Today's technical signals")
    sig = technicals.scan(px, lookback_days=1)
    grades = state.backtest_grades(demo)
    if len(sig):
        sig["backtest grade"] = sig["setup"].map(grades).fillna("not tested")
        sig = final2_trend.label_rows(sig, px, _market, missing_reason=_missing)
        cols = ["symbol", "setup", "side", "entry", "stop", "target", "backtest grade"]
        if sig["Final2 trend"].astype(str).str.len().gt(0).any():
            cols = ["symbol", "Final2 trend", "Why", "setup", "side", "entry", "stop", "target", "backtest grade"]
        st.dataframe(sig[cols].head(12), hide_index=True, width="stretch",
                     column_config={k: st.column_config.NumberColumn(format="%.1f") for k in ("entry", "stop", "target")})
    else:
        st.write("No setups triggered on the latest session.")
    st.page_link("pages/3_Trading_Ideas.py", label="Trading & F&O ideas →")

final2_trend.show_dip_picks(px, _market, missing_reason=_missing)

st.subheader("Breadth vs equal-weight Nifty 500")
fig = go.Figure()
fig.add_trace(go.Scatter(x=b.index, y=b["equal_weight_index"], name="Equal-weight N500", yaxis="y1"))
fig.add_trace(go.Scatter(x=b.index, y=b["pct_above_200dma"], name="% above 200 DMA", yaxis="y2",
                         line=dict(dash="dot")))
fig.update_layout(height=340, margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"),
                  yaxis2=dict(overlaying="y", side="right", range=[0, 100]))
st.plotly_chart(fig, width="stretch")

st.subheader("Track record snapshot")
st.page_link("pages/17_EOD_Summary.py", label="End-of-day P&L and carried-forward calls", icon="🌇")
st.page_link("pages/18_What_Went_Wrong.py", label="What went wrong — monthly entry review", icon="📓")
ib = ledger.ideas()
if len(ib):
    ev = ledger.evaluate_ideas(ib, px)
    closed = ev[ev["status"].isin(["target", "stop", "expired"])]
    k = st.columns(4)
    k[0].metric("Ideas published", len(ib))
    k[1].metric("Closed", len(closed))
    k[2].metric("Hit rate", state.pct(closed["ret"].gt(0).mean()) if len(closed) else "-")
    k[3].metric("Avg return / idea", state.pct(closed["ret"].mean()) if len(closed) else "-")
    ok, msg = ledger.verify_chain()
    if ok:
        st.success(f"Integrity check: {msg}")
    else:
        st.error(f"Integrity check: {msg}")
else:
    st.write("No ideas published yet. Publish from the Fundamental or Trading pages to start a verifiable track record.")
