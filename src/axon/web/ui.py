"""Axon design system for the Streamlit monitor.

Foundation (from the design deck):
  colour   Ink #07090F · Surface #10141F · Raised #171C2A · Text #F2F4F8 · Profit/Intraday #B8F25C ·
           Core #4FD1E8 · Swing/Brand #8B7CFF · Brake #FFB547 · Loss #FF6B6B
  type     Space Grotesk headlines · DM Sans body and labels · JetBrains Mono numbers
  spacing  3xs…8xl, a desktop and a mobile scale (repeated mobile values are intentional)
  headings display-1…body-sm, a desktop and a mobile size; body and label stay level

Every size and gap below is a token (CSS variables), and the mobile scale replaces the desktop
one under 640 px, so one page serves the web layout and the phone layout.

Accessibility rules applied on top of the deck:
  - no text smaller than body-sm (14 px);
  - text uses Text or Muted (#8A93A6, 6.4:1 on Surface); Faint (#5A6275, 3.0:1) is for lines,
    tracks and decorations only, never for words;
  - colour is never the only signal: P&L carries a sign, chips carry words, rails carry labels.

Components are small functions returning HTML; screens compose them. Every value put into
HTML goes through `esc`.
"""

from __future__ import annotations

import html
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------- colour tokens
INK = "#07090F"
SURFACE = "#10141F"
RAISED = "#171C2A"
LINE = "#262C3D"
TEXT = "#F2F4F8"
MUTED = "#8A93A6"
FAINT = "#5A6275"     # decoration only (fails AA as text)
PROFIT = "#B8F25C"    # also intraday
CORE = "#4FD1E8"
SWING = "#8B7CFF"     # also the brand accent
BRAKE = "#FFB547"
LOSS = "#FF6B6B"

PART_COLOUR = {"core": CORE, "swing": SWING, "intraday": PROFIT}
MODE_COLOUR = {"PAPER": PROFIT, "LIVE": LOSS, "TEST": BRAKE, "OFF": MUTED}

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
# where each step is used (deck: "Steps and use")
#   0    table cells            xs  menu items, ladder rows, calendar cells (small inner elements)
#   sm   tooltips, dropdowns    md  inputs, selects, compact cards: tiles, strip, bands, receipt, tables
#   lg   cards, expanders       xl  hero panels only      full  chips, tags, tab bar, progress bars
MOBILE_MAX = 640

FONTS_URL = ("https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700"
             "&family=JetBrains+Mono:wght@500;700&family=Space+Grotesk:wght@500;700&display=swap")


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


# ---------------------------------------------------------------------- global CSS
CSS = f"""
<style>
@import url('{FONTS_URL}');
:root {{
  --ink:{INK}; --surface:{SURFACE}; --raised:{RAISED}; --line:{LINE}; --text:{TEXT}; --muted:{MUTED};
  --faint:{FAINT}; --profit:{PROFIT}; --core:{CORE}; --swing:{SWING}; --brake:{BRAKE}; --loss:{LOSS};
  --head:'Space Grotesk',system-ui,sans-serif; --body:'DM Sans',system-ui,sans-serif;
  --mono:'JetBrains Mono',ui-monospace,monospace; {RADIUS_VARS}
  {_vars(SPACE_DESKTOP, TYPE_DESKTOP)}
  --gutter:var(--s-lg);   /* one gap between every card, row and column: 20 px desktop, 16 px phone */
  --inset:var(--s-lg);    /* padding inside every card */
  --stack:var(--s-sm);    /* gap between items inside a card */
}}
@media (max-width:{MOBILE_MAX}px) {{ :root {{ {_vars(SPACE_MOBILE, TYPE_MOBILE)} }} }}

html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {{ background:var(--ink); color:var(--text);
  font-family:var(--body); font-size:var(--t-body); }}
[data-testid="stHeader"] {{ background:transparent; }}
[data-testid="stToolbar"], [data-testid="stDecoration"], #MainMenu, footer {{ display:none !important; }}
[data-testid="stSidebar"] {{ background:var(--surface); border-right:1px solid var(--line); }}
[data-testid="stSidebarNav"] a {{ border-radius:var(--r-xs); padding:var(--s-xs) var(--s-sm); }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background:rgba(184,242,92,.12); }}
[data-testid="stSidebarNav"] a span {{ color:var(--muted); font-size:var(--t-body-sm); font-weight:500; }}
[data-testid="stSidebarNav"] a[aria-current="page"] span {{ color:var(--text); }}
[data-testid="stSidebarNavSeparator"] {{ border-color:var(--line); }}
.block-container {{ padding:var(--s-xxl) var(--s-xxl) var(--s-5xl); max-width:1520px; }}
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
[data-testid="stTabs"] [data-baseweb="tab-highlight"] {{ border-radius:var(--r-full); }}
[class*="st-key-card"] {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
  padding:var(--inset); gap:var(--stack) !important; }}
:focus-visible {{ outline:2px solid var(--profit) !important; outline-offset:2px; }}

/* type roles (foundation headings; body and label stay level) */
[data-testid="stMarkdownContainer"] .ax-title {{ font:700 var(--t-h3)/1.15 var(--head); letter-spacing:-.01em;
  color:var(--text); margin:0; }}
.ax-display {{ font:700 var(--t-h2)/1.1 var(--mono); letter-spacing:-.02em; }}
.ax-h {{ font:600 var(--t-h6)/1.3 var(--body); color:var(--text); }}
.ax-num {{ font:700 var(--t-h5)/1.2 var(--mono); }}
.ax-body {{ font:400 var(--t-body)/1.5 var(--body); color:var(--text); }}
.ax-note {{ font:400 var(--t-body-sm)/1.45 var(--body); color:var(--muted); margin-top:var(--s-3xs); }}
.ax-eyebrow {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); letter-spacing:.08em;
  text-transform:uppercase; }}
.ax-mono {{ font-family:var(--mono); }}
.ax-sub {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); margin-top:var(--s-3xs); }}

/* layout pieces */
.ax-head {{ display:flex; justify-content:space-between; align-items:flex-end; gap:var(--s-md); flex-wrap:wrap; }}
.ax-pills {{ display:flex; gap:var(--s-xs); flex-wrap:wrap; align-items:center; }}
.ax-pill {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-full);
  padding:var(--s-xs) var(--s-md); display:flex; gap:var(--s-xs); align-items:center;
  font:500 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-pill b {{ font:700 var(--t-body-sm) var(--mono); }}
.ax-pill.alarm {{ background:rgba(255,107,107,.12); border-color:var(--loss); color:var(--loss); font-weight:600; }}
.ax-banner {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--inset);
  display:flex; justify-content:space-between; align-items:center; gap:var(--stack); flex-wrap:wrap;
  font:500 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-banner.alarm {{ background:rgba(255,107,107,.12); border-color:var(--loss); color:var(--loss); font-weight:600; }}
.ax-row {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm); flex-wrap:wrap; }}
.ax-stack {{ display:grid; gap:var(--gutter); }}
.ax-grid {{ display:grid; gap:var(--gutter); grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));
  align-items:stretch; }}
.ax-grid.four {{ grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr)); }}
.ax-grid > * {{ height:100%; }}
.ax-card {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg); padding:var(--inset);
  display:flex; flex-direction:column; gap:var(--stack); }}
.ax-card > .ax-card-body {{ flex:1 1 auto; display:flex; flex-direction:column; gap:var(--stack); }}
.ax-chip {{ display:inline-flex; align-items:center; gap:var(--s-xxs); padding:var(--s-3xs) var(--s-sm);
  border-radius:var(--r-full); font:700 var(--t-body-sm) var(--mono); letter-spacing:.04em; text-transform:uppercase;
  white-space:nowrap; }}
.ax-chip i {{ width:6px; height:6px; border-radius:50%; display:inline-block; }}
[data-testid="stMarkdownContainer"] a.ax-link {{ color:var(--profit); text-decoration:none;
  font:600 var(--t-body-sm) var(--body); }}
[data-testid="stMarkdownContainer"] a.ax-link:hover {{ text-decoration:underline; }}
[data-testid="stMarkdownContainer"] a:has(> .ax-card) {{ color:inherit; text-decoration:none; }}

.ax-orb {{ display:flex; justify-content:center; margin:var(--s-sm) 0 var(--s-xs); }}
.ax-orb svg {{ width:220px; height:220px; max-width:100%; }}
.ax-legend {{ display:grid; gap:var(--s-sm); margin-top:var(--s-xs); }}
.ax-legend .lab {{ display:flex; gap:var(--s-xs); align-items:center; font:500 var(--t-body-sm) var(--body); }}
.ax-legend .val {{ white-space:nowrap; font:500 var(--t-body-sm) var(--mono); }}
.ax-legend .m {{ font:700 var(--t-body-sm) var(--mono); margin-left:var(--s-xs); }}
.ax-dot {{ width:8px; height:8px; border-radius:50%; display:inline-block; flex:none; }}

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
.ax-strip .v {{ font:700 var(--t-body-sm) var(--mono); margin-top:var(--s-3xs); }}

.ax-pos {{ display:grid; grid-template-columns:1.3fr 1fr 2.4fr .9fr 1fr; align-items:center; gap:var(--s-sm);
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); }}
.ax-pos:last-child {{ border-bottom:none; }}
.ax-table {{ width:100%; border-collapse:collapse; font:400 var(--t-body-sm) var(--body); }}
.ax-table th {{ text-align:left; padding:var(--s-3xs) var(--s-xs); font:500 var(--t-body-sm) var(--mono); color:var(--muted); border-bottom:1px solid var(--line); white-space:nowrap; }}
.ax-table td {{ padding:var(--s-xs); border-bottom:1px solid var(--line); vertical-align:top; }}
.ax-table tr:last-child td {{ border-bottom:none; }}
.ax-pos.h {{ padding:var(--s-xs) 0 var(--s-3xs); border:none; font:500 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-pos .sym {{ font:600 var(--t-body) var(--body); }}
.ax-pos .why {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-pos .q {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-pos .n {{ font:700 var(--t-body-sm) var(--mono); }}
.ax-pos svg {{ width:100%; height:26px; display:block; }}

.ax-band {{ background:rgba(184,242,92,.06); border:1px solid var(--line); border-radius:var(--r-md);
  padding:var(--s-sm) var(--s-md); display:flex; gap:var(--s-sm); align-items:center; flex-wrap:wrap; }}
.ax-band b {{ font:600 var(--t-body-sm) var(--body); }}
.ax-bar {{ flex:1; min-width:120px; height:8px; background:var(--raised); border-radius:var(--r-full); overflow:hidden; }}
.ax-bar > div {{ height:100%; border-radius:var(--r-full); }}

.ax-feed {{ display:grid; }}
.ax-feed > div {{ display:grid; grid-template-columns:52px 12px 1fr; gap:var(--s-sm); padding:var(--s-xs) 0; }}
.ax-feed .t {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-feed .d {{ width:8px; height:8px; border-radius:50%; margin-top:6px; }}
.ax-feed .h {{ font:600 var(--t-body-sm) var(--body); }}
.ax-feed .s {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-ecg svg {{ width:100%; height:36px; display:block; }}

.ax-ladder > div {{ display:grid; grid-template-columns:4px 72px 1fr; gap:var(--s-md); align-items:center;
  padding:var(--s-xs) var(--s-sm); border-radius:var(--r-xs); }}
.ax-ladder .k {{ width:4px; height:22px; border-radius:4px; }}
.ax-ladder .p {{ font:700 var(--t-body-sm) var(--mono); }}
.ax-ladder .x {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-ladder .here {{ background:rgba(184,242,92,.10); }}
.ax-ladder .here .x {{ color:var(--text); font-weight:600; }}

.ax-poscard {{ background:var(--surface); border:1px solid var(--line); border-radius:var(--r-lg);
  padding:var(--inset); display:flex; flex-direction:column; gap:var(--stack); }}
.ax-poscard .foot {{ margin-top:auto; }}
.ax-poscard .sym {{ font:700 var(--t-h6) var(--head); }}
.ax-poscard .px {{ font:700 var(--t-h6) var(--mono); }}
.ax-poscard .sub {{ font:500 var(--t-body-sm) var(--mono); color:var(--muted); }}
.ax-poscard svg {{ width:100%; height:26px; display:block; }}
.ax-poscard .lv {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:var(--s-xs);
  font:500 var(--t-body-sm) var(--mono); }}
.ax-poscard .lv span {{ display:flex; flex-direction:column; }}
.ax-poscard .lv span:nth-child(2) {{ text-align:center; align-items:center; }}
.ax-poscard .lv span:nth-child(3) {{ text-align:right; align-items:flex-end; }}
.ax-poscard .lv small {{ font:400 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-poscard .foot .sub {{ min-width:0; }}
a.ax-link {{ white-space:nowrap; }}

.ax-list > a, .ax-list > div {{ display:flex; justify-content:space-between; align-items:center; gap:var(--s-sm);
  padding:var(--s-sm) 0; border-bottom:1px solid var(--line); text-decoration:none; color:var(--text); }}
.ax-list > :last-child {{ border-bottom:none; }}
.ax-list .k {{ font:500 var(--t-body-sm) var(--body); color:var(--muted); }}
.ax-list .v {{ font:600 var(--t-body-sm) var(--mono); text-align:right; }}
.ax-list a .v::after {{ content:" ›"; color:var(--muted); }}

.ax-check {{ display:grid; grid-template-columns:24px 1fr auto; gap:var(--s-sm); align-items:center;
  padding:var(--s-xs) 0; font:400 var(--t-body-sm) var(--body); }}
.ax-check .i {{ font:700 var(--t-body) var(--mono); text-align:center; }}
.ax-check .r {{ font:600 var(--t-body-sm) var(--mono); }}

.ax-receipt {{ background:#ECEDE6; color:#14161C; border-radius:var(--r-md); padding:var(--inset);
  font:500 var(--t-body-sm) var(--mono); }}
.ax-receipt .row {{ display:flex; justify-content:space-between; padding:var(--s-3xs) 0; }}
.ax-receipt .row span:nth-child(2) {{ color:#5B6170; margin-left:auto; margin-right:var(--s-md); }}
.ax-receipt .tot {{ border-top:1px solid #C9CBC2; margin-top:var(--s-xs); padding-top:var(--s-xs); font-weight:700; }}
.ax-receipt .hd {{ letter-spacing:.06em; text-transform:uppercase; color:#5B6170; margin-bottom:var(--s-xs); }}

.ax-heat {{ display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:var(--s-xxs); }}
.ax-heat > div {{ aspect-ratio:1; border-radius:var(--r-xs); display:flex; align-items:flex-end; justify-content:flex-end;
  padding:3px 5px; font:500 var(--t-body-sm) var(--mono); }}

.ax-hero {{ border-radius:var(--r-xl); padding:var(--s-xl); border:1px solid var(--line);
  background:radial-gradient(120% 120% at 0% 0%, rgba(184,242,92,.14), transparent 55%), var(--surface); }}

/* phone: bottom tab bar (03 Pulse … 10 Income) */
.ax-tabbar {{ display:none; }}
.ax-only-phone {{ display:none; }}
@media (max-width:{MOBILE_MAX}px) {{
  .block-container {{ padding:var(--s-md) var(--s-md) 120px; }}
  [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebar"], [data-testid="stHeader"] {{ display:none; }}
  .ax-only-web, [class*="st-key-web"] {{ display:none !important; }}
  .ax-only-phone {{ display:block; }}
  .ax-strip {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
  .ax-pos {{ grid-template-columns:1.3fr 1fr 1fr; }}
  .ax-pos .rail, .ax-pos .q {{ display:none; }}
  .ax-head {{ align-items:flex-start; }}
  .ax-strip {{ gap:var(--s-xs); }}
  .ax-tabbar {{ display:grid; grid-template-columns:repeat(5,1fr); position:fixed; z-index:1000; left:16px;
    right:16px; bottom:16px; background:rgba(23,28,42,.94); backdrop-filter:blur(12px); border:1px solid var(--line);
    border-radius:var(--r-full); padding:6px; box-shadow:0 12px 32px rgba(0,0,0,.45); }}
  .ax-tabbar a {{ display:flex; flex-direction:column; align-items:center; gap:2px; padding:8px 0; border-radius:var(--r-full);
    color:var(--muted); text-decoration:none; font:500 var(--t-body-sm) var(--body); min-height:44px; }}
  .ax-tabbar a.on {{ background:rgba(184,242,92,.14); color:var(--profit); }}
  .ax-tabbar svg {{ width:22px; height:22px; }}
}}
@media (min-width:{MOBILE_MAX + 1}px) and (max-width:1100px) {{
  .ax-strip {{ grid-template-columns:repeat(4,minmax(0,1fr)); }}
}}
@media (prefers-reduced-motion: reduce) {{ * {{ animation:none !important; transition:none !important; }} }}
</style>
"""


# ---------------------------------------------------------------------- components
def _alpha(hex_colour: str, a: float) -> str:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{a})"


def chip(text: str, colour: str = PROFIT) -> str:
    return (f'<span class="ax-chip" style="color:{colour};background:{_alpha(colour, .14)}">'
            f'<i style="background:{colour}"></i>{esc(text)}</span>')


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


def orb(segments: Sequence[Tuple[float, str]], centre_value: str, centre_sub: str, centre_sub_colour: str,
        foot: str, eyebrow: str = "") -> str:
    """The book orb: one arc per part, sized by its share of the book (03 Pulse / W1)."""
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
    top = (f'<text x="{c}" y="82" text-anchor="middle" fill="{MUTED}" font-family="JetBrains Mono" font-size="11" '
           f'letter-spacing="1.5">{esc(eyebrow)}</text>') if eyebrow else ""
    return (f'<div class="ax-orb"><svg viewBox="0 0 220 220" role="img" aria-label="Book value {esc(centre_value)}, '
            f'{esc(centre_sub)}"><circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{RAISED}" stroke-width="14"/>'
            f'{"".join(arcs)}<circle cx="{c}" cy="{c}" r="70" fill="{RAISED}" opacity=".55"/>{top}'
            f'<text x="{c}" y="108" text-anchor="middle" fill="{TEXT}" font-family="JetBrains Mono" font-weight="700" '
            f'font-size="22">{esc(centre_value)}</text>'
            f'<text x="{c}" y="131" text-anchor="middle" fill="{centre_sub_colour}" font-family="DM Sans" '
            f'font-weight="600" font-size="14">{esc(centre_sub)}</text>'
            f'<text x="{c}" y="150" text-anchor="middle" fill="{MUTED}" font-family="JetBrains Mono" '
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
        lo, hi = min(entry, now) * 0.97, max(entry, now) * 1.03
    else:
        lo, hi = min(stop, now), max(target, now)
    span = (hi - lo) or 1.0
    x = lambda p: 8 + (p - lo) / span * 254  # noqa: E731
    xe, xn = x(entry), x(now)
    colour = PROFIT if now >= entry else LOSS
    seg = (f'<line x1="{min(xe, xn):.1f}" y1="13" x2="{max(xe, xn):.1f}" y2="13" stroke="{colour}" '
           f'stroke-width="4" stroke-linecap="round"/>')
    ends = ""
    if stop and target and target > stop:
        ends = (f'<circle cx="{x(stop):.1f}" cy="13" r="4" fill="{LOSS}"/>'
                f'<circle cx="{x(target):.1f}" cy="13" r="4" fill="{PROFIT}"/>')
    return (f'<svg viewBox="0 0 270 26" preserveAspectRatio="none" role="img" '
            f'aria-label="price {now:.2f}, entry {entry:.2f}'
            + (f', stop {stop:.2f}, target {target:.2f}' if stop and target else "") + '">'
            f'<line x1="8" y1="13" x2="262" y2="13" stroke="{RAISED}" stroke-width="4" stroke-linecap="round"/>'
            f'{seg}{ends}<line x1="{xe:.1f}" y1="4" x2="{xe:.1f}" y2="22" stroke="{TEXT}" stroke-width="1.5"/>'
            f'<circle cx="{xn:.1f}" cy="13" r="6" fill="{INK}" stroke="{colour}" stroke-width="3"/></svg>')


def positions_table(rows: Sequence[dict]) -> str:
    head = ('<div class="ax-pos h"><span>Stock</span><span class="q">Qty · entry</span><span class="rail">Rail</span>'
            '<span>Now</span><span>P&amp;L</span></div>')
    body = "".join(
        f'<div class="ax-pos"><div><div class="sym">{esc(r["symbol"])}</div><div class="why">{esc(r["sub"])}</div></div>'
        f'<div class="q">{r["quantity"]:,} · {r["avg_price"]:,.2f}</div>'
        f'<div class="rail">{rail(r["stop"], r["avg_price"], r["ltp"], r["target"])}</div>'
        f'<div class="n">{r["ltp"]:,.2f}</div>'
        f'<div class="n" style="color:{tone(r["pnl"])}">{inr(r["pnl"], sign=True)}</div></div>' for r in rows)
    return head + body


def position_card(r: dict, link: str = "") -> str:
    """04 Trades: one open position as a card on its rail. Every card has the same rows, so
    cards side by side line up (a core holding has no stop or target and says so)."""
    def lv(label: str, value: str, colour: str) -> str:
        return f'<span style="color:{colour}"><small>{label}</small>{value}</span>'

    has = bool(r["stop"] and r["target"])
    levels = ('<div class="lv">'
              + lv("stop", f"{r['stop']:,.2f}" if has else "none", LOSS if has else MUTED)
              + lv("entry", f"{r['avg_price']:,.2f}", TEXT)
              + lv("target", f"{r['target']:,.2f}" if has else "long-term", PROFIT if has else MUTED) + "</div>")
    foot = f'<a class="ax-link" href="{esc(link)}" target="_self">X-ray ›</a>' if link else ""
    return (f'<div class="ax-poscard"><div class="ax-row"><div><div class="sym">{esc(r["symbol"])}</div>'
            f'<div class="sub">{r["quantity"]:,} @ {r["avg_price"]:,.2f} · {esc(r["part"])}</div></div>'
            f'<div style="text-align:right"><div class="px">{r["ltp"]:,.2f}</div>'
            f'<div class="sub" style="color:{tone(r["pnl"])}">{inr(r["pnl"], sign=True)} '
            f'&nbsp;{pct(r["pnl_pct"])}</div></div></div>'
            f'{rail(r["stop"], r["avg_price"], r["ltp"], r["target"])}{levels}'
            f'<div class="ax-row foot"><span class="sub">{esc(r["sub"])}</span>{foot}</div></div>')


def band(label: str, pct_: float, text: str, colour: str = PROFIT) -> str:
    pct_ = max(0.0, min(100.0, pct_))
    return (f'<div class="ax-band"><b>{esc(label)}</b><div class="ax-bar" role="progressbar" '
            f'aria-valuenow="{pct_:.0f}" aria-valuemin="0" aria-valuemax="100"><div style="width:{max(pct_, 2):.0f}%;'
            f'background:{colour}"></div></div><span class="ax-mono" style="color:{colour};'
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
        f'<div class="ax-check"><span class="i" style="color:{PROFIT if ok else BRAKE}">{"✓" if ok else "!"}</span>'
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
    """05 Trade X-ray: expected against actual, then the totals."""
    body = "".join(f'<div class="row"><span>{esc(k)}</span><span>{esc(e)}</span><span>{esc(a)}</span></div>'
                   for k, e, a in rows)
    tot = "".join(f'<div class="row"><span>{esc(k)}</span><span>{esc(v)}</span></div>' for k, v in totals)
    return f'<div class="ax-receipt"><div class="hd">{esc(title)}</div>{body}<div class="tot">{tot}</div></div>'


def heatmap(days: Sequence[Tuple[str, Optional[float]]]) -> str:
    """Month grid of daily returns (10 Income). (label, pct or None for no trading)."""
    cells = []
    for label, v in days:
        if v is None:
            cells.append(f'<div style="background:{RAISED};color:{MUTED}">{esc(label)}</div>')
            continue
        strength = min(1.0, abs(v) / 1.0)
        colour = PROFIT if v >= 0 else LOSS
        fg = INK if strength > .5 else TEXT
        cells.append(f'<div title="{esc(label)}: {v:+.2f}%" style="background:{_alpha(colour, .25 + .65 * strength)};'
                     f'color:{fg}">{esc(label)}</div>')
    return f'<div class="ax-heat">{"".join(cells)}</div>'


def engine_card(lines: List[str], healthy: bool) -> str:
    colour = PROFIT if healthy else LOSS
    body = "".join(f'<div class="ax-mono" style="color:{MUTED};font-size:var(--t-body-sm)">'
                   f'{esc(x)}</div>' for x in lines)
    return (f'<div class="ax-card" style="background:{INK};padding:var(--s-md)">'
            f'{chip("ENGINE HEALTHY" if healthy else "ENGINE STOPPED", colour)}{body}</div>')


# ---------------------------------------------------------------------- phone tab bar
_ICONS = {
    "pulse": '<path d="M3 12h4l2-5 4 10 2-5h6" fill="none" stroke="currentColor" stroke-width="2" '
             'stroke-linecap="round" stroke-linejoin="round"/>',
    "trades": '<path d="M4 7h16M4 12h16M4 17h10" fill="none" stroke="currentColor" stroke-width="2" '
              'stroke-linecap="round"/>',
    "safety": '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z" fill="none" stroke="currentColor" '
              'stroke-width="2" stroke-linejoin="round"/>',
    "reports": '<path d="M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6" fill="none" stroke="currentColor" '
               'stroke-width="2" stroke-linejoin="round"/>',
    "me": '<circle cx="12" cy="8" r="4" fill="none" stroke="currentColor" stroke-width="2"/><path d="M4 21c1-4 '
          '4.5-6 8-6s7 2 8 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
}
TABS = [("pulse", "Pulse", "/"), ("trades", "Trades", "/trades"), ("safety", "Safety", "/safety"),
        ("reports", "Reports", "/reports"), ("me", "Me", "/me")]


def tabbar(active: str) -> str:
    links = "".join(
        f'<a href="{href}" target="_self" class="{"on" if key == active else ""}" '
        f'{"aria-current=page" if key == active else ""}><svg viewBox="0 0 24 24" aria-hidden="true">{_ICONS[key]}'
        f'</svg>{label}</a>' for key, label, href in TABS)
    return f'<nav class="ax-tabbar" aria-label="Main">{links}</nav>'


def grid(items: Sequence[str], four: bool = False) -> str:
    """Cards in a wrapping grid: every card in a row gets the row's height."""
    return f'<div class="ax-grid{" four" if four else ""}">{"".join(items)}</div>'


def banner(text_html: str, alarm: bool = False) -> str:
    return f'<div class="ax-banner{" alarm" if alarm else ""}">{text_html}</div>'
