"""Monthly review of which entry conditions lost money. Paper trading only.

The page suggests. It does not change a rule, a stop, or what the bot trades.
"""
import streamlit as st

from core import cloud, entry_context, snapshot, state

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

st.set_page_config(page_title="What went wrong", page_icon="📓", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero("What went wrong", "Closed paper trades, grouped by the conditions at entry.")
st.caption(entry_context.RULE_NOTE)

client = cloud.client()
if not client:
    st.info("This review reads the paper trades in Supabase. Connect that, then open this page again.")
    st.stop()

try:
    raw = client.select("paper_trades", {"order": "id.asc"})
except Exception as exc:
    state.report_error("Paper trades", exc)
    st.stop()

prices = {} if demo else (state.load_prices(False) or {})
if demo:
    st.warning("Demo prices are synthetic, so older trades are not backfilled from them.")
elif prices:
    ids = tuple(t.get("id") for t in raw if isinstance(t, dict))
    if st.session_state.get("_journal_ids") != ids:
        try:
            report = entry_context.remember(client, raw, prices)
            st.session_state["_journal_ids"] = ids
            st.session_state["_journal_report"] = report
        except Exception:
            report = {"saved": "error"}
            st.session_state["_journal_ids"] = ids
            st.session_state["_journal_report"] = report
    else:
        report = st.session_state.get("_journal_report") or {}
    if report.get("saved") == "missing":
        st.info("Entry conditions are not stored yet. Run sql/final2_trend.sql once in the Supabase SQL editor. "
                "The groups below use prices on file for this visit only. Paper trades are unchanged.")
    elif report.get("saved") == "ok" and report.get("filled"):
        st.caption(f"Saved entry conditions for {report['filled']} trade(s).")
    if report.get("left_out"):
        names = ", ".join(str(s) for s in report.get("left_out_symbols") or [] if s)
        st.caption(f"{report['left_out']} trade(s) had no saved price on the entry date and were left out"
                   + (f" ({names[:80]})." if names else "."))

try:
    scored = snapshot.evaluate_paper(raw, prices)
except Exception as exc:
    state.report_error("Scoring paper trades", exc)
    st.stop()
merged = entry_context.with_results(raw, scored)
choices = ["All time", *entry_context.months(merged)]


def _label(key: str) -> str:
    if key == "All time":
        return "All time"
    year, month = key.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"


choice = st.selectbox("Closed in", choices, format_func=_label)
month = None if choice == "All time" else choice
if not any(r.get("status") in ("target", "stop", "trail stop", "expired", "exit signal",
                               "stop (squared off)", "trail stop (squared off)", "target (squared off)")
           for r in merged):
    st.info("No closed paper trades yet. The groups appear after trades have finished.")
entry_context.render_review(entry_context.review(merged, month))
st.caption("Paper trading only. Not investment advice. Past results do not say what will happen next.")
