# USV Readiness Desk (notional data)

A small operations app for an unmanned surface vessel (USV) squadron. All data is notional. A watch officer reviews fault reports. The AI proposes an assessment, and a person confirms it. When a fault is confirmed as a software cause, the app computes which other hulls run the same build and what they are scheduled to do tomorrow. The AI then comments on each of those hulls, and a person decides holds and reassigns sorties.

It is a hand-built stand-in for a Palantir Foundry / AIP workflow, using SQLite, Python and Streamlit. See [the mapping](#foundry--aip-mapping) below and [DESIGN.md](DESIGN.md) for the reasoning.

## Who decides

The squadron operations officer (OPSO) recommends; the commanding officer (CO) approves. Every hold is precautionary, pending direction from the program office that owns the software. Each decision records who made it (`decided_by`, free text, default "OPSO (demo)"). A hold ends with **Lift hold** (the hull returns to Ready and its sortie tomorrow is covered again) or when the build is cleared: **Clear build** marks it Cleared and lifts the holds that remain. Rolling back to an earlier build is the program office's call and out of scope for this app.

## Setup

Requires Python 3.11+ with the `venv` module (on Debian/Ubuntu: `sudo apt install python3-venv`, or the versioned package such as `python3.14-venv`).

```
python3 -m venv .venv
source .venv/bin/activate            # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**API key.** The AI buttons and `evals.py` need an Anthropic API key. Either export it in the shell that runs the app:

```
export ANTHROPIC_API_KEY="sk-ant-..."   # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
```

or put one line, `ANTHROPIC_API_KEY=sk-ant-...`, in a `.env` file in the repo root. `.env` is git-ignored. `config.api_key()` checks the environment first, then `.env`, and passes the key straight to the client. It is never written to the environment, the code or the database. Without a key the app still runs; the AI buttons are disabled.

The model is `claude-sonnet-5-5` (`config.MODEL`).

## Run

```
python pipeline.py        # builds ontology.db from the CSVs, prints cleaning stats
pytest                    # full suite, no key needed (AI tests use a fake client)
streamlit run app.py      # the app
python evals.py           # 33 model calls: Function 1 pass rates, Function 3 precision/recall
                          # (--only assess or --only related runs one suite)
```

`python pipeline.py` should print 61 reports read, 34 hull spellings normalized, 4 duplicates removed (R-0007, R-0017, R-0020, R-0059), 57 kept, 0 unknown hulls.

## Pages

| Page | What it does |
|---|---|
| Review queue | Unreviewed and Proposed reports, newest first. Shows the raw report and exactly what the model is given (comms dropouts and the hull's previous 14 days of reports). **Assess with AI** stores a proposal; **Confirm** records the person's assessment. |
| Exposure view | For a confirmed software-cause report: the build and what it changed, the reporting hull (with **Hold reporting hull**), every report from hulls on that build in the 14 days before (**Find related reports with AI** proposes which describe the same symptom, quoting the words; a person confirms or rejects each link), and the computed list of other hulls on that build with tomorrow's sortie, each hull's own reports and its confirmed same-symptom reports. **Explain exposure with AI** adds a Hold/Monitor recommendation per hull. per hull **Accept recommendation** (source AI) or **Override: hold** / **Override: don't hold** (your own reason, source Manual); **Hold** / **Don't hold** before the AI is asked; **Lift hold** under an active hold, **Clear build** on the build panel. A "Decided by" field records who decided. |
| Sortie board | Ready/Held counts, the fleet (implicated builds marked), tomorrow's sorties by priority (1 = highest), and a **Reassign** control for each uncovered sortie listing only eligible hulls, with reasons when none qualify. |
| Object view | One object's page (what Foundry calls an Object View, not Object Explorer, which searches object sets). Pick an object type (Vessel, Software Build, Fault Report, Sortie, Hold Decision) and an object. Shows its properties with readable labels (the raw AI proposal JSON in an expander), its linked objects as buttons from both sides of every link type (a vessel lists its build, sorties, fault reports and hold decisions; a build its hulls and the reports implicating it; a report its hull, build, hold decisions and confirmed same-symptom reports), only the actions valid for it right now (the same `actions.py` functions and submission criteria), and a clickable Search Around-style graph (one hop; for a build, also its hulls' sorties). Hull, report, build and sortie ids on the other pages (link buttons and table cells) open the object here. |
| Data & model | Cleaning stats, row counts, a graph of the 5 object types and 6 links, the last 20 AI calls. |
| Evals | The latest `python evals.py` run: Function 1's run-level and report-level pass rates and per-report results; Function 3's precision and recall on R-0060's candidate set. |

Pages are chosen from the icon rail on the left (hover an icon for the page name). **Reset demo** is the circular-arrow icon at the bottom of the rail; it rebuilds the data from the CSVs and keeps eval results. The model name sits under it.

## Demo script

Start from **Reset demo**.

1. **Review queue.** R-0060 (USV-11, 2026-12-11 22:15: "nav froze right at comms switchover to satcom, DIW ~8 min in SS5") is on top. Click **Assess with AI**: a proposal appears, labeled "Proposed by AI, not confirmed".
2. Check the proposal has software cause ticked and click **Confirm**. The report is Confirmed and implicates build 4.3.0. Click **Open Exposure view for R-0060**.
3. **Exposure view.** Build 4.3.0 changed the nav-comms handoff and satcom failover logic. The panel "Reports from build 4.3.0 hulls, 14 days before R-0060" lists 15 reports, computed by one traversal: Build -> Vessels -> Fault Reports. Click **Find related reports with AI**. The model proposes R-0042 and R-0050 (USV-07: "brief nav hold during comms handoff", "nav froze and went to loiter") and R-0055 (USV-11: "each time nav paused a sec"), quoting the words. **Confirm link** on each. USV-07 had the same fault twice, days earlier, and nothing had connected the three reports.
4. Click **Explain exposure with AI**. The model gets the computed fault pattern (R-0060 and its three confirmed reports, with the sortie area and sea state each happened in and the symptom quoted) and each hull's own confirmed reports. Expected: Hold for USV-07 (it has shown the fault twice) and for USV-03 and USV-09 (offshore, sea state 5 tomorrow, like the pattern); Monitor for USV-05 (harbor, sea state 1) and USV-12 (no sortie).
5. **Hold reporting hull** USV-11 with a typed reason. **Accept recommendation** on USV-07, USV-03 and USV-09 (held, source AI) and on USV-05 (not held, recorded with the AI's Monitor reason, source AI). Leave USV-12. To go against a recommendation, use **Override: hold** or **Override: don't hold**; both need your own reason and record source Manual.
6. **Sortie board.** Ready 8, Held 4. S-005 and S-006 are Uncovered. Reassign S-005 to USV-02 (the only eligible hull). S-006 has no eligible hull: USV-09 and USV-11 are Held, USV-10 is on S-012, USV-12 runs 4.3.0.

End state: 3 confirmed same-symptom links; 5 hold decisions (USV-11, USV-07, USV-03, USV-09 held, USV-05 rejected); 7 of tomorrow's 8 sorties Covered, S-006 Uncovered. `tests/test_actions.py::test_scripted_demo_end_state` replays this without the UI.

## Evals

`python evals.py` runs two small suites (33 model calls) and stores both, kept across Reset.

**Function 1 (assess fault).** `labels_draft.csv` holds 10 hand-labeled reports; each is assessed 3 times (iterations). One evaluator per field: subsystem and software cause must match exactly; severity is scored both within 1 (the pass criterion) and exactly, so a severity that is always one off shows up. Two pass rates:

- **run-level**: passed runs out of 30;
- **report-level**: reports whose 3 runs all passed, out of 10.

The Evals page also shows per-field pass rates and a software-cause confusion table over the 30 runs.

R-0032 is an expected miss. It reads like an autonomy glitch, and the follow-up that found a cracked antenna mount (R-0034) was filed a day later, outside the window the model sees. R-0055 is the hard positive: a planted 4.3.0 report that reads as a comms problem ("link dropped ... each time nav paused a sec"). Function 1 is not told the build, so it calls it Comms and not software; Function 3 finds it as the same symptom once R-0060 is confirmed.

**Function 3 (find related reports).** R-0060's 16 candidates (reports from hulls on build 4.3.0 in the 14 days before) are labeled from `seeds.txt`: a report generated from a PLANTED story is expected to be proposed. One candidate is a DECOY: R-0061 on USV-05, link drops with navigation unaffected and a loose antenna mount found. Scored over 3 iterations as precision, recall and the number of iterations that returned exactly the planted reports.

Ten labels for Function 1 and one case for Function 3: the rates show the method; they are not a measurement.

## About `seeds.txt`

`seeds.txt` is the answer key for how the fault reports were generated: four PLANTED reports carry the 4.3.0 software fault (R-0042 and R-0050 on USV-07, R-0055 and R-0060 on USV-11), four DECOYs look like it but are not (R-0032 / R-0034 the cracked antenna mount, R-0024 water in an RF connector, R-0061 a loose antenna mount on 4.3.0 hull USV-05), and the rest are ROUTINE. The app never loads it. It is the label source for the Function 3 eval, and one pipeline test checks the planted narratives survive cleaning.

## Files

| File | Role |
|---|---|
| `config.py` | Constants (model, db path, `TOMORROW = 2026-12-13`, 14-day window, 15-minute dedup), `connect()`, `api_key()` |
| `pipeline.py` | CSVs -> cleaned object tables; hull normalization and dedup; cleaning stats |
| `queries.py` | Read-only queries: review queue, prior reports, exposed hulls, build reports, links (both sides), eligibility, fleet counts |
| `actions.py` | Every write (action types): stage AI proposal, confirm assessment, confirm/reject same-symptom link, apply/reject/lift hold, clear build, reassign sortie |
| `ai.py` | The three Claude calls; prompts loaded verbatim from `aip_prompts.md`; writes no object table |
| `app.py` | Streamlit UI |
| `graph_layout.py` | Fixed radial layout for the Object view's Search Around graph |
| `evals.py` | Labeled evals: Function 1 on `labels_draft.csv`, Function 3 on R-0060's candidates against `seeds.txt` |
| `tests/` | pytest suite; each test builds a fresh db from the real CSVs |
| `.streamlit/config.toml` | Dark theme (neutral grays, one muted blue accent, compact type) |
| `DECISIONS.md` | Every decision and routine choice made during the build |
| `DESIGN.md` | Why it is built this way, and what was rejected |

## Foundry / AIP mapping

This is the same workflow on open tools (SQLite, Python, Streamlit, the Claude API). Each part is named for the Foundry piece it stands for; none of it is Foundry.

| This demo | Stands in for | What carries over | What does not |
|---|---|---|---|
| `pipeline.py` + the 4 CSVs | Pipeline Builder | Raw inputs -> cleaned, typed outputs (object types and link types). Hull spellings normalized; duplicates removed as a "Drop duplicates" step; an unknown hull fails the build, like a data expectation; cleaning stats as health checks | No lineage graph, scheduling, or incremental builds |
| `ontology.db`: 5 object tables, 7 link types (6 foreign keys and the `same_symptom_link` table) | Ontology: object types, properties, link types | Object types (Vessel, Software Build, Fault Report, Sortie, Hold Decision), properties, link types walkable from both sides in the Object view | No permissions or markings, no object history, single user |
| `actions.py` | Action types | Each function is an action type with parameters. Its checks are the **submission criteria** (checked before anything is written, with a readable failure); its writes are the **rules** (the edits). Actions are the only way object state changes, including staging an AI assessment (`stage_ai_proposal`) | No action log: `hold_decision` and `same_symptom_link` are hand-made decision objects, where Foundry would record decisions through the action log ("writeback"). No per-user permissions; `decided_by` is free text |
| `queries.py` | Functions on objects; Search Around | Exposed hulls and build reports are deterministic traversals: Fault Report -> Software Build -> Vessels -> Sorties / Fault Reports. The Object view's graph is a one-hop Search Around | |
| `ai.py` + `aip_prompts.md` | AIP Logic functions, run from an action and staged as proposals | Each Claude call stands in for a Logic function: inputs taken from objects, output validated and filtered against a computed list, the result staged as a proposal ("Proposed by AI, not confirmed") that a person accepts or rejects through an action | These are direct Claude API calls, not Logic blocks, and they run from a button, not from Automate on each new report |
| `app.py` | A Workshop app | Review queue, Exposure view and Sortie board as Workshop-style pages with buttons bound to actions; the Object view page is one object's Object View with its links, valid actions and a Search Around graph (Vertex-style) | Hand-built layout. Not Object Explorer (search and analysis over object sets). The queue is a picker, not a filterable Object Table |
| `evals.py` | An AIP Evals evaluation suite | Test cases; one evaluator per field (exact match for subsystem and software cause, numeric with an allowed deviation of 1 for severity, also scored exactly); 3 iterations per case; a case fails if any iteration fails. Function 3 has its own small suite (precision and recall over 3 iterations) | 10 + 15 cases, one target model, no run-over-run comparison UI. The cases show a method; they are not a measurement |

### Terminology

| What this demo says | Foundry term |
|---|---|
| Object view (page) | Object View; the graph is a Search Around, as in Vertex |
| Checks an action makes before writing | Submission criteria (Foundry's "rules" are the edits) |
| An action with its inputs | Action type with parameters |
| Hold decision and same-symptom link records | Hand-made decision objects; Foundry's standard is the action log ("writeback") |
| "Proposed by AI, not confirmed" | A proposal, staged for human review, then accepted or rejected |
| Function 1, 2, 3 (Claude calls) | Logic functions, called from an action |
| Labeled cases, per-field checks, 3 runs | Evaluation suite: test cases, evaluators, iterations |
| Cleaning stats; unknown hull fails the build | Data expectations; health checks |
| Duplicate removal | Drop duplicates transform |
| Reassign with eligibility reasons | A scheduling save handler with validation rules |
