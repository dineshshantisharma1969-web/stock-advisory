import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from core import cloud, entry_context, final2_trend, snapshot, state

st.set_page_config(page_title="Paper Trading", page_icon="🎮", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero("Paper trading", "₹20 lakh paper capital per book · fills and P&L computed from real prices.")

from core import chris_swing, forward, income


def _show_comparison(stats):
    """Chris swing beside Momentum and Pullbacks, from 11 Dec 2026."""
    st.subheader("Strategy comparison")
    st.info(stats["note"])
    if stats.get("sample"):
        st.caption("Demo data is on. These figures are a sample of the layout, not your trades and not a forecast.")
    for row in stats["rows"]:
        with st.expander(row["book"], expanded=row["key"] == chris_swing.BOOK):
            left, right = st.columns(2)
            left.metric("Total P&L", f"₹{row['pnl']:,.0f}", None if row["pnl_pct"] is None else f"{row['pnl_pct']:+.1%}")
            right.metric("Trades", f"{row['trades']} ({row['open']} open)")
            left, right = st.columns(2)
            left.metric("Win rate", "—" if row["win_rate"] is None else f"{row['win_rate']:.0%}")
            right.metric("Average R", "—" if row["avg_r"] is None else f"{row['avg_r']:.2f}")
            left, right = st.columns(2)
            drop = f"₹{row['max_dd']:,.0f}"
            if row.get("max_dd_pct"):
                drop += f" ({row['max_dd_pct']:.1%})"
            left.metric("Largest drop", drop)
            right.metric("Open risk", f"₹{row['open_risk']:,.0f}")
    curve = pd.DataFrame(stats.get("curve") or [])
    if len(curve):
        fig = go.Figure()
        for name, grp in curve.groupby("book", sort=False):
            fig.add_trace(go.Scatter(x=grp["date"], y=grp["equity"], name=name, mode="lines"))
        fig.update_layout(height=320, title="Book equity since 11 Dec 2026", yaxis_tickprefix="₹",
                          legend=dict(orientation="h"), margin=dict(l=10, r=10, t=40, b=10))
        st.plotly_chart(fig, width="stretch")
    st.markdown("**Indicator vs outcome — closed Chris swing trades**")
    st.caption("Each reading was saved when the trade was opened. It did not decide the trade. "
               "Bullish means the reading favoured a long. This table only suggests what to look at. "
               "Risk stays 1% of the book.")
    outcomes = pd.DataFrame(stats.get("outcomes") or [])
    if outcomes.empty:
        st.caption("No closed Chris swing trades in this window yet.")
    else:
        pct = st.column_config.NumberColumn(format="percent")
        num = st.column_config.NumberColumn(format="%.2f")
        st.dataframe(outcomes, hide_index=True, width="stretch", column_config={
            "Bullish win rate": pct, "Other win rate": pct, "Bullish avg R": num, "Other avg R": num})


c = cloud.client()
if demo:
    _show_comparison(chris_swing.sample_comparison())
    st.markdown("**Chris swing — main strategy under test**")
    st.caption("A sample of the readings saved beside a Chris swing trade. They are for reading only.")
    st.markdown("".join(state.pill(text, "mid") for text in (
        "Final2 trend OK", "Supertrend up", "Above the 200-day average", "RSI 14: 58", "India VIX 14.2",
        "Breadth Risk-on")), unsafe_allow_html=True)
if not c:
    if demo:
        st.info("Connect Supabase to see the live paper books. The sample above is only the layout.")
    else:
        st.info(chris_swing.NOTE)
        st.info("Paper trading needs Supabase (the trades and results live there).")
    st.stop()

BOOKS = {chris_swing.BOOK: (chris_swing.LABEL, chris_swing.MAX_NEW, chris_swing.RISK),
         "claude": ("Main book (A-grade setups only)", 5, 0.02),
         forward.BOOK: ("Forward test: Momentum leaders", forward.MAX_NEW, forward.RISK),
         forward.DIP_BOOK: ("Forward test: Pullbacks (F&O stocks)", forward.MAX_NEW, forward.RISK),
         income.BOOK: ("Forward test: Nifty weekly condor", 1, 0.02)}
book = st.radio("Book", list(BOOKS), format_func=lambda b: BOOKS[b][0], horizontal=True)
label, max_day, max_risk = BOOKS[book]

from core import live as _health
_health.show_health(st, c)
_runs = c.select("bot_runs", {"order": "id.desc", "limit": "1"})
if _runs:
    _r = _runs[0]
    _at = pd.Timestamp(_r["run_at"]).tz_convert("Asia/Kolkata")
    with st.expander(("✅" if _r.get("ok") else "⚠️") + f" Bot summary · ran {_at:%d %b %H:%M} · prices of {_r.get('session')}",
                     expanded=False):
        st.caption("WhatsApp-ready text - use the copy icon at the top right of the box.")
        st.code(_r.get("summary") or "", language=None)
        if not _r.get("ok"):
            st.warning(_r.get("log") or "The bot reported a problem.")

if not demo:
    try:
        _show_comparison(chris_swing.comparison(
            c.select("paper_trades", {"order": "id.asc"}), state.load_prices(False) or {}))
    except Exception:
        st.info(chris_swing.NOTE)
        st.caption("The comparison could not be loaded. Your books are unchanged.")

if book == income.BOOK:
    st.caption("Rules: one hedged condor a week, one lot · sold strikes 0.75 expected moves from Nifty · closed if "
               "Nifty ends a day at or beyond a sold strike, else held to expiry · every price is NSE's closing "
               "price, 1 point cost per leg.")
    ct = pd.DataFrame(c.select("condor_trades", {"order": "expiry.asc"}))
    if ct.empty:
        st.info("No condor yet. The first one is opened by 'Prepare data for Claude' on the evening of the first "
                "session after a weekly expiry (normally Wednesday).")
        st.stop()
    done = ct[ct["status"] != "open"]
    live = ct[ct["status"] == "open"]
    realised = done["pnl_rupees"].sum() if len(done) else 0.0
    unreal = (live["open_pnl_points"].fillna(0) * live["lot_size"]).sum() if len(live) else 0.0
    k = st.columns(5)
    k[0].metric("Equity", f"₹{snapshot.CAPITAL + realised + unreal:,.0f}",
                f"{(realised + unreal) / snapshot.CAPITAL:+.2%}")
    k[1].metric("Realised P&L", f"₹{realised:,.0f}")
    k[2].metric("Open P&L", f"₹{unreal:,.0f}")
    k[3].metric("Weeks", f"{len(ct)} ({len(live)} open)")
    k[4].metric("Weeks in profit", f"{(done['pnl_points'] > 0).mean():.0%}" if len(done) else "-")
    N = st.column_config.NumberColumn
    st.dataframe(ct[["entry_date", "expiry", "spot", "vix", "sell_put", "buy_put", "sell_call", "buy_call", "credit",
                     "max_loss", "status", "open_pnl_points", "exit_date", "exit_spot", "pnl_points", "pnl_rupees",
                     "r_multiple"]].iloc[::-1], hide_index=True, width="stretch",
                 column_config={"credit": N("Credit (pts)", format="%.1f"), "max_loss": N("Max loss (pts)", format="%.1f"),
                                "pnl_rupees": N("P&L ₹", format="%.0f"), "r_multiple": N("R", format="%.2f"),
                                "open_pnl_points": N("Open P&L (pts)", format="%.1f")})
    st.caption("Research result this is testing (5 years of NSE prices): 64% of weeks profitable, profit factor "
               "about 1.4. Thin and partly luck - which is why it is a paper test and not a client call.")
    st.stop()
_raw = c.select("paper_trades", {"order": "id.asc"})
if not demo:
    _ids = tuple(t.get("id") for t in _raw if isinstance(t, dict))
    if st.session_state.get("_journal_ids") != _ids:
        try:
            _prices = state.load_prices(False) or {}
            _report = entry_context.remember(c, _raw, _prices) if _prices else {"saved": "empty"}
            st.session_state["_journal_ids"] = _ids
            st.session_state["_journal_report"] = _report
        except Exception:
            st.session_state["_journal_ids"] = _ids
            st.session_state["_journal_report"] = {"saved": "error"}
    _report = st.session_state.get("_journal_report") or {}
    if _report.get("saved") == "missing":
        st.info("Entry conditions are not stored yet. Run sql/final2_trend.sql once in the Supabase SQL editor. "
                "Paper trades are unchanged.")
    elif _report.get("saved") == "ok" and _report.get("filled"):
        st.caption(f"Saved entry conditions for {_report['filled']} paper trade(s).")
trades = pd.DataFrame(_raw)
if trades.empty:
    st.info("No paper trades yet. Claude places them in Supabase before the session; results appear after the "
            "next refresh or 'Update snapshot'.")
    st.stop()

if book == chris_swing.BOOK:
    st.caption("Rules: at most 3 new trades a day · 1% of the book at the stop · no stock above a quarter of the book · "
               "no fixed target · leave after 20 trading days. Readings on the row are for display only.")
else:
    st.caption(f"Rules: max {max_day} new trades a day · max {max_risk:.0%} risk per trade"
               + (" · mechanical: trades are opened automatically from the strategy's signals" if book != "claude" else ""))
trades = trades[trades["book"] == book] if "book" in trades else trades
if trades.empty:
    why = {chris_swing.BOOK: " Chris swing can open from the 11 Dec 2026 session, when an F&O stock in an uptrend "
                             "makes a deep pullback and a higher low.",
           forward.BOOK: " Momentum leaders stays in cash until at least 50% of stocks are above their 200 DMA.",
           forward.DIP_BOOK: " The pullback book opens a trade when an F&O stock above its 200 DMA has a sharp "
                             "2-3 day dip; it is checked each time you run 'Prepare data for Claude'."}
    st.info("No trades in this book yet." + why.get(book, ""))
    st.stop()

# Recompute live from the loaded prices so the page is current even between snapshots
res = pd.DataFrame(snapshot.evaluate_paper(trades.to_dict("records"), state.load_prices(False)))
df = trades.merge(res, left_on="id", right_on="trade_id", how="left")
df["risk"] = (df["entry"] - df["stop"]).abs() * df["qty"]
closed = df[df["status"].isin(["target", "stop", "trail stop", "expired", "exit signal"])]
opn = df[df["status"] == "open"]

# Live prices from the Kotak relay (office PC), when it is running
from core import live as _live
try:
    _lp = _live.live_pnl(df, _live.quotes(c))
except Exception:
    _lp = pd.DataFrame()
if len(_lp):
    df.loc[_lp.index, "net_pnl"] = _lp["live_pnl"]
    df.loc[_lp.index, "exit"] = _lp["live_exit"]
    df.loc[_lp.index, "fill"] = _lp["live_fill"]          # today's new orders: filled at the 9:15 open
    df.loc[_lp.index, "status"] = _lp["live_status"]
    _sq = _lp[_lp["live_status"] != "open"]
    closed = df[df["status"].isin(["target", "stop", "trail stop", "expired", "exit signal", "stop (squared off)",
                                   "trail stop (squared off)", "target (squared off)"])]
    opn = df[df["status"] == "open"]
    _t = _lp["live_time"].max().tz_convert(_live.IST)
    st.success(f"🟢 Open positions marked to Kotak live prices ({_t:%H:%M})."
               + (f" Squared off today: {', '.join(_sq['symbol'])}." if len(_sq) else ""))
realised, unreal = closed["net_pnl"].sum(), opn["net_pnl"].sum()
equity = snapshot.CAPITAL + realised + unreal
k = st.columns(6)
k[0].metric("Equity", f"₹{equity:,.0f}", f"{(equity / snapshot.CAPITAL - 1):+.2%}")
k[1].metric("Realised P&L", f"₹{realised:,.0f}")
k[2].metric("Open P&L", f"₹{unreal:,.0f}")
k[3].metric("Trades", f"{len(df)} ({len(opn)} open)")
k[4].metric("Win rate", f"{(closed['net_pnl'] > 0).mean():.0%}" if len(closed) else "-")
k[5].metric("Avg R (closed)", f"{closed['r_multiple'].mean():.2f}" if len(closed) else "-")

if book == chris_swing.BOOK:
    breaches = chris_swing.rule_breaches(df.to_dict("records"))
    ok_line = "All Chris swing trades stay inside the rules (≤3 a day, 1% risk, ≤25% of the book)."
else:
    breaches = snapshot.rule_checks(df, max_per_day=max_day, max_risk=max_risk)
    ok_line = f"All trades within the rules (≤{max_day} a day, ≤{max_risk:.0%} risk each)."
if breaches:
    st.error("Rule breaches: " + "; ".join(breaches))
else:
    st.success(ok_line)

if book == forward.DIP_BOOK:
    final2_trend.render_split(final2_trend.split_trades(df.to_dict("records")))

if len(closed):
    closed = closed.assign(exit_date=pd.to_datetime(closed["exit_date"]))
    daily = closed.groupby("exit_date")["net_pnl"].sum()
    t1, t2, t3 = st.tabs(["Daily", "Weekly", "Monthly"])
    for tab, rule, label in ((t1, "D", "%d %b"), (t2, "W-FRI", "w/e %d %b"), (t3, "ME", "%b %Y")):
        with tab:
            agg = daily.resample(rule).sum()
            agg = agg[agg != 0] if rule == "D" else agg
            fig = go.Figure(go.Bar(x=agg.index.strftime(label), y=agg.values,
                                   marker_color=[state.UP if v >= 0 else state.DOWN for v in agg.values]))
            fig.update_layout(height=280, yaxis_tickprefix="₹", margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig, width="stretch")
    curve = snapshot.CAPITAL + daily.cumsum()
    fig = go.Figure(go.Scatter(x=curve.index, y=curve.values, mode="lines+markers", line=dict(color=state.ACCENT)))
    fig.update_layout(height=280, title="Realised equity curve", yaxis_tickprefix="₹",
                      margin=dict(l=10, r=10, t=40, b=10))
    st.plotly_chart(fig, width="stretch")

N = st.column_config.NumberColumn
st.subheader("All trades")
show_cols = ["id", "trade_date", "symbol", "segment", "side", "entry_type", "entry", "stop", "target", "qty",
             "risk", "status", "fill", "exit", "exit_date", "net_pnl", "r_multiple", "setup", "grade", "rationale"]
if book == forward.DIP_BOOK:
    flags = df["final2_trend_ok"] if "final2_trend_ok" in df.columns else [None] * len(df)
    df = df.copy()
    df["Final2 trend"] = [final2_trend.stored_label(v) for v in flags]
    if "final2_trend_note" in df.columns:
        df["Why"] = df["final2_trend_note"].where(df["final2_trend_note"].notna(), "").astype(str)
    else:
        df["Why"] = ""
    show_cols = ["id", "trade_date", "symbol", "Final2 trend", "Why"] + show_cols[3:]
if book == chris_swing.BOOK:
    df = df.copy()
    if "entry_context" in df.columns:
        contexts = list(df["entry_context"])
        missing = all(not chris_swing.as_context(ctx) for ctx in contexts)
    else:
        contexts = [None] * len(df)
        missing = True
    if missing:
        st.info("Indicator readings are not stored yet. Run sql/chris_swing.sql once in the Supabase SQL editor. "
                "Chris swing trades are still recorded, and the other books are unchanged.")
    extra = {key: [] for key in chris_swing.indicator_fields(None)}
    for ctx in contexts:
        for key, value in chris_swing.indicator_fields(ctx).items():
            extra[key].append(value)
    for key, values in extra.items():
        df[key] = values
    df["Exit plan"] = "No fixed target"
    show_cols = ["id", "trade_date", "symbol", "Exit plan"] + list(extra) + [
        "side", "entry", "stop", "qty", "risk", "status", "fill", "exit", "exit_date",
        "net_pnl", "r_multiple", "setup", "rationale"]
    for _, pos in opn.iterrows():
        labels = chris_swing.chips(pos.get("entry_context") if "entry_context" in df.columns else None)
        if labels:
            st.markdown(f"**{pos['symbol']}** " + "".join(state.pill(text, "mid") for text in labels),
                        unsafe_allow_html=True)
st.dataframe(df[show_cols].iloc[::-1], hide_index=True, width="stretch",
             column_config={"risk": N("Risk ₹", format="%.0f"), "net_pnl": N("Net P&L ₹", format="%.0f"),
                            "r_multiple": N("R", format="%.2f"), "fill": N(format="%.2f"), "exit": N(format="%.2f")})
st.caption("Fills: market orders at the session open; limit orders only if the session trades through the limit. "
           "If a bar touches stop and target, the stop counts. Costs 0.1% per side. F&O trades are booked at "
           "futures exposure on the underlying (no option prices in free data). Paper results only.")
