"""Axon Observatory design system for the Streamlit monitor (Figma: "Axon — Experience Mockups").

Tokens, global CSS and small HTML components (cards, chips, the book orb, position rails,
the brake ladder, the cycle feed). Screens compose these; nothing here reads the ledger.
Every value put into HTML goes through `esc`.

Layout rules (web and mobile from one code path):
- wide screens: left sidebar + cards in st.columns, as in the W1/W2 artboards;
- under 640 px Streamlit stacks the columns, and the CSS below tightens padding and type,
  so the same page becomes the phone layout (03 Pulse, 04 Trades, 06 Safety).
"""

from __future__ import annotations

import html
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------- tokens
INK = "#07090F"
SURFACE = "#10141F"
RAISED = "#171C2A"
LINE = "#262C3D"
TEXT = "#F2F4F8"
MUTED = "#8A93A6"
FAINT = "#5A6275"
PROFIT = "#B8F25C"   # also intraday
CORE = "#4FD1E8"
SWING = "#8B7CFF"    # also the brand accent
BRAKE = "#FFB547"
LOSS = "#FF6B6B"

PART_COLOUR = {"core": CORE, "swing": SWING, "intraday": PROFIT}
MODE_COLOUR = {"PAPER": PROFIT, "LIVE": LOSS, "TEST": BRAKE, "OFF": FAINT}

FONTS_URL = ("https://fonts.googleapis.com/css2?family=DM+Sans:opsz,wght@9..40,400;9..40,500;9..40,600;9..40,700"
             "&family=JetBrains+Mono:wght@500;700&family=Space+Grotesk:wght@500;700&display=swap")


def esc(value) -> str:
    return html.escape(str(value), quote=True)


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


def tone(v: float) -> str:
    return PROFIT if v > 0 else LOSS if v < 0 else TEXT


CSS = f"""
<style>
@import url('{FONTS_URL}');
:root {{
  --ink:{INK}; --surface:{SURFACE}; --raised:{RAISED}; --line:{LINE}; --text:{TEXT}; --muted:{MUTED};
  --faint:{FAINT}; --profit:{PROFIT}; --core:{CORE}; --swing:{SWING}; --brake:{BRAKE}; --loss:{LOSS};
  --head:'Space Grotesk',system-ui,sans-serif; --body:'DM Sans',system-ui,sans-serif;
  --mono:'JetBrains Mono',ui-monospace,monospace;
}}
html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] {{ background:var(--ink); color:var(--text);
  font-family:var(--body); }}
[data-testid="stHeader"] {{ background:transparent; }}
[data-testid="stToolbar"], [data-testid="stDecoration"], #MainMenu, footer {{ display:none !important; }}
[data-testid="stSidebar"] {{ background:var(--surface); border-right:1px solid var(--line); }}
[data-testid="stSidebarNav"] a {{ border-radius:12px; padding:10px 12px; }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background:rgba(184,242,92,.12); }}
[data-testid="stSidebarNav"] a span {{ color:var(--muted); font-size:14.5px; font-weight:500; }}
[data-testid="stSidebarNav"] a[aria-current="page"] span {{ color:var(--text); }}
.block-container {{ padding:28px 32px 48px; max-width:1500px; }}
[class*="st-key-card"] {{ background:var(--surface); border:1px solid var(--line); border-radius:20px;
  padding:18px 20px; }}
.ax-h {{ font:600 15px var(--body); color:var(--text); }}
.ax-note {{ font:400 12.5px var(--body); color:var(--muted); margin:2px 0 0; }}
[data-testid="stMarkdownContainer"] .ax-title {{ font:700 30px/1.15 var(--head); letter-spacing:-.3px;
  color:var(--text); margin:0; }}
h1,h2,h3 {{ font-family:var(--head) !important; color:var(--text) !important; letter-spacing:-.01em; }}
p, li, label, span {{ color:inherit; }}
[data-testid="stVerticalBlockBorderWrapper"] > div {{ gap:16px; }}
[data-testid="stExpander"] {{ background:var(--surface); border:1px solid var(--line); border-radius:16px; }}
[data-testid="stDataFrame"] {{ border:1px solid var(--line); border-radius:14px; overflow:hidden; }}

.ax-mono {{ font-family:var(--mono); }}
.ax-head {{ display:flex; justify-content:space-between; align-items:center; gap:16px; flex-wrap:wrap;
  margin-bottom:6px; }}
.ax-sub {{ font:500 12.5px var(--mono); color:var(--muted); margin-top:4px; }}
.ax-pills {{ display:flex; gap:10px; flex-wrap:wrap; align-items:center; }}
.ax-pill {{ background:var(--surface); border:1px solid var(--line); border-radius:12px; padding:8px 12px;
  display:flex; gap:8px; align-items:center; font:500 13px var(--body); color:var(--muted); }}
.ax-pill b {{ font:700 12px var(--mono); }}
.ax-pill.alarm {{ background:rgba(255,107,107,.12); border-color:var(--loss); color:var(--loss); font-weight:600; }}
.ax-pill.ok {{ color:var(--muted); }}

.ax-card {{ background:var(--surface); border:1px solid var(--line); border-radius:20px; padding:20px;
  margin-bottom:16px; }}
.ax-row {{ display:flex; justify-content:space-between; align-items:center; gap:12px; }}
.ax-chip {{ display:inline-flex; align-items:center; gap:6px; padding:5px 10px; border-radius:99px;
  font:700 11px var(--mono); letter-spacing:.66px; text-transform:uppercase; white-space:nowrap; }}
.ax-chip i {{ width:6px; height:6px; border-radius:50%; display:inline-block; }}

.ax-orb {{ display:flex; justify-content:center; margin:12px 0 8px; }}
.ax-orb svg {{ width:210px; height:210px; max-width:100%; }}
.ax-legend {{ display:grid; gap:10px; margin-top:6px; }}
.ax-legend .lab {{ display:flex; gap:8px; align-items:center; font:500 13px var(--body); }}
.ax-legend .val {{ white-space:nowrap; }}
.ax-dot {{ width:8px; height:8px; border-radius:50%; display:inline-block; }}
.ax-legend .v {{ font:500 12.5px var(--mono); color:var(--text); }}
.ax-legend .m {{ font:700 11px var(--mono); margin-left:8px; }}

.ax-tiles {{ display:grid; gap:10px; }}
.ax-tile {{ background:var(--ink); border-radius:12px; padding:10px 12px; }}
.ax-tile .l {{ font:400 12px var(--body); color:var(--muted); }}
.ax-tile .v {{ font:700 18px var(--mono); margin:2px 0; }}
.ax-tile .s {{ font:400 11px var(--body); color:var(--faint); }}

.ax-strip {{ display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:10px; }}
.ax-strip > div {{ background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:10px 14px; }}
.ax-strip .l {{ font:400 11.5px var(--body); color:var(--muted); }}
.ax-strip .v {{ font:700 12px var(--mono); margin-top:2px; }}

.ax-pos {{ display:grid; grid-template-columns:1.3fr 1fr 2.6fr .9fr .9fr; align-items:center; gap:10px;
  padding:10px 0; border-bottom:1px solid var(--line); }}
.ax-pos:last-child {{ border-bottom:none; }}
.ax-pos.h {{ padding:8px 0 4px; border:none; font:500 11px var(--mono); color:var(--faint); }}
.ax-pos .sym {{ font:600 14px var(--body); }}
.ax-pos .why {{ font:400 11px var(--body); color:var(--faint); }}
.ax-pos .q {{ font:500 12.5px var(--mono); color:var(--muted); }}
.ax-pos .n {{ font:700 13px var(--mono); }}
.ax-pos svg {{ width:100%; height:26px; display:block; }}

.ax-band {{ background:rgba(184,242,92,.08); border:1px solid rgba(184,242,92,.3); border-radius:14px;
  padding:12px 14px; display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin-top:8px; }}
.ax-band b {{ font:600 13.5px var(--body); }}
.ax-bar {{ flex:1; min-width:120px; height:8px; background:var(--raised); border-radius:99px; overflow:hidden; }}
.ax-bar > div {{ height:100%; border-radius:99px; }}

.ax-feed {{ display:grid; gap:2px; }}
.ax-feed > div {{ display:grid; grid-template-columns:44px 12px 1fr; gap:10px; padding:7px 0; }}
.ax-feed .t {{ font:500 11.5px var(--mono); color:var(--faint); }}
.ax-feed .d {{ width:8px; height:8px; border-radius:50%; margin-top:4px; }}
.ax-feed .h {{ font:600 13px var(--body); }}
.ax-feed .s {{ font:400 11.5px var(--body); color:var(--muted); }}
.ax-ecg svg {{ width:100%; height:32px; display:block; }}

.ax-ladder > div {{ display:grid; grid-template-columns:4px 64px 1fr; gap:14px; align-items:center;
  padding:9px 10px; border-radius:12px; }}
.ax-ladder .k {{ width:4px; height:20px; border-radius:4px; }}
.ax-ladder .p {{ font:700 13px var(--mono); }}
.ax-ladder .x {{ font:400 13px var(--body); color:var(--muted); }}
.ax-ladder .here {{ background:rgba(184,242,92,.10); }}
.ax-ladder .here .x {{ color:var(--text); font-weight:600; }}

.ax-poscard {{ background:var(--surface); border:1px solid var(--line); border-radius:18px; padding:16px 18px;
  margin-bottom:12px; }}
.ax-poscard .top {{ display:flex; justify-content:space-between; }}
.ax-poscard .sym {{ font:700 16px var(--head); }}
.ax-poscard .px {{ font:700 18px var(--mono); }}
.ax-poscard .sub {{ font:500 12px var(--mono); color:var(--muted); }}
.ax-poscard svg {{ width:100%; height:26px; display:block; margin:10px 0 6px; }}
.ax-poscard .lv {{ display:flex; justify-content:space-between; font:500 11px var(--mono); }}

/* phones: the 390 px artboards */
@media (max-width: 640px) {{
  .block-container {{ padding:14px 14px 40px; }}
  [data-testid="stMarkdownContainer"] .ax-title {{ font-size:26px; }}
  [class*="st-key-card"] {{ padding:14px 16px; border-radius:18px; }}
  .ax-card {{ padding:16px; border-radius:18px; }}
  .ax-strip {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
  .ax-pos {{ grid-template-columns:1.2fr 1fr .9fr; }}
  .ax-pos .rail, .ax-pos.h .rail, .ax-pos .q, .ax-pos.h .q {{ display:none; }}
  .ax-orb svg {{ width:230px; height:230px; }}
}}
@media (min-width: 641px) and (max-width: 1100px) {{
  .ax-strip {{ grid-template-columns:repeat(3,minmax(0,1fr)); }}
}}
</style>
"""


# ---------------------------------------------------------------------- components
def chip(text: str, colour: str = PROFIT) -> str:
    return (f'<span class="ax-chip" style="color:{colour};background:{_alpha(colour, .14)}">'
            f'<i style="background:{colour}"></i>{esc(text)}</span>')


def _alpha(hex_colour: str, a: float) -> str:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{a})"


def card(title: str, body: str, right: str = "", note: str = "", style: str = "") -> str:
    head = (f'<div class="ax-row"><div><div class="ax-h">{esc(title)}</div>'
            + (f'<div class="ax-note">{esc(note)}</div>' if note else "") + f"</div>{right}</div>") if title else ""
    return f'<div class="ax-card" style="{style}">{head}{body}</div>'


def header(title: str, sub: str, pills: Sequence[str] = ()) -> str:
    return (f'<div class="ax-head"><div><div class="ax-title">{esc(title)}</div><div class="ax-sub">{esc(sub)}</div>'
            f'</div><div class="ax-pills">{"".join(pills)}</div></div>')


def mode_pill(part: str, mode: str) -> str:
    return f'<div class="ax-pill">{esc(part.title())} <b style="color:{MODE_COLOUR.get(mode, FAINT)}">{esc(mode)}</b></div>'


def orb(segments: Sequence[Tuple[float, str]], centre_value: str, centre_sub: str, centre_sub_colour: str,
        foot: str) -> str:
    """The book orb: one arc per part, sized by its share of the book (03 Pulse / W1)."""
    total = sum(max(0.0, v) for v, _ in segments) or 1.0
    r, c = 88.0, 105.0
    circ = 2 * 3.14159265 * r
    gap = 10.0 if len([v for v, _ in segments if v > 0]) > 1 else 0.0
    arcs, offset = [], 0.0
    for v, colour in segments:
        if v <= 0:
            continue
        length = max(0.0, v / total * circ - gap)
        arcs.append(f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{colour}" stroke-width="14" '
                    f'stroke-linecap="round" stroke-dasharray="{length:.1f} {circ:.1f}" '
                    f'stroke-dashoffset="{-offset:.1f}" transform="rotate(-90 {c} {c})"/>')
        offset += v / total * circ
    return (f'<div class="ax-orb"><svg viewBox="0 0 210 210" role="img" aria-label="Book value {esc(centre_value)}">'
            f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="{RAISED}" stroke-width="14"/>{"".join(arcs)}'
            f'<circle cx="{c}" cy="{c}" r="66" fill="{RAISED}" opacity=".55"/>'
            f'<text x="{c}" y="100" text-anchor="middle" fill="{TEXT}" font-family="JetBrains Mono" font-weight="700" '
            f'font-size="21">{esc(centre_value)}</text>'
            f'<text x="{c}" y="122" text-anchor="middle" fill="{centre_sub_colour}" font-family="DM Sans" '
            f'font-weight="600" font-size="13">{esc(centre_sub)}</text>'
            f'<text x="{c}" y="140" text-anchor="middle" fill="{FAINT}" font-family="JetBrains Mono" '
            f'font-size="10.5">{esc(foot)}</text></svg></div>')


def legend(rows: Iterable[Tuple[str, str, str, str]]) -> str:
    """rows: (label, colour, value, mode)."""
    out = []
    for label, colour, value, mode in rows:
        out.append(f'<div class="ax-row"><span class="lab"><i class="ax-dot" style="background:{colour}"></i>'
                   f'{esc(label)}</span><span class="val"><span class="v">{esc(value)}</span><span class="m" '
                   f'style="color:{MODE_COLOUR.get(mode, FAINT)}">{esc(mode)}</span></span></div>')
    return f'<div class="ax-legend">{"".join(out)}</div>'


def tiles(items: Iterable[Tuple[str, str, str, str]], columns: int = 1) -> str:
    """items: (label, value, sub, value colour)."""
    body = "".join(f'<div class="ax-tile"><div class="l">{esc(l)}</div><div class="v" style="color:{c}">{esc(v)}'
                   f'</div><div class="s">{esc(s)}</div></div>' for l, v, s, c in items)
    return f'<div class="ax-tiles" style="grid-template-columns:repeat({columns},minmax(0,1fr))">{body}</div>'


def strip(items: Iterable[Tuple[str, str, str]]) -> str:
    """The status strip under Mission control: (label, value, colour)."""
    return '<div class="ax-strip">' + "".join(
        f'<div><div class="l">{esc(l)}</div><div class="v" style="color:{c}">{esc(v)}</div></div>'
        for l, v, c in items) + "</div>"


def rail(stop: Optional[float], entry: float, now: float, target: Optional[float]) -> str:
    """A position on its rail: stop (left) … entry │ … target (right), the dot is the price now."""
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
        ends = (f'<circle cx="{x(stop):.1f}" cy="13" r="3.5" fill="{LOSS}"/>'
                f'<circle cx="{x(target):.1f}" cy="13" r="3.5" fill="{PROFIT}"/>')
    return (f'<svg viewBox="0 0 270 26" preserveAspectRatio="none" role="img" '
            f'aria-label="price {now:.2f}, entry {entry:.2f}">'
            f'<line x1="8" y1="13" x2="262" y2="13" stroke="{RAISED}" stroke-width="4" stroke-linecap="round"/>'
            f'{seg}{ends}<line x1="{xe:.1f}" y1="5" x2="{xe:.1f}" y2="21" stroke="{TEXT}" stroke-width="1.5"/>'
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


def position_card(r: dict) -> str:
    """04 Trades: one open position as a card with its rail."""
    levels = ""
    if r["stop"] and r["target"]:
        levels = (f'<div class="lv"><span style="color:{LOSS}">stop {r["stop"]:,.2f}</span>'
                  f'<span style="color:{MUTED}">entry {r["avg_price"]:,.2f}</span>'
                  f'<span style="color:{PROFIT}">target {r["target"]:,.2f}</span></div>')
    return (f'<div class="ax-poscard"><div class="top"><div><div class="sym">{esc(r["symbol"])}</div>'
            f'<div class="sub">{r["quantity"]:,} @ {r["avg_price"]:,.2f} · {esc(r["part"])}</div></div>'
            f'<div style="text-align:right"><div class="px">{r["ltp"]:,.2f}</div>'
            f'<div class="sub" style="color:{tone(r["pnl"])}">{inr(r["pnl"], sign=True)} '
            f'&nbsp;{(r["pnl_pct"] or 0):+.2f}%</div></div></div>'
            f'{rail(r["stop"], r["avg_price"], r["ltp"], r["target"])}{levels}'
            f'<div class="sub" style="color:{FAINT};margin-top:6px">{esc(r["sub"])}</div></div>')


def band(label: str, pct: float, text: str, colour: str = PROFIT) -> str:
    pct = max(0.0, min(100.0, pct))
    return (f'<div class="ax-band"><b>{esc(label)}</b><div class="ax-bar"><div style="width:{pct:.0f}%;'
            f'background:{colour}"></div></div><span class="ax-mono" style="color:{colour};font-size:12px">'
            f'{esc(text)}</span></div>')


def ecg(beats: int = 9) -> str:
    """The heartbeat line on the cycle feed: one blip per recent cycle."""
    pts, w = ["0,16"], 300 / max(beats, 1)
    for i in range(beats):
        x0 = i * w + w * 0.35
        pts += [f"{x0:.0f},16", f"{x0 + 4:.0f},4", f"{x0 + 8:.0f},28", f"{x0 + 12:.0f},16"]
    pts.append("300,16")
    return (f'<div class="ax-ecg"><svg viewBox="0 0 300 32" preserveAspectRatio="none" aria-hidden="true">'
            f'<polyline points="{" ".join(pts)}" fill="none" stroke="{PROFIT}" stroke-width="1.6" '
            f'stroke-linejoin="round"/></svg></div>')


def feed(items: Sequence[dict]) -> str:
    """items: {time, title, sub, colour}."""
    if not items:
        return '<div class="ax-note" style="margin-top:8px">Nothing yet today.</div>'
    return '<div class="ax-feed">' + "".join(
        f'<div><span class="t">{esc(i["time"])}</span><span class="d" style="background:{i["colour"]}"></span>'
        f'<div><div class="h">{esc(i["title"])}</div><div class="s">{esc(i["sub"])}</div></div></div>'
        for i in items) + "</div>"


def ladder(rungs: Sequence[Tuple[str, str, str, bool]]) -> str:
    """06 Safety: (percent, text, colour, you-are-here)."""
    return '<div class="ax-ladder">' + "".join(
        f'<div class="{"here" if here else ""}"><span class="k" style="background:{c}"></span>'
        f'<span class="p" style="color:{c}">{esc(p)}</span><span class="x">{esc(t)}</span></div>'
        for p, t, c, here in rungs) + "</div>"


def engine_card(lines: List[str], healthy: bool) -> str:
    colour = PROFIT if healthy else LOSS
    body = "".join(f'<div class="ax-mono" style="color:{MUTED};font-size:11px;margin-top:6px">{esc(x)}</div>'
                   for x in lines)
    return (f'<div class="ax-card" style="background:{INK};padding:14px;border-radius:16px">'
            f'{chip("ENGINE HEALTHY" if healthy else "ENGINE STOPPED", colour)}{body}</div>')
