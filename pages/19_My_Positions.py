"""Every open position, with live profit and loss. Research desk only.

Reads paper_trades, condor_trades and laptop_positions. Never updates them.
"""
from datetime import datetime, timedelta
from html import escape

import pandas as pd
import streamlit as st

from core import cloud, positions as pos, state

st.set_page_config(page_title="My positions", page_icon="📌", layout="wide")
demo = state.sidebar()
state.require_admin()
state.hero("My positions", "Every open trade in one place, with profit and loss while the market is open.")

st.markdown("""
<style>
.pos-tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 2px 0 14px; }
@media (min-width: 960px) { .pos-tiles { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.pos-tiles .tile p { font-size: .78rem; text-transform: uppercase; letter-spacing: .04em; font-weight: 600; }
.pos-tiles .big { font-size: 1.35rem; font-weight: 800; margin: 2px 0 0; letter-spacing: -.02em; line-height: 1.15; }
.pos-tiles .big.up { color: #4ade80; } .pos-tiles .big.down { color: #f87171; } .pos-tiles .big.flat { color: #f8fafc; }
.pos-card { border-radius: 16px; padding: 14px 14px 12px; margin: 0 0 10px;
  background: rgba(17,26,46,.8); border: 1px solid rgba(148,163,184,.16); }
.pos-top { display: flex; justify-content: space-between; gap: 8px; align-items: flex-start; }
.pos-top h3 { margin: 0; font-size: 1.15rem; color: #f8fafc; }
.pos-meta { color: #94a3b8; font-size: .86rem; margin-top: 2px; }
.pos-pnl { font-size: 1.28rem; font-weight: 800; margin: 8px 0 2px; letter-spacing: -.02em; }
.pos-pnl.up { color: #4ade80; } .pos-pnl.down { color: #f87171; } .pos-pnl.flat { color: #f8fafc; }
.pos-sub { color: #cbd5e1; font-size: .9rem; margin: 0 0 4px; }
.pos-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 12px; margin-top: 8px; }
.pos-grid span { display: block; color: #94a3b8; font-size: .7rem; font-weight: 600;
  text-transform: uppercase; letter-spacing: .04em; }
.pos-grid b { color: #f8fafc; font-weight: 650; font-size: .95rem; }
.pos-note { color: #94a3b8; font-size: .82rem; margin: 8px 0 0; }
.chip-row { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.pill.ok { background: rgba(56,189,248,.15); color: #7dd3fc; }
</style>
""", unsafe_allow_html=True)

_every = timedelta(seconds=60) if pos.market_hours(datetime.now(pos.IST)) else None


def _tone(amount) -> str:
    n = amount or 0
    if n > 0:
        return "up"
    if n < 0:
        return "down"
    return "flat"


def _tile(label: str, value: str, tone: str) -> str:
    return f'<div class="tile"><p>{escape(label)}</p><div class="big {tone}">{escape(value)}</div></div>'


def _card(p) -> str:
    tone = _tone(p.unrealised_pnl)
    bits = [escape(p.book_label), "Long" if p.side == "long" else "Short", f"{pos.qty_text(p.qty)} shares"]
    if p.source == "condor":
        bits = [escape(p.book_label), f"{pos.qty_text(p.qty)} lot size"]
    bits.append(pos.pretty_date(p.entry_date))
    bits.append(pos.days_text(p.days_held) + " held")
    tag = f' {state.pill(escape(p.final2), "up" if "not" not in (p.final2 or "") else "down")}' if p.final2 else ""
    note = f'<p class="pos-note">{escape(p.note)}</p>' if p.note else ""
    readings = getattr(p, "indicators", ()) or ()
    chips = ""
    if readings:
        chips = '<div class="chip-row">' + "".join(state.pill(escape(text), "mid") for text in readings) + "</div>"
    cells = [
        ("Entry", pos.price_text(p.entry)),
        ("Now", pos.price_text(p.price)),
        ("Stop", pos.price_text(p.stop)),
        ("Target", pos.price_text(p.target)),
    ]
    grid = "".join(f"<div><span>{escape(k)}</span><b>{escape(v)}</b></div>" for k, v in cells)
    return (
        '<div class="pos-card">'
        '<div class="pos-top"><div><h3>' + escape(p.symbol) + "</h3>"
        f'<div class="pos-meta">{" · ".join(bits)}</div></div>'
        f'{state.pill(escape(p.status), pos.chip_tone(p.status))}</div>'
        f'<div class="pos-pnl {tone}">{escape(pos.inr(p.unrealised_pnl))} · {escape(pos.pct_text(p.unrealised_pct))}'
        f' · {escape(pos.r_text(p.r_multiple))}</div>'
        f'<div class="pos-sub">Today {escape(pos.inr(p.pnl_today))}{tag}</div>'
        f'<div class="pos-grid">{grid}</div>{chips}{note}</div>'
    )


def _draw(board: pos.Board) -> None:
    if board.demo:
        st.info("Demo data is on. These are sample positions so you can see the page. They are not your trades.")
    if board.banner:
        st.warning(board.banner)
    st.caption(board.as_of_text)
    if board.laptop_note:
        st.info(board.laptop_note)
    t = board.totals
    tiles = [
        ("Open P&L today", pos.inr(t.open_pnl_today), _tone(t.open_pnl_today)),
        ("Total open P&L", pos.inr(t.open_pnl), _tone(t.open_pnl)),
        ("Booked this month", pos.inr(t.booked_month), _tone(t.booked_month)),
        ("Booked since start", pos.inr(t.booked_all), _tone(t.booked_all)),
        ("Open positions", str(t.open_count), "flat"),
        ("Capital at risk", pos.inr(t.capital_at_risk, signed=False), "flat"),
    ]
    st.markdown('<div class="pos-tiles">' + "".join(_tile(*item) for item in tiles) + "</div>", unsafe_allow_html=True)
    st.caption("Today is the move since the previous close. A trade opened today shows its full open result. "
               "Total open is since entry, using the same fill as Paper trading. "
               "Capital at risk is the gap from the price down to the stop (up to the stop for a short), and never below zero. "
               "The condor shows its known maximum loss. R uses the stop you started with.")

    st.subheader("By book")
    if board.books:
        frame = pd.DataFrame([{
            "Book": b.book_label,
            "Open": b.open_count,
            "Open P&L": pos.inr(b.open_pnl),
            "Today": pos.inr(b.open_pnl_today),
            "Booked this month": pos.inr(b.booked_month),
            "Booked since start": pos.inr(b.booked_all),
            "At risk": pos.inr(b.capital_at_risk, signed=False),
        } for b in board.books])
        st.dataframe(frame, hide_index=True, width="stretch")
    else:
        st.caption("No books to summarise yet.")

    st.subheader("Open trades")
    if not board.positions:
        st.info("No open positions right now. Closed trades still count in the booked figures above.")
    else:
        st.markdown("".join(_card(p) for p in board.positions), unsafe_allow_html=True)
    if pos.market_hours(datetime.now(pos.IST)):
        st.caption("This page refreshes every minute until 3:30 pm IST.")
    else:
        st.caption("The market is closed, so this page stays still. It refreshes every minute from 9:15 am to 3:30 pm IST.")


@st.fragment(run_every=_every)
def _board(demo=demo):
    now = datetime.now(pos.IST)
    open_now = pos.market_hours(now)
    if st.session_state.get("_pos_mkt") != open_now and st.session_state.get("_pos_booted"):
        st.session_state["_pos_mkt"] = open_now
        st.rerun()
    st.session_state["_pos_mkt"] = open_now
    st.session_state["_pos_booted"] = True
    if demo:
        _draw(pos.sample_board(now))
        return
    client = cloud.client()
    if client is None:
        st.info("My positions reads your trades from Supabase. Connect Supabase to see them.")
        return
    try:
        board = pos.load(client, state.load_prices(False), now=now)
    except Exception as exc:
        state.report_error("My positions", exc)
        return
    _draw(board)


_board()
