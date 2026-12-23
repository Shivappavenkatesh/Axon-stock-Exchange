"""Axon monitor (Streamlit): the shell. Design: "Axon — Experience Mockups" plus the spacing and
heading foundation (see ui.py). Screens live in screens.py.

Read-only by design: it reads the ledger that the trading loop writes (prices are refreshed
by Axon every cycle), places no orders, changes no modes and opens no broker connection,
so it cannot use up Angel One's request limits. The kill switch stays in Telegram (/kill).
It listens on 127.0.0.1 only; your phone reaches it through Tailscale (`tailscale serve`),
which only your own signed-in devices can use.

  python -m axon monitor        # http://127.0.0.1:8501

Shell (Figma W01-W07): sidebar Home · Trades · Positions · Safety · Agents · Reports · Learning ·
Settings with the PAPER note, and a top bar with search, the market and book pills and "Stop new
trades" (a link to the Telegram commands). The screens are in pages.py and screens.py.

Pages (URL)            web (sidebar)              phone (tab bar: Home · Trades · Positions · Safety · More)
  /                    Home                       Home: today's buys and sells
  /trades?id=N         Trades + trade detail      Trades
  /positions           Positions                  Positions
  /stock?symbol=X      (from a stock)             Stock chart with B/S markers
  /safety              Safety                     Safety
  /agents              Agents                     More › Agents
  /learning            Learning                   More › Strategies
  /reports /brief /wrap /alerts /income           More › …
  /modes /me           Modes (LIVE readiness), Settings
  /replay?id=N         (from a trade)             Full trade replay
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

SRC = Path(__file__).resolve().parents[2]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from axon.clock import now_ist  # noqa: E402
from axon.config import load_settings  # noqa: E402
from axon.web import screens, ui, views  # noqa: E402

st.set_page_config(page_title="Axon", page_icon=str(screens.STATIC / "axon-a.svg"), layout="wide",
                   initial_sidebar_state="auto")
st.markdown(ui.CSS, unsafe_allow_html=True)

# Which sidebar item lights up for each page (hidden pages light up their parent).
ACTIVE = {"": "home", "trades": "trades", "replay": "trades", "positions": "positions", "stock": "positions",
          "safety": "safety", "agents": "agents", "reports": "reports", "brief": "reports", "wrap": "reports",
          "alerts": "reports", "income": "reports", "learning": "learning", "modes": "settings", "me": "settings",
          "more": "settings"}


@st.cache_data(ttl=3600)
def _search_names() -> list:
    return views.universe_symbols(load_settings())


def _search_options() -> list:
    ledger, now = screens._ledger(), now_ist()
    book = screens._book()
    mine = {h["symbol"] for h in views.positions(ledger, book, now)}
    mine |= {r["symbol"] for r in views.day_trades(ledger, book, now, period="Month")}
    return sorted(mine) + [s for s in _search_names() if s not in mine]


def _go() -> None:
    pick = st.session_state.get("search")
    if pick:
        st.session_state["goto"] = pick
    st.session_state["search"] = None


def _topbar() -> None:
    """Search (left) and the market, book and stop pills (right), as on every Figma web frame."""
    ledger, settings, cal, now = screens._ledger(), load_settings(), screens._calendar(), now_ist()
    eng = views.engine(ledger, cal, now, settings.cycle_minutes)
    with st.container(key="web_topbar", horizontal=True, vertical_alignment="center",
                      horizontal_alignment="distribute"):
        st.selectbox("Search a stock or a trade", _search_options(), index=None, key="search", on_change=_go,
                     placeholder="Search a stock or a trade", label_visibility="collapsed", width=380)
        st.markdown(ui.topbar_right(f"{eng['market'].capitalize()} · {now:%H:%M}", eng["in_session"],
                                    screens._book()), unsafe_allow_html=True, width="content")


stock_page = st.Page(screens.stock_screen, title="Stock", url_path="stock")
page = st.navigation([
    st.Page(screens.home_screen, title="Home", default=True),
    st.Page(screens.trades_screen, title="Trades", url_path="trades"),
    st.Page(screens.positions_screen, title="Positions", url_path="positions"),
    st.Page(screens.safety_screen, title="Safety", url_path="safety"),
    st.Page(screens.agents_screen, title="Agents", url_path="agents"),
    st.Page(screens.reports_screen, title="Reports", url_path="reports"),
    st.Page(screens.learning_screen, title="Learning", url_path="learning"),
    st.Page(screens.me_screen, title="Settings", url_path="me"),
    stock_page,
    st.Page(screens.replay_screen, title="Trade replay", url_path="replay"),
    st.Page(screens.more_screen, title="More", url_path="more"),
    st.Page(screens.brief_screen, title="Morning brief", url_path="brief"),
    st.Page(screens.wrap_screen, title="Evening wrap", url_path="wrap"),
    st.Page(screens.alerts_screen, title="Alerts", url_path="alerts"),
    st.Page(screens.income_screen, title="Income", url_path="income"),
    st.Page(screens.modes_screen, title="Modes", url_path="modes"),
], position="hidden")
with st.sidebar:
    st.markdown(ui.sidebar(ACTIVE.get(page.url_path, ""), screens._book()), unsafe_allow_html=True)
_topbar()
goto = st.session_state.pop("goto", None)
if goto:
    st.switch_page(stock_page, query_params={"symbol": goto})
page.run()
