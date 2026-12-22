"""Axon monitor (Streamlit): the shell. Design: "Axon — Experience Mockups" plus the spacing and
heading foundation (see ui.py). Screens live in screens.py.

Read-only by design: it reads the ledger that the trading loop writes (prices are refreshed
by Axon every cycle), places no orders, changes no modes and opens no broker connection,
so it cannot use up Angel One's request limits. The kill switch stays in Telegram (/kill).
It listens on 127.0.0.1 only; your phone reaches it through Tailscale (`tailscale serve`),
which only your own signed-in devices can use.

  python -m axon monitor        # http://127.0.0.1:8501

Pages (URL)            web (sidebar)              phone (tab bar: Pulse · Trades · Safety · Reports · Me)
  /                    W1 Mission control         03 Pulse
  /brief               Morning brief              02 Morning brief
  /wrap                Evening wrap               09 Evening wrap
  /trades              Trades                     04 Trades (rails)
  /replay?id=N         W2 Trade replay            05 Trade X-ray
  /safety              Safety                     06 Safety
  /modes               Modes                      07 Modes and the go-live gate
  /alerts              Alerts                     08 Alerts inbox
  /reports             Reports                    Reports hub
  /income              Income                     10 Month-end income
  /me                  Settings                   Me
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
from axon.web import screens, ui, views  # noqa: E402

st.set_page_config(page_title="Axon", page_icon=str(screens.STATIC / "axon-mark.svg"), layout="wide",
                   initial_sidebar_state="auto")
st.markdown(ui.CSS, unsafe_allow_html=True)


def _sidebar() -> None:
    ledger, settings, cal, now = screens._ledger(), load_settings(), screens._calendar(), now_ist()
    with st.sidebar:
        eng = views.engine(ledger, cal, now, settings.cycle_minutes)
        lines = [f"Heartbeat {eng['alive'].astimezone(IST):%H:%M:%S}" if eng["alive"] else "No heartbeat yet",
                 f"Last cycle {eng['cycle'].astimezone(IST):%d %b %H:%M}" if eng["cycle"] else "No cycle yet",
                 "LIVE blocked · paper only" if not settings.static_ip else f"Static IP {settings.static_ip}",
                 f"Updated {now:%H:%M:%S}"]
        st.markdown(ui.engine_card(lines, eng["running"]), unsafe_allow_html=True)
        st.selectbox("Book", ["paper", "live", "test"], key="book",
                     index=["paper", "live", "test"].index(views.active_book(ledger)))


st.logo(str(screens.STATIC / "axon-mark.svg"), size="large")
_sidebar()
page = st.navigation({
    "Today": [
        st.Page(screens.mission_control, title="Mission control", icon=":material/monitor_heart:", default=True),
        st.Page(screens.agents_screen, title="Agents", icon=":material/groups:", url_path="agents"),
        st.Page(screens.brief_screen, title="Morning brief", icon=":material/wb_sunny:", url_path="brief"),
        st.Page(screens.wrap_screen, title="Evening wrap", icon=":material/bedtime:", url_path="wrap"),
    ],
    "Trading": [
        st.Page(screens.trades_screen, title="Trades", icon=":material/view_list:", url_path="trades"),
        st.Page(screens.replay_screen, title="Trade replay", icon=":material/play_arrow:", url_path="replay"),
    ],
    "Safety": [
        st.Page(screens.safety_screen, title="Safety", icon=":material/shield:", url_path="safety"),
        st.Page(screens.modes_screen, title="Modes", icon=":material/tune:", url_path="modes"),
        st.Page(screens.alerts_screen, title="Alerts", icon=":material/notifications:", url_path="alerts"),
    ],
    "Money": [
        st.Page(screens.reports_screen, title="Reports", icon=":material/description:", url_path="reports"),
        st.Page(screens.income_screen, title="Income", icon=":material/payments:", url_path="income"),
        st.Page(screens.me_screen, title="Settings", icon=":material/settings:", url_path="me"),
    ],
})
page.run()
