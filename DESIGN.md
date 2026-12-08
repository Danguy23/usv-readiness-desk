# DESIGN.md

Why the USV Readiness Desk is built the way it is. Each decision lists what was rejected and why. The full log, including routine choices, is in [DECISIONS.md](DECISIONS.md).

## The two decisions that matter

### 1. The exposed-hull list is computed; the model only comments on it

`queries.compute_exposed_hulls(report_id)` is a fixed traversal: confirmed Fault Report -> its implicated Software Build -> every other Vessel on that build -> that vessel's Mission tomorrow (left join, so hulls with no mission stay in the list). `ai.explain_exposure` receives that list and returns one Hold/Monitor recommendation per hull. Its answer is then filtered against the list: a hull the model adds is dropped and logged (`dropped_hull`); a hull it leaves out is shown as "No recommendation" and logged (`missing_hull`), and nothing is filled in for it. The page says so: "This list is computed from the data. The model does not choose which hulls appear."

**Rejected: give the model the fleet and ask which hulls are exposed.** Exposure here is a fact about the data (same build), not a judgment. Asking a model would turn a fact into a guess that can be wrong in either direction, and the person reading would have no way to tell. The model's job is the part that is judgment: what tomorrow's conditions mean for each hull.

### 2. Every AI output is a proposal; a person commits it through an action

`ai.assess_fault` stages the model's four fields through the action `actions.stage_ai_proposal`, which keeps the original in `proposal_json` and sets the report to `Proposed`; `ai.py` itself writes no object table (a test checks its source). Nothing sets `Confirmed` or `implicated_build` except `actions.confirm_assessment`, with the person's (possibly edited) fields. Function 3's proposed links are saved as proposals and become links only through `confirm_related_link`. No hold is ever applied automatically: `actions.apply_hold` and `actions.reject_hold` run only from a button, and each decision records whether it was the AI's unedited Hold (`source = AI`) or the person's own (`Manual`), and who decided (`decided_by`). In Foundry terms each Claude call is a Logic function run from an action whose edits are staged as a proposal.

**Rejected: auto-apply confident AI assessments, or auto-hold every hull the AI marks Hold.** The evals show why: R-0032 reads like the 4.3.0 software fault but was a cracked antenna mount, found in a report filed a day later. A model given the prior 14 days cannot know that. A human confirmation step is where that knowledge enters.

## Other decisions

| Decision | Chosen | Rejected alternative, and why |
|---|---|---|
| Hull history on the Exposure view | "Own reports (14d)": a count per exposed hull, expandable to the report ids, times and narratives, computed on read. Function 2 receives only the reports a person confirmed as the same symptom. | An `already_reported` yes/no flag. Every 4.3.0 hull has routine reports in the window (camera, AIS, bilge, battery), so the flag would be true for all five and say nothing. |
| Finding the same fault on other hulls (added 2026-12-06) | The list of candidates is computed (`build_reports`: Build -> Vessels -> Fault Reports, 14 days); Function 3 proposes which describe the same symptom and quotes the words; its answer is filtered against the list like Function 2's; a person confirms or rejects each link, and only confirmed links reach Function 2. | Leaving the link to a person reading expanders (the first build). It put the model on the easy job and left the hard one, spotting that R-0042 and R-0050 on USV-07 are the same fault as R-0060, to whoever opened the third of five expanders. Letting the model link reports directly was also rejected: a wrong link would change Hold recommendations with no one having agreed to it. |
| Reassignment eligibility | Four rules, checked in a fixed order so the reason shown is the first that fails: Ready, class matches, not on an implicated build, not already on another mission that day. `reassign_sortie` reuses the same check, so the UI and the action cannot disagree. | Ready + class only. That would offer USV-11/USV-12 (on the faulty build) or USV-10 (already flying S-012) for S-006. |
| Reporting hull | A separate **Hold reporting hull** button on the Exposure view. | Auto-hold the reporting hull on Confirm. Holds are decisions with reasons; automating one would break "no automatic holds anywhere". |
| Prompts | Loaded verbatim from `aip_prompts.md` at runtime, including the "Respond with only a JSON object" lines. `ai.py` holds no instruction text; placeholders are filled by text replacement, never `str.format()` (the JSON example's braces would break it). | A JSON-format block appended in code, or API structured outputs. Both would make the prompt the model sees differ from the prompt the reviewer reads. Validation plus one identical resend keeps the contract visible and logged. |
| Retry | One identical resend on any failure (API error, refusal, invalid JSON, invalid fields), then `AIError`. Every attempt goes to `ai_log`. A code fence around otherwise valid JSON is stripped, not counted as a failure. | A corrective follow-up ("your JSON was invalid, try again"). It adds instruction text outside `aip_prompts.md` and changes the request between attempts, which makes failures harder to compare. |
| What the model sees for Function 1 | The narrative, the hull's 7-day comms dropouts, and the hull's reports from the 14 days before, as plain labeled data. | Report id, hull, reporter or the hull's build. None is in the prompt's input list, and the build would hand the model the answer to "software cause". |
| Reset and eval results | Reset drops and recreates the object and support tables in child-first order and rebuilds them from the CSVs. `eval_run` / `eval_result` are created only if missing, so they survive; `eval_result.report_id` is plain text, not a foreign key. | Delete `ontology.db`. Simpler, but it would erase the eval history the Evals page exists to show. |
| Pass rate | Both run-level (of 30) and report-level (of 10, all 3 runs must pass). | Run-level only. It hides inconsistency: a report that passes 2 of 3 runs looks almost fine at run level, but a person cannot rely on it. |
| "Tomorrow" | The constant `2026-12-13`. Demo logic never reads the clock. | The system date. The data is a fixed scenario; a moving "tomorrow" would empty the mission board. |
| Storage and dependencies | SQLite through stdlib `sqlite3` with `PRAGMA foreign_keys = ON`; stdlib `csv`; no pandas or ORM in our code. | An ORM or dataframes. More machinery than five small tables need, and it hides the schema the Ontology mapping is meant to show. |
| Where rules live | All business rules in `actions.py` (each action's submission criteria) and `queries.py`; `app.py` only calls them and shows their errors. The Object view offers an action only when the same check passes. | Validation in the UI. It would let the UI and the rules drift, and tests would need the UI to check them. |
| Links in the Object view (added 2026-12-06) | Every link type is shown from both sides: a vessel lists its fault reports and hold decisions, a build the reports implicating it, a report its hold decisions and confirmed same-symptom reports. | One-way links (the first build). In an ontology a link type has two sides; a Held vessel with no link to the decision that held it hides the reason. |

## Visual design

A quiet dark dashboard: near-black page, slightly lighter panels, hairline borders, one accent. Colour carries status; everything else is gray. The rules live in `.streamlit/config.toml` (theme) and the stylesheet at the top of `app.py` (`STYLE`, CSS variables in `:root`).

**Palette**

| Role | Value | Used for |
|---|---|---|
| Page | `#0A0A0C` | background, graph canvas |
| Panel | `#111114` | bordered panels, property tables, metrics, expanders, alerts, table headers |
| Input / hover | `#16161A` | inputs, pickers, hovered nav items |
| Border | `#232329` (strong `#2F2F37`) | 1px panel borders, rules, outlined buttons |
| Text / muted / faint | `#E6E6EB` / `#9A9AA6` / `#6E6E7A` | body; labels and captions; kickers and section labels |
| Accent (soft purple) | `#A895F9`, hover `#C7BBFF`; active fill `#241C3E` | links, focus, checked boxes, the active nav item, the selected graph node. Nothing else. |
| Status | green `#4FBF8B`, amber `#E3A64B`, red `#E8706B`, gray `#8D8D99` | pills, badges, table pills, graph nodes, alert edges |

Status mapping: green for Ready, Confirmed, Covered, Cleared, Lifted; amber for Proposed, Monitor; red for Held, Hold, Accepted (a hold), Implicated, Uncovered; gray for Unreviewed, Rejected, not implicated.

**Type**: Inter for the interface, JetBrains Mono for ids, hull numbers, build versions, timestamps, section labels, nav group labels and the model name. Both are open fonts (OFL), self-hosted from `static/fonts`. Base 16 px; Streamlit sets labels, buttons, captions and table text at 14 px. Page title 1.6rem / 600; the app name above it is a 0.72rem monospace kicker in spaced capitals; section labels are 0.7rem monospace capitals over a hairline.

**Spacing and shape**: 0.65rem between elements, 1.6rem around dividers, settings-style sections 1.7rem apart; panels padded 18 × 20 px; radii 6 px (controls) and 8 px (panels, tables); no shadows or gradients. Content up to 1760 px wide.

**Components**
- Sidebar: app name, WORK and DATA groups (monospace capitals), icon + name items; the active page filled in muted purple; Reset demo and the model at the bottom. 768–1439 px wide: a 64 px icon rail with names as tooltips. Phones: Streamlit's overlay sidebar.
- Settings-style sections (Data & model): title and one-line description left, content right, hairline between sections.
- Buttons: primary solid light fill with dark text; secondary outlined; both 2.3rem high, so a row lines up. Object links are accent-coloured monospace.
- Status pills: small, rounded, tinted, with a check for green states and a dot for the others.
- Property panels: two-column tables on a panel, muted keys, ids in monospace.
- Tables: header labels in capitals, muted, on the panel colour; thin dividers, no stripes; 35 px rows, 66 px when a long-text column wraps; fixed widths where a table must fit 1280 px.
- Alerts: neutral panel with a 3 px left edge in the accent (info) or the status colour (success, warning, error).
- Search Around graph: page-coloured canvas; node colour is the object's status, node shape its type (dot vessel, diamond build, square report, triangle mission, hexagon hold decision); the selected node has an accent ring; thin gray edges.

**Limits**: tables are drawn by Streamlit on a canvas, so their header and cell text share one font and size (no small capitals, no monospace cells) and vertical cell borders stay; a pill cell sits at the top of a wrapped row. Pickers show their value on one line, so long option labels are shortened in the picker and spelled out beside it.

## Known limits

- Function 3 sees only reports from hulls on the implicated build in the 14 days before. A same-symptom report from a hull that was on that build earlier, or filed outside the window, is not a candidate.
- `comms_dropouts_7d` is a snapshot of now, so evals on November reports feed the model today's figure.
- The JSON examples in `aip_prompts.md` (severity 1, software cause true; USV-03 Hold) may anchor the model. If evals skew that way, the prompt file is the first place to look.
- Ten draft labels, three positive: the pass rates demonstrate the method; they are not a measurement.
