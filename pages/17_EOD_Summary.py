"""End-of-day P&L and the calls carried into the next session."""
import streamlit as st

from core import eod, state

st.set_page_config(page_title="End of day", page_icon="🌇", layout="wide")
demo = state.sidebar()
state.hero("End of day", "Whether the book made money today, and which calls are still open for the next session.")

px = state.load_prices(demo)
if state.need_data(px):
    st.stop()

try:
    summary = eod.load_summary(px, admin=state.is_admin(), demo=demo)
except Exception as e:
    state.report_error("End-of-day summary", e)
    st.stop()
eod.show(summary)
if state.is_admin():
    st.page_link("pages/18_What_Went_Wrong.py", label="What went wrong — which entry conditions lost money", icon="📓")

# Pullback-book comparison only. It does not change today's P&L figures above.
# Demo prices are synthetic, so they are not used to score the forward-test book.
if state.is_admin() and not demo:
    try:
        from core import cloud, final2_trend, snapshot
        db = cloud.client()
        if db is not None:
            raw = db.select("paper_trades", {"order": "id.asc"})
            dip = [t for t in raw if t.get("book") == final2_trend.DIP_BOOK]
            scored = snapshot.evaluate_paper(dip, px) if dip else []
            final2_trend.render_split(final2_trend.split_trades(final2_trend.with_scores(raw, scored)))
    except Exception as e:
        state.report_error("Final2 trend summary", e)
