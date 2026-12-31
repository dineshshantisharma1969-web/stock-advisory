"""Nifty 500 Research Desk - entry point and menu.   Run:  streamlit run Home.py

Clients see only published calls, their risk profile, the track record and market/education pages.
The research desk (scanner, screener, backtest, publishing) appears only after admin login.
"""
import hashlib
import pathlib
import sys

import streamlit as st

# Streamlit Cloud can keep an older copy of the core/ modules in memory after an update, so new pages
# call functions the old modules don't have (AttributeError). Fingerprint core/*.py and, only when the code
# on disk has changed within a running server, drop the cached modules ONCE (under a lock shared by all
# sessions), so the next import loads the new code. The first load of a fresh server never purges.
import threading  # noqa: E402

_core = pathlib.Path(__file__).parent / "core"
_stamp = hashlib.md5(b"".join(p.read_bytes() for p in sorted(_core.glob("*.py")))).hexdigest()[:8]
_lock = getattr(sys, "_desk_reload_lock", None)
if _lock is None:
    _lock = sys._desk_reload_lock = threading.Lock()
with _lock:
    _seen = getattr(sys, "_desk_core_stamp", None)
    if _seen is not None and _seen != _stamp:
        for _m in [m for m in list(sys.modules) if m == "core" or m.startswith("core.")]:
            sys.modules.pop(_m, None)
        st.cache_data.clear()
    sys._desk_core_stamp = _stamp
    import core  # noqa: E402  (imported inside the lock so no session sees a half-loaded package)

    core._stamp = _stamp

from core import state  # noqa: E402

st.set_page_config(page_title="Nifty 500 Research Desk", page_icon="📊", layout="wide")

# Zerodha sends the browser back here after the daily login with ?request_token=...&status=success
_qp = st.query_params
if _qp.get("request_token") and _qp.get("status", "success") == "success":
    from core import kite
    try:
        info = kite.exchange_token(_qp["request_token"])
        st.toast(f"Zerodha connected ({info.get('user_id') or 'ok'}) until 6:00 am tomorrow", icon="✅")
    except Exception as e:
        state.report_error("Zerodha login (token exchange)", e)
    st.query_params.clear()
elif _qp.get("status") and _qp.get("status") != "success":
    st.error(f"Zerodha returned status '{_qp.get('status')}'. Please try Connect Zerodha again.")
    st.query_params.clear()

admin = state.is_admin()


def page(path, title, icon, default=False, url_path=None):
    kwargs = {"url_path": url_path} if url_path else {}
    return st.Page(path, title=title, icon=icon, default=default, **kwargs)


menu = {}
nifty = page("pages/0_NIFTY_Chart.py", "NIFTY Chart", "📈")
gianluca = page("pages/22_Gianluca_Breakouts.py", "Gianluca Breakouts", "📐", url_path="gianluca_breakouts")
natenberg = page("pages/23_Natenberg_Condor.py", "Natenberg Condor", "📉", url_path="natenberg_condor")
if admin:
    menu["Research desk"] = [
        nifty,
        gianluca,
        natenberg,
        page("pages/21_Volume_Profile_Read.py", "Volume profile read", "📊"),
        page("pages/0_Desk_Home.py", "Desk home", "📊", default=True),
        page("pages/1_Fundamental_Ideas.py", "Fundamental ideas", "📈"),
        page("pages/2_Stock_Analysis.py", "Stock analysis", "🔍"),
        page("pages/3_Trading_Ideas.py", "Trading & F&O ideas", "⚡"),
        page("pages/4_Backtest.py", "Backtest", "🧪"),
        page("pages/19_My_Positions.py", "My positions", "📌"),
        page("pages/15_Paper_Trading.py", "Paper trading", "🎮"),
        page("pages/17_EOD_Summary.py", "End of day", "🌇"),
        page("pages/18_What_Went_Wrong.py", "What went wrong", "📓"),
        page("pages/16_Market_Pulse.py", "Market pulse", "🫀"),
        page("pages/14_Client_Profiles.py", "Client profiles", "👥"),
        page("pages/11_Client_Access.py", "Client QR code", "📱"),
    ]
client_pages = [
    page("pages/00_Client_Home.py", "Welcome", "🏠", default=not admin),
    page("pages/12_My_Calls.py", "My calls", "🎯"),
    page("pages/13_Risk_Profile.py", "Risk profile", "🧭"),
    page("pages/8_Track_Record.py", "Track record", "📒"),
]
if not admin:  # admins already have End of day on the research desk; one URL only
    client_pages.append(page("pages/17_EOD_Summary.py", "End of day", "🌇"))
menu["For clients"] = client_pages
menu["Markets"] = [
    *([] if admin else [nifty, gianluca]),
    page("pages/5_Market_Breadth.py", "Market breadth", "🌊"),
    page("pages/6_FII_DII.py", "FII / DII flows", "💰"),
    page("pages/7_Macro.py", "Macro", "🌍"),
    page("pages/9_Q2_Results.py", "Q2 results", "🧾"),
]
menu["Tools"] = [page("pages/10_Personal_Finance.py", "Personal finance", "💼")]

try:
    st.navigation(menu, expanded=True).run()
except (KeyError, ImportError) as e:
    # another session was swapping in new code at that instant; a rerun loads the new modules cleanly
    if not st.session_state.get("_reload_retry"):
        st.session_state["_reload_retry"] = True
        import time
        time.sleep(1)
        st.rerun()
    raise
else:
    st.session_state["_reload_retry"] = False
