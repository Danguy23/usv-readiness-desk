"""USV Readiness Desk (notional data). Streamlit UI.

Reads through queries.py; writes only by calling actions.py and ai.py.
Run with `streamlit run app.py`.
"""
import hmac
import html
import json
import os
import re

import streamlit as st

import actions
import ai
import config
import evals
import graph_layout
import pipeline
import queries
import replay
import sessions
from config import DB_PATH, DEFAULT_DECIDER, MODEL, SUBSYSTEMS, TOMORROW, api_key

HEADER = "USV Readiness Desk (notional data)"
PAGES = ["Review queue", "Exposure view", "Mission board", "Object view", "Data & model", "Evals"]
PAGE_ICONS = {  # Material Symbols, shipped with Streamlit
    "Review queue": ":material/rate_review:",
    "Exposure view": ":material/crisis_alert:",
    "Mission board": ":material/sailing:",
    "Object view": ":material/hub:",
    "Data & model": ":material/database:",
    "Evals": ":material/fact_check:",
}
SEVERITY_LABELS = {  # Function 1's scale (aip_prompts.md), shortened for pickers
    1: "1 cosmetic, no mission impact",
    2: "2 degraded, can sail with limits",
    3: "3 cannot sail until fixed (incl. nav or propulsion lost for minutes or needing intervention)",
    4: "4 immediate safety risk",
}
# In the picker, 3 is shortened so it fits a laptop-width column (a picker shows its value on one line);
# the rest of its definition sits under the picker.
SEVERITY_PICK = {**SEVERITY_LABELS, 3: "3 cannot sail until fixed"}
SEVERITY_3_NOTE = "3 includes navigation or propulsion lost for minutes, or needing intervention."

ONTOLOGY_DOT = """
digraph ontology {
  rankdir=LR; bgcolor="transparent";
  node [shape=box, style="rounded,filled", fillcolor="#16161A", color="#3A3A44", fontcolor="#E6E6EB",
        fontname="Helvetica", fontsize=11, penwidth=1];
  edge [color="#4A4A55", fontcolor="#9A9AA6", fontname="Helvetica", fontsize=9, dir=both, arrowtail=none, penwidth=1];
  SoftwareBuild [label="Software Build"];
  Vessel; FaultReport [label="Fault Report"]; Mission; HoldDecision [label="Hold Decision"];
  Vessel -> SoftwareBuild [label="runs build"];
  FaultReport -> Vessel [label="about hull"];
  FaultReport -> SoftwareBuild [label="implicates build"];
  FaultReport -> FaultReport [label="same symptom (confirmed)"];
  Mission -> Vessel [label="assigned hull"];
  HoldDecision -> Vessel [label="about hull"];
  HoldDecision -> FaultReport [label="triggered by"];
}
"""


# ---------------------------------------------------------------- look and feel

STATUS_COLORS = {
    "Ready": "green", "Held": "red", "Covered": "green", "Uncovered": "red",
    "Unreviewed": "gray", "Proposed": "orange", "Confirmed": "green",
    "Accepted": "red", "Rejected": "gray", "Hold": "red", "Monitor": "orange",
    "Implicated": "red", "Cleared": "green", "Lifted": "green",
}
PILL_HEX = {"green": "#4FBF8B", "red": "#E8706B", "orange": "#E3A64B", "gray": "#8D8D99"}  # the status palette
NAV_GROUPS = [("Work", PAGES[:3]), ("Data", PAGES[3:])]  # sidebar groups, in PAGES order
ID_RE = re.compile(r"(R-\d{4}|USV-\d{2}|S-\d{3}|\d+\.\d+\.\d+|#\d+|\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?)")

STYLE = """
<style>
/* ---- tokens: near-black page, slightly lighter panels, 1px low-contrast borders, one soft-purple accent */
:root {
  --bg: #0A0A0C; --panel: #111114; --panel-2: #16161A; --border: #232329; --border-2: #2F2F37;
  --text: #E6E6EB; --muted: #9A9AA6; --faint: #6E6E7A;
  --accent: #A895F9; --accent-2: #C7BBFF; --nav-active: #241C3E; --nav-active-text: #E9E3FF;
  --green: #4FBF8B; --amber: #E3A64B; --red: #E8706B; --gray: #8D8D99;
  --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  --sidebar: 232px; --rail: 64px;
}

/* ---- page: header is a small monospace kicker (app name) over the page title */
.block-container {padding: 2rem 2.5rem 3rem 2.5rem !important; max-width: 1760px;}
[data-testid="stMain"] h1 {font-family: var(--mono); font-size: .72rem !important; font-weight: 500 !important;
  letter-spacing: .14em; text-transform: uppercase; color: var(--faint); padding: 0 0 .15rem !important;}
[data-testid="stMain"] h2 {letter-spacing: -.02em; padding: .15rem 0 0 !important;}
/* the page header (kicker + title) ends in a hairline, as on a settings page */
[data-testid="stMain"] [data-testid="stHeading"]:has(h2) {border-bottom: 1px solid var(--border); padding-bottom: 1rem;
  margin-bottom: .5rem;}
[data-testid="stMain"] h3 {letter-spacing: -.005em;}
[data-testid="stHeaderActionElements"] {display: none;}
div[data-testid="stVerticalBlock"] {gap: .65rem;}
hr {border-color: var(--border) !important; margin: 1.6rem 0 !important;}
[data-testid="stCaptionContainer"] {color: var(--muted);}
.muted {color: var(--faint);}
.mono {font-family: var(--mono); font-size: .88em; letter-spacing: -.01em;}

/* ---- section labels: small uppercase monospace over a hairline */
.section-h {font-family: var(--mono); font-size: .7rem; font-weight: 500; letter-spacing: .13em; text-transform: uppercase;
  color: var(--faint); border-bottom: 1px solid var(--border); padding: 0 0 7px; margin: 16px 0 8px;}
/* Markdown blocks carry a -1rem bottom margin, which pulled whatever follows a section label up over its
   rule (the Actions buttons sat on the line). Section labels and link prefixes keep their own margin. */
[data-testid="stMarkdownContainer"]:has(> .section-h), [data-testid="stMarkdownContainer"]:has(> .link-prefix),
[data-testid="stMarkdownContainer"]:has(> .set-head) {margin-bottom: 0 !important;}

/* ---- settings-style sections: title and one-line description left, content right */
[class*="st-key-set-"] {border-top: 1px solid var(--border); padding: 1.7rem 0 1.5rem;}
.set-head {padding-right: 1rem;}
.set-title {font-weight: 600; font-size: 1rem; color: var(--text); margin-bottom: .3rem;}
.set-desc {font-size: .86rem; color: var(--muted); line-height: 1.5;}

/* ---- panels */
[class*="st-key-panel-"] {background: var(--panel); border-color: var(--border) !important; border-radius: 8px !important;
  padding: 18px 20px !important;}
/* the graph's canvas is the page colour, so its panel is too */
.st-key-panel-graph {background: var(--bg);}
[data-testid="stMetric"] {background: var(--panel); border-color: var(--border) !important; border-radius: 8px !important;
  padding: 16px 20px !important;}
[data-testid="stMetricLabel"] p {font-family: var(--mono); font-size: .7rem !important; letter-spacing: .13em;
  text-transform: uppercase; color: var(--faint);}
[data-testid="stExpander"] details {background: var(--panel); border-color: var(--border) !important; border-radius: 8px !important;}
[data-testid="stExpander"] summary:hover {color: var(--text);}
[data-testid="stAlertContainer"] {background: var(--panel) !important; border: 1px solid var(--border); border-radius: 8px;
  border-left-width: 3px;}
[data-testid="stAlertContainer"] p, [data-testid="stAlertContainer"] li {color: var(--text) !important;}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {border-left-color: var(--accent);}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {border-left-color: var(--green);}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {border-left-color: var(--amber);}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {border-left-color: var(--red);}
[data-testid="stAlertContainer"] [data-testid^="stAlertContent"] {color: var(--text);}

/* ---- property panels */
table.props {width: 100%; border-collapse: separate; border-spacing: 0; font-size: .92rem; margin: 0 0 .4rem 0;
  border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: var(--panel);}
table.props th, table.props td {border: none; border-bottom: 1px solid var(--border); padding: 7px 12px; vertical-align: top;}
table.props th {text-align: left; font-weight: 500; color: var(--muted); width: 32%; white-space: nowrap; background: transparent;}
table.props td {color: var(--text); word-break: break-word;}
table.props tr:last-child th, table.props tr:last-child td {border-bottom: none;}

/* ---- status pills: tinted, rounded, a check for good states and a dot for the rest */
.pill {display: inline-flex; align-items: center; gap: .38em; padding: .05em .62em; border-radius: 999px; font-size: .78rem;
  font-weight: 500; line-height: 1.55; white-space: nowrap; border: 1px solid transparent; vertical-align: .05em;}
.pill::before {content: ""; width: .42em; height: .42em; border-radius: 50%; background: currentColor; flex: none;}
.pill-green::before {content: "✓"; width: auto; height: auto; background: none; font-size: .95em; font-weight: 700;}
.pill-green {color: #86D9B2; background: rgba(79,191,139,.12); border-color: rgba(79,191,139,.28);}
.pill-orange {color: #EEC487; background: rgba(227,166,75,.12); border-color: rgba(227,166,75,.28);}
.pill-red {color: #F2A19C; background: rgba(232,112,107,.12); border-color: rgba(232,112,107,.28);}
.pill-gray {color: #B6B6C0; background: rgba(141,141,153,.12); border-color: rgba(141,141,153,.26);}
.stMarkdownBadge {border-radius: 999px !important; padding: .05em .62em !important; font-size: .78rem !important; font-weight: 500;}

/* ---- buttons: primary is a solid light fill, secondary is outlined; one height for both */
[data-testid="stMain"] button[data-testid="stBaseButton-primary"],
[data-testid="stMain"] button[data-testid="stBaseButton-secondary"] {min-height: 2.3rem; padding: .3rem .95rem;
  border-radius: 6px; font-weight: 500; box-shadow: none;}
[data-testid="stMain"] button[data-testid="stBaseButton-primary"] p,
[data-testid="stMain"] button[data-testid="stBaseButton-secondary"] p {font-size: .9rem; font-weight: 500;}
[data-testid="stMain"] button[data-testid="stBaseButton-primary"] {background: #ECEBF3; border: 1px solid #ECEBF3; color: #0A0A0C;}
[data-testid="stMain"] button[data-testid="stBaseButton-primary"]:hover {background: #FFFFFF; border-color: #FFFFFF; color: #0A0A0C;}
[data-testid="stMain"] button[data-testid="stBaseButton-secondary"] {background: transparent; border: 1px solid var(--border-2); color: var(--text);}
[data-testid="stMain"] button[data-testid="stBaseButton-secondary"]:hover {background: var(--panel-2); border-color: #4A4A55; color: var(--text);}
[data-testid="stMain"] button:disabled {opacity: .45;}
/* object links: accent colour, monospace ids */
[data-testid="stMain"] button[data-testid="stBaseButton-tertiary"] {color: var(--accent); font-family: var(--mono);
  padding: 0 .3rem; min-height: 1.8rem; font-size: .86rem;}
[data-testid="stMain"] button[data-testid="stBaseButton-tertiary"] p {font-size: inherit; font-family: inherit;}
[data-testid="stMain"] button[data-testid="stBaseButton-tertiary"]:hover {color: var(--accent-2); text-decoration: underline;}
.link-prefix {font-size: .86rem; color: var(--muted); white-space: nowrap;}
.link-rel {min-width: 10.5rem;}

/* ---- sidebar: brand, uppercase monospace group labels, icon + text items, muted purple for the active one */
section[data-testid="stSidebar"] {width: var(--sidebar) !important; min-width: var(--sidebar) !important;
  max-width: var(--sidebar) !important;}
[data-testid="stSidebarHeader"], [data-testid="stSidebarCollapseButton"],
[data-testid="stSidebarResizeHandle"] {display: none !important;}
[data-testid="stSidebarUserContent"] {padding: 1.2rem .75rem 0 .75rem !important;}
.nav-brand {font-weight: 600; font-size: .95rem; color: var(--text); padding: 0 .55rem .3rem; white-space: nowrap;}
.nav-brand small {display: block; font-family: var(--mono); font-size: .62rem; font-weight: 500; letter-spacing: .13em;
  color: var(--faint); text-transform: uppercase; margin-top: .2rem;}
.nav-group {font-family: var(--mono); font-size: .64rem; font-weight: 500; letter-spacing: .15em; color: var(--faint);
  text-transform: uppercase; padding: .85rem .55rem .2rem;}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]:has(> .nav-group),
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]:has(> .nav-brand),
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]:has(> .rail-model) {margin-bottom: 0 !important;}
.st-key-rail {gap: .12rem;}
.st-key-rail [data-testid="stButton"], .st-key-rail_bottom [data-testid="stButton"] {width: 100% !important;}
.st-key-rail button, .st-key-rail_bottom button {width: 100% !important; height: 2.2rem !important; min-height: 2.2rem !important;
  justify-content: flex-start !important; padding: 0 .6rem !important; border-radius: 6px !important; border: none !important;
  gap: .65rem; color: var(--muted) !important; background: transparent !important; box-shadow: none !important;}
.st-key-rail button span, .st-key-rail_bottom button span {font-size: 1.15rem;}
.st-key-rail button::after, .st-key-rail_bottom button::after {font-family: Inter, sans-serif; font-size: .9rem;
  font-weight: 500; white-space: nowrap; letter-spacing: -.005em;}
.st-key-rail button:hover, .st-key-rail_bottom button:hover {background: var(--panel-2) !important; color: var(--text) !important;
  text-decoration: none !important;}
.st-key-rail button[data-testid="stBaseButton-primary"] {background: var(--nav-active) !important;
  color: var(--nav-active-text) !important;}
.st-key-rail button[data-testid="stBaseButton-primary"] span {color: var(--accent);}
.st-key-rail_bottom {position: fixed; bottom: 18px; left: 0; width: var(--sidebar); padding: 0 .75rem; gap: .2rem;}
.st-key-reset button::after {content: "Reset demo";}
.rail-model {font-family: var(--mono); font-size: .66rem; line-height: 1.45; color: var(--faint); padding: .45rem .6rem .1rem;
  white-space: nowrap; overflow: visible; border-top: 1px solid var(--border); margin-top: .35rem;}
.rail-model .short {display: none;}

/* Laptops and tablets: the sidebar collapses to an icon rail (names stay as tooltips). */
@media (min-width: 768px) and (max-width: 1439px) {
  .block-container {padding-left: 1.25rem !important; padding-right: 1.25rem !important;}
  section[data-testid="stSidebar"] {width: var(--rail) !important; min-width: var(--rail) !important; max-width: var(--rail) !important;}
  [data-testid="stSidebarUserContent"] {padding: 1rem .55rem 0 .55rem !important;}
  .nav-brand {display: none;}
  .nav-group {font-size: 0; padding: 0; margin: .55rem .25rem .45rem; border-top: 1px solid var(--border);}
  .st-key-rail > div:nth-child(2) .nav-group {border-top: none; margin: 0;}  /* no rule above the first group */
  .st-key-rail button, .st-key-rail_bottom button {justify-content: center !important; padding: 0 !important;}
  .st-key-rail button::after, .st-key-rail_bottom button::after {display: none;}
  .st-key-rail_bottom {width: var(--rail); padding: 0 .55rem;}
  .rail-model {text-align: center; padding: .35rem 0 0;}
  .rail-model .full {display: none;}
  .rail-model .short {display: inline;}
}

/* Touch screens show a table's toolbar all the time, above its top edge: leave room so it does not
   cover the line before the table. */
@media (hover: none) {
  .stElementContainer:has(> [data-testid="stDataFrame"]), .stElementContainer:has(> div > [data-testid="stDataFrame"])
    {margin-top: 2.4rem;}
}
/* Phones: less padding; prefixes no longer reserve a column. */
@media (max-width: 640px) {
  .block-container {padding: 3.25rem .75rem 2rem .75rem !important;}  /* clears Streamlit's top bar (the » button) */
  .link-rel {min-width: 0;}
  [class*="st-key-panel-"] {padding: 14px 14px !important;}
  /* a picker shows its value on one line: the report picker's "id · time · hull · status" fits at 13 px */
  [data-testid="stSelectbox"] input {font-size: .8rem !important;}
}
</style>
"""


def badge(value):
    """Markdown status pill (Streamlit badge) in the status colour, with a check for good states and a dot
    for the rest (same rule as the HTML pills)."""
    color = STATUS_COLORS.get(value, "gray")
    return f":{color}-badge[{'✓' if color == 'green' else '•'} {value}]"


def nav_label_css():
    """Sidebar item names. The nav buttons keep an empty label and the page name as tooltip (the icon rail
    on narrow screens shows only the icon), so the name is drawn by CSS on wide screens."""
    rules = [f".st-key-{re.sub(r'[^A-Za-z0-9_-]', '-', 'nav:' + p)} button::after {{content: \"{p}\";}}" for p in PAGES]
    return "<style>" + "\n".join(rules) + "</style>"


def is_id(value) -> bool:
    """Ids, hull numbers, build versions and timestamps (alone or as a comma list) are set in monospace."""
    return all(ID_RE.fullmatch(part.strip()) for part in str(value).split(",")) if str(value).strip() else False


def pill_html(value):
    color = STATUS_COLORS.get(value, "gray")
    return f"<span class='pill pill-{color}'>{html.escape(str(value))}</span>"


def pill_column(label, options, **kwargs):
    """Table column that shows a status as a coloured pill (cell value: [status])."""
    return st.column_config.MultiselectColumn(label, options=options, color=[STATUS_COLORS[o] for o in options], **kwargs)


def properties(pairs):
    """Dense key/value panel. Values are plain text unless given as ("html", markup)."""
    rows = []
    for key, value in pairs:
        if isinstance(value, tuple) and value[0] == "html":
            shown = value[1]
        elif value is None or value == "":
            shown = "<span class='muted'>none</span>"
        elif is_id(value):
            shown = f"<span class='mono'>{html.escape(str(value))}</span>"
        else:
            shown = html.escape(str(value))
        rows.append(f"<tr><th>{html.escape(key)}</th><td>{shown}</td></tr>")
    st.markdown(f"<table class='props'>{''.join(rows)}</table>", unsafe_allow_html=True)


def panel(*parts):
    """A bordered panel. Its key (unique per run) gives it the st-key-panel-* class the stylesheet draws panels with."""
    return st.container(border=True, key="panel-" + "-".join(str(p) for p in parts))


def settings_section(title, description, key):
    """Settings-style section: title and a one-line description on the left, the content on the right.
    Returns the right-hand column."""
    with st.container(key=f"set-{key}"):
        left, right = st.columns([1, 2.6], gap="large")
        left.markdown(f"<div class='set-head'><div class='set-title'>{html.escape(title)}</div>"
                      f"<div class='set-desc'>{html.escape(description)}</div></div>", unsafe_allow_html=True)
    return right


def heading_row(title):
    """A subheader with an action on the same line: the action sits at the right edge, centred on the heading.
    Returns the container to put the button in."""
    head, right = st.columns([3, 1], vertical_alignment="center")
    head.subheader(title)
    return right.container(horizontal=True, horizontal_alignment="right")


def section(title):
    st.markdown(f"<div class='section-h'>{html.escape(title)}</div>", unsafe_allow_html=True)


# ---------------------------------------------------------------- helpers

def vkey(name):
    """Key for a widget that holds a value (picker, text box, checkbox).

    It changes on every Reset. The browser keeps a widget's last value under its key and sends it
    back on the next click; a new key makes it start fresh, so after Reset the picker and the page
    body always agree (without it, Reset left the picker on R-0058 while the body showed R-0060).
    """
    epoch = st.session_state.get("epoch", 0)
    return name if not epoch else f"{name}~{epoch}"


def flash(kind, message):
    st.session_state.setdefault("flash", []).append((kind, message))


def show_flash():
    for kind, message in st.session_state.pop("flash", []):
        getattr(st, kind)(message)


def run_action(fn, *args, success=None, **kwargs):
    """Call an action or AI function; report its error instead of crashing. Returns True on success."""
    try:
        out = fn(*args, **kwargs)
    except ai.NoRecording:
        flash("info", f"{replay.NO_RECORDING}: there is no recorded response for this request.")
        return False
    except (actions.ActionError, ai.AIError, queries.QueryError) as e:
        flash("error", str(e))
        return False
    if success:
        flash("success", success(out) if callable(success) else success)
    return True


def run_confirm(rid, fields):
    """Confirm an assessment; after a software cause, offer the way on to its Exposure view."""
    def done(o):
        if o["implicated_build"]:
            st.session_state["just_confirmed"] = rid
        return f"{rid} Confirmed. Implicated build: {o['implicated_build'] or 'none'}."
    return run_action(actions.confirm_assessment, rid, fields, success=done)


def open_exposure(rid):
    st.session_state.pop("just_confirmed", None)
    st.session_state["page"] = "Exposure view"
    st.session_state["exposure_select"] = rid


def next_step_after_confirm():
    """After a software-cause Confirm: a button to its Exposure view (no dead end)."""
    rid = st.session_state.get("just_confirmed")
    if rid and queries.get_report(rid) and queries.get_report(rid)["implicated_build"]:
        with st.container(horizontal=True, horizontal_alignment="left", gap="small"):
            st.button(f"Open Exposure view for {rid}", key=f"open_exposure:{rid}", type="primary",
                      icon=":material/crisis_alert:", on_click=open_exposure, args=(rid,))


def int_or_blank(value):
    """Integer as text, or "" for None, so a column with gaps never displays as floats."""
    return "" if value is None else str(int(value))


def fmt_time(ts):
    return ts.replace("T", " ") if ts else ""


# ---------------------------------------------------------------- Object view navigation
# Every way of opening an object (link button, table cell, graph node) queues a "pending open".
# main() applies it at the start of the next run, before any widget exists, so it can set the
# page and Object view pickers safely.

COLUMN_TYPES = {  # table column -> object type, for clickable id cells
    "Hull": "Vessel", "Assigned hull": "Vessel", "Build": "Software Build", "Report": "Fault Report",
    "report_id": "Fault Report", "Mission": "Mission", "Tomorrow": "Mission",
}


def request_open(object_type, object_id):
    st.session_state["pending_open"] = (object_type, str(object_id))


def apply_pending_open():
    pending = st.session_state.pop("pending_open", None)
    if not pending or queries.get_object(*pending) is None:
        return
    object_type, object_id = pending
    trail = st.session_state.get("ex_trail", [])
    here = (st.session_state.get(vkey("ex_type")), st.session_state.get(vkey("ex_id")))
    if st.session_state.get("page") == "Object view" and all(here):
        trail = [t for t in trail if t != here] + [here]
    trail = [t for t in trail if t != (object_type, object_id)] + [(object_type, object_id)]
    st.session_state["ex_trail"] = trail[-8:]
    st.session_state["page"] = "Object view"
    st.session_state[vkey("ex_type")] = object_type
    st.session_state[vkey("ex_id")] = object_id
    st.session_state["nav"] = st.session_state.get("nav", 0) + 1  # fresh table widgets, no stale selection


def link_button(object_type, object_id, ctx, label=None):
    """A link-style button that opens the object in the Object view."""
    default = f"#{object_id}" if object_type == "Hold Decision" else str(object_id)
    st.button(label or default, key=f"open:{ctx}:{object_type}|{object_id}", type="tertiary", width="content",
              on_click=request_open, args=(object_type, object_id),
              help=f"Open {object_type} {object_id} in the Object view")


def link_row(items, ctx, prefix=None):
    """A row of link buttons: items are (object_type, object_id) or (object_type, object_id, label)."""
    items = list(items)
    if not items:
        return
    # One wrapping row, links side by side; the prefix has a fixed width so stacked rows line up.
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        if prefix:
            # Relation names ("has fault report") get a fixed width so stacked rows line up; "Open:" does not.
            cls = "link-prefix" if prefix.endswith(":") else "link-prefix link-rel"
            st.markdown(f"<div class='{cls}'>{html.escape(prefix)}</div>", unsafe_allow_html=True, width="content")
        for item in items:
            link_button(item[0], item[1], ctx, item[2] if len(item) > 2 else None)


ROW_H = 35       # table row height at the 16 px base font (14 px table text)
WRAP_ROW_H = 66  # rows that wrap long text (three lines); Streamlit wraps cell text only above 4rem (64 px)
LONG_TEXT = ("Narrative", "Label note (labels_draft.csv)")


def table_kwargs(rows, wrap=None, **kwargs):
    """Row height and height for a table: rows wrap when a long-text column is present (or wrap=True),
    so narratives are read in full instead of cut off; the long-text column gets the most room."""
    wrap = any(c in rows[0] for c in LONG_TEXT) if wrap is None and rows else bool(wrap)
    row_h = kwargs.pop("row_height", None) or (WRAP_ROW_H if wrap else ROW_H)
    if wrap:
        cfg = dict(kwargs.get("column_config") or {})
        for c in LONG_TEXT:
            if rows and c in rows[0] and c not in cfg:
                cfg[c] = st.column_config.TextColumn(c, width="large")
        kwargs["column_config"] = cfg
    if len(rows) <= 20:
        kwargs.setdefault("height", ROW_H + row_h * len(rows) + 3)  # header keeps the plain row height
    kwargs["column_config"] = upper_headers(rows, kwargs.get("column_config"))
    return {"row_height": row_h, **kwargs}


def upper_headers(rows, column_config):
    """Header labels in capitals (the table header style); the data keys, and any label or settings a column
    already has, are kept."""
    cfg = dict(column_config or {})
    for col in (rows[0] if rows else {}):
        spec = cfg.get(col)
        if spec is None:
            cfg[col] = {"label": col.upper()}
        elif isinstance(spec, str):
            cfg[col] = {"label": spec.upper()}
        elif isinstance(spec, dict):
            cfg[col] = {**spec, "label": (spec.get("label") or col).upper()}
    return cfg


def id_table(rows, key, wrap=None, **kwargs):
    """st.dataframe whose id cells (hull, build, report, mission columns) open the object in the Object view."""
    tkey = vkey(f"tbl:{key}:{st.session_state.get('nav', 0)}")

    def on_select():
        state = st.session_state.get(tkey)
        cells = (state or {}).get("selection", {}).get("cells", []) if isinstance(state, dict) else \
            getattr(getattr(state, "selection", None), "cells", [])
        for cell in cells:
            row, col = (cell["row"], cell["column"]) if isinstance(cell, dict) else (cell[0], cell[1])
            object_type = COLUMN_TYPES.get(col)
            value = rows[row].get(col) if 0 <= row < len(rows) else None
            if object_type and value and queries.get_object(object_type, value) is not None:
                request_open(object_type, value)

    st.dataframe(rows, key=tkey, on_select=on_select, selection_mode="single-cell", hide_index=True,
                 **table_kwargs(rows, wrap, **kwargs))


# ---------------------------------------------------------------- page 1

def assessment_fields(report, prefix=""):
    """Editable assessment fields, filled from the AI proposal when Proposed. Returns the confirm payload."""
    proposed = report["review_status"] == "Proposed"
    # Keys include the proposal so the widgets refill after Assess with AI.
    k = f"{report['report_id']}:{report['review_status']}:{report['proposal_json'] or ''}"
    subsystem = st.selectbox(
        "Subsystem", SUBSYSTEMS,
        index=SUBSYSTEMS.index(report["subsystem"]) if proposed else None,
        placeholder="Choose a subsystem", key=vkey(f"{prefix}subsystem:{k}"),
    )
    severity = st.selectbox(
        "Severity", [1, 2, 3, 4], format_func=SEVERITY_PICK.get,
        index=report["severity"] - 1 if proposed else None,
        placeholder="Choose a severity", key=vkey(f"{prefix}severity:{k}"),
    )
    st.caption(SEVERITY_3_NOTE)
    software_cause = st.checkbox(
        "Software cause", value=bool(report["software_cause"]) if proposed else False, key=vkey(f"{prefix}software:{k}")
    )
    rationale = st.text_area("Rationale", value=report["rationale"] if proposed else "", key=vkey(f"{prefix}rationale:{k}"))
    return {"subsystem": subsystem, "severity": severity, "software_cause": software_cause, "rationale": rationale}


INBOX_DEFAULT = ["Unreviewed", "Proposed"]  # the open work; Confirmed is one click away
INBOX_ROWS = 12  # rows shown before the inbox table scrolls


def preview(text, n=27):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def inbox_pick(key, ids):
    """The inbox table's on_select: the clicked row (its checkbox or any cell in it) becomes the selected
    report. A second click on the selected row clears the table's selection but keeps the report."""
    selection = (st.session_state.get(key) or {}).get("selection") or {}
    rows = list(selection.get("rows") or [])
    rows += [cell["row"] if isinstance(cell, dict) else cell[0] for cell in selection.get("cells") or []]
    # The table keeps its default row selected when a cell is clicked: the new choice is the row that differs.
    current = st.session_state.get("inbox_selected")
    for row in rows:
        if 0 <= row < len(ids) and ids[row] != current:
            st.session_state["inbox_selected"] = ids[row]
            return


RECEIVE_LABEL = "Receive new report (simulated trigger)"


def receive_control():
    """Stands in for an automated trigger on new reports: the next report arrives at scenario time and
    Function 1 runs on it at once (recorded response in the demo). Shown while a report is waiting."""
    waiting = queries.incoming_reports()
    if not waiting:
        return
    with panel("receive"):
        if st.button(RECEIVE_LABEL, key="receive", type="primary", icon=":material/move_to_inbox:"):
            with st.spinner("Receiving the report and running Function 1..."):
                try:
                    out = ai.receive_new_report(client=ai_client())
                except (actions.ActionError, queries.QueryError) as e:
                    flash("error", str(e))
                else:
                    rid, p = out["report_id"], out["proposal"]
                    st.session_state["inbox_selected"] = rid
                    if p:
                        flash("success", f"{rid} received at {fmt_time(out['received_at'])}. Function 1 ran on arrival "
                                         f"and proposed {p['subsystem']} / {p['severity']} / "
                                         f"{'software' if p['software_cause'] else 'not software'}. Review it, then Confirm.")
                    else:
                        flash("warning", f"{rid} received at {fmt_time(out['received_at'])}, but Function 1 did not "
                                         f"run: {out['error']}. Assess it with AI or by hand.")
            st.rerun()
        st.caption(f"Simulates an automated trigger on new reports: the next report arrives at scenario time and "
                   f"Function 1 assesses it at once, staging a Proposed assessment for a person to confirm. "
                   f"{len(waiting)} report{'s' * (len(waiting) != 1)} waiting.")


def inbox_panel():
    """Workshop-style inbox: status filter with counts, hull filter, reports newest first with a short
    preview. Returns the selected report id, or None when nothing matches the filters."""
    section("Inbox")
    receive_control()
    hull = st.selectbox("Hull", ["All hulls"] + [v["hull_id"] for v in queries.fleet()], key=vkey("inbox_hull"))
    hull_id = None if hull == "All hulls" else hull
    counts = queries.status_counts(hull_id)
    statuses = st.segmented_control(
        "Status", list(queries.REVIEW_STATUSES), selection_mode="multi", default=INBOX_DEFAULT,
        format_func=lambda s: f"{s}  {counts[s]}", key=vkey("inbox_status"),
    ) or list(queries.REVIEW_STATUSES)  # nothing chosen: show everything
    rows = queries.inbox(statuses, hull_id)
    if not rows:
        st.caption("No reports match these filters.")
        return None
    ids = [r["report_id"] for r in rows]
    selected = st.session_state.get("inbox_selected")
    if selected not in ids:  # default: the newest open report (Unreviewed or Proposed), else the newest
        selected = next((r["report_id"] for r in rows if r["review_status"] != "Confirmed"), ids[0])
        st.session_state["inbox_selected"] = selected
    table = [{"Report": r["report_id"], "Time": fmt_time(r["reported_at"]), "Hull": r["hull_id"],
              "Status": [r["review_status"]], "Preview": preview(r["narrative"])} for r in rows]
    # The key carries the selection, so a selection made in code (after Assess, Confirm or a filter
    # change) mounts a table with that row highlighted.
    key = vkey(f"inbox:{selected}:{'+'.join(statuses)}:{hull_id or 'all'}")
    st.dataframe(table, key=key, on_select=lambda: inbox_pick(key, ids), selection_mode=["single-row", "single-cell"],
                 selection_default={"selection": {"rows": [ids.index(selected)]}}, hide_index=True,
                 **table_kwargs(table, height=ROW_H * (min(len(table), INBOX_ROWS) + 1) + 3, column_config={
                     "Report": st.column_config.TextColumn(width=72), "Time": st.column_config.TextColumn(width=136),
                     "Hull": st.column_config.TextColumn(width=64),
                     "Status": pill_column("Status", list(queries.REVIEW_STATUSES), width=104),
                     "Preview": st.column_config.TextColumn(width=200)}))
    st.caption(f"{len(rows)} report{'s' * (len(rows) != 1)}, newest first. Select a row to review it.")
    return selected


def page_review_queue(key_ok):
    left, right = st.columns([1.15, 1], gap="medium")  # at 1280 px: a 612 px inbox and a 532 px report
    with left:
        rid = inbox_panel()
    if rid is None:
        return
    with right:
        review_panel(rid, key_ok)


def review_panel(rid, key_ok):
    """The selected report: what was filed, what the model is given, and the assessment to confirm."""
    report = queries.get_report(rid)
    vessel = queries.get_vessel(report["hull_id"])
    st.subheader(f"{rid} · {report['review_status']}")
    properties([
        ("Status", ("html", pill_html(report["review_status"]))),
        ("Time", fmt_time(report["reported_at"])),
        ("Hull", f"{report['hull_id']} (filed as “{report['hull_raw']}”)"),
        ("Reporter", report["reporter_role"]),
    ] + ([("Received", f"{fmt_time(report['received_at'])} (new report; Function 1 ran on arrival)")]
         if report["received_at"] else []))
    link_row([("Fault Report", rid), ("Vessel", report["hull_id"]),
              ("Software Build", vessel["build_version"])], "queue", prefix="Open:")
    st.markdown("**Narrative**")
    st.text(report["narrative"])
    section("What the model is given")
    st.markdown(f"Comms dropouts (7d): **{vessel['comms_dropouts_7d']}**")
    prior = queries.prior_reports(rid)
    st.markdown(f"{report['hull_id']}'s reports in the 14 days before this one: **{len(prior)}**")
    if prior:
        id_table([{"Report": p["report_id"], "Time": fmt_time(p["reported_at"]), "Narrative": p["narrative"]}
                  for p in prior], "prior", column_config={  # 526 px in all: fits the report pane at 1280 px
                      "Report": st.column_config.TextColumn(width=70), "Time": st.column_config.TextColumn(width=136),
                      "Narrative": st.column_config.TextColumn(width=320)})

    st.divider()
    proposed = report["review_status"] == "Proposed"
    st.subheader("Assessment")
    if report["review_status"] == "Confirmed":  # selectable through the Confirmed filter: read-only
        st.caption("Confirmed. Assessments are not edited after Confirm.")
        properties([
            ("Subsystem", report["subsystem"]), ("Severity", SEVERITY_LABELS.get(report["severity"], report["severity"])),
            ("Software cause", "yes" if report["software_cause"] else "no"), ("Rationale", report["rationale"]),
            ("Implicated build", report["implicated_build"]), ("Confirmed", fmt_time(report["confirmed_at"])),
        ])
        return
    if proposed:
        st.caption("Proposed by AI, not confirmed" + recorded_note("assess_fault", rid))
    else:
        st.caption("Unreviewed. Assess with AI, or fill in the fields and confirm.")
    fields = assessment_fields(report)

    section("Actions")
    buttons = st.container(horizontal=True, horizontal_alignment="left", gap="small")
    assess = buttons.button("Assess with AI", key="assess", disabled=not key_ok)
    confirm = buttons.button("Confirm", key="confirm", type="primary")
    if assess:
        with st.spinner("Asking the model..."):
            run_action(ai.assess_fault, rid, client=ai_client(),
                       success=lambda o: f"{rid}: proposal stored, status Proposed. Review it, then Confirm.")
        st.session_state["inbox_selected"] = rid
        st.rerun()
    if confirm:
        if run_confirm(rid, fields):
            st.session_state.pop("inbox_selected", None)  # rid left the open work: show the newest open report
        st.rerun()


# ---------------------------------------------------------------- page 2

def page_exposure(key_ok):
    reports = queries.confirmed_software_reports()
    if not reports:
        st.info("Confirm a software-cause report first")
        return
    by_id = {r["report_id"]: r for r in reports}
    key = vkey("exposure_pick")
    if st.session_state.get("exposure_select") in by_id:
        st.session_state[key] = st.session_state.pop("exposure_select")
    rid = st.selectbox(
        "Confirmed software-cause report", list(by_id),
        format_func=lambda i: f"{i} · {by_id[i]['hull_id']} · build {by_id[i]['implicated_build']}",
        key=key,
    )
    report = by_id[rid]
    build = queries.get_build(report["implicated_build"])
    decisions = {d["hull_id"]: d for d in queries.hold_decisions(rid)}
    cleared = build["status"] == "Cleared"
    who = decided_by_field()
    st.caption(DECISION_COPY)

    c1, c2 = st.columns(2)
    with c1:
        st.subheader(f"Build {build['version']}")
        link_row([("Software Build", build["version"]), ("Fault Report", rid)], "exp_build", prefix="Open:")
        properties([("Status", ("html", pill_html(build["status"] or "Not implicated"))),
                    ("Released", build["release_date"]), ("Release notes", build["release_notes"])]
                   + ([("Cleared", f"{fmt_time(build['cleared_at'])} by {build['cleared_by']}: {build['cleared_reason']}")]
                      if cleared else []))
        st.markdown("**Changed components**")
        st.markdown("\n".join(f"- {c.strip()}" for c in build["components_changed"].split(";")))
        if build["status"] == "Implicated":
            with st.expander(f"Clear build {build['version']}"):
                clear_build_form(build["version"], who, "exp")
    with c2:
        hull = report["hull_id"]
        vessel = queries.get_vessel(hull)
        st.subheader(f"Reporting hull {hull}")
        link_row([("Vessel", hull)], "exp_rhull", prefix="Open:")
        own_same = [r["report_id"] for r in queries.confirmed_same_symptom(rid) if r["hull_id"] == hull]
        properties([("Status", ("html", pill_html(vessel["status"]))), ("Report", report["narrative"]),
                    ("Same symptom (confirmed)", ", ".join(own_same))])
        section("Actions")
        if hull in decisions:
            show_decision(decisions[hull], who)
        elif cleared:
            st.caption(f"Build {build['version']} was cleared; no hold decisions are taken against it.")
        else:
            reason = st.text_input("Reason", key=vkey(f"rh_reason:{rid}"))
            if st.button("Hold reporting hull", key="hold_reporting"):
                run_action(actions.apply_hold, hull, rid, reason, "Manual", who,
                           success=lambda o: f"{hull} Held. Missions uncovered: {', '.join(o['sorties_uncovered']) or 'none'}.")
                st.rerun()

    st.divider()
    related_panel(rid, report, build, key_ok, who)

    st.divider()
    exposed = queries.compute_exposed_hulls(rid)
    exposure = queries.get_exposure(rid)
    button = heading_row(f"Exposed hulls ({len(exposed)})")
    if exposure and is_recorded(exposure["model"]):
        st.caption(RECORDED)
    if button.button("Explain exposure with AI", key="explain", disabled=not key_ok or not exposed):
        with st.spinner("Asking the model..."):
            run_action(ai.explain_exposure, rid, client=ai_client(), success="Recommendations saved.")
        st.rerun()

    if not exposed:
        st.info(f"No other hull runs build {build['version']}.")
        return
    id_table(
        [
            {
                "Hull": h["hull_id"], "Class": h["vessel_class"], "Detachment": h["detachment"],
                "Status": [h["status"]], "Comms dropouts (7d)": h["comms_dropouts_7d"],
                "Own reports (14d)": len(h["own_reports"]),
                "Same symptom (confirmed)": ", ".join(r["report_id"] for r in h["same_symptom"]),
                "AI recommendation": [rec_of(exposure, h["hull_id"])] if rec_of(exposure, h["hull_id"]) else [],
                "Tomorrow": h["sortie_id"] or "no mission tomorrow",
                "Area": h["operating_area"] or "",
                # Left join: hulls with no mission have no sea state or priority. Shown blank,
                # never as NaN, which would turn the whole column into floats (5.0).
                "Sea state": int_or_blank(h["sea_state"]), "Priority": int_or_blank(h["priority"]),
            }
            for h in exposed
        ],
        "exposed",
        # Short headers (full meaning on hover) and widths that fit each capitalised header: all twelve columns
        # fit a 1280 px screen (they sum to 1172 px) and stretch on wider ones.
        column_config={"Hull": st.column_config.TextColumn(width=62), "Class": st.column_config.TextColumn(width=70),
                       "Detachment": st.column_config.TextColumn(width=110),
                       "Status": pill_column("Status", ["Ready", "Held"], width=78),
                       "Comms dropouts (7d)": st.column_config.NumberColumn(
                           "Dropouts 7d", help="Comms dropouts in the last 7 days", width=112),
                       "Own reports (14d)": st.column_config.NumberColumn(
                           "Reports 14d", help="The hull's own reports in the 14 days before the confirmed one", width=112),
                       "Same symptom (confirmed)": st.column_config.TextColumn(
                           "Same symptom", help="The hull's reports a person confirmed as the same symptom", width=134),
                       "AI recommendation": pill_column("AI rec.", ["Hold", "Monitor"], width=80,
                                                        help="AI recommendation: Hold or Monitor"),
                       "Tomorrow": st.column_config.TextColumn(width=138), "Area": st.column_config.TextColumn(width=108),
                       "Sea state": st.column_config.TextColumn(width=88), "Priority": st.column_config.TextColumn(width=80)},
    )
    st.caption("This list is computed from the data. The model does not choose which hulls appear.")
    st.caption(f"Own reports (14d): each hull's reports in the 14 days before {rid}. Only the ones a person "
               "confirmed as the same symptom are sent to the model; open a hull below to read them all.")

    for h in exposed:
        hid = h["hull_id"]
        with panel("hull", hid):
            mission = (f"{h['sortie_id']}, {h['operating_area']}, sea state {h['sea_state']}, priority {h['priority']}"
                       if h["sortie_id"] else "no mission tomorrow")
            st.markdown(f"**{hid}** {badge(h['status'])} · tomorrow: {mission}")
            link_row([("Vessel", hid)] + ([("Mission", h["sortie_id"])] if h["sortie_id"] else []),
                     f"exp_{hid}", prefix="Open:")
            if h["same_symptom"]:
                st.markdown("Same symptom (confirmed): " + "; ".join(
                    f"**{r['report_id']}** ({fmt_time(r['reported_at'])[:10]})" for r in h["same_symptom"]))
            with st.expander(f"Own reports (14d): {len(h['own_reports'])}"):
                for r in h["own_reports"]:
                    link_button("Fault Report", r["report_id"], f"own_{hid}")
                    st.markdown(f"{fmt_time(r['reported_at'])}  \n{r['narrative']}")
            rec = exposure["recommendations"].get(hid) if exposure else None
            if exposure is None:
                st.markdown("AI recommendation: _not requested yet_")
            elif rec is None:
                st.markdown("AI recommendation: **No recommendation**")
            else:
                st.markdown(f"AI recommendation: {badge(rec['recommendation'])} {rec['reason']}")
            if hid in decisions:
                show_decision(decisions[hid], who)
                continue
            if cleared:
                continue
            hold_decision_form(hid, rid, rec, who, {"apply_hold", "reject_hold"}, "",
                               exposure["created_at"] if exposure else "none")

    if exposure:
        st.divider()
        st.markdown(f"**What would clear build {build['version']}:** {exposure['clearing_evidence']}")
        dropped = queries.dropped_hulls(rid)
        if dropped:
            st.warning(f"The model also named {', '.join(dropped)}, which are not in the computed list. "
                       "They were dropped and logged.")


def rec_of(exposure, hull_id):
    rec = exposure["recommendations"].get(hull_id) if exposure else None
    return rec["recommendation"] if rec else None


def quote_found(words, narrative):
    norm = lambda t: " ".join(t.lower().replace("“", '"').replace("”", '"').split())
    return norm(words).strip('"') in norm(narrative)


def related_panel(rid, report, build, key_ok, who):
    """Computed Build -> Vessels -> Fault Reports list, the AI's proposed same-symptom matches,
    and a person's confirm/reject per proposal."""
    candidates = queries.build_reports(rid)
    related = queries.get_related(rid)
    proposals = related["proposals"] if related else {}
    links = {l["related_id"]: l for l in queries.same_symptom_links(rid)}

    button = heading_row(f"Reports from build {build['version']} hulls, 14 days before {rid} ({len(candidates)})")
    if button.button("Find related reports with AI", key="find_related", disabled=not key_ok or not candidates):
        with st.spinner("Asking the model..."):
            run_action(ai.find_related, rid, client=ai_client(),
                       success=lambda o: f"{len(o['related'])} related report(s) proposed. Confirm or reject each.")
        st.rerun()
    if not candidates:
        st.info(f"No hull on build {build['version']} filed a report in the 14 days before {rid}.")
        return
    id_table(
        [
            {"Report": r["report_id"], "Hull": r["hull_id"], "Time": fmt_time(r["reported_at"]),
             "Narrative": r["narrative"],
             "Reviewed as": (f"{r['subsystem']} / {r['severity']} / "
                             f"{'software' if r['software_cause'] else 'not software'}"
                             if r["review_status"] == "Confirmed" else r["review_status"]),
             "AI: same symptom": proposals.get(r["report_id"], "") if related else "",
             "Link": [links[r["report_id"]]["outcome"]] if r["report_id"] in links else []}
            for r in candidates
        ],
        "build_reports",
        # widths sum to 1114 px: every column fits a 1280 px screen and stretches on wider ones
        column_config={"Link": pill_column("Link", ["Confirmed", "Rejected"], width=110),
                       "Report": st.column_config.TextColumn(width=72), "Hull": st.column_config.TextColumn(width=66),
                       "Time": st.column_config.TextColumn(width=136), "Narrative": st.column_config.TextColumn(width=330),
                       "Reviewed as": st.column_config.TextColumn(width=180),
                       "AI: same symptom": st.column_config.TextColumn(width=220)},
    )
    st.caption(f"This list is computed: every report from hulls on build {build['version']} (the reporting hull "
               f"included) in the 14 days before {rid}, whatever its review status. \"Reviewed as\" is how each "
               "was closed at the time. The model only proposes which ones describe the same symptom, quoting the "
               "words; a person confirms or rejects each link.")
    if related and is_recorded(related["model"]):
        st.caption(f"AI matches: {RECORDED}")
    if related is None:
        st.caption("AI matches: not requested yet.")
        return
    dropped = queries.related_dropped(rid)
    if dropped:
        st.warning(f"The model also named {', '.join(dropped)}, which are not in the computed list. "
                   "They were dropped and logged.")
    if related["notes"]:
        with st.expander("The model's check of the candidates"):
            st.markdown(related["notes"])
    pending = [r for r in candidates if r["report_id"] in proposals and r["report_id"] not in links]
    if not proposals:
        st.caption("The model proposed no related reports.")
    elif pending:
        section("Actions: proposed links")
    for r in pending:
        oid, words = r["report_id"], proposals[r["report_id"]]
        with panel("link", oid):
            st.markdown(f"**{oid}** ({r['hull_id']}, {fmt_time(r['reported_at'])}) · AI quotes: “{words}”")
            if not quote_found(words, r["narrative"]):
                st.caption("The quote does not appear word for word in the report.")
            link_row([("Fault Report", oid), ("Vessel", r["hull_id"])], f"rel_{oid}", prefix="Open:")
            reason = st.text_input("Reason (required to reject)", key=vkey(f"link_reason:{rid}:{oid}"))
            row = st.container(horizontal=True, horizontal_alignment="left", gap="small")
            if row.button("Confirm link", key=f"link_confirm:{oid}", type="primary"):
                run_action(actions.confirm_related_link, rid, oid, who, success=f"{oid} linked to {rid} (same symptom).")
                st.rerun()
            if row.button("Reject link", key=f"link_reject:{oid}"):
                run_action(actions.reject_related_link, rid, oid, reason, who, success=f"Link {rid} to {oid} rejected.")
                st.rerun()


DECISION_COPY = ("The OPSO recommends; the CO approves. Holds are precautionary, pending program-office direction. "
                 "Rolling back to an earlier build is the program office's call and out of scope here.")


def decided_by_field():
    """Who the decisions on this page are recorded as (free text)."""
    return st.text_input("Decided by", value=DEFAULT_DECIDER, key=vkey("decided_by"),
                         help="Recorded on every hold, lift, link and build decision made on this page.")


def show_decision(d, who=None):
    """A hold decision, its lifecycle, and (for an active hold) a Lift hold form."""
    icon = "Held" if d["outcome"] == "Accepted" else "Not held"
    source = "AI recommendation accepted" if d["source"] == "AI" else "manual"
    st.markdown(f"**Decision: {icon}** {badge(d['outcome'])} ({source}, decided by {d['decided_by']}, "
                f"{fmt_time(d['decided_at'])}): {d['reason']}")
    if d["lifted_at"]:
        st.markdown(f"**Lifted** {badge('Lifted')} by {d['lifted_by']}, {fmt_time(d['lifted_at'])}: {d['lift_reason']}")
    elif d["outcome"] == "Accepted" and who is not None:
        with st.expander(f"Lift hold on {d['hull_id']}"):
            lift_hold_form(d["hull_id"], who, f"dec{d['decision_id']}")


def override_problem(reason, ai_reason):
    """An override needs the person's own reason: not blank, and not the AI's text left in the box."""
    if not reason.strip() or reason.strip() == (ai_reason or "").strip():
        return "To override the recommendation, type your own reason."
    return None


def hold_decision_form(hid, rid, rec, who, kinds, prefix, stamp):
    """One hull's hold decision. With an AI recommendation: "Accept recommendation" (source AI) and the
    override that goes against it ("Override: hold" / "Override: don't hold", own reason required, source
    Manual). Without one: "Hold" / "Don't hold" (reason required, Manual). The reason box is pre-filled
    only with an AI Hold reason, so it never holds a hull with a reason that argues against holding.
    `kinds` are the actions available ({"apply_hold", "reject_hold"})."""
    ai_reason = rec["reason"] if rec else ""
    hold_rec = bool(rec) and rec["recommendation"] == "Hold"
    label = ("Reason (the AI's; edit it, or replace it to override)" if hold_rec else
             "Your reason (required to override)" if rec else "Reason")
    reason = st.text_area(label, value=ai_reason if hold_rec else "", key=vkey(f"{prefix}reason:{rid}:{hid}:{stamp}"))
    row = st.container(horizontal=True, horizontal_alignment="left", gap="small")
    held = lambda src: (lambda o: f"{hid} Held ({src}). Missions uncovered: {', '.join(o['sorties_uncovered']) or 'none'}.")
    clicked = None
    if rec:
        accept_kind = "apply_hold" if hold_rec else "reject_hold"
        if accept_kind in kinds and row.button("Accept recommendation", key=f"{prefix}accept_rec:{hid}:{rid}",
                                               type="primary", help=f"Record the AI's {rec['recommendation']} (source AI)"):
            clicked = ("accept", accept_kind)
        override_kind = "reject_hold" if hold_rec else "apply_hold"
        override_label = "Override: don't hold" if hold_rec else "Override: hold"
        if override_kind in kinds and row.button(override_label, key=f"{prefix}{'release' if hold_rec else 'hold'}:{hid}:{rid}",
                                                 help="Your own decision against the recommendation (source Manual)"):
            clicked = ("override", override_kind)
    else:
        if "apply_hold" in kinds and row.button("Hold", key=f"{prefix}hold:{hid}:{rid}"):
            clicked = ("manual", "apply_hold")
        if "reject_hold" in kinds and row.button("Don't hold", key=f"{prefix}release:{hid}:{rid}"):
            clicked = ("manual", "reject_hold")
    if clicked is None:
        return
    how, kind = clicked
    if how == "accept":
        text = reason if reason.strip() else ai_reason
        if kind == "apply_hold":
            run_action(actions.apply_hold, hid, rid, text, "AI", who, success=held("AI recommendation accepted"))
        else:
            run_action(actions.reject_hold, hid, rid, text, who, "AI",
                       success=f"{hid} not held (AI recommendation accepted).")
    else:
        problem = override_problem(reason, ai_reason) if how == "override" else None
        if problem:
            flash("error", problem)
        elif kind == "apply_hold":
            run_action(actions.apply_hold, hid, rid, reason, "Manual", who, success=held("Manual"))
        else:
            run_action(actions.reject_hold, hid, rid, reason, who, "Manual", success=f"{hid} not held (Manual).")
    st.rerun()


def lift_hold_form(hull_id, who, ctx):
    reason = st.text_input("Reason for lifting", key=vkey(f"lift_reason:{ctx}:{hull_id}"))
    if st.button("Lift hold", key=f"lift:{ctx}:{hull_id}"):
        run_action(actions.lift_hold, hull_id, reason, who,
                   success=lambda o: f"{hull_id} Ready. Missions covered again: {', '.join(o['sorties_covered']) or 'none'}.")
        st.rerun()


def clear_build_form(version, who, ctx):
    st.caption("Clearing the build lifts the remaining holds on its hulls and lets them be reassigned.")
    reason = st.text_input("Reason for clearing", key=vkey(f"clear_reason:{ctx}:{version}"))
    if st.button("Clear build", key=f"clear:{ctx}:{version}"):
        run_action(actions.clear_build, version, reason, who,
                   success=lambda o: f"Build {version} Cleared. Holds lifted: {', '.join(o['hulls_lifted']) or 'none'}.")
        st.rerun()


# ---------------------------------------------------------------- page 3

def page_mission_board():
    counts = queries.fleet_status_counts()
    c1, c2 = st.columns(2)
    c1.metric("Ready", counts["Ready"], border=True)
    c2.metric("Held", counts["Held"], border=True)

    implicated = queries.implicated_builds()
    st.subheader("Fleet")
    id_table(
        [
            {"Hull": v["hull_id"], "Class": v["vessel_class"], "Detachment": v["detachment"],
             "Build": v["build_version"],
             "Implicated build": "⚠ yes" if v["build_version"] in implicated else "",
             "Status": [v["status"]], "Comms dropouts (7d)": v["comms_dropouts_7d"]}
            for v in queries.fleet()
        ],
        "fleet",
        column_config={"Status": pill_column("Status", ["Ready", "Held"])},
    )

    sorties = queries.sorties_on(TOMORROW)
    st.subheader(f"Tomorrow's missions ({TOMORROW})")
    id_table(
        [
            {"Mission": s["sortie_id"], "Area": s["operating_area"], "Required class": s["required_class"],
             "Priority (1 = highest)": s["priority"], "Sea state": s["sea_state"],
             "Assigned hull": s["assigned_hull_id"], "Coverage": [s["coverage_status"]]}
            for s in sorties
        ],
        "sorties",
        column_config={"Coverage": pill_column("Coverage", ["Covered", "Uncovered"])},
    )
    st.caption("Click a hull, build or mission id to open it in the Object view.")

    uncovered = [s for s in sorties if s["coverage_status"] == "Uncovered"]
    if uncovered:
        section("Actions: uncovered missions")
    for s in uncovered:
        sid = s["sortie_id"]
        with panel("mission", sid):
            st.markdown(f"**{sid}** {badge('Uncovered')} · {s['operating_area']} · {s['required_class']} · "
                        f"priority {s['priority']} · sea state {s['sea_state']} · held hull {s['assigned_hull_id']}")
            link_row([("Mission", sid), ("Vessel", s["assigned_hull_id"])], f"board_{sid}", prefix="Open:")
            hulls = queries.hull_eligibility(sid)
            eligible = [h["hull_id"] for h in hulls if h["eligible"]]
            if eligible:
                pick = st.selectbox("Eligible hulls", eligible, key=vkey(f"reassign_pick:{sid}"))
                if st.button("Reassign", key=f"reassign:{sid}"):
                    run_action(actions.reassign_sortie, sid, pick,
                               success=lambda o: f"{sid} reassigned from {o['previous_hull_id']} to {o['new_hull_id']}. Covered.")
                    st.rerun()
            else:
                st.warning("No eligible hull, mission stays uncovered")
                st.markdown("\n".join(f"- {h['reason']}" for h in hulls))


# ---------------------------------------------------------------- page 4: Object view

STATUS_FIELDS = {"status", "coverage_status", "review_status", "outcome"}
# Search Around graph: the shape says the object type, the colour its status (the status palette).
TYPE_SHAPES = {"Vessel": ("dot", "ellipse", "●"), "Software Build": ("diamond", "diamond", "◆"),
               "Fault Report": ("square", "box", "■"), "Mission": ("triangle", "triangle", "▲"),
               "Hold Decision": ("hexagon", "hexagon", "⬢")}
GRAPH_BG = "#0A0A0C"   # the graph canvas (the page colour)
GRAPH_ACCENT = "#A895F9"


def node_status(n):
    """The status a graph node is coloured by (a build that was never implicated counts as gray)."""
    obj = queries.get_object(n["type"], n["object_id"]) or {}
    return next((obj[k] for k in STATUS_FIELDS if obj.get(k)), "Not implicated")


def node_color(n):
    return PILL_HEX[STATUS_COLORS.get(node_status(n), "gray")]


PROPERTY_LABELS = {
    "hull_id": "Hull", "vessel_class": "Class", "detachment": "Detachment", "build_version": "Build",
    "status": "Status", "comms_dropouts_7d": "Comms dropouts (7d)",
    "version": "Version", "release_date": "Released", "components_changed": "Changed components",
    "release_notes": "Release notes", "cleared_reason": "Cleared because", "cleared_by": "Cleared by",
    "cleared_at": "Cleared",
    "report_id": "Report", "reported_at": "Reported", "hull_raw": "Hull as filed", "reporter_role": "Reporter",
    "narrative": "Narrative", "subsystem": "Subsystem", "severity": "Severity", "software_cause": "Software cause",
    "rationale": "Rationale", "review_status": "Review status", "implicated_build": "Implicated build",
    "confirmed_at": "Confirmed", "received_at": "Received",
    "sortie_id": "Mission", "sortie_date": "Date", "required_class": "Required class",
    "operating_area": "Operating area", "priority": "Priority (1 = highest)", "sea_state": "Sea state",
    "assigned_hull_id": "Assigned hull", "coverage_status": "Coverage",
    "decision_id": "Decision", "outcome": "Outcome", "reason": "Reason", "source": "Source",
    "decided_by": "Decided by", "decided_at": "Decided", "lifted_at": "Lifted", "lifted_by": "Lifted by",
    "lift_reason": "Lift reason",
}
TIME_FIELDS = {"reported_at", "confirmed_at", "decided_at", "lifted_at", "cleared_at", "received_at"}


def property_panel(object_type, obj):
    """Properties with readable labels. The raw AI proposal JSON sits in an expander below."""
    pairs = []
    for key, value in obj.items():
        if key == "proposal_json" or (key == "received_at" and value is None):  # Received: only reports that arrived
            continue
        if key == "status" and object_type == "Software Build" and value is None:
            value = "Not implicated"
        if value is not None and key in STATUS_FIELDS:
            value = ("html", pill_html(value))
        elif value is not None and key in TIME_FIELDS:
            value = fmt_time(value)
        elif value is not None and key == "software_cause":
            value = "yes" if value else "no"
        elif value is not None and key == "severity":
            value = SEVERITY_LABELS.get(value, value)
        elif key == "source" and object_type == "Hold Decision":
            value = "AI recommendation, accepted unedited" if value == "AI" else "Manual"
        pairs.append((PROPERTY_LABELS.get(key, key.replace("_", " ").capitalize()), value))
    properties(pairs)
    if obj.get("proposal_json"):
        with st.expander("AI proposal as returned (raw JSON)"):
            st.caption("Kept beside the confirmed fields, so a person's edits before Confirm stay visible.")
            st.code(json.dumps(json.loads(obj["proposal_json"]), indent=2), language="json")


def node_label(n):
    return f"#{n['object_id']}" if n["type"] == "Hold Decision" else n["object_id"]


def neighborhood_dot(nb, current):
    lines = ['digraph g {', 'bgcolor="transparent"; rankdir=LR;',
             'node [style="filled", fontname="Courier", fontsize=10, fontcolor="#0A0A0C", penwidth=1];',
             'edge [fontname="Helvetica", fontsize=8, color="#3A3A44", fontcolor="#8A8A96", penwidth=1];']
    for n in nb["nodes"]:
        pen = f', penwidth=3, color="{GRAPH_ACCENT}"' if n["id"] == current else ""
        lines.append(f'"{n["id"]}" [label="{node_label(n)}", shape={TYPE_SHAPES[n["type"]][1]}, '
                     f'fillcolor="{node_color(n)}"{pen}];')
    for e in nb["edges"]:
        lines.append(f'"{e["source"]}" -> "{e["target"]}" [label="{e["label"]}"];')
    return "\n".join(lines + ["}"])


def graph_component():
    """streamlit-agraph (the clickable neighborhood graph), imported on first use: only the Object view
    draws a graph, so other pages and new sessions don't pay for the import. None if it is not installed;
    the view then falls back to graphviz plus the link buttons."""
    try:
        import streamlit_agraph
    except ImportError:  # pragma: no cover
        return None
    return streamlit_agraph


def neighborhood_graph(object_type, object_id):
    nb = queries.neighborhood(object_type, object_id)
    current = queries.node_id(object_type, object_id)
    ag = graph_component()
    if ag is None:
        st.graphviz_chart(neighborhood_dot(nb, current))
    else:
        size = {0: 26, 1: 17, 2: 12}
        pos = graph_layout.radial_layout(nb)  # fixed positions; physics stays off, so nothing moves
        # No node `title`: the component opens a node's title as a URL on double-click.
        nodes = []
        for n in nb["nodes"]:
            fill = node_color(n)
            ring = GRAPH_ACCENT if n["id"] == current else fill
            nodes.append(ag.Node(
                id=n["id"], label=node_label(n), size=size[n["hop"]], shape=TYPE_SHAPES[n["type"]][0],
                x=pos[n["id"]][0], y=pos[n["id"]][1],
                color={"background": fill, "border": ring,
                       "highlight": {"background": fill, "border": GRAPH_ACCENT},
                       "hover": {"background": fill, "border": GRAPH_ACCENT}},
                borderWidth=4 if n["id"] == current else 1,
                font={"color": "#D9D9E0", "size": 19 if n["hop"] < 2 else 16, "strokeWidth": 0,
                      "face": "JetBrains Mono, ui-monospace, monospace"},
            ))
        edges = [ag.Edge(source=e["source"], target=e["target"], label=e["label"],
                           color={"color": "#3A3A44", "highlight": GRAPH_ACCENT, "hover": "#5A5A66"}, width=1,
                           smooth=False, arrows={"to": {"enabled": True, "scaleFactor": .5}},
                           font={"color": "#8A8A96", "size": graph_layout.LABEL_FONT_PX, "strokeWidth": 0,
                                 "background": GRAPH_BG, "face": "Inter, sans-serif"})
                 for e in nb["edges"]]
        config = ag.Config(height=640, directed=True, physics=False, hierarchical=False,
                             interaction={"dragView": True, "zoomView": True, "dragNodes": True})
        config.width = "100%"  # Config would turn a width into "<width>px"
        clicked = ag.agraph(nodes=nodes, edges=edges, config=config)
        # The component keeps returning its last click; act on each click once per selected object.
        handled = st.session_state.setdefault("graph_handled", {})
        if clicked and clicked != current and handled.get(current) != clicked:
            handled[current] = clicked
            target = queries.parse_node_id(clicked)
            if target:
                request_open(*target)
                st.rerun()
    st.caption("Shape: " + " · ".join(f"{glyph} {t}" for t, (_, _, glyph) in TYPE_SHAPES.items()))
    st.caption("Colour: status. " + " · ".join(
        f"<span style='color:{PILL_HEX[c]}'>●</span> {names}" for c, names in
        (("green", "Ready, Confirmed, Covered"), ("orange", "Proposed, Monitor"),
         ("red", "Held, Implicated, Uncovered"), ("gray", "Unreviewed, not implicated"))), unsafe_allow_html=True)
    st.caption("A Search Around-style neighborhood: every object one link away from the selected one (for a "
               "build, also its hulls' missions). Click a node, or use the link buttons, to open it.")


def ex_type_changed():
    st.session_state.pop(vkey("ex_id"), None)


def page_object_view():
    types = list(queries.OBJECT_TYPES)
    c1, c2 = st.columns([1, 3])
    with c1:
        object_type = st.selectbox("Object type", types, key=vkey("ex_type"), on_change=ex_type_changed)
    objects = queries.list_objects(object_type)
    if not objects:
        st.info(f"There are no {object_type} objects yet.")
        return
    ids = [o["id"] for o in objects]
    labels = {o["id"]: o["label"] for o in objects}
    if st.session_state.get(vkey("ex_id")) not in ids:
        st.session_state[vkey("ex_id")] = ids[0]
    with c2:
        object_id = st.selectbox("Object", ids, format_func=labels.get, key=vkey("ex_id"))

    # Objects reached by navigation (links, table cells, graph), most recent last.
    trail = [t for t in st.session_state.get("ex_trail", []) if t != (object_type, object_id)]
    if trail:
        link_row([(t, i, f"{i}") for t, i in trail], "trail", prefix="Visited:")

    st.subheader(f"{object_type} · {object_id}", anchor=False)
    obj = queries.get_object(object_type, object_id)
    status = next((obj[k] for k in STATUS_FIELDS if k in obj), None)
    if status:
        st.markdown(badge(status))
    left, right = st.columns([3, 2])
    with left:
        section("Properties")
        property_panel(object_type, obj)

        section("Links")
        links = queries.object_links(object_type, object_id)
        if not links:
            st.caption("No linked objects.")
        relations = {}
        for link in links:
            relations.setdefault(link["relation"], []).append((link["type"], link["id"]))
        for relation, items in relations.items():
            link_row(items, "link", prefix=relation)

        section("Actions")
        explorer_actions(object_type, object_id)
    with right:
        section("Search Around")
        with panel("graph"):
            neighborhood_graph(object_type, object_id)


def explorer_actions(object_type, object_id):
    if object_type == "Hold Decision":
        st.caption("No actions apply to this object type. A hold is lifted from its Vessel.")
        return
    available = actions.available_actions(object_type, object_id)
    if not available:
        st.caption("No actions are valid for this object right now.")
        if object_type == "Mission":
            sortie = queries.get_sortie(object_id)
            if sortie["coverage_status"] == "Uncovered":
                st.warning("No eligible hull, mission stays uncovered")
                st.markdown("\n".join(f"- {h['reason']}" for h in queries.hull_eligibility(object_id)))
        return

    who = decided_by_field()
    st.caption(DECISION_COPY)
    holds = {}
    for a in available:
        if a["action"] == "confirm_assessment":
            rid = a["report_id"]
            with panel("ex-confirm", rid):
                st.markdown(f"**Confirm assessment** of {rid}")
                fields = assessment_fields(queries.get_report(rid), prefix="ex_")
                if st.button("Confirm assessment", key=f"ex_confirm:{rid}", type="primary"):
                    run_confirm(rid, fields)
                    st.rerun()
        elif a["action"] == "confirm_related_link":
            anchor, oid = a["report_id"], a["related_id"]
            with panel("ex-link", anchor, oid):
                st.markdown(f"**Same-symptom link** to {anchor} (proposed by AI) · AI quotes: “{a['matching_words']}”")
                reason = st.text_input("Reason (required to reject)", key=vkey(f"ex_link_reason:{anchor}:{oid}"))
                row = st.container(horizontal=True, horizontal_alignment="left", gap="small")
                if row.button("Confirm link", key=f"ex_link_confirm:{anchor}:{oid}", type="primary"):
                    run_action(actions.confirm_related_link, anchor, oid, who, success=f"{oid} linked to {anchor} (same symptom).")
                    st.rerun()
                if row.button("Reject link", key=f"ex_link_reject:{anchor}:{oid}"):
                    run_action(actions.reject_related_link, anchor, oid, reason, who, success=f"Link {anchor} to {oid} rejected.")
                    st.rerun()
        elif a["action"] == "lift_hold":
            with panel("ex-lift", a["hull_id"]):
                st.markdown(f"**Lift hold** on {a['hull_id']}: back to Ready; its missions tomorrow are covered again")
                lift_hold_form(a["hull_id"], who, "ex")
        elif a["action"] == "clear_build":
            with panel("ex-clear", a["version"]):
                st.markdown(f"**Clear build** {a['version']}")
                clear_build_form(a["version"], who, "ex")
        elif a["action"] in ("apply_hold", "reject_hold"):
            holds.setdefault((a["hull_id"], a["report_id"]), []).append(a["action"])
        elif a["action"] == "reassign_sortie":
            sid = a["sortie_id"]
            with panel("ex-reassign", sid):
                st.markdown(f"**Reassign {sid}** to an eligible hull")
                pick = st.selectbox("Eligible hulls", a["options"], key=vkey(f"ex_pick:{sid}"))
                if st.button("Reassign", key=f"ex_reassign:{sid}", type="primary"):
                    run_action(actions.reassign_sortie, sid, pick,
                               success=lambda o: f"{sid} reassigned from {o['previous_hull_id']} to {o['new_hull_id']}. Covered.")
                    st.rerun()

    for (hid, rid), kinds in holds.items():
        exposure = queries.get_exposure(rid)
        rec = exposure["recommendations"].get(hid) if exposure else None
        with panel("ex-hold", hid, rid):
            st.markdown(f"**Hold decision** for {hid} (re {rid})" +
                        (f" · AI recommendation: {pill_html(rec['recommendation'])} {html.escape(rec['reason'])}"
                         if rec else ""),
                        unsafe_allow_html=True)
            hold_decision_form(hid, rid, rec, who, set(kinds), "ex_", exposure["created_at"] if exposure else "none")


# ---------------------------------------------------------------- page 5: Data & model

def page_data_model():
    stats = [{"Stat": r["stat"], "Value": r["value"], "Detail": r["detail"] or ""} for r in queries.cleaning_stats()]
    with settings_section("Cleaning stats", "What the pipeline did to the raw reports before storing them.", "cleaning"):
        st.dataframe(stats, hide_index=True, **table_kwargs(stats, column_config={
            "Stat": st.column_config.TextColumn(width=190), "Value": st.column_config.NumberColumn(width=80),
            "Detail": st.column_config.TextColumn(width=420)}))
    counts = [{"Table": t, "Rows": n} for t, n in queries.table_counts().items()]
    with settings_section("Object tables", "Rows in each object table and in the link table.", "tables"):
        st.dataframe(counts, hide_index=True, **table_kwargs(counts))
    with settings_section("Object types and links", "Five object types and seven link types.", "ontology"):
        st.graphviz_chart(ONTOLOGY_DOT)
        st.caption("Each link can be walked from both sides in the Object view (a vessel lists its reports and hold "
                   "decisions; a build lists the reports implicating it). \"Same symptom\" lives in its own link "
                   "table and exists only once a person confirms it.")
    log = queries.recent_ai_log(20)
    with st.container(key="set-ailog"):  # full width: the log has eight columns
        st.markdown("<div class='set-head'><div class='set-title'>AI log</div><div class='set-desc'>The last 20 model "
                    "calls: function, model, attempt and outcome.</div></div>", unsafe_allow_html=True)
        if log:
            id_table(log, "ai_log", column_config={
                "log_id": st.column_config.NumberColumn(width=70), "created_at": st.column_config.TextColumn(width=170),
                "function": st.column_config.TextColumn(width=130), "report_id": st.column_config.TextColumn(width=90),
                "model": st.column_config.TextColumn(width=200), "attempt": st.column_config.NumberColumn(width=80),
                "outcome": st.column_config.TextColumn(width=110), "detail": st.column_config.TextColumn(width=280)})
        else:
            st.caption("No model calls yet.")


# ---------------------------------------------------------------- page 6: Evals

def _answer(r):
    return f"{r['got_subsystem']} / {r['got_severity']} / {'software' if r['got_software_cause'] else 'not software'}"


def label_disagreements(results):
    """Function 1, one report's runs: the answers that differ from the label, with counts and whether they
    still pass (severity within 1), e.g. "Comms / 2 / not software ×3 (fails)". "agrees" if none."""
    groups = {}
    for r in results:
        if r["error"]:
            groups.setdefault(("error", False), 0)
            groups[("error", False)] += 1
        elif (r["got_subsystem"], r["got_severity"], r["got_software_cause"]) != (
                r["expected_subsystem"], r["expected_severity"], r["expected_software_cause"]):
            key = (_answer(r), bool(r["passed"]))
            groups[key] = groups.get(key, 0) + 1
    if not groups:
        return f"agrees ({len(results)}/{len(results)})"
    return "; ".join(f"{a} ×{n} ({'passes: severity within 1' if ok else 'fails'})" for (a, ok), n in groups.items())


def model_comparison_section():
    """The app's model against every other model with a metered eval run: same labels, prompts and runs."""
    models = [MODEL] + [m for m in queries.eval_models() if m != MODEL]
    if len(models) < 2 or not queries.eval_models():
        return
    runs = {m: (queries.latest_metered_run("assess", m), queries.latest_metered_run("related", m)) for m in models}
    st.subheader("Model comparison")
    st.caption("The same labels, prompts and number of runs for each model; the app itself uses "
               f"{MODEL}. Latency and tokens are per API call (a resend counts as a call).")
    frac = lambda a, b: f"{a}/{b} ({a / b:.0%})" if b else "n/a"
    pct = lambda x: "n/a" if x is None else f"{x:.0%}"
    rows = []

    def add(function, metric, values):
        rows.append({"Function": function, "Metric": metric, **dict(zip(models, values))})

    def add_calls(function, rs):
        add(function, "API calls", [str(r["calls"]) if r else "n/a" for r in rs])
        add(function, "Median latency per call", [f"{r['median_latency_ms'] / 1000:.1f} s" if r else "n/a" for r in rs])
        add(function, "Input tokens per call", [f"{r['input_tokens_per_call']:,.0f}" if r and r["input_tokens_per_call"] else "n/a" for r in rs])
        add(function, "Output tokens per call", [f"{r['output_tokens_per_call']:,.0f}" if r and r["output_tokens_per_call"] else "n/a" for r in rs])

    f1 = [runs[m][0] for m in models]
    res = {m: queries.eval_results(runs[m][0]["run_id"]) if runs[m][0] else [] for m in models}
    if any(f1):
        add("1: assess fault", "Runs passed", [frac(r["runs_passed"], r["runs_total"]) if r else "n/a" for r in f1])
        add("1: assess fault", "Reports passed (all runs)", [frac(r["reports_passed"], r["reports_total"]) if r else "n/a" for r in f1])
        for i, name in enumerate(("Subsystem (exact)", "Severity (exact)", "Severity (within 1)", "Software cause (exact)")):
            add("1: assess fault", name, [frac(evals.field_rates(res[m])[i]["runs_passed"], len(res[m])) if res[m] else "n/a"
                                          for m in models])
        add_calls("1: assess fault", f1)
    f3 = [runs[m][1] for m in models]
    if any(f3):
        add("3: find related", "Precision", [f"{pct(r['precision'])} ({r['true_pos']}/{r['true_pos'] + r['false_pos']})" if r else "n/a" for r in f3])
        add("3: find related", "Recall", [f"{pct(r['recall'])} ({r['true_pos']}/{r['true_pos'] + r['false_neg']})" if r else "n/a" for r in f3])
        add("3: find related", "Exact set", [f"{r['iterations_exact']}/{r['iterations']}" if r else "n/a" for r in f3])
        add_calls("3: find related", f3)
    section("Per function")
    st.dataframe(rows, hide_index=True, **table_kwargs(rows, column_config={
        "Function": st.column_config.TextColumn(width=150), "Metric": st.column_config.TextColumn(width=230),
        **{m: st.column_config.TextColumn(width=200) for m in models}}))

    section("Where each model disagrees with the label")
    per = []
    labels = {r["report_id"]: r for m in models for r in res[m]}
    for rid in sorted(labels):
        e = labels[rid]
        cells = {m: label_disagreements([r for r in res[m] if r["report_id"] == rid]) if res[m] else "n/a" for m in models}
        if any(not v.startswith("agrees") for v in cells.values()):
            per.append({"Report": rid, "Label": f"{e['expected_subsystem']} / {e['expected_severity']} / "
                                                 f"{'software' if e['expected_software_cause'] else 'not software'}", **cells})
    f3res = {m: queries.related_eval_results(runs[m][1]["run_id"]) if runs[m][1] else [] for m in models}
    for cid in sorted({r["candidate_id"] for rs in f3res.values() for r in rs}, reverse=True):
        cells, expected = {}, None
        for m in models:
            rs = [r for r in f3res[m] if r["candidate_id"] == cid]
            expected = bool(rs[0]["expected"]) if rs else expected
            wrong = [r for r in rs if r["proposed"] is None or bool(r["proposed"]) != bool(r["expected"])]
            cells[m] = ("n/a" if not rs else f"agrees ({len(rs)}/{len(rs)})" if not wrong else
                        f"{'missed' if expected else 'proposed'} in {len(wrong)} of {len(rs)} iterations")
        if any(not v.startswith(("agrees", "n/a")) for v in cells.values()):
            per.append({"Report": cid, "Label": "Function 3: same symptom" if expected else "Function 3: not related",
                        **cells})
    if per:
        st.dataframe(per, hide_index=True, **table_kwargs(per, wrap=True, column_config={
            "Report": st.column_config.TextColumn(width=80), "Label": st.column_config.TextColumn(width=220),
            **{m: st.column_config.TextColumn(width=380) for m in models}}))
        st.caption("Function 1: answers that differ from the label in any field, with how many runs gave each and "
                   "whether the run still passes (severity within 1 counts as a pass). Reports where every model "
                   "matched the label in every run are left out. Function 3: candidates a model got wrong.")
    else:
        st.caption("Every model matched every label in every run.")
    st.divider()



def page_evals():
    model_comparison_section()
    run = queries.latest_eval_run(model=MODEL)  # the app's model; other models appear in the comparison
    if run is None:
        st.info("No eval run yet. Run `python evals.py` from the terminal.")
        related_eval_section()
        return
    st.subheader("Function 1: assess fault")
    st.markdown(f"**Model:** {run['model']} · **Run at:** {fmt_time(run['started_at'])} · "
                f"**Iterations per case:** {run['runs_per_report']}")
    c1, c2 = st.columns(2)
    c1.metric("Run-level pass rate", f"{run['runs_passed']}/{run['runs_total']}", f"{run['run_pass_rate']:.0%}",
              delta_color="off", delta_arrow="off", border=True)
    c2.metric("Report-level pass rate", f"{run['reports_passed']}/{run['reports_total']}",
              f"{run['report_pass_rate']:.0%}", delta_color="off", delta_arrow="off", border=True)
    st.caption("Run-level: each call scored on its own. Report-level: a report passes only if all of its runs pass. "
               "A run passes when subsystem and software cause match exactly and severity is within 1. Severity is "
               "also scored exactly, below.")

    results = queries.eval_results(run["run_id"])
    left, right = st.columns([3, 2])
    with left:
        section("Per field")
        per_field = [{"Field": f["field"], "Evaluator": f["evaluator"],
                      "Runs passed": f"{f['runs_passed']}/{f['runs_total']}",
                      "Reports passed (all runs)": f"{f['reports_passed']}/{f['reports_total']}"}
                     for f in evals.field_rates(results)]
        st.dataframe(per_field, hide_index=True, **table_kwargs(per_field))
    with right:
        section("Software cause, over runs")
        m = evals.software_cause_confusion(results)
        confusion = [{"Expected": "software", "Model: software": m["tp"], "Model: not software": m["fn"]},
                     {"Expected": "not software", "Model: software": m["fp"], "Model: not software": m["tn"]}]
        st.dataframe(confusion, hide_index=True, **table_kwargs(confusion))
        found = f"{m['tp']}/{m['tp'] + m['fn']}" if m["tp"] + m["fn"] else "n/a"
        right_calls = f"{m['tp']}/{m['tp'] + m['fp']}" if m["tp"] + m["fp"] else "n/a"
        st.caption(f"Software-cause runs found: {found}. Software calls that were right: {right_calls}."
                   + (f" Errors: {m['errors']}." if m["errors"] else ""))

    section("Per report")
    notes = queries.label_notes()
    rows = []
    for rid in sorted({r["report_id"] for r in results}):
        rs = [r for r in results if r["report_id"] == rid]
        e = rs[0]
        row = {
            "Report": rid,
            "Expected": f"{e['expected_subsystem']} / {e['expected_severity']} / "
                        f"{'software' if e['expected_software_cause'] else 'not software'}",
        }
        for r in rs:
            if r["error"]:
                got = f"error: {r['error'][:80]}"
            else:
                got = (f"{r['got_subsystem']} / {r['got_severity']} / "
                       f"{'software' if r['got_software_cause'] else 'not software'}")
            row[f"Run {r['run_number']}"] = ("✓ " if r["passed"] else "✗ ") + got
        failed = set()
        for r in rs:
            if r["error"]:
                failed.add("error")
            for check in ("subsystem", "severity", "software_cause"):
                if not r[f"{check}_ok"] and not r["error"]:
                    failed.add(check)
        row["Passed"] = f"{sum(r['passed'] for r in rs)}/{len(rs)}"
        row["Severity exact"] = f"{sum(evals.severity_exact(r) for r in rs)}/{len(rs)}"
        row["Failed checks"] = ", ".join(sorted(failed)) or ""
        rows.append(row)
    # Wrapped rows and fixed widths: every column fits a 1280 px screen and an error message reads in full.
    id_table(rows, "evals", wrap=True, row_height=88, column_config={  # 88 px: four lines for an error
        "Report": st.column_config.TextColumn(width=70), "Expected": st.column_config.TextColumn(width=165),
        **{f"Run {n}": st.column_config.TextColumn(width=190) for n in (1, 2, 3)},
        "Passed": st.column_config.TextColumn(width=60), "Severity exact": st.column_config.TextColumn(width=105),
        "Failed checks": st.column_config.TextColumn(width=145)})
    # Notes get their own full-width table: as a last column they were cut off.
    id_table([{"Report": rid, "Label note (labels_draft.csv)": notes.get(rid, "")}
              for rid in sorted({r["report_id"] for r in results})], "eval_notes",
             column_config={"Report": st.column_config.TextColumn(width=70)})
    st.info(
        "Why R-0032 is an expected software-cause miss: its subsystem is Autonomy, because that is where the "
        "problem showed up (\"nav acting weird\", settled after a reboot), so the model can get subsystem and "
        "severity right. Its cause was hardware: the follow-up that found a cracked antenna mount (R-0034) was "
        "filed a day later, outside the \"prior 14 days\" the model sees. The model cannot know that, and calls it "
        "software. This is the case for a person confirming every assessment."
    )
    st.info(r0055_note(results))
    related_eval_section()
    st.caption("Eval results are kept when the demo is Reset.")


def r0055_note(results):
    """R-0055: a planted positive that reads like a comms problem. The text states this run's result."""
    rs = [r for r in results if r["report_id"] == "R-0055" and not r["error"]]
    missed = sum(not r["got_software_cause"] for r in rs)
    comms = sum(r["got_subsystem"] == "Comms" for r in rs)
    result = (f"In this run the model called it not software in {missed} of {len(rs)} runs"
              + (f" and Comms in {comms}" if comms else "") + "." if rs else "It has no results in this run.")
    return (
        "Why R-0055 is hard: it is one of the four planted 4.3.0 reports (\"link dropped 3 or 4 times on outbound "
        "leg, each time nav paused a sec\"). Read alone it is a comms problem with a side effect: no freeze, no "
        "restart, no alarm, and the hull's other reports in the 14 days before (heading drift, a GNSS jump, a "
        "fogged camera) say nothing about software. The software signal is that navigation paused every time the "
        "link changed, which is exactly what build 4.3.0 changed; Function 1 is not told the build, so it cannot "
        f"connect the two. {result} Function 3 looks from the other side: once R-0060 is confirmed, R-0055 is in "
        f"its candidate list{related_r0055()}. That is the case for linking reports across a build rather than "
        "judging each one alone."
    )


def related_r0055():
    run = queries.latest_related_eval_run(model=MODEL)
    rs = [r for r in queries.related_eval_results(run["run_id"]) if r["candidate_id"] == "R-0055"] if run else []
    if not rs:
        return ""
    hits = sum(bool(r["proposed"]) for r in rs)
    return f", and the latest Function 3 eval proposed it as the same symptom in {hits} of {len(rs)} iterations (below)"


def related_eval_section():
    st.subheader("Function 3: find related reports")
    run = queries.latest_related_eval_run(model=MODEL)
    if run is None:
        st.info("No Function 3 eval run yet. Run `python evals.py --only related` from the terminal.")
        return
    pct = lambda x: "n/a" if x is None else f"{x:.0%}"
    st.markdown(f"**Model:** {run['model']} · **Run at:** {fmt_time(run['started_at'])} · **Report:** "
                f"{run['report_id']} · **Iterations:** {run['iterations']} · **Candidates:** {run['candidates']} "
                f"({run['positives']} expected)")
    c1, c2, c3 = st.columns(3)
    c1.metric("Precision", pct(run["precision"]), f"{run['true_pos']}/{run['true_pos'] + run['false_pos']} proposed were planted",
              delta_color="off", delta_arrow="off", border=True)
    c2.metric("Recall", pct(run["recall"]), f"{run['true_pos']}/{run['true_pos'] + run['false_neg']} planted were proposed",
              delta_color="off", delta_arrow="off", border=True)
    c3.metric("Exact set", f"{run['iterations_exact']}/{run['iterations']}", "iterations with exactly the planted reports",
              delta_color="off", delta_arrow="off", border=True)
    results = queries.related_eval_results(run["run_id"])
    by_id = {}
    for r in results:
        by_id.setdefault(r["candidate_id"], []).append(r)
    rows = []
    for cid, rs in by_id.items():
        row = {"Report": cid, "Tag (seeds.txt)": rs[0]["tag"], "Expected": "same symptom" if rs[0]["expected"] else "no"}
        for r in rs:
            row[f"Iteration {r['iteration']}"] = ("error" if r["proposed"] is None else
                                                  ("proposed" if r["proposed"] else "—"))
        row["Result"] = ("✓" if all(r["proposed"] == r["expected"] for r in rs) else "✗")
        rows.append(row)
    id_table(rows, "related_evals")
    st.caption(f"Labels come from the seeds.txt tags: a candidate is expected when it was generated from a PLANTED "
               f"story (the 4.3.0 handoff fault). The candidate set is what the function sees for {run['report_id']}: "
               "reports from hulls on the reporting hull's build in the 14 days before it. A candidate tagged DECOY "
               "looks related but is not (for R-0060, R-0061: link drops on USV-05 with navigation unaffected, a "
               "loose antenna mount).")


# ---------------------------------------------------------------- main

def go_to(page):
    st.session_state["page"] = page
    st.session_state.pop("just_confirmed", None)


def icon_rail():
    """Sidebar nav: the app name, then the pages in groups (WORK, DATA) as icon + name items, the active one
    filled in muted purple; Reset demo and the model pinned at the bottom. On laptop and tablet widths it
    collapses to an icon rail with the names as tooltips. Returns the current page."""
    page = st.session_state.setdefault("page", PAGES[0])
    with st.sidebar:
        with st.container(key="rail"):
            st.markdown("<div class='nav-brand'>USV Readiness Desk<small>Notional data</small></div>",
                        unsafe_allow_html=True)
            for group, names in NAV_GROUPS:
                st.markdown(f"<div class='nav-group'>{group}</div>", unsafe_allow_html=True)
                for name in names:
                    st.button("", key=f"nav:{name}", icon=PAGE_ICONS[name], help=name, on_click=go_to, args=(name,),
                              type="primary" if name == page else "tertiary")
        with st.container(key="rail_bottom"):
            if st.button("", key="reset", icon=":material/restart_alt:", type="tertiary",
                         help="Reset demo: rebuild the data from the CSVs. Eval results are kept."):
                keep = {"epoch": st.session_state.get("epoch", 0) + 1,  # every value widget gets a new key (see vkey)
                        "live_unlocked": st.session_state.get("live_unlocked", False)}
                if session_mode():
                    keep["_session_db"] = sessions.reset_session_db(pristine_db(), st.session_state["_session_db"])
                else:
                    pipeline.build_db(db_path=DB_PATH)
                st.session_state.clear()
                st.session_state.update(keep)
                st.session_state["page"] = PAGES[0]
                flash("success", "Demo reset to the start state.")
                st.rerun()
            live_ai_control()
            # The icon rail is 64 px wide: there the name shows as family and version on two lines
            # ("opus" / "5.5") instead of breaking mid-word.
            family, _, version = MODEL.removeprefix("claude-").partition("-")
            short = f"{html.escape(family)}<br>{html.escape(version.replace('-', '.'))}"
            st.markdown(f"<div class='rail-model' title='Model: {html.escape(MODEL)}'><span class='full'>{MODEL}</span>"
                        f"<span class='short'>{short}</span></div>", unsafe_allow_html=True)
    return page


# ---------------------------------------------------------------- public demo and per-session data

RECORDED = "Recorded AI response"


def _explicit(name):
    value = config.setting(name)
    return None if value is None or value == "" else config.flag(name)


def demo_mode() -> bool:
    """Public demo: AI buttons replay recorded responses, the demo banner shows, and replayed answers are
    tagged. On only when DEMO_MODE=true (secret or environment); off otherwise, whatever key or access
    password is configured."""
    return config.flag("DEMO_MODE")


def session_mode() -> bool:
    """Each browser session works on its own copy of the start-state db: with the public demo, or when
    SESSION_DB says so. Off for local use."""
    explicit = _explicit("SESSION_DB")
    return demo_mode() if explicit is None else explicit


def live_ai() -> bool:
    """May this session call Claude? Locally whenever a key exists; in the demo only after unlocking."""
    if not api_key():
        return False
    return not demo_mode() or st.session_state.get("live_unlocked", False)


@st.cache_resource(show_spinner=False)
def _recordings() -> dict:
    return replay.load()


def ai_client():
    """The client for AI buttons: None (live, the default) or the recordings."""
    return None if live_ai() else replay.ReplayClient(_recordings())


def is_recorded(model) -> bool:
    """Tag an AI result "Recorded AI response"? Only in demo mode, and only for a replayed answer."""
    return demo_mode() and bool(model) and model.endswith("(recorded)")


def recorded_note(function, report_id) -> str:
    return f" · {RECORDED}" if is_recorded(queries.ai_model(function, report_id)) else ""


def unlock_live_ai():
    password = str(config.setting("ACCESS_PASSWORD") or "")
    entered = st.session_state.get("access_pw", "") or ""
    if password and hmac.compare_digest(entered.encode("utf-8"), password.encode("utf-8")):
        st.session_state["live_unlocked"] = True
        flash("success", "Live AI is on for this session.")
    else:
        flash("error", "Wrong access password.")
    st.session_state["access_pw"] = ""


def live_ai_control():
    """Rail control: unlock live AI with the access password (only when a key and a password exist)."""
    if not (demo_mode() and api_key() and config.setting("ACCESS_PASSWORD")):
        return
    unlocked = st.session_state.get("live_unlocked", False)
    with st.popover("", icon=":material/lock_open:" if unlocked else ":material/lock:",
                    help="Live AI is on" if unlocked else "Live AI: enter the access password"):
        if unlocked:
            st.caption("Live AI is on for this session.")
        else:
            st.text_input("Access password", type="password", key="access_pw")
            st.button("Unlock live AI", key="unlock", on_click=unlock_live_ai)


@st.cache_resource(show_spinner=False)
def _pristine_db() -> str:
    return sessions.build_pristine()


def pristine_db() -> str:
    """Built once per server process: the start state plus the committed eval history.
    Rebuilt if the temp file has gone."""
    path = _pristine_db()
    if not os.path.exists(path):
        _pristine_db.clear()
        path = _pristine_db()
    return path


def session_db_path():
    """config.connect's resolver: this browser session's db, read from its session state."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        if get_script_run_ctx() is None:
            return None
        return st.session_state.get("_session_db")
    except Exception:
        return None


config.set_db_resolver(session_db_path)


def ensure_db():
    if session_mode():
        path = st.session_state.get("_session_db")
        if not path or not os.path.exists(path):
            st.session_state["_session_db"] = sessions.new_session_db(pristine_db())
    elif not pipeline.schema_current(DB_PATH):  # missing, or built by an older version: rebuild (evals kept)
        pipeline.build_db(db_path=DB_PATH)


def main():
    st.set_page_config(page_title="USV Readiness Desk", layout="wide")
    ensure_db()

    st.markdown(STYLE + nav_label_css(), unsafe_allow_html=True)
    apply_pending_open()
    demo = demo_mode()
    key_ok = demo or bool(api_key())  # in the demo the AI buttons replay recordings
    page = icon_rail()

    st.title(HEADER)
    st.header(page)
    # HIDE_DEMO_BANNER=true (for screen recordings) hides only this banner; the per-response tags stay.
    if demo and not live_ai() and not config.flag("HIDE_DEMO_BANNER"):
        st.info(f"Public demo: the AI buttons replay real Claude responses recorded for the scripted demo, marked "
                f"\"{RECORDED}\". For anything else: {replay.NO_RECORDING}. Your changes are visible only to you; "
                "Reset starts over.")
    elif not key_ok:
        st.warning("ANTHROPIC_API_KEY is missing. AI buttons are disabled; everything else works.")
    show_flash()
    if page in ("Review queue", "Object view"):
        next_step_after_confirm()
    if page == "Review queue":
        page_review_queue(key_ok)
    elif page == "Exposure view":
        page_exposure(key_ok)
    elif page == "Mission board":
        page_mission_board()
    elif page == "Object view":
        page_object_view()
    elif page == "Data & model":
        page_data_model()
    else:
        page_evals()


main()
