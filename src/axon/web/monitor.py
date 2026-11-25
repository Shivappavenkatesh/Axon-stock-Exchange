"""Axon monitor (Streamlit), styled on the "Axon — Experience Mockups" Figma artboards.

Read-only by design: it reads the ledger that the trading loop writes (prices are refreshed
by Axon every cycle), places no orders, changes no modes and opens no broker connection,
so it cannot use up Angel One's request limits. The kill switch stays in Telegram (/kill).
It listens on 127.0.0.1 only; your phone reaches it through Tailscale (`tailscale serve`),
which only your own signed-in devices can use.

  python -m axon monitor        # http://127.0.0.1:8501

Screens (one code path for web and phone; columns stack under 640 px):
  Mission control   W1 on the web, 03 Pulse on a phone: book orb, value per unit with brake
                    bands, today, positions on rails, live cycle feed, status strip
  Trades            04 Trades: live positions on rails, today's timeline, history, price moves
  Safety            06 Safety: kill switch state, brake ladder, intraday daily stop, checks
  Reports           performance against the Nifty 50, allocation, orders, alerts
Later (designed, not built yet): Trade replay (W2), Modes and the go-live gate, Income.
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from axon.clock import IST, now_ist  # noqa: E402
from axon.config import load_settings  # noqa: E402
from axon.web import ui, views  # noqa: E402
from axon.web.screens import (REFRESH, STATIC, _calendar, _html, _ledger, mission_control,  # noqa: E402
                              reports_screen, safety_screen, trades_screen)

st.set_page_config(page_title="Axon", page_icon=str(STATIC / "axon-mark.svg"), layout="wide",
                   initial_sidebar_state="auto")
st.markdown(ui.CSS, unsafe_allow_html=True)


# ---------------------------------------------------------------------- shell
def _sidebar() -> None:
    ledger, settings, cal, now = _ledger(), load_settings(), _calendar(), now_ist()
    with st.sidebar:
        eng = views.engine(ledger, cal, now, settings.cycle_minutes)
        lines = [f"Heartbeat {eng['alive'].astimezone(IST):%H:%M:%S}" if eng["alive"] else "No heartbeat yet",
                 f"Last cycle {eng['cycle'].astimezone(IST):%d %b %H:%M}" if eng["cycle"] else "No cycle yet",
                 "LIVE blocked · paper only" if not settings.static_ip else f"Static IP {settings.static_ip}",
                 f"Updated {now:%H:%M:%S} · every {REFRESH}"]
        _html(ui.engine_card(lines, eng["running"]))
        st.selectbox("Book", ["paper", "live", "test"], key="book",
                     index=["paper", "live", "test"].index(views.active_book(ledger)))
        st.caption("Axon monitor · read-only. Orders come only from Axon's rules; the kill switch is /kill "
                   "in Telegram.")


st.logo(str(STATIC / "axon-mark.svg"), size="large")
_sidebar()
page = st.navigation([
    st.Page(mission_control, title="Mission control", icon=":material/monitor_heart:", default=True),
    st.Page(trades_screen, title="Trades", icon=":material/view_list:", url_path="trades"),
    st.Page(safety_screen, title="Safety", icon=":material/shield:", url_path="safety"),
    st.Page(reports_screen, title="Reports", icon=":material/description:", url_path="reports"),
])
page.run()
