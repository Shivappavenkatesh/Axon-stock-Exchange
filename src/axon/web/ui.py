"""Axon v2 design system for the Streamlit monitor.

Source: the Figma page "Axon v2 — End-to-end (MVP + Scalable)" (light, calm, buy and sell first;
Groww-inspired layout with Axon's own colours). The tokens match the Figma variables
"Axon / Color" (Light mode):

  page #F5F6F8 · surface #FFFFFF · subtle #ECEEF2 · line #E7E9EE · text #111827 · muted #6B7280
  gain #08875D · loss #D33A40 · brand #4F46E5 · warn #B45309
  parts: core indigo #4F46E5 · swing teal #0891B2 · intraday amber #D97706
  type   Inter for everything; numbers use tabular figures so columns line up

Gain and loss are a little darker than the Figma swatches (#0E9F6E, #E0464B) so that text in
them reaches 4.5:1 on white. Rules carried over from v1:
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
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------- colour tokens
INK = "#F5F6F8"       # page background (name kept from v1: "the colour behind everything")
SURFACE = "#FFFFFF"   # cards
RAISED = "#ECEEF2"    # subtle fills: tracks, tiles, segmented controls
LINE = "#E7E9EE"
TEXT = "#111827"
MUTED = "#6B7280"     # 4.8:1 on white
FAINT = "#9CA3AF"     # decoration only (fails AA as text)
PROFIT = "#08875D"    # gains and buys (4.5:1 on white)
LOSS = "#D33A40"      # losses and sells (4.7:1 on white)
BRAND = "#4F46E5"
BRAKE = "#B45309"     # warnings and brakes
CORE = BRAND
SWING = "#0891B2"
INTRADAY = "#D97706"
LAB = "#7C3AED"

GAIN_TINT, LOSS_TINT, BRAND_TINT, WARN_TINT = "#E6F6EF", "#FDEEEE", "#EEF0FF", "#FDF4E3"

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
  --brand-tint:{BRAND_TINT}; --warn-tint:{WARN_TINT};
  --head:'Inter',system-ui,sans-serif; --body:'Inter',system-ui,sans-serif; --mono:'Inter',system-ui,sans-serif;
  {RADIUS_VARS}
  {_vars(SPACE_DESKTOP, TYPE_DESKTOP)}
  --gutter:var(--s-lg);   /* one gap between every card, row and column: 20 px desktop, 16 px phone */
  --inset:var(--s-lg);    /* padding inside every card */
  --stack:var(--s-sm);    /* gap between items inside a card */
  --shadow:0 1px 2px rgba(17,24,39,.04);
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
.ax-banner.warn {{ background:var(--warn-tint); border-color:#F3D9A8; color:var(--text); }}
.ax-row {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm); flex-wrap:wrap; }}
.ax-stack {{ display:grid; gap:var(--gutter); }}
.ax-grid {{ display:grid; gap:var(--gutter); grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));
  align-items:stretch; }}
.ax-grid.four {{ grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr)); }}
.ax-grid > * {{ height:100%; }}
.ax-card {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--inset);
  display:flex; flex-direction:column; gap:var(--stack); box-shadow:var(--shadow); }}
.ax-card > .ax-card-body {{ flex:1 1 auto; display:flex; flex-direction:column; gap:var(--stack); }}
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

/* KPI cards (one big number each) */
.ax-kpis {{ display:grid; gap:var(--s-md); grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr)); }}
.ax-kpi {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--s-md) var(--s-lg);
  box-shadow:var(--shadow); min-width:0; }}
.ax-kpi .l {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-kpi .v {{ font:700 var(--t-h5)/1.25 var(--mono); margin:var(--s-3xs) 0; letter-spacing:-.01em; overflow-wrap:anywhere; }}
.ax-kpi .s {{ font:500 var(--t-body-sm) var(--body); color:var(--muted); }}

/* the buys-and-sells table: every row is a link to its trade */
.ax-tt {{ display:grid; }}
.ax-tt > .r {{ display:grid; grid-template-columns:var(--cols); gap:var(--s-sm); align-items:center;
  padding:10px var(--s-sm); border-bottom:1px solid var(--line); color:var(--text); text-decoration:none;
  font:400 var(--t-body-sm) var(--body); border-radius:var(--r-sm); }}
.ax-tt > a.r:hover {{ background:#FAFAFB; }}
.ax-tt > .r.sel {{ background:#F7F7FF; outline:1px solid #D9DBFF; }}
.ax-tt > .r:last-child {{ border-bottom:none; }}
.ax-tt > .r.h {{ padding:6px var(--s-sm); font:500 var(--t-body-sm) var(--body); color:var(--faint); border-bottom:1px solid var(--line);
  text-transform:uppercase; letter-spacing:.03em; }}
.ax-tt .R {{ text-align:right; }}
.ax-tt .m {{ color:var(--muted); }}
.ax-tt .sym {{ font-weight:600; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ax-tt .res {{ font-weight:600; white-space:nowrap; }}
.ax-tt .clip {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}

/* phone trade rows */
.ax-tl > a, .ax-tl > div {{ display:grid; grid-template-columns:auto 1fr auto; gap:var(--s-sm); align-items:center;
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
.ax-tl > :last-child {{ border-bottom:none; }}
.ax-tl .sym {{ font:600 var(--t-body) var(--body); }}
.ax-tl .d {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-tl .a {{ font:600 var(--t-body-sm) var(--mono); text-align:right; }}
.ax-tl .res {{ font:500 var(--t-body-sm) var(--body); text-align:right; }}

/* filter pills (links, so the choice lives in the address) */
.ax-filters {{ display:flex; gap:var(--s-xs); flex-wrap:wrap; align-items:center; }}
.ax-filters a {{ padding:6px var(--s-sm); border-radius:var(--r-full); border:1px solid var(--line); background:var(--surface);
  color:var(--text); text-decoration:none; font:500 var(--t-body-sm) var(--body); white-space:nowrap; }}
.ax-filters a.on {{ background:var(--text); border-color:var(--text); color:#fff; }}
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

.ax-pos {{ display:grid; grid-template-columns:1.3fr .7fr 1fr .9fr 2fr .9fr 1fr; align-items:center; gap:var(--s-sm);
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); color:var(--text); text-decoration:none; }}
.ax-pos:last-child {{ border-bottom:none; }}
.ax-pos.h {{ padding:var(--s-xs) 0 var(--s-3xs); font:500 var(--t-body-sm) var(--body); color:var(--faint);
  text-transform:uppercase; letter-spacing:.03em; }}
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
.ax-list .v {{ font:600 var(--t-body-sm) var(--body); text-align:right; }}
.ax-list a .v::after {{ content:" ›"; color:var(--muted); }}

.ax-check {{ display:grid; grid-template-columns:28px 1fr auto; gap:var(--s-sm); align-items:center;
  padding:var(--s-xs) 0; font:400 var(--t-body-sm) var(--body); }}
.ax-check .i {{ font:700 var(--t-body-sm) var(--body); text-align:center; border-radius:var(--r-full); padding:2px 0; }}
.ax-check .r {{ font:600 var(--t-body-sm) var(--mono); }}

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
    right:0; bottom:0; background:rgba(255,255,255,.97); backdrop-filter:blur(12px); border-top:1px solid var(--line);
    padding:6px 8px 10px; }}
  .ax-tabbar a {{ display:flex; flex-direction:column; align-items:center; gap:2px; padding:6px 0;
    color:var(--muted); text-decoration:none; font:500 var(--t-body-sm) var(--body); min-height:44px; }}
  .ax-tabbar a.on {{ color:var(--brand); font-weight:600; }}
  .ax-tabbar svg {{ width:22px; height:22px; }}
}}
@media (min-width:{MOBILE_MAX + 1}px) and (max-width:1100px) {{
  .ax-strip {{ grid-template-columns:repeat(4,minmax(0,1fr)); }}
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
    """The buys-and-sells table. columns: (heading, key, css width, align 'L'|'R').
    A row with 'href' becomes a link; 'side' renders as a BUY/SELL badge; 'result' uses
    'result_colour'. Rows of the selected position are highlighted."""
    if not rows:
        return f'<div class="ax-note">{esc(empty)}</div>'
    cols = " ".join(w for _, _, w, _ in columns)
    head = '<div class="r h">' + "".join(
        f'<span class="{"R" if a == "R" else ""}">{esc(h)}</span>' for h, _, _, a in columns) + "</div>"
    out = []
    for r in rows:
        cells = []
        for _, key, _, align in columns:
            cls = "R" if align == "R" else ""
            if key == "side":
                cells.append(f'<span>{side_badge(r["side"])}</span>')
            elif key == "result":
                cells.append(f'<span class="res {cls}" style="color:{r.get("result_colour", TEXT)}">'
                             f'{esc(r.get("result", ""))}</span>')
            elif key == "symbol":
                cells.append(f'<span class="sym {cls}">{esc(r["symbol"])}</span>')
            elif key in ("time", "part", "when", "reason"):
                cells.append(f'<span class="m clip {cls}">{esc(r.get(key, ""))}</span>')
            else:
                cells.append(f'<span class="{cls}">{esc(r.get(key, ""))}</span>')
        sel = " sel" if selected is not None and r.get("position_id") == selected else ""
        tag = (f'a class="r{sel}" href="{esc(r["href"])}" target="_self"' if r.get("href") else f'div class="r{sel}"')
        out.append(f'<{tag}>{"".join(cells)}</{tag.split()[0]}>')
    return f'<div class="ax-tt" style="--cols:{cols}">{head}{"".join(out)}</div>'


def trade_rows_phone(rows: Sequence[dict], empty: str = "No trades.") -> str:
    """Phone list: badge · stock and 'qty @ price · time' · value and result."""
    if not rows:
        return f'<div class="ax-note">{esc(empty)}</div>'
    out = []
    for r in rows:
        tag = f'a href="{esc(r["href"])}" target="_self"' if r.get("href") else "div"
        out.append(f'<{tag}>{side_badge(r["side"])}<div><div class="sym">{esc(r["symbol"])}</div>'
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
