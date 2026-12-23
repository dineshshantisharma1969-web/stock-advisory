"""One-day cash swing. Research desk only. The backtest decides whether the rule is usable."""
import pandas as pd
import plotly.express as px
import streamlit as st

from core import cash_oneday as cash
from core import data, state

st.set_page_config(page_title="Cash one-day swing", page_icon="📅", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero(
    "Cash one-day swing",
    "A daily cash-share rule that is bought at the next open and sold the same session. "
    "It is separate from the 15-minute F&O strategy.",
)

st.markdown(
    "Long only. After the close, a liquid share qualifies when Nifty 50 and the share are both above "
    "the 200-day average, the share has pulled back under its 20-day VWAP and the lower Keltner band, "
    "RSI(2) is under 15, and the close is in the bottom 30% of the day's range. "
    "The fill is the **next open**. The stop is **1.5 ATR**. If the stop holds, the exit is **that session's close**. "
    "Round-trip cost in the test is **0.30%**."
)
st.caption(
    "Research replay on Yahoo daily prices, 22 Dec 2021 to 22 Dec 2026, 497 shares, 0.30% round trip: "
    "3,595 one-day trades, win rate 42.1%, profit factor 0.82, average trade -0.20%. "
    "The held-out 30% was weaker still: profit factor 0.73. Grade C. Not a call, and not investment advice."
)

px_data = state.load_prices(demo)
if state.need_data(px_data):
    st.stop()


@st.cache_data(show_spinner="Loading Nifty 50...", ttl=1800)
def _nifty(demo_mode: bool) -> pd.DataFrame:
    if demo_mode:
        return data.DemoProvider().prices(["NIFTY"])["NIFTY"]
    saved, _ = data.load_cache("nifty_daily")
    if saved is not None and len(saved) >= 260:
        return saved
    import yfinance as yf
    raw = yf.download("^NSEI", period="5y", interval="1d", auto_adjust=True, progress=False)
    if raw is None or raw.empty:
        return pd.DataFrame()
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    daily = raw[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    return data.drop_unfinished(daily)


nifty = _nifty(demo)
if nifty is None or len(nifty) < 220:
    st.warning("Nifty 50 daily history is not loaded, so the market filter cannot be checked.")
    st.stop()

st.subheader("Latest signals")
st.caption("These are names to study for the next open. The reference stop uses today's close. "
           "The actual stop is 1.5 ATR under the fill. At most 3 names, lowest RSI(2) first.")
signals = cash.scan(px_data, nifty)
if signals.empty:
    st.write("No share passed the one-day rule on the latest close.")
else:
    show = signals.head(cash.MAX_NEW)
    st.dataframe(show, hide_index=True, width="stretch")
    if len(signals) > cash.MAX_NEW:
        st.caption(f"{len(signals) - cash.MAX_NEW} further names passed and are left off the 3-name list.")

st.subheader("Backtest")
st.caption("No look-ahead: the signal uses the close, the fill is the next open, and a bar that gaps through "
           "the stop fills at the open. The last 30% of trades are held out.")
if st.button("Run the one-day cash backtest", type="primary"):
    bar = st.progress(0.0)
    result = cash.compare(px_data, nifty, progress=bar.progress)
    st.session_state["cash_oneday"] = result

result = st.session_state.get("cash_oneday")
if not result:
    st.stop()

labels = (
    ("one_day", "One-day rule — sell the same close"),
    ("one_day_capped", "One-day rule — at most 3 shares a day"),
    ("overnight", "Same entry, held one extra session"),
    ("multi_day", "Same entry, multi-day SMA(5) exit — comparison only"),
)
rows = []
for key, label in labels:
    tr = result.get(key)
    if tr is None or len(tr) == 0:
        rows.append({"rule": label, "sample": "all", "trades": 0, "grade": "no trades"})
        continue
    sm = cash.summary(tr)
    for rec in sm.to_dict("records"):
        rows.append({"rule": label, **rec})
table = pd.DataFrame(rows)
st.dataframe(table, hide_index=True, width="stretch")
st.caption("The multi-day row uses a 3 ATR stop, a sale at the next open after a close above the 5-day average, "
           "and a 0.25% cost. It is shown only to compare holding periods. It is not the one-day rule.")

one = result.get("one_day")
if one is not None and len(one):
    grade = cash.summary(one).iloc[0]["grade"]
    if str(grade).startswith("C") or str(grade).startswith("insufficient"):
        st.error(f"One-day rule grade: {grade}. Do not publish it and do not trade it from this test.")
    else:
        st.info(f"One-day rule grade: {grade}.")
    curve = one.sort_values("exit_date").assign(cum_r=lambda d: d["r"].cumsum())
    fig = px.line(curve, x="exit_date", y="cum_r", title="One-day rule, cumulative R")
    cut = one.loc[one["sample"] == "out-of-sample", "entry_date"].min()
    if pd.notna(cut):
        fig.add_vline(x=cut, line_dash="dash", annotation_text="out-of-sample")
    st.plotly_chart(fig, width="stretch")
    st.download_button("Download one-day trades", one.to_csv(index=False), "cash_oneday_trades.csv")
