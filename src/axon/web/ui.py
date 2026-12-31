"""Axon v2 design system for the Streamlit monitor.

Source: the Figma page "Axon v2 — End-to-end (MVP + Scalable)" (calm, buy and sell first;
Groww-inspired layout with Axon's own colours). The tokens match the Figma variables
"Axon / Color"; Dark mode is the default (THEMES below), Light mode is AXON_MONITOR_THEME=light.
Light values:

  page #F5F6F8 · surface #FFFFFF · subtle #ECEEF2 · line #E7E9EE · text #111827 · muted #4B5563
  gain #047857 · loss #C81E1E · brand #4F46E5 · warn #B45309   (v3 "accessible" tokens, 23 Dec 2026)
  parts: core indigo #4F46E5 · swing teal #0891B2 · intraday amber #D97706
  type   Inter for everything; numbers use tabular figures so columns line up

v3 (Figma "v3 · Components (accessible)"): 44 px tap targets, 13 px+ labels, contrast >= 4.5:1;
the light tokens above are the v3 values, the dark ones are unchanged. Rules carried over from v1:
  - no text smaller than body-sm (14 px);
  - words use Text or Muted; Faint is for lines and decorations only;
  - colour is never the only signal: P&L carries a sign, BUY and SELL are words, chips carry words;
  - green is only for gains and buys, red only for losses and sells.

Spacing and heading sizes are tokens (CSS variables) with a desktop and a phone scale; under
640 px the phone scale replaces the desktop one, so one page serves the web and the phone.
Components are small functions returning HTML; screens compose them. Every value put into
HTML goes through `esc`.
"""

from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------- colour tokens
# Two themes with the Figma variables' Light and Dark values. AXON_MONITOR_THEME (dark, the
# default, or light) picks one when the monitor starts; Streamlit's own widgets get the same
# colours from streamlit_theme_args().
THEMES = {
    "light": {"ink": "#F5F6F8", "surface": "#FFFFFF", "raised": "#ECEEF2", "line": "#E7E9EE", "text": "#111827",
              "muted": "#4B5563", "faint": "#9CA3AF", "profit": "#047857", "loss": "#C81E1E", "brand": "#4F46E5",
              "brake": "#B45309", "swing": "#0891B2", "intraday": "#D97706", "lab": "#7C3AED",
              "gain_tint": "#E6F6EF", "loss_tint": "#FDEEEE", "brand_tint": "#EEF0FF", "warn_tint": "#FDF4E3",
              "hover": "#FAFAFB", "selected": "#F7F7FF", "selected_line": "#D9DBFF", "warn_line": "#F3D9A8",
              "bar": "rgba(255,255,255,.97)", "shadow": "0 1px 2px rgba(17,24,39,.04)"},
    "dark": {"ink": "#0B0F19", "surface": "#151B27", "raised": "#1E2533", "line": "#273142", "text": "#F3F4F6",
             "muted": "#9AA3B2", "faint": "#6B7586", "profit": "#2CC28F", "loss": "#F06A70", "brand": "#8B93FF",
             "brake": "#F0A54A", "swing": "#22D3EE", "intraday": "#FBBF24", "lab": "#A78BFA",
             "gain_tint": "#0F2A21", "loss_tint": "#2E1618", "brand_tint": "#1F2250", "warn_tint": "#2C2210",
             "hover": "#1A2130", "selected": "#1A1F3A", "selected_line": "#33377A", "warn_line": "#5A4320",
             "bar": "rgba(21,27,39,.97)", "shadow": "0 1px 2px rgba(0,0,0,.35)"},
}
THEME = os.getenv("AXON_MONITOR_THEME", "dark").strip().lower()
if THEME not in THEMES:
    THEME = "dark"
_P = THEMES[THEME]

INK = _P["ink"]          # page background (name kept from v1: "the colour behind everything")
SURFACE = _P["surface"]  # cards
RAISED = _P["raised"]    # subtle fills: tracks, tiles, segmented controls
LINE = _P["line"]
TEXT = _P["text"]
MUTED = _P["muted"]      # 4.8:1 on its surface
FAINT = _P["faint"]      # decoration only (fails AA as text)
PROFIT = _P["profit"]    # gains and buys
LOSS = _P["loss"]        # losses and sells
BRAND = _P["brand"]
BRAKE = _P["brake"]      # warnings and brakes
CORE = BRAND
SWING = _P["swing"]
INTRADAY = _P["intraday"]
LAB = _P["lab"]

GAIN_TINT, LOSS_TINT, BRAND_TINT, WARN_TINT = _P["gain_tint"], _P["loss_tint"], _P["brand_tint"], _P["warn_tint"]


def streamlit_theme_args() -> List[str]:
    """`streamlit run` flags that give Streamlit's own widgets the monitor's colours."""
    font = f"Inter:{FONTS_URL}"
    return [f"--theme.base={THEME}", f"--theme.primaryColor={BRAND}", f"--theme.backgroundColor={INK}",
            f"--theme.secondaryBackgroundColor={SURFACE}", f"--theme.textColor={TEXT}",
            f"--theme.borderColor={LINE}", f"--theme.font={font}", f"--theme.headingFont={font}",
            f"--theme.codeFont={font}", f"--theme.sidebar.backgroundColor={SURFACE}"]


PART_COLOUR = {"core": CORE, "swing": SWING, "intraday": INTRADAY}
MODE_COLOUR = {"PAPER": BRAND, "LIVE": LOSS, "TEST": BRAKE, "OFF": MUTED}

# ---------------------------------------------------------------------- spacing and type tokens
SPACE_DESKTOP = {"3xs": 4, "xxs": 6, "xs": 8, "sm": 12, "md": 16, "lg": 20, "xl": 24, "xxl": 32, "3xl": 40,
                 "4xl": 48, "5xl": 64, "6xl": 80, "7xl": 96, "8xl": 128}
SPACE_MOBILE = {"3xs": 4, "xxs": 6, "xs": 8, "sm": 12, "md": 16, "lg": 16, "xl": 16, "xxl": 24, "3xl": 32,
                "4xl": 32, "5xl": 40, "6xl": 48, "7xl": 64, "8xl": 80}
TYPE_DESKTOP = {"display-1": 96, "display-2": 64, "h1": 48, "h2": 40, "h3": 32, "h4": 28, "h5": 24, "h6": 20,
                "body-md": 18, "body": 16, "body-sm": 14}
TYPE_MOBILE = {"display-1": 48, "display-2": 40, "h1": 32, "h2": 28, "h3": 24, "h4": 22, "h5": 20, "h6": 18,
               "body-md": 18, "body": 16, "body-sm": 14}
RADIUS = {"0": 0, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "full": 999}
MOBILE_MAX = 640

FONTS_URL = "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap"


def _vars(space: dict, type_: dict) -> str:
    return " ".join([f"--s-{k}:{v}px;" for k, v in space.items()] + [f"--t-{k}:{v}px;" for k, v in type_.items()])


RADIUS_VARS = " ".join(f"--r-{k}:{v}px;" for k, v in RADIUS.items())


def esc(value) -> str:
    return html.escape(str(value), quote=True)


# ---------------------------------------------------------------------- formatting
def inr(v: float, decimals: int = 0, sign: bool = False) -> str:
    """Indian grouping: ₹10,24,860."""
    neg = v < 0
    whole, _, frac = f"{abs(v):.{decimals}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    out = f"₹{whole}" + (f".{frac}" if frac else "")
    if neg:
        return "−" + out
    return ("+" + out) if sign and v > 0 else out


def lakh(v: float) -> str:
    """Short form for small tiles: ₹6.15L, ₹1.02Cr."""
    a = abs(v)
    s = f"₹{a / 1e7:.2f}Cr" if a >= 1e7 else f"₹{a / 1e5:.2f}L" if a >= 1e5 else inr(a)
    return ("−" if v < 0 else "") + s


def pct(v: Optional[float], decimals: int = 2) -> str:
    return "—" if v is None else f"{v:+.{decimals}f}%".replace("-", "−")


def tone(v: float) -> str:
    return PROFIT if v > 0 else LOSS if v < 0 else TEXT


def _alpha(hex_colour: str, a: float) -> str:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{a})"


# ---------------------------------------------------------------------- global CSS
CSS = f"""
<style>
@import url('{FONTS_URL}');
:root {{
  --ink:{INK}; --surface:{SURFACE}; --raised:{RAISED}; --line:{LINE}; --text:{TEXT}; --muted:{MUTED};
  --faint:{FAINT}; --profit:{PROFIT}; --loss:{LOSS}; --brand:{BRAND}; --brake:{BRAKE}; --core:{CORE};
  --swing:{SWING}; --intraday:{INTRADAY}; --gain-tint:{GAIN_TINT}; --loss-tint:{LOSS_TINT};
  --brand-tint:{BRAND_TINT}; --warn-tint:{WARN_TINT}; --hover:{_P['hover']}; --selected:{_P['selected']};
  --selected-line:{_P['selected_line']}; --warn-line:{_P['warn_line']}; --bar:{_P['bar']};
  color-scheme:{THEME};
  --head:'Inter',system-ui,sans-serif; --body:'Inter',system-ui,sans-serif; --mono:'Inter',system-ui,sans-serif;
  {RADIUS_VARS}
  {_vars(SPACE_DESKTOP, TYPE_DESKTOP)}
  --gutter:var(--s-lg);   /* one gap between every card, row and column: 20 px desktop, 16 px phone */
  --inset:var(--s-lg);    /* padding inside every card */
  --stack:var(--s-sm);    /* gap between items inside a card */
  --shadow:{_P['shadow']};
}}
@media (max-width:{MOBILE_MAX}px) {{ :root {{ {_vars(SPACE_MOBILE, TYPE_MOBILE)} }} }}

html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {{ background:var(--ink); color:var(--text);
  font-family:var(--body); font-size:var(--t-body); font-variant-numeric:tabular-nums; }}
[data-testid="stHeader"] {{ background:transparent; }}
[data-testid="stToolbar"], [data-testid="stDecoration"], #MainMenu, footer {{ display:none !important; }}
[data-testid="stSidebar"] {{ background:var(--surface); border-right:1px solid var(--line); }}
[data-testid="stSidebarNav"] a {{ border-radius:var(--r-sm); padding:var(--s-xs) var(--s-sm); }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background:var(--brand-tint); }}
[data-testid="stSidebarNav"] a span {{ color:var(--muted); font-size:var(--t-body-sm); font-weight:500; }}
[data-testid="stSidebarNav"] a[aria-current="page"] span {{ color:var(--brand); font-weight:600; }}
[data-testid="stSidebarNavSeparator"] {{ border-color:var(--line); }}
[data-testid="stNavSectionHeader"] {{ color:var(--faint); }}
.block-container {{ padding:var(--s-xl) var(--s-xxl) var(--s-5xl); max-width:1480px; }}
[data-testid="stMain"] [data-testid="stVerticalBlock"] {{ gap:var(--gutter) !important; }}
[data-testid="stHorizontalBlock"] {{ gap:var(--gutter) !important; align-items:stretch !important; }}
/* equal heights: every column fills the row, and its last card fills the column */
[data-testid="stColumn"] > [data-testid="stVerticalBlock"] {{ height:100%; }}
[data-testid="stColumn"] > [data-testid="stVerticalBlock"] > :last-child {{ flex:1 1 auto; }}
[data-testid="stColumn"] > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:last-child
  :is([data-testid="stMarkdown"], [data-testid="stMarkdown"] > div, [data-testid="stMarkdownContainer"]) {{ height:100%; }}
[data-testid="stColumn"] [data-testid="stMarkdownContainer"] > .ax-card:last-child {{ height:100%; }}
[data-testid="stMarkdownContainer"] > :last-child {{ margin-bottom:0; }}
[data-testid="stExpander"] {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); }}
[data-testid="stExpander"] details {{ border-radius:var(--r-lg); }}
[data-testid="stDataFrame"] {{ border:1px solid var(--line); border-radius:var(--r-md); overflow:hidden; }}
[data-testid="stAlert"] > div {{ background:var(--surface) !important; border:1px solid var(--line);
  border-radius:var(--r-md); color:var(--muted) !important; padding:var(--s-sm) var(--s-md); }}
[data-testid="stAlert"] p {{ color:var(--muted); font-size:var(--t-body-sm); }}
[data-testid="stTabs"] [data-baseweb="tab-highlight"] {{ border-radius:var(--r-full); background:var(--brand); }}
[class*="st-key-card"] {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
  padding:var(--inset); gap:var(--stack) !important; box-shadow:var(--shadow); }}
:focus-visible {{ outline:2px solid var(--brand) !important; outline-offset:2px; }}

/* type roles */
[data-testid="stMarkdownContainer"] .ax-title {{ font:700 var(--t-h4)/1.15 var(--head); letter-spacing:-.01em;
  color:var(--text); margin:0; }}
.ax-display {{ font:700 var(--t-h3)/1.1 var(--mono); letter-spacing:-.02em; }}
.ax-h {{ font:600 var(--t-body)/1.35 var(--body); color:var(--text); }}
.ax-num {{ font:700 var(--t-h5)/1.2 var(--mono); letter-spacing:-.01em; }}
.ax-body {{ font:400 var(--t-body-sm)/1.55 var(--body); color:var(--text); }}
.ax-note {{ font:400 var(--t-body-sm)/1.45 var(--body); color:var(--muted); margin-top:var(--s-3xs); }}
.ax-eyebrow {{ font:600 var(--t-body-sm) var(--body); color:var(--muted); letter-spacing:.04em;
  text-transform:uppercase; }}
.ax-mono {{ font-family:var(--mono); font-variant-numeric:tabular-nums; }}
.ax-sub {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); margin-top:var(--s-3xs); }}
.ax-gain {{ color:var(--profit); }} .ax-loss {{ color:var(--loss); }} .ax-muted {{ color:var(--muted); }}

/* layout pieces */
.ax-head {{ display:flex; justify-content:space-between; align-items:flex-end; gap:var(--s-md); flex-wrap:wrap; }}
.ax-pills {{ display:flex; gap:var(--s-xs); flex-wrap:wrap; align-items:center; }}
.ax-pill {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-full);
  padding:var(--s-3xs) var(--s-sm); display:flex; gap:var(--s-xs); align-items:center;
  font:500 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-pill b {{ font:600 var(--t-body-sm) var(--body); }}
.ax-pill.ok {{ background:var(--gain-tint); border-color:transparent; color:var(--profit); }}
.ax-pill.alarm {{ background:var(--loss-tint); border-color:transparent; color:var(--loss); font-weight:600; }}
.ax-pill.warn {{ background:var(--warn-tint); border-color:transparent; color:var(--brake); font-weight:600; }}
.ax-banner {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--s-md) var(--inset);
  display:flex; justify-content:space-between; align-items:center; gap:var(--stack); flex-wrap:wrap;
  font:500 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-banner.alarm {{ background:var(--loss-tint); border-color:transparent; color:var(--loss); font-weight:600; }}
.ax-banner.warn {{ background:var(--warn-tint); border-color:var(--warn-line); color:var(--text); }}
.ax-row {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm); flex-wrap:wrap; }}
.ax-stack {{ display:grid; gap:var(--gutter); }}
.ax-grid {{ display:grid; gap:var(--gutter); grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));
  align-items:stretch; }}
.ax-grid.four {{ grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr)); }}
.ax-grid > * {{ height:100%; }}
.ax-card {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--inset);
  display:flex; flex-direction:column; gap:var(--stack); box-shadow:var(--shadow); }}
.ax-card, [class*="st-key-card"] {{ min-width:0; }}
.ax-card > .ax-card-body {{ min-width:0; flex:1 1 auto; display:flex; flex-direction:column; gap:var(--stack); }}
.ax-chip {{ display:inline-flex; align-items:center; gap:var(--s-xxs); padding:2px var(--s-sm);
  border-radius:var(--r-full); font:600 var(--t-body-sm) var(--body); letter-spacing:.02em; white-space:nowrap; }}
.ax-chip i {{ width:6px; height:6px; border-radius:50%; display:inline-block; }}
.ax-side {{ display:inline-block; padding:3px 10px; border-radius:var(--r-sm); font:700 var(--t-body-sm) var(--body);
  letter-spacing:.03em; }}
.ax-side.buy {{ background:var(--gain-tint); color:var(--profit); }}
.ax-side.sell {{ background:var(--loss-tint); color:var(--loss); }}
[data-testid="stMarkdownContainer"] a.ax-link {{ color:var(--brand); text-decoration:none;
  font:600 var(--t-body-sm) var(--body); white-space:nowrap; }}
[data-testid="stMarkdownContainer"] a.ax-link:hover {{ text-decoration:underline; }}
[data-testid="stMarkdownContainer"] a:has(> .ax-card) {{ color:inherit; text-decoration:none; }}
[data-testid="stMarkdownContainer"] :is(a.r, a.ax-pos, .ax-tl > a) {{ color:var(--text); text-decoration:none; }}
[data-testid="stMarkdownContainer"] a.ax-pos:hover {{ background:var(--hover); }}

/* KPI cards (one big number each) */
.ax-kpis {{ display:grid; gap:var(--s-md); grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr)); }}
.ax-kpi {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--s-md) var(--s-lg);
  box-shadow:var(--shadow); min-width:0; }}
.ax-kpi .l {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-kpi .v {{ font:700 var(--t-h5)/1.25 var(--mono); margin:var(--s-3xs) 0; letter-spacing:-.01em; overflow-wrap:anywhere; }}
.ax-kpi .s {{ font:500 var(--t-body-sm) var(--body); color:var(--muted); }}

/* the buys-and-sells table: every row is a link to its trade */
.ax-ttw {{ container-type:inline-size; overflow-x:auto; min-width:0; }}
.ax-tt {{ display:grid; min-width:0; }}
.ax-tt > .r {{ display:grid; grid-template-columns:var(--cols); gap:var(--s-sm); align-items:center; min-width:0;
  padding:10px var(--s-sm); border-bottom:1px solid var(--line); color:var(--text); text-decoration:none;
  font:400 var(--t-body-sm) var(--body); border-radius:var(--r-sm); }}
.ax-tt > a.r:hover {{ background:var(--hover); }}
.ax-tt > .r.sel {{ background:var(--selected); outline:1px solid var(--selected-line); }}
.ax-tt > .r:last-child {{ border-bottom:none; }}
.ax-tt > .r.h {{ padding:6px var(--s-sm); font:500 var(--t-body-sm) var(--body); color:var(--faint); border-bottom:1px solid var(--line);
  text-transform:uppercase; letter-spacing:.03em; }}
.ax-tt .R {{ text-align:right; }}
.ax-tt .m {{ color:var(--muted); }}
.ax-tt .sym {{ font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ax-tt .r > span {{ min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ax-tt .res {{ font-weight:600; }}
.ax-tt .r > span.when {{ white-space:normal; line-height:1.25; }}   /* "22/12 14:45" wraps to two lines */
@container (max-width:700px) {{ .ax-tt > .r {{ grid-template-columns:var(--cols-n); }} .ax-tt .o {{ display:none; }} }}

/* phone trade rows */
.ax-tl > a, .ax-tl > div {{ display:grid; grid-template-columns:auto 1fr auto; gap:var(--s-sm); align-items:center;
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
.ax-tl > :last-child {{ border-bottom:none; }}
.ax-tl > a > div, .ax-tl > div > div {{ min-width:0; }}
.ax-tl .sym {{ font:600 var(--t-body) var(--body); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ax-tl .d {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-tl .a {{ font:600 var(--t-body-sm) var(--mono); text-align:right; }}
.ax-tl .res {{ font:500 var(--t-body-sm) var(--body); text-align:right; }}

/* filter pills (links, so the choice lives in the address) */
.ax-filters {{ display:flex; gap:var(--s-xs); flex-wrap:wrap; align-items:center; }}
.ax-filters a {{ padding:6px var(--s-sm); border-radius:var(--r-full); border:1px solid var(--line); background:var(--surface);
  color:var(--text); text-decoration:none; font:500 var(--t-body-sm) var(--body); white-space:nowrap; }}
.ax-filters a.on {{ background:var(--text); border-color:var(--text); color:var(--surface); }}
.ax-seg {{ display:inline-flex; gap:2px; padding:4px; background:var(--raised); border-radius:var(--r-md); }}
.ax-seg a {{ padding:6px 14px; border-radius:var(--r-sm); color:var(--muted); text-decoration:none;
  font:500 var(--t-body-sm) var(--body); }}
.ax-seg a.on {{ background:var(--surface); color:var(--text); font-weight:600; box-shadow:var(--shadow); }}

.ax-legend {{ display:grid; gap:var(--s-sm); margin-top:var(--s-xs); }}
.ax-legend .lab {{ display:flex; gap:var(--s-xs); align-items:center; font:500 var(--t-body-sm) var(--body); }}
.ax-legend .val {{ white-space:nowrap; font:500 var(--t-body-sm) var(--mono); }}
.ax-legend .m {{ font:600 var(--t-body-sm) var(--body); margin-left:var(--s-xs); }}
.ax-dot {{ width:8px; height:8px; border-radius:50%; display:inline-block; flex:none; }}

.ax-orb {{ display:flex; justify-content:center; margin:var(--s-sm) 0 var(--s-xs); }}
.ax-orb svg {{ width:220px; height:220px; max-width:100%; }}

.ax-tiles {{ display:grid; gap:var(--s-sm); }}
.ax-tile {{ background:var(--ink); border:1px solid var(--line); border-radius:var(--r-md);
  padding:var(--s-sm) var(--s-md); min-width:0; height:100%; }}
.ax-tile .l {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-tile .v {{ font:700 var(--t-h6) var(--mono); margin:var(--s-3xs) 0; overflow-wrap:anywhere; }}
.ax-tile .s {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}

.ax-strip {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--stack); }}
.ax-strip > div {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-md);
  padding:var(--s-sm) var(--s-md); }}
.ax-strip .l {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-strip .v {{ font:600 var(--t-body-sm) var(--body); margin-top:var(--s-3xs); }}

.ax-pos {{ display:grid; grid-template-columns:minmax(0,1.3fr) minmax(0,.7fr) minmax(0,1fr) minmax(0,.9fr) minmax(0,2fr)
  minmax(0,.9fr) minmax(0,1fr); align-items:center; gap:var(--s-sm); border-radius:var(--r-sm);
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
.ax-pos:last-child {{ border-bottom:none; }}
.ax-pos.h {{ padding:var(--s-xs) 0 var(--s-3xs); font:500 var(--t-body-sm) var(--body); color:var(--faint);
  text-transform:uppercase; letter-spacing:.03em; }}
.ax-pos > * {{ min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ax-pos .sym {{ font:600 var(--t-body-sm) var(--body); }}
.ax-pos .why {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-pos .q {{ font:400 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-pos .n {{ font:600 var(--t-body-sm) var(--mono); }}
.ax-pos .R {{ text-align:right; }}
.ax-pos svg {{ width:100%; height:26px; display:block; }}
.ax-table {{ width:100%; border-collapse:collapse; font:400 var(--t-body-sm) var(--body); }}
.ax-table th {{ text-align:left; padding:6px var(--s-xs); font:500 var(--t-body-sm) var(--body); color:var(--faint);
  border-bottom:1px solid var(--line); white-space:nowrap; text-transform:uppercase; letter-spacing:.03em; }}
.ax-table td {{ padding:var(--s-xs); border-bottom:1px solid var(--line); vertical-align:top; }}
.ax-table tr:last-child td {{ border-bottom:none; }}

.ax-band {{ background:var(--ink); border:1px solid var(--line); border-radius:var(--r-md);
  padding:var(--s-sm) var(--s-md); display:flex; gap:var(--s-sm); align-items:center; flex-wrap:wrap; }}
.ax-band b {{ font:600 var(--t-body-sm) var(--body); }}
.ax-bar {{ flex:1; min-width:120px; height:8px; background:var(--raised); border-radius:var(--r-full); overflow:hidden; }}
.ax-bar > div {{ height:100%; border-radius:var(--r-full); }}
.ax-card-body > .ax-bar {{ flex:none; }}   /* in a card's column, flex:1 would make the bar tall */
.ax-split {{ display:flex; gap:3px; height:12px; border-radius:var(--r-xs); overflow:hidden; }}

.ax-feed {{ display:grid; }}
.ax-feed > div {{ display:grid; grid-template-columns:52px 12px 1fr; gap:var(--s-sm); padding:var(--s-xs) 0; }}
.ax-feed .t {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-feed .d {{ width:8px; height:8px; border-radius:50%; margin-top:6px; }}
.ax-feed .h {{ font:600 var(--t-body-sm) var(--body); }}
.ax-feed .s {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-ecg svg {{ width:100%; height:36px; display:block; }}

.ax-next > div {{ display:flex; gap:var(--s-sm); align-items:center; padding:var(--s-3xs) 0; font:400 var(--t-body-sm) var(--body); }}
.ax-next .t {{ background:var(--brand-tint); color:var(--brand); border-radius:var(--r-full); padding:2px 10px;
  font:600 var(--t-body-sm) var(--mono); flex:none; }}

.ax-rules > div {{ display:grid; grid-template-columns:1fr auto; gap:var(--s-sm); align-items:center; padding:var(--s-xs) 0;
  border-bottom:1px solid var(--line); }}
.ax-rules > div:last-child {{ border-bottom:none; }}
.ax-rules .n {{ font:600 var(--t-body-sm) var(--body); }}
.ax-rules .s {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}

.ax-ladder > div {{ display:grid; grid-template-columns:4px 72px 1fr; gap:var(--s-md); align-items:center;
  padding:var(--s-xs) var(--s-sm); border-radius:var(--r-xs); }}
.ax-ladder .k {{ width:4px; height:22px; border-radius:4px; }}
.ax-ladder .p {{ font:700 var(--t-body-sm) var(--mono); }}
.ax-ladder .x {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-ladder .here {{ background:var(--brand-tint); }}
.ax-ladder .here .x {{ color:var(--text); font-weight:600; }}

.ax-poscard {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
  padding:var(--inset); display:flex; flex-direction:column; gap:var(--stack); box-shadow:var(--shadow); }}
.ax-poscard .foot {{ margin-top:auto; }}
.ax-poscard .sym {{ font:700 var(--t-body-md) var(--head); }}
.ax-poscard .px {{ font:700 var(--t-body-md) var(--mono); }}
.ax-poscard .sub {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-poscard svg {{ width:100%; height:26px; display:block; }}
.ax-poscard .lv {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:var(--s-xs);
  font:500 var(--t-body-sm) var(--mono); }}
.ax-poscard .lv span {{ display:flex; flex-direction:column; }}
.ax-poscard .lv span:nth-child(2) {{ text-align:center; align-items:center; }}
.ax-poscard .lv span:nth-child(3) {{ text-align:right; align-items:flex-end; }}
.ax-poscard .lv small {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-poscard .foot .sub {{ min-width:0; }}

.ax-list > a, .ax-list > div {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm);
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); text-decoration:none; color:var(--text); }}
.ax-list > :last-child {{ border-bottom:none; }}
.ax-list .k {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-list .v {{ font:600 var(--t-body-sm) var(--body); text-align:right; min-width:0; overflow-wrap:anywhere; }}
.ax-list .k {{ min-width:0; }}
.ax-list a .v::after {{ content:" ›"; color:var(--muted); }}

.ax-step {{ display:grid; grid-template-columns:auto minmax(0,1fr); gap:var(--s-sm); align-items:start;
  padding:var(--s-xs) 0; border-bottom:1px solid var(--line); font:400 var(--t-body-sm) var(--body); }}
.ax-step:last-of-type {{ border-bottom:none; }}
.ax-step b {{ font-weight:600; }}
.ax-check {{ display:grid; grid-template-columns:28px minmax(0,1fr) auto; gap:var(--s-sm); align-items:center;
  padding:var(--s-xs) 0; font:400 var(--t-body-sm) var(--body); }}
.ax-check .i {{ font:700 var(--t-body-sm) var(--body); text-align:center; border-radius:var(--r-full); padding:2px 0; }}
.ax-check .r {{ font:600 var(--t-body-sm) var(--mono); text-align:right; max-width:45vw; overflow-wrap:anywhere; }}

.ax-receipt {{ background:var(--ink); color:var(--text); border:1px solid var(--line); border-radius:var(--r-md);
  padding:var(--inset); font:400 var(--t-body-sm) var(--body); }}
.ax-receipt .row {{ display:flex; justify-content:space-between; padding:var(--s-3xs) 0; }}
.ax-receipt .row span:nth-child(2) {{ color:var(--muted); margin-left:auto; margin-right:var(--s-md); }}
.ax-receipt .tot {{ border-top:1px solid var(--line); margin-top:var(--s-xs); padding-top:var(--s-xs); font-weight:600; }}
.ax-receipt .hd {{ font-weight:600; color:var(--muted); margin-bottom:var(--s-xs); text-transform:uppercase;
  letter-spacing:.03em; }}

.ax-heat {{ display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:var(--s-xxs); }}
.ax-heat > div {{ aspect-ratio:1; border-radius:var(--r-xs); display:flex; align-items:flex-end; justify-content:flex-end;
  padding:3px 5px; font:500 var(--t-body-sm) var(--mono); }}

.ax-hero {{ border-radius:var(--r-xl); padding:var(--s-xl); border:1px solid var(--line);
  background:linear-gradient(135deg, var(--brand-tint), var(--surface) 60%); }}

.ax-brandmark {{ display:flex; gap:var(--s-xs); align-items:center; font:700 var(--t-h6) var(--head); }}

/* phone: bottom tab bar (Home · Trades · Positions · Safety · More) */
.ax-tabbar {{ display:none; }}
.ax-only-phone {{ display:none; }}
@media (max-width:{MOBILE_MAX}px) {{
  .block-container {{ padding:var(--s-md) var(--s-md) 110px; }}
  [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebar"], [data-testid="stHeader"] {{ display:none; }}
  .ax-only-web, [class*="st-key-web"] {{ display:none !important; }}
  .ax-only-phone {{ display:block; }}
  .ax-strip {{ grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--s-xs); }}
  .ax-pos {{ grid-template-columns:1.3fr 1fr 1fr; }}
  .ax-pos .rail, .ax-pos .q, .ax-pos .hide-phone {{ display:none; }}
  .ax-head {{ align-items:flex-start; }}
  .ax-kpis {{ grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--s-xs); }}
  .ax-tabbar {{ display:grid; grid-template-columns:repeat(5,1fr); position:fixed; z-index:1000; left:0;
    right:0; bottom:0; background:var(--bar); backdrop-filter:blur(12px); border-top:1px solid var(--line);
    padding:6px 8px 10px; }}
  .ax-tabbar a {{ display:flex; flex-direction:column; align-items:center; gap:2px; padding:6px 0;
    color:var(--muted); text-decoration:none; font:500 var(--t-body-sm) var(--body); min-height:44px; }}
  .ax-tabbar a.on {{ color:var(--brand); font-weight:600; }}
  .ax-tabbar svg {{ width:22px; height:22px; }}
}}
@media (min-width:{MOBILE_MAX + 1}px) and (max-width:1100px) {{
  .ax-strip {{ grid-template-columns:repeat(4,minmax(0,1fr)); }}
}}
/* Trades: the detail panel stays in view beside the long table */
.st-key-web_trades_table [data-testid="stColumn"]:last-child > [data-testid="stVerticalBlock"] {{ height:auto;
  position:sticky; top:var(--s-md); align-self:flex-start; }}
@media (max-width:1180px) {{
  .st-key-web_trades_table [data-testid="stColumn"]:last-child {{ order:-1; }}   /* stacked: the detail comes first */
  [class*="st-key-web"] [data-testid="stHorizontalBlock"] {{ flex-wrap:wrap !important; }}
  [class*="st-key-web"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{ flex:1 1 100% !important;
    width:100% !important; min-width:100% !important; }}
}}
@media (prefers-reduced-motion: reduce) {{ * {{ animation:none !important; transition:none !important; }} }}
</style>
"""


# ---------------------------------------------------------------------- components
def chip(text: str, colour: str = BRAND) -> str:
    return (f'<span class="ax-chip" style="color:{colour};background:{_alpha(colour, .10)}">'
            f'<i style="background:{colour}"></i>{esc(text)}</span>')


def side_badge(side: str) -> str:
    s = (side or "").upper()
    return f'<span class="ax-side {"buy" if s == "BUY" else "sell"}">{esc(s)}</span>'


def card(title: str, body: str, right: str = "", note: str = "", cls: str = "", style: str = "") -> str:
    head = ""
    if title:
        head = (f'<div class="ax-row"><div><div class="ax-h">{esc(title)}</div>'
                + (f'<div class="ax-note">{esc(note)}</div>' if note else "") + f"</div>{right}</div>")
    return f'<div class="ax-card {cls}" style="{style}">{head}<div class="ax-card-body">{body}</div></div>'


def title_block(title: str, note: str = "", right: str = "") -> str:
    """The title row inside a Streamlit-held card."""
    return (f'<div class="ax-row"><div><div class="ax-h">{esc(title)}</div>'
            + (f'<div class="ax-note">{esc(note)}</div>' if note else "") + f"</div>{right}</div>")


def header(title: str, sub: str, pills: Sequence[str] = ()) -> str:
    return (f'<div class="ax-head"><div><div class="ax-title">{esc(title)}</div><div class="ax-sub">{esc(sub)}</div>'
            f'</div><div class="ax-pills">{"".join(pills)}</div></div>')


def mode_pill(part: str, mode: str) -> str:
    return f'<div class="ax-pill">{esc(part.title())} <b style="color:{MODE_COLOUR.get(mode, MUTED)}">{esc(mode)}</b></div>'


def kpis(items: Iterable[Tuple[str, str, str, str]]) -> str:
    """One big number per card: (label, value, sub line, value colour)."""
    return '<div class="ax-kpis">' + "".join(
        f'<div class="ax-kpi"><div class="l">{esc(l)}</div><div class="v" style="color:{c}">{esc(v)}</div>'
        f'<div class="s" style="color:{c if c not in (TEXT, "") else MUTED}">{esc(s)}</div></div>'
        for l, v, s, c in items) + "</div>"


def trade_table(rows: Sequence[dict], columns: Sequence[Tuple[str, str, str, str]], selected: Optional[int] = None,
                empty: str = "No trades.") -> str:
    """The buys-and-sells table. columns: (heading, key, css width, align 'L'|'R', plus 'o' for a
    column that drops out when the card is under 660 px wide).
    A row with 'href' becomes a link; 'side' renders as a BUY/SELL badge; 'result' uses
    'result_colour'. Rows of the selected position are highlighted."""
    if not rows:
        return f'<div class="ax-note">{esc(empty)}</div>'
    cols = " ".join(w for _, _, w, _ in columns)
    cols_n = " ".join(w for _, _, w, a in columns if "o" not in a)

    def kls(a: str) -> str:
        return " ".join(c for c in ("R" if "R" in a else "", "o" if "o" in a else "") if c)

    head = '<div class="r h">' + "".join(f'<span class="{kls(a)}">{esc(h)}</span>' for h, _, _, a in columns) + "</div>"
    out = []
    for r in rows:
        cells = []
        for _, key, _, align in columns:
            cls = kls(align)
            if key == "side":
                cells.append(f'<span>{side_badge(r["side"])}</span>')
            elif key == "result":
                cells.append(f'<span class="res {cls}" style="color:{r.get("result_colour", TEXT)}">'
                             f'{esc(r.get("result", ""))}</span>')
            elif key == "symbol":
                cells.append(f'<span class="sym {cls}" title="{esc(r["symbol"])}">{esc(r["symbol"])}</span>')
            elif key in ("time", "part", "Part", "when", "reason", "day"):
                extra = " when" if key in ("time", "when") else ""
                cells.append(f'<span class="m clip{extra} {cls}">{esc(r.get(key, ""))}</span>')
            else:
                cells.append(f'<span class="{cls}">{esc(r.get(key, ""))}</span>')
        sel = " sel" if selected is not None and r.get("position_id") == selected else ""
        tag = (f'a class="r{sel}" href="{esc(r["href"])}" target="_self"' if r.get("href") else f'div class="r{sel}"')
        out.append(f'<{tag}>{"".join(cells)}</{tag.split()[0]}>')
    return (f'<div class="ax-ttw"><div class="ax-tt" style="--cols:{cols};--cols-n:{cols_n}">{head}'
            f'{"".join(out)}</div></div>')


def trade_rows_phone(rows: Sequence[dict], empty: str = "No trades.") -> str:
    """Phone list: badge · stock and 'qty @ price · time' · value and result."""
    if not rows:
        return f'<div class="ax-note">{esc(empty)}</div>'
    out = []
    for r in rows:
        tag = f'a href="{esc(r["href"])}" target="_self"' if r.get("href") else "div"
        sq = "buy" if r["side"] == "BUY" else "sell"
        out.append(f'<{tag}><span class="ax-sq {sq}">{esc(r["side"])}</span><div><div class="sym">{esc(r["symbol"])}</div>'
                   f'<div class="d">{esc(r["qty"])} @ {esc(r["price"])} · {esc(r.get("when") or r["time"])}</div></div>'
                   f'<div><div class="a">{esc(r["value"])}</div><div class="res" style="color:'
                   f'{r.get("result_colour", MUTED)}">{esc(r.get("result", ""))}</div></div></{tag.split()[0]}>')
    return f'<div class="ax-tl">{"".join(out)}</div>'


def filter_links(options: Sequence[Tuple[str, str]], active: str) -> str:
    """Pills that are links: (label, href). The active one is dark."""
    return '<div class="ax-filters">' + "".join(
        f'<a href="{esc(h)}" target="_self" class="{"on" if l == active else ""}">{esc(l)}</a>'
        for l, h in options) + "</div>"


def segmented(options: Sequence[Tuple[str, str]], active: str) -> str:
    return '<div class="ax-seg">' + "".join(
        f'<a href="{esc(h)}" target="_self" class="{"on" if l == active else ""}">{esc(l)}</a>'
        for l, h in options) + "</div>"


def next_up(items: Sequence[Tuple[str, str]]) -> str:
    if not items:
        return '<div class="ax-note">Nothing more today.</div>'
    return '<div class="ax-next">' + "".join(f'<div><span class="t">{esc(t)}</span><span>{esc(x)}</span></div>'
                                             for t, x in items) + "</div>"


def rules_list(items: Sequence[Tuple[str, str, str, str]]) -> str:
    """(name, detail, state word, colour)."""
    return '<div class="ax-rules">' + "".join(
        f'<div><div><div class="n">{esc(n)}</div><div class="s">{esc(s)}</div></div>{chip(w, c)}</div>'
        for n, s, w, c in items) + "</div>"


def split_bar(parts: Sequence[Tuple[float, str]]) -> str:
    total = sum(max(0.0, v) for v, _ in parts) or 1.0
    return '<div class="ax-split">' + "".join(
        f'<div style="flex:{max(0.0, v) / total:.4f};background:{c}"></div>' for v, c in parts if v > 0) + "</div>"


def orb(segments: Sequence[Tuple[float, str]], centre_value: str, centre_sub: str, centre_sub_colour: str,
        foot: str, eyebrow: str = "") -> str:
    """The book ring: one arc per part, sized by its share of the book."""
    total = sum(max(0.0, v) for v, _ in segments) or 1.0
    r, c = 92.0, 110.0
    circ = 2 * 3.14159265 * r
    live = [v for v, _ in segments if v > 0]
    gap = 10.0 if len(live) > 1 else 0.0
    arcs, offset = [], 0.0
    for v, colour in segments:
        if v <= 0:
            continue
        length = max(0.0, v / total * circ - gap)
        arcs.append(f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{colour}" stroke-width="14" '
                    f'stroke-linecap="round" stroke-dasharray="{length:.1f} {circ:.1f}" '
                    f'stroke-dashoffset="{-offset:.1f}" transform="rotate(-90 {c} {c})"/>')
        offset += v / total * circ
    top = (f'<text x="{c}" y="82" text-anchor="middle" fill="{MUTED}" font-family="Inter" font-size="12" '
           f'letter-spacing="1">{esc(eyebrow)}</text>') if eyebrow else ""
    return (f'<div class="ax-orb"><svg viewBox="0 0 220 220" role="img" aria-label="Book value {esc(centre_value)}, '
            f'{esc(centre_sub)}"><circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{RAISED}" stroke-width="14"/>'
            f'{"".join(arcs)}{top}'
            f'<text x="{c}" y="108" text-anchor="middle" fill="{TEXT}" font-family="Inter" font-weight="700" '
            f'font-size="22">{esc(centre_value)}</text>'
            f'<text x="{c}" y="131" text-anchor="middle" fill="{centre_sub_colour}" font-family="Inter" '
            f'font-weight="600" font-size="14">{esc(centre_sub)}</text>'
            f'<text x="{c}" y="150" text-anchor="middle" fill="{MUTED}" font-family="Inter" '
            f'font-size="12">{esc(foot)}</text></svg></div>')


def legend(rows: Iterable[Tuple[str, str, str, str]]) -> str:
    """rows: (label, colour, value, mode)."""
    out = []
    for label, colour, value, mode in rows:
        out.append(f'<div class="ax-row"><span class="lab"><i class="ax-dot" style="background:{colour}"></i>'
                   f'{esc(label)}</span><span class="val">{esc(value)}<span class="m" '
                   f'style="color:{MODE_COLOUR.get(mode, MUTED)}">{esc(mode)}</span></span></div>')
    return f'<div class="ax-legend">{"".join(out)}</div>'


def tiles(items: Iterable[Tuple[str, str, str, str]], columns: int = 1, min_width: int = 0) -> str:
    """items: (label, value, sub, value colour). With min_width the grid wraps to fit."""
    body = "".join(f'<div class="ax-tile"><div class="l">{esc(l)}</div><div class="v" style="color:{c}">{esc(v)}'
                   f'</div><div class="s">{esc(s)}</div></div>' for l, v, s, c in items)
    cols = (f"repeat(auto-fit,minmax({min_width}px,1fr))" if min_width
            else f"repeat({columns},minmax(0,1fr))")
    return f'<div class="ax-tiles" style="grid-template-columns:{cols}">{body}</div>'


def strip(items: Iterable[Tuple[str, str, str]]) -> str:
    return '<div class="ax-strip">' + "".join(
        f'<div><div class="l">{esc(l)}</div><div class="v" style="color:{c}">{esc(v)}</div></div>'
        for l, v, c in items) + "</div>"


def rail(stop: Optional[float], entry: float, now: float, target: Optional[float]) -> str:
    """A position on its rail: stop (left) … entry │ … target (right); the ring is the price now."""
    if not stop or not target or target <= stop:
        lo, hi = min(entry, now, stop or entry) * 0.995, max(entry, now) * 1.03
    else:
        lo, hi = min(stop, now), max(target, now)
    span = (hi - lo) or 1.0
    x = lambda p: 8 + (p - lo) / span * 254  # noqa: E731
    xe, xn = x(entry), x(now)
    colour = PROFIT if now >= entry else LOSS
    seg = (f'<line x1="{min(xe, xn):.1f}" y1="13" x2="{max(xe, xn):.1f}" y2="13" stroke="{colour}" '
           f'stroke-width="4" stroke-linecap="round"/>')
    ends = ""
    if stop:
        ends += f'<circle cx="{x(stop):.1f}" cy="13" r="4" fill="{LOSS}"/>'
    if stop and target and target > stop:
        ends += f'<circle cx="{x(target):.1f}" cy="13" r="4" fill="{PROFIT}"/>'
    return (f'<svg viewBox="0 0 270 26" preserveAspectRatio="none" role="img" '
            f'aria-label="price {now:.2f}, entry {entry:.2f}'
            + (f', stop {stop:.2f}' if stop else "") + (f', target {target:.2f}' if target else "") + '">'
            f'<line x1="8" y1="13" x2="262" y2="13" stroke="{RAISED}" stroke-width="4" stroke-linecap="round"/>'
            f'{seg}{ends}<line x1="{xe:.1f}" y1="4" x2="{xe:.1f}" y2="22" stroke="{TEXT}" stroke-width="1.5"/>'
            f'<circle cx="{xn:.1f}" cy="13" r="6" fill="{SURFACE}" stroke="{colour}" stroke-width="3"/></svg>')


def positions_table(rows: Sequence[dict], link: str = "") -> str:
    """Open positions: stock · part · qty · avg · rail · now · P&L. With `link`, rows open the trade."""
    head = ('<div class="ax-pos h"><span>Stock</span><span class="hide-phone">Part</span>'
            '<span class="q R">Qty · avg</span><span class="R hide-phone">Now</span>'
            '<span class="rail">Stop · entry · now</span><span class="R">P&amp;L</span><span class="R">Sells</span></div>')
    body = []
    for r in rows:
        tag = f'a class="ax-pos" href="{esc(link.format(**r))}" target="_self"' if link else 'div class="ax-pos"'
        body.append(
            f'<{tag}><div><div class="sym">{esc(r["symbol"])}</div></div>'
            f'<div class="why hide-phone">{esc(r["part"])}</div>'
            f'<div class="q R">{r["quantity"]:,} · {r["avg_price"]:,.2f}</div>'
            f'<div class="n R hide-phone">{r["ltp"]:,.2f}</div>'
            f'<div class="rail">{rail(r["stop"], r["avg_price"], r["ltp"], r["target"]) if r.get("stop") else '<span class="why">Long-term, no stop</span>'}</div>'
            f'<div class="n R" style="color:{tone(r["pnl"])}">{inr(r["pnl"], sign=True)}</div>'
            f'<div class="why R">{esc(r.get("sells", ""))}</div></{tag.split()[0]}>')
    return head + "".join(body)


def position_card(r: dict, link: str = "") -> str:
    """One open position as a card on its rail (phone)."""
    def lv(label: str, value: str, colour: str) -> str:
        return f'<span style="color:{colour}"><small>{label}</small>{value}</span>'

    has = bool(r["stop"] and r["target"])
    levels = ('<div class="lv">'
              + lv("stop", f"{r['stop']:,.2f}" if r["stop"] else "none", LOSS if r["stop"] else MUTED)
              + lv("entry", f"{r['avg_price']:,.2f}", TEXT)
              + lv("target", f"{r['target']:,.2f}" if has else "long-term", PROFIT if has else MUTED) + "</div>")
    foot = f'<a class="ax-link" href="{esc(link)}" target="_self">Details ›</a>' if link else ""
    return (f'<div class="ax-poscard"><div class="ax-row"><div><div class="sym">{esc(r["symbol"])}</div>'
            f'<div class="sub">{r["quantity"]:,} @ {r["avg_price"]:,.2f} · {esc(r["part"])}</div></div>'
            f'<div style="text-align:right"><div class="px">{r["ltp"]:,.2f}</div>'
            f'<div class="sub" style="color:{tone(r["pnl"])}">{inr(r["pnl"], sign=True)} '
            f'&nbsp;{pct(r["pnl_pct"])}</div></div></div>'
            f'{rail(r["stop"], r["avg_price"], r["ltp"], r["target"])}{levels}'
            f'<div class="ax-row foot"><span class="sub">{esc(r["sub"])}</span>{foot}</div></div>')


def band(label: str, pct_: float, text: str, colour: str = BRAND) -> str:
    pct_ = max(0.0, min(100.0, pct_))
    return (f'<div class="ax-band"><b>{esc(label)}</b><div class="ax-bar" role="progressbar" '
            f'aria-valuenow="{pct_:.0f}" aria-valuemin="0" aria-valuemax="100"><div style="width:{max(pct_, 2):.0f}%;'
            f'background:{colour}"></div></div><span style="color:{MUTED};'
            f'font-size:var(--t-body-sm)">{esc(text)}</span></div>')


def bar(pct_: float, colour: str) -> str:
    pct_ = max(0.0, min(100.0, pct_))
    return (f'<div class="ax-bar" role="progressbar" aria-valuenow="{pct_:.0f}" aria-valuemin="0" '
            f'aria-valuemax="100"><div style="width:{max(pct_, 2):.0f}%;background:{colour}"></div></div>')


def ecg(beats: int = 9, colour: str = PROFIT) -> str:
    pts, w = ["0,18"], 300 / max(beats, 1)
    for i in range(beats):
        x0 = i * w + w * 0.35
        pts += [f"{x0:.0f},18", f"{x0 + 4:.0f},5", f"{x0 + 8:.0f},31", f"{x0 + 12:.0f},18"]
    pts.append("300,18")
    return (f'<div class="ax-ecg"><svg viewBox="0 0 300 36" preserveAspectRatio="none" aria-hidden="true">'
            f'<polyline points="{" ".join(pts)}" fill="none" stroke="{colour}" stroke-width="1.6" '
            f'stroke-linejoin="round"/></svg></div>')


def feed(items: Sequence[dict], wide_time: bool = False) -> str:
    """items: {time, title, sub, colour}."""
    if not items:
        return '<div class="ax-note">Nothing yet today.</div>'
    style = ' style="grid-template-columns:96px 12px 1fr"' if wide_time else ""
    return '<div class="ax-feed">' + "".join(
        f'<div{style}><span class="t">{esc(i["time"])}</span><span class="d" style="background:{i["colour"]}"></span>'
        f'<div><div class="h">{esc(i["title"])}</div><div class="s">{esc(i["sub"])}</div></div></div>'
        for i in items) + "</div>"


def ladder(rungs: Sequence[Tuple[str, str, str, bool]]) -> str:
    return '<div class="ax-ladder">' + "".join(
        f'<div class="{"here" if here else ""}"><span class="k" style="background:{c}"></span>'
        f'<span class="p" style="color:{c}">{esc(p)}</span><span class="x">{esc(t)}</span></div>'
        for p, t, c, here in rungs) + "</div>"


def checklist(items: Sequence[Tuple[bool, str, str]]) -> str:
    """(ok, label, right text): ✓ / ! marks carry the state, not colour alone."""
    return "".join(
        f'<div class="ax-check"><span class="i" style="color:{PROFIT if ok else BRAKE};background:'
        f'{GAIN_TINT if ok else WARN_TINT}">{"✓" if ok else "!"}</span>'
        f'<span>{esc(label)}</span><span class="r" style="color:{PROFIT if ok else BRAKE}">{esc(right)}</span></div>'
        for ok, label, right in items)


def kv_list(rows: Sequence[Tuple[str, str]], links: Optional[Sequence[str]] = None) -> str:
    out = []
    for i, (k, v) in enumerate(rows):
        href = links[i] if links and i < len(links) and links[i] else ""
        tag = f'a href="{esc(href)}" target="_self"' if href else "div"
        v = str(v).replace("+₹", "+\u2060₹").replace("−₹", "−\u2060₹")  # a sign never wraps away from its amount
        out.append(f'<{tag}><span class="k">{esc(k)}</span><span class="v">{esc(v)}</span></{tag.split()[0]}>')
    return f'<div class="ax-list">{"".join(out)}</div>'


def receipt(rows: Sequence[Tuple[str, str, str]], totals: Sequence[Tuple[str, str]], title: str) -> str:
    """Expected against actual costs, then the totals."""
    body = "".join(f'<div class="row"><span>{esc(k)}</span><span>{esc(e)}</span><span>{esc(a)}</span></div>'
                   for k, e, a in rows)
    tot = "".join(f'<div class="row"><span>{esc(k)}</span><span>{esc(v)}</span></div>' for k, v in totals)
    return f'<div class="ax-receipt"><div class="hd">{esc(title)}</div>{body}<div class="tot">{tot}</div></div>'


def heatmap(days: Sequence[Tuple[str, Optional[float]]]) -> str:
    """Month grid of daily returns. (label, pct or None for no trading)."""
    cells = []
    for label, v in days:
        if v is None:
            cells.append(f'<div style="background:{RAISED};color:{MUTED}">{esc(label)}</div>')
            continue
        strength = min(1.0, abs(v) / 1.0)
        colour = PROFIT if v >= 0 else LOSS
        fg = "#FFFFFF" if strength > .5 else TEXT
        cells.append(f'<div title="{esc(label)}: {v:+.2f}%" style="background:{_alpha(colour, .15 + .75 * strength)};'
                     f'color:{fg}">{esc(label)}</div>')
    return f'<div class="ax-heat">{"".join(cells)}</div>'


def engine_card(lines: List[str], healthy: bool) -> str:
    colour = PROFIT if healthy else LOSS
    body = "".join(f'<div style="color:{MUTED};font-size:var(--t-body-sm)">{esc(x)}</div>' for x in lines)
    return (f'<div class="ax-card" style="background:{INK};padding:var(--s-md);box-shadow:none">'
            f'{chip("Axon running" if healthy else "Axon stopped", colour)}{body}</div>')


# ---------------------------------------------------------------------- phone tab bar
_ICONS = {
    "market": '<path d="M3 17l5-6 4 4 8-9M15 6h5v5" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round" stroke-linejoin="round"/>',
    "home": '<path d="M4 11l8-7 8 7v9h-5v-6h-6v6H4z" fill="none" stroke="currentColor" stroke-width="2" '
            'stroke-linejoin="round"/>',
    "trades": '<path d="M7 4v16M7 4l-3 3M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3" fill="none" stroke="currentColor" '
              'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    "positions": '<rect x="3" y="7" width="18" height="13" rx="2" fill="none" stroke="currentColor" stroke-width="2"/>'
                 '<path d="M8 7V5a2 2 0 012-2h4a2 2 0 012 2v2M3 13h18" fill="none" stroke="currentColor" '
                 'stroke-width="2"/>',
    "safety": '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z" fill="none" stroke="currentColor" '
              'stroke-width="2" stroke-linejoin="round"/>',
    "more": '<rect x="4" y="4" width="6" height="6" rx="1" fill="none" stroke="currentColor" stroke-width="2"/>'
            '<rect x="14" y="4" width="6" height="6" rx="1" fill="none" stroke="currentColor" stroke-width="2"/>'
            '<rect x="4" y="14" width="6" height="6" rx="1" fill="none" stroke="currentColor" stroke-width="2"/>'
            '<rect x="14" y="14" width="6" height="6" rx="1" fill="none" stroke="currentColor" stroke-width="2"/>',
}
TABS = [("home", "Home", "/"), ("trades", "Trades", "/trades"), ("positions", "Positions", "/positions"),
        ("safety", "Safety", "/safety"), ("more", "More", "/more")]
_OLD_TAB = {"pulse": "home", "reports": "more", "me": "more"}


def tabbar(active: str) -> str:
    active = _OLD_TAB.get(active, active)
    links = "".join(
        f'<a href="{href}" target="_self" class="{"on" if key == active else ""}" '
        f'{"aria-current=page" if key == active else ""}><svg viewBox="0 0 24 24" aria-hidden="true">{_ICONS[key]}'
        f'</svg>{label}</a>' for key, label, href in TABS)
    return f'<nav class="ax-tabbar" aria-label="Main">{links}</nav>'


def grid(items: Sequence[str], four: bool = False) -> str:
    """Cards in a wrapping grid: every card in a row gets the row's height."""
    return f'<div class="ax-grid{" four" if four else ""}">{"".join(items)}</div>'


def banner(text_html: str, alarm: bool = False, warn: bool = False) -> str:
    return f'<div class="ax-banner{" alarm" if alarm else " warn" if warn else ""}">{text_html}</div>'


# ====================================================================== Figma kit (MVP frames W01-W07, M02-M11)
# The shell and the pieces the Figma MVP screens are built from: sidebar, top bar, buttons,
# status tags, area chart with B/S markers, the exit-plan rail, tick rows, toggles and the
# icon list. Sizes follow the frames: page title 26, card title 16, body 14, labels 12.
AGENT_DOT = {"supervisor": "#8B5CF6", "data": "#06B6D4", "research": "#F59E0B", "trading": "#10B981",
             "risk": "#EF4444", "compliance": "#EC4899", "analytics": "#22C55E", "learning": "#A855F7",
             "peer_review": "#3B82F6", "events": "#F97316"}

KIT_CSS = f"""
<style>
:root {{ --on-fill:#FFFFFF; --brand-fill:#4F46E5; --danger-fill:#DC3A40; }}
/* ---- shell: sidebar */
[data-testid="stSidebar"] {{ min-width:256px !important; max-width:256px !important; }}
[data-testid="stSidebarHeader"], [data-testid="stSidebarNav"] {{ display:none !important; }}
[data-testid="stSidebarUserContent"] {{ padding:var(--s-lg) var(--s-md) var(--s-md) !important; }}
.ax-sb {{ display:flex; flex-direction:column; min-height:calc(100vh - 40px); gap:var(--s-xl); }}
.ax-brand {{ display:flex; align-items:center; gap:10px; padding:var(--s-3xs) var(--s-xs); }}
.ax-brand .m {{ width:32px; height:32px; border-radius:9px; background:var(--brand-fill); color:var(--on-fill); display:grid;
  place-items:center; font:700 17px/1 var(--head); }}
.ax-brand .w {{ font:700 20px/1 var(--head); letter-spacing:-.01em; color:var(--text); }}
.ax-nav {{ display:grid; gap:4px; }}
[data-testid="stMarkdownContainer"] .ax-nav a {{ display:flex; align-items:center; gap:var(--s-sm); min-height:44px;
  padding:0 var(--s-sm); box-sizing:border-box; border-radius:10px; color:var(--muted); text-decoration:none;
  font:500 15px/1.4 var(--body); }}
[data-testid="stMarkdownContainer"] .ax-nav a:hover {{ background:var(--hover); color:var(--text); }}
[data-testid="stMarkdownContainer"] .ax-nav a.on {{ background:var(--brand-tint); color:var(--brand); }}
.ax-nav svg {{ width:20px; height:20px; flex:none; }}
.ax-sbnote {{ margin-top:auto; background:var(--brand-tint); border-radius:var(--r-md); padding:14px;
  display:grid; gap:6px; font:400 13px/1.4 var(--body); color:var(--text); }}
.ax-sbnote b {{ color:var(--brand); font-weight:700; }}
/* top bar v3: alerts button with a count, 44 px buttons */
[data-testid="stMarkdownContainer"] a.ax-btn.ax-alerts {{ min-height:44px; padding:0 14px; font-weight:500; font-size:15px; }}
.ax-alerts svg {{ width:20px; height:20px; }}
.ax-badge {{ background:var(--brand-fill); color:var(--on-fill); border-radius:999px; padding:1px 7px; font:700 13px/1.4 var(--body); }}
[data-testid="stMarkdownContainer"] a.ax-btn.ax-stopbtn {{ min-height:44px; border-width:1.5px; font-size:15px; }}
.ax-topr .ax-tag {{ font-size:14px; padding:6px 12px; }}

/* ---- shell: top bar (web) */
.st-key-web_topbar {{ background:var(--surface); border-bottom:1px solid var(--line);
  margin:calc(-1 * var(--s-xl)) calc(-1 * var(--s-xxl)) var(--s-3xs) !important; padding:10px var(--s-xxl) !important;
  width:calc(100% + 2 * var(--s-xxl)) !important; max-width:none !important; }}
.st-key-web_topbar [data-testid="stSelectbox"] [data-baseweb="select"] > div {{ background:var(--raised);
  border-color:var(--line); border-radius:var(--r-sm); min-height:38px; }}
.ax-topr {{ display:flex; gap:var(--s-xs); align-items:center; justify-content:flex-end; flex-wrap:wrap; }}
[data-testid="stHeader"] {{ pointer-events:none; height:0 !important; }}
[data-testid="stHeader"] * {{ pointer-events:auto; }}

/* ---- status tags and buttons */
.ax-tag {{ display:inline-flex; align-items:center; gap:5px; padding:2px 8px; border-radius:var(--r-full);
  font:600 12px/1.5 var(--body); letter-spacing:.02em; white-space:nowrap; }}
.ax-tag i {{ width:6px; height:6px; border-radius:50%; background:currentColor; display:inline-block; }}
.ax-tag.ok {{ background:var(--gain-tint); color:var(--profit); }}
.ax-tag.bad {{ background:var(--loss-tint); color:var(--loss); }}
.ax-tag.warn {{ background:var(--warn-tint); color:var(--brake); }}
.ax-tag.on {{ background:var(--brand-tint); color:var(--brand); }}
.ax-tag.mute {{ background:var(--raised); color:var(--muted); }}
[data-testid="stMarkdownContainer"] a.ax-btn {{ display:inline-flex; align-items:center; justify-content:center; gap:6px;
  padding:8px 16px; border-radius:var(--r-sm); font:600 14px/1.2 var(--body); text-decoration:none; white-space:nowrap;
  border:1px solid var(--line); background:var(--surface); color:var(--text); }}
[data-testid="stMarkdownContainer"] a.ax-btn:hover {{ background:var(--hover); }}
[data-testid="stMarkdownContainer"] a.ax-btn.primary {{ background:var(--brand-fill); border-color:var(--brand-fill); color:var(--on-fill); }}
[data-testid="stMarkdownContainer"] a.ax-btn.danger {{ border-color:var(--loss); color:var(--loss); background:transparent; }}
[data-testid="stMarkdownContainer"] a.ax-btn.danger-solid {{ background:var(--danger-fill); border-color:var(--danger-fill); color:var(--on-fill); }}
[data-testid="stMarkdownContainer"] a.ax-btn.wide {{ flex:1; }}
.ax-btns {{ display:flex; gap:var(--s-sm); align-items:center; flex-wrap:wrap; }}

/* ---- page head and card heads */
.ax-phead {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-md); flex-wrap:wrap;
  margin-bottom:var(--s-xs); }}
[data-testid="stMarkdownContainer"] .ax-phead .ax-title {{ font-size:26px; }}
.ax-phead .ax-sub {{ font-size:14px; }}
.ax-ch {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm); flex-wrap:wrap; }}
.ax-ch .t {{ font:600 16px/1.3 var(--body); color:var(--text); }}
.ax-ch .r {{ display:flex; gap:var(--s-md); align-items:center; font:400 13px var(--body); color:var(--muted); }}
.ax-eye {{ font:600 12px var(--body); color:var(--muted); letter-spacing:.05em; text-transform:uppercase; }}
.ax-crumb {{ font:500 14px var(--body); color:var(--muted); }}
[data-testid="stMarkdownContainer"] .ax-crumb a {{ color:var(--brand); text-decoration:none; }}
.ax-big {{ font:700 30px/1.15 var(--mono); letter-spacing:-.02em; }}
.ax-mid {{ font:700 22px/1.2 var(--mono); letter-spacing:-.01em; }}
.ax-p {{ font:400 14px/1.55 var(--body); color:var(--muted); }}
.ax-hr {{ border:none; border-top:1px solid var(--line); margin:var(--s-3xs) 0; }}
.ax-dots {{ display:flex; gap:var(--s-md); align-items:center; flex-wrap:wrap; font:500 13px var(--body); color:var(--muted); }}
.ax-dots i {{ display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; }}

/* ---- Figma tables: small uppercase heads, 14 px rows */
.ax-tt > .r {{ font-size:14px; padding:12px var(--s-sm); gap:var(--s-xs); }}
.ax-tt > .r.h {{ font:500 12px var(--body); color:var(--muted); padding:4px var(--s-sm) 8px; letter-spacing:.04em; }}
.ax-side {{ font:700 12px/1.4 var(--body); padding:3px 9px; border-radius:6px; letter-spacing:.03em; }}
.ax-tt .dot {{ display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:8px; }}
.ax-tt .b {{ font-weight:600; color:var(--text); }}

/* ---- KPI cards: label 13, value 22 */
.ax-kpi {{ padding:var(--s-md) var(--s-lg); }}
.ax-kpi .l {{ font-size:13px; }}
.ax-kpi .v {{ font-size:22px; margin:6px 0 4px; }}
.ax-kpi .s {{ font-size:12px; }}

/* ---- charts */
/* candlestick chart (broker style): SVG shapes stretch, text and markers are HTML on top */
.ax-cdl {{ display:grid; grid-template-columns:minmax(0,1fr) 64px; grid-template-rows:auto auto 22px; margin-top:var(--s-sm); }}
.ax-cdl .plot {{ position:relative; min-width:0; }}
.ax-cdl .plot svg {{ width:100%; height:100%; display:block; }}
.ax-cdl .yax {{ position:relative; }}
.ax-cdl .yax span {{ position:absolute; left:8px; transform:translateY(-50%); font-size:12px; color:var(--muted);
  font-variant-numeric:tabular-nums; white-space:nowrap; }}
.ax-cdl .yax span.lp {{ left:2px; padding:1px 6px; border-radius:4px; color:var(--on-fill); font-weight:600; }}
.ax-cdl .xax {{ position:relative; grid-column:1; }}
.ax-cdl .xax span {{ position:absolute; top:4px; transform:translateX(-50%); font-size:12px; color:var(--muted); white-space:nowrap; }}
.ax-cdl .mk {{ position:absolute; min-width:18px; height:18px; padding:0 3px; transform:translate(-50%,-50%); box-sizing:border-box; border-radius:9px; font-size:12px; line-height:18px;
  text-align:center; font-weight:700; color:var(--on-fill); box-shadow:0 0 0 2px var(--surface); }}
.ax-cdl .ohlc {{ grid-column:1 / -1; font-size:12px; color:var(--muted); display:flex; gap:var(--s-sm); flex-wrap:wrap; margin-bottom:4px; }}
.ax-cdl .ohlc b {{ font-weight:600; color:var(--text); font-variant-numeric:tabular-nums; }}
.ax-area svg {{ width:100%; height:auto; display:block; overflow:visible; }}
.ax-xrail svg {{ width:100%; height:24px; display:block; }}
.ax-xrail .lb {{ display:flex; justify-content:space-between; gap:var(--s-xs); font:500 13px var(--mono); margin-top:var(--s-xs); }}
.ax-bul {{ margin:0; padding-left:18px; font:400 13px/1.7 var(--body); color:var(--muted); }}
[data-testid="stMarkdownContainer"] .ax-bul li {{ font-size:13px; line-height:1.6; margin:0 0 4px; padding:0; color:var(--muted); }}

/* ---- tick rows, rule rows, toggles, dot rows */
.ax-tick {{ display:grid; grid-template-columns:22px minmax(0,1fr) auto; gap:var(--s-sm); align-items:center; padding:6px 0; }}
.ax-tick .i {{ width:22px; height:22px; border-radius:50%; display:grid; place-items:center; font:700 12px var(--body); }}
.ax-tick .n {{ font:500 14px var(--body); }} .ax-tick .s {{ font:400 12px var(--body); color:var(--muted); }}
.ax-tick .r {{ font:400 12px var(--mono); color:var(--muted); }}
.ax-rl > div {{ display:grid; grid-template-columns:minmax(0,1fr) auto; gap:var(--s-sm); align-items:center; padding:7px 0; }}
.ax-rl .n {{ font:600 14px var(--body); }} .ax-rl .s {{ font:400 12px var(--body); color:var(--muted); }}
.ax-kv > div {{ display:flex; justify-content:space-between; gap:var(--s-sm); padding:6px 0; font:400 14px var(--body); }}
.ax-kv .k {{ color:var(--muted); min-width:0; }} .ax-kv .v {{ font-weight:600; text-align:right; min-width:0; overflow-wrap:anywhere; }}
.ax-kv > div.sep {{ border-bottom:1px solid var(--line); padding:10px 0; }}
.ax-kv > div.sep:last-child {{ border-bottom:none; }}
.ax-tog {{ width:36px; height:20px; border-radius:999px; background:var(--raised); position:relative; display:inline-block;
  flex:none; border:1px solid var(--line); }}
.ax-tog::after {{ content:""; position:absolute; top:2px; left:2px; width:14px; height:14px; border-radius:50%; background:var(--muted); }}
.ax-tog.on {{ background:var(--brand-fill); border-color:var(--brand-fill); }}
.ax-tog.on::after {{ left:18px; background:var(--on-fill); }}
.ax-prt > div {{ display:grid; grid-template-columns:10px minmax(0,1fr) auto; gap:var(--s-sm); align-items:center; padding:6px 0; }}
.ax-prt i {{ width:10px; height:10px; border-radius:50%; }}
.ax-prt .n {{ font:600 14px var(--body); }} .ax-prt .s {{ font:400 12px var(--body); color:var(--muted); }}
.ax-prt .p {{ font:600 14px var(--mono); }}
.ax-split {{ height:10px; }}

/* ---- phone pieces */
.ax-sq {{ width:40px; height:40px; border-radius:10px; display:grid; place-items:center; font:700 12px var(--body); flex:none;
  letter-spacing:.03em; }}
.ax-sq.buy {{ background:var(--gain-tint); color:var(--profit); }} .ax-sq.sell {{ background:var(--loss-tint); color:var(--loss); }}
.ax-tl > a, .ax-tl > div {{ grid-template-columns:auto minmax(0,1fr) auto; }}
.ax-tl .a {{ font-size:15px; }}
.ax-tl .res {{ font-size:13px; }}
.ax-tl .d {{ font-size:13px; }}
.ax-ml > a, .ax-ml > div {{ display:grid; grid-template-columns:40px minmax(0,1fr) auto 14px; gap:var(--s-sm); align-items:center;
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
[data-testid="stMarkdownContainer"] .ax-ml > a {{ color:var(--text); text-decoration:none; }}
.ax-ml > :last-child {{ border-bottom:none; }}
.ax-ml .ib {{ width:40px; height:40px; border-radius:10px; display:grid; place-items:center; background:var(--raised); }}
.ax-ml .ib svg {{ width:20px; height:20px; }}
.ax-ml .n {{ font:600 15px var(--body); }} .ax-ml .s {{ font:400 13px var(--body); color:var(--muted); }}
.ax-ml .r {{ font:500 13px var(--body); }} .ax-ml .c {{ color:var(--muted); font:600 16px var(--body); }}
.ax-heroc {{ background:var(--brand-fill); color:var(--on-fill); border-radius:var(--r-lg); padding:var(--s-lg); display:grid; gap:6px; }}
.ax-heroc .l {{ font:500 13px var(--body); opacity:.85; }} .ax-heroc .v {{ font:700 28px var(--mono); }}
.ax-heroc .s {{ font:400 13px/1.45 var(--body); opacity:.85; }}
.ax-cols3 {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); }}
.ax-cols3 > div {{ padding:0 var(--s-sm); border-left:1px solid var(--line); min-width:0; }}
.ax-cols3 > div:first-child {{ border-left:none; padding-left:0; }}
.ax-cols3 .v {{ font:700 15px var(--mono); }} .ax-cols3 .l {{ font:400 12px var(--body); color:var(--muted); }}
.ax-note-b {{ background:var(--brand-tint); color:var(--brand); border-radius:var(--r-md); padding:10px var(--s-md);
  font:500 13px var(--body); }}
.ax-okcard {{ background:var(--gain-tint); border:1px solid transparent; border-radius:var(--r-lg); padding:var(--s-md) var(--s-lg); }}
.ax-okcard .t {{ font:600 16px var(--body); color:var(--profit); }}
.ax-okcard.warn {{ background:var(--warn-tint); }} .ax-okcard.warn .t {{ color:var(--brake); }}
.ax-slide {{ display:flex; align-items:center; gap:var(--s-sm); background:var(--loss-tint); border-radius:999px; padding:6px;
  color:var(--loss); font:600 14px var(--body); }}
.ax-slide b {{ width:40px; height:40px; border-radius:50%; background:var(--danger-fill); color:var(--on-fill); display:grid; place-items:center; }}
.ax-pcard {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--s-md); display:grid; gap:6px; }}
[data-testid="stMarkdownContainer"] a.ax-pcard {{ color:var(--text); text-decoration:none; }}
.ax-pcard .sym {{ font:700 15px var(--body); }}
.ax-pcard .s {{ font:400 13px var(--body); color:var(--muted); }}
.ax-pcard svg {{ width:100%; height:22px; display:block; }}
.ax-phtop {{ display:flex; justify-content:space-between; align-items:flex-end; gap:var(--s-sm); }}
[data-testid="stMarkdownContainer"] .ax-phtop .ax-title {{ font-size:26px; }}
.ax-segfull {{ display:grid; grid-auto-flow:column; grid-auto-columns:1fr; }}
.ax-segfull a {{ text-align:center; }}
.ax-scrollx {{ display:flex; gap:var(--s-xs); overflow-x:auto; flex-wrap:nowrap; scrollbar-width:none; }}
.ax-scrollx a {{ flex:none; }}
@media (max-width:{MOBILE_MAX}px) {{ .ax-kpi .v {{ font-size:20px; }} }}
</style>
"""
CSS = CSS + KIT_CSS

_ICONS.update({
    "agents": '<circle cx="12" cy="5.5" r="2.5" fill="none" stroke="currentColor" stroke-width="2"/>'
              '<circle cx="5.5" cy="18" r="2.5" fill="none" stroke="currentColor" stroke-width="2"/>'
              '<circle cx="18.5" cy="18" r="2.5" fill="none" stroke="currentColor" stroke-width="2"/>'
              '<path d="M10.8 7.7L6.7 15.8M13.2 7.7l4.1 8.1M8 18h8" fill="none" stroke="currentColor" stroke-width="2"/>',
    "reports": '<path d="M14 3H7a2 2 0 00-2 2v14a2 2 0 002 2h10a2 2 0 002-2V8z" fill="none" stroke="currentColor" '
               'stroke-width="2" stroke-linejoin="round"/><path d="M14 3v5h5" fill="none" stroke="currentColor" '
               'stroke-width="2" stroke-linejoin="round"/>',
    "learning": '<path d="M4 20h16M6 20V10l6 3 6-3v10M12 13V4m0 0l-3 3m3-3l3 3" fill="none" stroke="currentColor" '
                'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
    "settings": '<circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="2"/>'
                '<path d="M12 2v3M12 19v3M4.9 4.9L7 7M17 17l2.1 2.1M2 12h3M19 12h3M4.9 19.1L7 17M17 7l2.1-2.1" '
                'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    "alerts": '<path d="M3 12h4l3-7 4 14 3-7h4" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round" stroke-linejoin="round"/>',
    "send": '<path d="M21 3L3 10.5l7 3 3 7z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>',
    "wallet": '<rect x="3" y="6" width="18" height="14" rx="2" fill="none" stroke="currentColor" stroke-width="2"/>'
              '<path d="M3 10h18M16 15h2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
    "search": '<circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" stroke-width="2"/>'
              '<path d="M20 20l-4-4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
})


def icon(name: str, colour: str = "currentColor") -> str:
    return f'<svg viewBox="0 0 24 24" aria-hidden="true" style="color:{colour}">{_ICONS[name]}</svg>'


# v3 sidebar (Figma "W / Sidebar v3"). Money and Strategies use the Figma icon files in static/
# (only the stroke colour is switched to currentColor so the active item can turn brand).
_STATIC = Path(__file__).resolve().parent / "static"


def _figma_svg(name: str) -> str:
    """The inside of a Figma SVG file, stroke colour set to currentColor."""
    raw = (_STATIC / name).read_text(encoding="utf-8")
    inner = raw[raw.index(">", raw.index("<svg")) + 1:raw.rindex("</svg>")]
    return re.sub(r'stroke="#[0-9A-Fa-f]{6}"', 'stroke="currentColor"', inner)


def _figma_nested(name: str, x: float, y: float, w: float, h: float) -> str:
    raw = (_STATIC / name).read_text(encoding="utf-8")
    vb = re.search(r'viewBox="([^"]+)"', raw).group(1)
    return (f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="{vb}" fill="none" overflow="visible">'
            f'{_figma_svg(name)}</svg>')


_ICONS.update({
    "money": f'<svg x="2" y="2" width="20" height="20" viewBox="0 0 20 20" fill="none">{_figma_svg("icon-money.svg")}</svg>',
    "bell": f'<svg x="2" y="2" width="20" height="20" viewBox="0 0 20 20" fill="none">{_figma_svg("icon-bell.svg")}</svg>',
    # Icon / Learning: open-book at inset 40.92% 12.5% 12.5%, review-check at 12.5% 37.5% 70.83% (24 px box)
    "strategies": _figma_nested("icon-open-book.svg", 2.1, 8.92, 19.8, 12.98)
                  + _figma_nested("icon-review-check.svg", 8.1, 2.1, 7.8, 5.8),
})
_ICONS["system"] = _ICONS["agents"]

NAV = [("home", "Home", "/"), ("trades", "Trades", "/trades"), ("positions", "Positions", "/positions"),
       ("market", "Market", "/market"), ("safety", "Safety", "/safety"), ("money", "Money", "/money"), ("strategies", "Strategies", "/strategies"),
       ("reports", "Reports", "/reports"), ("system", "System", "/system"), ("settings", "Settings", "/me")]


def tag(text: str, kind: str = "ok", dot: bool = False) -> str:
    """A status word on a tinted pill: ok (green), bad (red), warn (amber), on (brand), mute."""
    return f'<span class="ax-tag {kind}">{"<i></i>" if dot else ""}{esc(text)}</span>'


def btn(label: str, href: str, kind: str = "", title: str = "") -> str:
    """A link drawn as a button (the monitor is read-only: buttons only move between pages)."""
    t = f' title="{esc(title)}"' if title else ""
    return f'<a class="ax-btn {kind}" href="{esc(href)}" target="_self"{t}>{esc(label)}</a>'


def sidebar(active: str, book: str = "paper") -> str:
    links = "".join(f'<a href="{h}" target="_self" class="{"on" if k == active else ""}"'
                    f'{" aria-current=page" if k == active else ""}>{icon(k)}<span>{esc(t)}</span></a>'
                    for k, t, h in NAV)
    return (f'<div class="ax-sb"><div class="ax-brand"><span class="m">a</span><span class="w">axon</span></div>'
            f'<nav class="ax-nav" aria-label="Main">{links}</nav>'
            f'<div class="ax-sbnote"><b>{esc(book.upper())}</b>'
            f'<span>{"Paper money only. " if book == "paper" else ""}LIVE stays locked until you confirm it.'
            f'</span></div></div>')


def topbar_right(market: str, open_: bool, book: str = "paper", fresh: str = "", fresh_kind: str = "mute",
                 alerts_n: int = 0) -> str:
    """W / Top bar v3: price freshness, market, mode chip, Alerts with its count, Stop new trades.
    Stop new trades is a link to the Safety page's Telegram instructions (the monitor is read-only)."""
    badge = f'<span class="ax-badge">{alerts_n}</span>' if alerts_n else ""
    return ('<div class="ax-topr">' + (tag(fresh, fresh_kind, dot=True) if fresh and open_ else "")
            + tag(market, "ok" if open_ else "mute", dot=True) + tag(book.upper(), "on")
            + f'<a class="ax-btn ax-alerts" href="/alerts" target="_self">{icon("bell")}<span>Alerts</span>{badge}</a>'
            + btn("Stop new trades", "/safety#stop", "danger ax-stopbtn", "Send /kill to Axon in Telegram") + "</div>")


def page_head(title: str, sub: str = "", right: str = "") -> str:
    return (f'<div class="ax-phead"><div><div class="ax-title">{esc(title)}</div>'
            + (f'<div class="ax-sub">{esc(sub)}</div>' if sub else "") + f'</div><div class="ax-btns">{right}</div></div>')


def phone_head(title: str, book: str = "paper", above: str = "") -> str:
    return (f'<div class="ax-phtop"><div>' + (f'<div class="ax-sub">{esc(above)}</div>' if above else "")
            + f'<div class="ax-title">{esc(title)}</div></div>{tag(book.upper(), "on", dot=True)}</div>')


def card_head(title: str, right: str = "") -> str:
    return f'<div class="ax-ch"><div class="t">{esc(title)}</div><div class="r">{right}</div></div>'


def kcard(title: str, body: str, right: str = "", style: str = "", cls: str = "") -> str:
    """A card with the Figma card head: title left, small grey text or links right."""
    return (f'<div class="ax-card {cls}" style="{style}">' + (card_head(title, right) if title or right else "")
            + f'<div class="ax-card-body">{body}</div></div>')


def area(values: Sequence[float], colour: str = PROFIT, height: int = 120, width: int = 600,
         markers: Sequence[Tuple[int, str, str]] = (), fill: bool = True) -> str:
    """An area sparkline. markers: (index, letter 'B'|'S', time label) drawn as circles with a
    dark time pill above, as on the Figma stock screen."""
    vals = [float(v) for v in values if v is not None]
    if len(vals) < 2:
        return '<div class="ax-p">Not enough prices yet for a line.</div>'
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or (abs(hi) * 0.01 or 1.0)
    top, bot = 28 if markers else 6, 6
    xs = [i / (len(vals) - 1) * (width - 4) + 2 for i in range(len(vals))]
    ys = [top + (1 - (v - lo) / span) * (height - top - bot) for v in vals]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    poly = (f'<polygon points="2,{height} {line} {xs[-1]:.1f},{height}" fill="{_alpha(colour, .12)}"/>' if fill else "")
    shape = ("" if markers else f' preserveAspectRatio="none" style="height:{height}px"')
    out = [f'<svg viewBox="0 0 {width} {height}"{shape} role="img" aria-label="price line">{poly}'
           f'<polyline points="{line}" fill="none" stroke="{colour}" stroke-width="2.2" stroke-linejoin="round"/>']
    for i, letter, label in markers:
        if not 0 <= i < len(vals):
            continue
        c = PROFIT if letter == "B" else LOSS
        x, y = xs[i], ys[i]
        if label:
            w = 8 + 7 * len(label)
            out.append(f'<rect x="{x - w / 2:.1f}" y="{max(0, y - 34):.1f}" width="{w}" height="18" rx="5" fill="{TEXT}"/>'
                       f'<text x="{x:.1f}" y="{max(0, y - 34) + 13:.1f}" text-anchor="middle" fill="{SURFACE}" '
                       f'font-family="Inter" font-size="11" font-weight="600">{esc(label)}</text>')
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="9" fill="{c}"/><text x="{x:.1f}" y="{y + 4:.1f}" '
                   f'text-anchor="middle" fill="#fff" font-family="Inter" font-size="10" font-weight="700">{letter}</text>')
    return f'<div class="ax-area">{"".join(out)}</svg></div>'


def candles(bars: Sequence[dict], markers: Sequence[Tuple[int, str, str]] = (), height: int = 300,
            prev_close: Optional[float] = None, xfmt=None, interval: str = "") -> str:
    """A broker-style candlestick chart: green up / red down candles with wicks, a volume strip,
    price labels on the right, the last price in a pill, the previous close dashed, and Axon's
    buys (B, under the candle) and sells (S, over it). bars: [{t,o,h,l,c,v}].
    The SVG uses a 1000x1000 box stretched to the card (shapes only); all text and the B/S
    markers are HTML placed by percent, so they stay 12px at every width."""
    if not bars:
        return '<div class="ax-p">No price history for this stock in this range.</div>'
    n = len(bars)
    hi = max(b["h"] for b in bars)
    lo = min(b["l"] for b in bars)
    if prev_close and lo * 0.97 <= prev_close <= hi * 1.03:
        hi, lo = max(hi, prev_close), min(lo, prev_close)
    pad = (hi - lo) * 0.06 or hi * 0.005 or 1.0
    hi, lo = hi + pad, lo - pad
    p_top, p_bot, v_top, v_bot = 2.0, 76.0, 82.0, 100.0  # percent of the plot height
    y = lambda v: p_top + (hi - v) / (hi - lo) * (p_bot - p_top)  # noqa: E731
    vmax = max((b["v"] for b in bars), default=0) or 1.0
    slot = 1000 / n
    body = max(1.2, slot * 0.64)
    cx = lambda i: (i + 0.5) * slot  # noqa: E731
    fmt = xfmt or (lambda t: f"{t:%d %b}")
    svg = []
    ticks = []
    for k in range(5):
        v = hi - (hi - lo) * (0.08 + 0.84 * k / 4)
        svg.append(f'<line x1="0" x2="1000" y1="{y(v) * 10:.1f}" y2="{y(v) * 10:.1f}" stroke="{LINE}" '
                   f'stroke-width="1" vector-effect="non-scaling-stroke"/>')
        ticks.append(f'<span style="top:{y(v):.2f}%">{inr(v, 2)[1:]}</span>')
    if prev_close and lo <= prev_close <= hi:
        yy = y(prev_close) * 10
        svg.append(f'<line x1="0" x2="1000" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{MUTED}" stroke-width="1" '
                   f'stroke-dasharray="4 4" vector-effect="non-scaling-stroke"><title>Previous close '
                   f'{inr(prev_close, 2)}</title></line>')
    for i, b in enumerate(bars):
        up = b["c"] >= b["o"]
        c = PROFIT if up else LOSS
        x = cx(i)
        top, bot = y(max(b["o"], b["c"])) * 10, y(min(b["o"], b["c"])) * 10
        tip = (f'{fmt(b["t"])} · O {inr(b["o"], 2)} H {inr(b["h"], 2)} L {inr(b["l"], 2)} '
               f'C {inr(b["c"], 2)} · Vol {b["v"]:,.0f}')
        vh = b["v"] / vmax * (v_bot - v_top) * 10
        svg.append(f'<g><title>{esc(tip)}</title>'
                   f'<line x1="{x:.2f}" x2="{x:.2f}" y1="{y(b["h"]) * 10:.1f}" y2="{y(b["l"]) * 10:.1f}" stroke="{c}" '
                   f'stroke-width="1" vector-effect="non-scaling-stroke"/>'
                   f'<rect x="{x - body / 2:.2f}" y="{top:.1f}" width="{body:.2f}" height="{max(bot - top, 2):.1f}" fill="{c}"/>'
                   f'<rect x="{x - body / 2:.2f}" y="{v_bot * 10 - vh:.1f}" width="{body:.2f}" height="{vh:.1f}" '
                   f'fill="{_alpha(c, .45)}"/></g>')
    last = bars[-1]
    lc = PROFIT if last["c"] >= (prev_close or bars[0]["o"]) else LOSS
    ly = y(last["c"])
    svg.append(f'<line x1="0" x2="1000" y1="{ly * 10:.1f}" y2="{ly * 10:.1f}" stroke="{lc}" stroke-width="1" '
               f'stroke-dasharray="2 3" vector-effect="non-scaling-stroke"/>')
    ticks = [t for t in ticks if abs(float(t.split("top:")[1].split("%")[0]) - ly) > 7]
    ticks.append(f'<span class="lp" style="top:{ly:.2f}%;background:{lc}">{inr(last["c"], 2)[1:]}</span>')
    grouped: dict = {}
    for i, letter, label in markers:  # several trades in one candle share one marker
        if 0 <= i < n:
            grouped.setdefault((i, letter), []).append(label)
    marks = []
    for (i, letter), labels in grouped.items():
        label = ", ".join(labels) if len(labels) <= 4 else f"{len(labels)} times"
        b = bars[i]
        buy = letter == "B"
        letter = letter if len(labels) == 1 else f"{letter}{len(labels)}"
        top = min(y(b["l"]) + 5, p_bot + 2) if buy else max(y(b["h"]) - 5, 2)
        marks.append(f'<span class="mk" title="Axon {"bought" if buy else "sold"} {esc(label)}" '
                     f'style="left:{cx(i) / 10:.2f}%;top:{top:.2f}%;background:{PROFIT if buy else LOSS}">{letter}</span>')
    xl = []
    names = [fmt(b["t"]) for b in bars]
    firsts = [i for i in range(n) if i == 0 or names[i] != names[i - 1]]
    if len(firsts) < n and len(firsts) <= 8:  # e.g. 30-minute candles: one label where each day starts
        picks = firsts
    else:
        count = 5 if n > 8 else n
        picks = sorted({round(k * (n - 1) / max(count - 1, 1)) for k in range(count)})
    for i in picks:
        left = min(max(cx(i) / 10, 4), 96)
        xl.append(f'<span style="left:{left:.1f}%">{esc(names[i])}</span>')
    up = last["c"] - (prev_close or bars[0]["o"])
    ohlc = (f'<div class="ohlc"><span>{esc(interval)} candles</span><span>O <b>{inr(last["o"], 2)}</b></span>'
            f'<span>H <b>{inr(last["h"], 2)}</b></span><span>L <b>{inr(last["l"], 2)}</b></span>'
            f'<span>C <b style="color:{tone(up)}">{inr(last["c"], 2)}</b></span></div>')
    return (f'<div class="ax-cdl">{ohlc}<div class="plot" style="height:{height}px">'
            f'<svg viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label="candlestick chart">'
            f'{"".join(svg)}</svg>{"".join(marks)}</div><div class="yax">{"".join(ticks)}</div>'
            f'<div class="xax">{"".join(xl)}</div></div>')


def exit_rail(stop: Optional[float], entry: float, now: float, target: Optional[float] = None) -> str:
    """The exit plan: stop (red) · entry (dark) · price now (green or red), labels under the rail."""
    pts = [p for p in (stop, entry, now, target) if p]
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0
    x = lambda p: 8 + (p - lo) / span * 384  # noqa: E731
    c = PROFIT if now >= entry else LOSS
    parts = [f'<line x1="8" y1="12" x2="392" y2="12" stroke="{RAISED}" stroke-width="4" stroke-linecap="round"/>',
             f'<line x1="{min(x(entry), x(now)):.1f}" y1="12" x2="{max(x(entry), x(now)):.1f}" y2="12" stroke="{c}" '
             f'stroke-width="4" stroke-linecap="round"/>']
    if stop:
        parts.append(f'<circle cx="{x(stop):.1f}" cy="12" r="6" fill="{LOSS}"/>')
    if target:
        parts.append(f'<circle cx="{x(target):.1f}" cy="12" r="5" fill="none" stroke="{PROFIT}" stroke-width="2"/>')
    parts.append(f'<circle cx="{x(entry):.1f}" cy="12" r="6" fill="{TEXT}"/><circle cx="{x(now):.1f}" cy="12" r="6" fill="{c}"/>')
    labels = ((f'<span style="color:{LOSS}">Stop {inr(stop, 2)}</span>' if stop else '<span class="ax-muted">No stop</span>')
              + f'<span>Entry {inr(entry, 2)}</span><span style="color:{c}">Now {inr(now, 2)}</span>')
    return (f'<div class="ax-xrail"><svg viewBox="0 0 400 24" preserveAspectRatio="none" role="img" '
            f'aria-label="stop, entry and price now">{"".join(parts)}</svg><div class="lb">{labels}</div></div>')


def ticks(items: Sequence[Tuple[bool, str, str, str]]) -> str:
    """(ok, name, small line, time) rows with a round tick."""
    return "".join(
        f'<div class="ax-tick"><span class="i" style="color:{PROFIT if ok else BRAKE};background:'
        f'{GAIN_TINT if ok else WARN_TINT}">{"✓" if ok else "!"}</span><div><div class="n">{esc(n)}</div>'
        + (f'<div class="s">{esc(s)}</div>' if s else "") + f'</div><span class="r">{esc(t)}</span></div>'
        for ok, n, s, t in items)


def rule_rows(items: Sequence[Tuple[str, str, str, str]]) -> str:
    """(name, detail, tag word, tag kind)."""
    return '<div class="ax-rl">' + "".join(
        f'<div><div><div class="n">{esc(n)}</div><div class="s">{esc(s)}</div></div>{tag(w, k)}</div>'
        for n, s, w, k in items) + "</div>"


def kv(rows: Sequence[Tuple[str, str]], colours: Optional[Sequence[str]] = None, sep: bool = False,
       raw: bool = False) -> str:
    """Label left, value right. With raw=True values are HTML (tags, toggles) and must be escaped by the caller."""
    out = []
    for i, (k, v) in enumerate(rows):
        c = colours[i] if colours and i < len(colours) and colours[i] else ""
        v = str(v) if raw else esc(str(v).replace("+₹", "+\u2060₹").replace("−₹", "−\u2060₹"))
        out.append(f'<div class="{"sep" if sep else ""}"><span class="k">{esc(k)}</span>'
                   f'<span class="v"{f" style=color:{c}" if c else ""}>{v}</span></div>')
    return f'<div class="ax-kv">{"".join(out)}</div>'


def toggle(on: bool) -> str:
    return f'<span class="ax-tog{" on" if on else ""}" role="img" aria-label="{"on" if on else "off"}"></span>'


def part_rows(items: Sequence[Tuple[str, str, str, str]]) -> str:
    """Money by part: (name, small line, share text, colour)."""
    return '<div class="ax-prt">' + "".join(
        f'<div><i style="background:{c}"></i><div><div class="n">{esc(n)}</div><div class="s">{esc(s)}</div></div>'
        f'<span class="p">{esc(p)}</span></div>' for n, s, p, c in items) + "</div>"


def menu_list(items: Sequence[Tuple[str, str, str, str, str, str]]) -> str:
    """The phone More list: (icon, colour, title, sub, right text, href)."""
    out = []
    for ic, colour, title, sub, right, href in items:
        out.append(f'<a href="{esc(href)}" target="_self"><span class="ib" style="color:{colour};background:'
                   f'{_alpha(colour, .12)}">{icon(ic)}</span><div><div class="n">{esc(title)}</div>'
                   f'<div class="s">{esc(sub)}</div></div><span class="r">{right}</span><span class="c">›</span></a>')
    return f'<div class="ax-ml">{"".join(out)}</div>'


def grid_table(columns: Sequence[Tuple[str, str, str]], rows: Sequence[Sequence[str]], hrefs: Sequence[str] = (),
               selected: int = -1) -> str:
    """A table of ready-made HTML cells. columns: (heading, css width, align 'L'|'R' + 'o' optional)."""
    cols = " ".join(w for _, w, _ in columns)
    cols_n = " ".join(w for _, w, a in columns if "o" not in a)

    def k(a: str) -> str:
        return " ".join(c for c in ("R" if "R" in a else "", "o" if "o" in a else "") if c)

    head = '<div class="r h">' + "".join(f'<span class="{k(a)}">{esc(h)}</span>' for h, _, a in columns) + "</div>"
    body = []
    for i, cells in enumerate(rows):
        inner = "".join(f'<span class="{k(a)}">{c}</span>' for (_, _, a), c in zip(columns, cells))
        sel = " sel" if i == selected else ""
        href = hrefs[i] if i < len(hrefs) else ""
        body.append(f'<a class="r{sel}" href="{esc(href)}" target="_self">{inner}</a>' if href
                    else f'<div class="r{sel}">{inner}</div>')
    return (f'<div class="ax-ttw"><div class="ax-tt" style="--cols:{cols};--cols-n:{cols_n}">{head}{"".join(body)}'
            f'</div></div>')


# ---------------------------------------------------------------------- v3 components
# Figma "v3 · Components (accessible)": rows of a name with a small grey line and a value on the
# right (Market today, Safety, Market calendar, Connections), tinted banners, the strategy board.
def rows3(items: Sequence[Tuple[str, str, str, str]]) -> str:
    """(name, small line, value, value colour) — value may be a ready-made tag (starts with '<')."""
    out = []
    for n, s, v, c in items:
        val = v if str(v).startswith("<") else (f'<b style="color:{c}">{esc(v)}</b>' if c else f"<b>{esc(v)}</b>")
        out.append(f'<div><div><div class="n">{esc(n)}</div>' + (f'<div class="s">{esc(s)}</div>' if s else "")
                   + f'</div><span class="v">{val}</span></div>')
    return f'<div class="ax-r3">{"".join(out)}</div>'


def banner3(title: str, text: str, kind: str = "bad", right: str = "") -> str:
    """A tinted banner: bad (loss tint, red dot), warn, on (brand tint), ok."""
    dot = '<i class="d"></i>' if kind == "bad" else ""
    return (f'<div class="ax-b3 {kind}"><div><div class="t">{dot}{esc(title)}</div>'
            + (f'<div class="s">{esc(text)}</div>' if text else "") + f'</div>{right}</div>')


def board(columns: Sequence[dict], link: str = "") -> str:
    """The strategy board: columns of {'title', 'items': [{'name', 'sub'}], 'empty'}."""
    cols = []
    for c in columns:
        cards = "".join(f'<div class="cd"><div class="n">{esc(i["name"])}</div><div class="s">{esc(i["sub"])}</div></div>'
                        for i in c["items"]) or f'<div class="e">{esc(c.get("empty", "Nothing here."))}</div>'
        cols.append(f'<div class="col"><div class="h"><span>{esc(c["title"])}</span><span>{len(c["items"])}</span></div>'
                    f'{cards}</div>')
    return f'<div class="ax-board">{"".join(cols)}</div>'


def checks3(items: Sequence[Tuple[str, str, str, str]]) -> str:
    """(state ok|warn|bad, text, small line, right text) with a ✓, clock or ✕ mark."""
    mark = {"ok": ("✓", PROFIT), "warn": ("◷", BRAKE), "bad": ("✕", LOSS)}
    out = []
    for k, t, s, r in items:
        m, c = mark.get(k, ("•", MUTED))
        out.append(f'<div><span class="m" style="color:{c}">{m}</span><div><div class="n">{esc(t)}</div>'
                   + (f'<div class="s">{esc(s)}</div>' if s else "") + f'</div><span class="r" style="color:{c}">'
                   f'{esc(r)}</span></div>')
    return f'<div class="ax-c3">{"".join(out)}</div>'


V3_CSS = f"""
<style>
.ax-r3 > div {{ display:grid; grid-template-columns:minmax(0,1fr) auto; gap:var(--s-xs); align-items:start; padding:5px 0; }}
.ax-r3 .n {{ font:500 15px/1.4 var(--body); color:var(--text); }}
.ax-r3 .s {{ font:400 13px/1.4 var(--body); color:var(--muted); }}
.ax-r3 .v {{ font:600 15px/1.4 var(--body); text-align:right; }}
.ax-b3 {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-md); flex-wrap:wrap;
  border-radius:var(--r-lg); padding:var(--s-lg); }}
.ax-b3 .t {{ font:700 18px/1.4 var(--body); color:var(--text); display:flex; align-items:center; gap:10px; }}
.ax-b3 .s {{ font:400 15px/1.45 var(--body); color:var(--text); margin-top:2px; }}
.ax-b3 .d {{ width:10px; height:10px; border-radius:50%; background:var(--loss); display:inline-block; }}
.ax-b3.bad {{ background:var(--loss-tint); }} .ax-b3.warn {{ background:var(--warn-tint); }}
.ax-b3.on {{ background:var(--brand-tint); padding:var(--s-sm) var(--s-md); }}
.ax-b3.on .t {{ font-size:14px; }} .ax-b3.on .s {{ font-size:13px; color:var(--muted); }}
.ax-b3.ok {{ background:var(--gain-tint); }}
.ax-board {{ display:grid; grid-template-columns:repeat(5,minmax(0,1fr)); gap:var(--s-md); align-items:start; }}
.ax-board .col {{ background:var(--raised); border-radius:var(--r-lg); padding:var(--s-md); display:grid; gap:var(--s-xs); }}
.ax-board .h {{ display:flex; justify-content:space-between; font:600 15px var(--body); color:var(--text); margin-bottom:4px; }}
.ax-board .h span:last-child {{ color:var(--muted); font-weight:500; }}
.ax-board .cd {{ background:var(--surface); border-radius:var(--r-md); padding:var(--s-sm); }}
.ax-board .cd .n {{ font:600 14px/1.35 var(--body); color:var(--text); }}
.ax-board .cd .s {{ font:400 13px/1.4 var(--body); color:var(--muted); margin-top:2px; }}
.ax-board .e {{ font:400 13px/1.4 var(--body); color:var(--muted); }}
@media (max-width:1100px) {{ .ax-board {{ grid-template-columns:repeat(2,minmax(0,1fr)); }} }}
@media (max-width:{MOBILE_MAX}px) {{ .ax-board {{ grid-template-columns:1fr; }} }}
.ax-c3 > div {{ display:grid; grid-template-columns:22px minmax(0,1fr) auto; gap:var(--s-xs); align-items:start; padding:5px 0; }}
.ax-c3 .m {{ font:700 15px/1.4 var(--body); }} .ax-c3 .n {{ font:400 15px/1.4 var(--body); color:var(--text); }}
.ax-c3 .s {{ font:400 13px var(--body); color:var(--muted); }} .ax-c3 .r {{ font:600 13px/1.6 var(--body); }}
.ax-tt .res {{ font-weight:600; }}
.ax-al {{ display:grid; grid-template-columns:10px 90px minmax(0,1fr) auto auto; gap:var(--s-sm); align-items:center;
  padding:12px var(--s-sm); border-bottom:1px solid var(--line); }}
.ax-al:last-child {{ border-bottom:none; }}
.ax-al.new {{ background:var(--selected); border-radius:var(--r-md); }}
.ax-al > i {{ width:8px; height:8px; border-radius:50%; }} .ax-al.new > i {{ background:var(--brand); }}
.ax-al .ax-tag {{ justify-self:start; }}
.ax-al .t {{ font:500 15px/1.4 var(--body); color:var(--text); min-width:0; overflow-wrap:anywhere; }}
.ax-al .w {{ font:400 13px var(--body); color:var(--muted); white-space:nowrap; }}
[data-testid="stMarkdownContainer"] .ax-al a {{ color:var(--brand); font:600 15px var(--body); text-decoration:none; white-space:nowrap; }}
@media (max-width:{MOBILE_MAX}px) {{ .ax-al {{ grid-template-columns:10px minmax(0,1fr) auto; }}
  .ax-al .ax-tag, .ax-al .w {{ display:none; }} }}
.ax-filters.ax-tint a {{ border-color:transparent; background:var(--raised); }}
.ax-filters.ax-tint a.on {{ background:var(--brand-tint); color:var(--brand); border-color:transparent; }}
/* v3 phone screens (A-H frames) */
.ax-back {{ display:inline-flex; align-items:center; min-height:44px; font:500 15px var(--body); color:var(--brand) !important;
  text-decoration:none !important; }}
.ax-lbl {{ font:600 12px var(--body); letter-spacing:.06em; color:var(--muted); margin:6px 0 -4px; }}
.ax-steps {{ display:grid; grid-auto-flow:column; grid-auto-columns:1fr; gap:4px; }}
.ax-steps span {{ text-align:center; padding:8px 0; border-radius:var(--r-sm); background:var(--raised); color:var(--muted);
  font:500 13px var(--body); }}
.ax-steps span.on {{ background:var(--brand-fill); color:var(--on-fill); font-weight:600; }}
[data-testid="stMarkdownContainer"] a.ax-alp {{ display:grid; gap:4px; padding:12px 0; min-height:44px;
  border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
a.ax-alp:last-child {{ border-bottom:0; }}
a.ax-alp .w {{ font:500 13px var(--body); color:var(--muted); }}
a.ax-alp .t {{ font:500 15px/1.4 var(--body); }}
</style>

"""
CSS = CSS + V3_CSS
