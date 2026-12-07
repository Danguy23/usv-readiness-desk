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

`python pipeline.py` should print 60 reports read, 33 hull spellings normalized, 4 duplicates removed (R-0007, R-0017, R-0020, R-0059), 56 kept, 0 unknown hulls.

## Pages

| Page | What it does |
|---|---|
| Review queue | Unreviewed and Proposed reports, newest first. Shows the raw report and exactly what the model is given (comms dropouts and the hull's previous 14 days of reports). **Assess with AI** stores a proposal; **Confirm** records the person's assessment. |
| Exposure view | For a confirmed software-cause report: the build and what it changed, the reporting hull (with **Hold reporting hull**), every report from hulls on that build in the 14 days before (**Find related reports with AI** proposes which describe the same symptom, quoting the words; a person confirms or rejects each link), and the computed list of other hulls on that build with tomorrow's sortie, each hull's own reports and its confirmed same-symptom reports. **Explain exposure with AI** adds a Hold/Monitor recommendation per hull. **Accept hold** / **Reject hold** per hull, **Lift hold** under an active hold, **Clear build** on the build panel. A "Decided by" field records who decided. |
| Sortie board | Ready/Held counts, the fleet (implicated builds marked), tomorrow's sorties by priority (1 = highest), and a **Reassign** control for each uncovered sortie listing only eligible hulls, with reasons when none qualify. |
| Explorer | Pick an object type (Vessel, Software Build, Fault Report, Sortie, Hold Decision) and an object. Shows its properties, its linked objects as buttons (Vessel <-> Build, Report -> Vessel and implicated Build, Sortie <-> Vessel, Hold Decision -> Vessel and Report), only the actions valid for it right now (the same `actions.py` functions and rules), and a clickable neighborhood graph (one hop; build -> hulls -> sorties for a build). Hull, report, build and sortie ids on the other pages (link buttons and table cells) open the object here. |
| Data & model | Cleaning stats, row counts, a graph of the 5 object types and 6 links, the last 20 AI calls. |
| Evals | The latest `python evals.py` run: Function 1's run-level and report-level pass rates and per-report results; Function 3's precision and recall on R-0060's candidate set. |

Pages are chosen from the icon rail on the left (hover an icon for the page name). **Reset demo** is the circular-arrow icon at the bottom of the rail; it rebuilds the data from the CSVs and keeps eval results. The model name sits under it.

## Demo script

Start from **Reset demo**.

1. **Review queue.** R-0060 (USV-11, 2026-12-11 22:15: "nav froze right at comms switchover to satcom, DIW ~8 min in SS5") is on top. Click **Assess with AI**: a proposal appears, labeled "Proposed by AI, not confirmed".
2. Check the proposal has software cause ticked and click **Confirm**. The report is Confirmed and implicates build 4.3.0. Click **Open Exposure view for R-0060**.
3. **Exposure view.** Build 4.3.0 changed the nav-comms handoff and satcom failover logic. The panel "Reports from build 4.3.0 hulls, 14 days before R-0060" lists 15 reports, computed by one traversal: Build -> Vessels -> Fault Reports. Click **Find related reports with AI**. The model proposes R-0042 and R-0050 (USV-07: "brief nav hold during comms handoff", "nav froze and went to loiter") and R-0055 (USV-11: "each time nav paused a sec"), quoting the words. **Confirm link** on each. USV-07 had the same fault twice, days earlier, and nothing had connected the three reports.
4. Click **Explain exposure with AI**. USV-07's line now carries its two confirmed same-symptom reports, so the model sees that it has already shown the fault.
5. **Hold reporting hull** USV-11. **Accept hold** on USV-07, USV-03 and USV-09. Type a reason and **Reject hold** on USV-05. Leave USV-12.
6. **Sortie board.** Ready 8, Held 4. S-005 and S-006 are Uncovered. Reassign S-005 to USV-02 (the only eligible hull). S-006 has no eligible hull: USV-09 and USV-11 are Held, USV-10 is on S-012, USV-12 runs 4.3.0.

End state: 3 confirmed same-symptom links; 5 hold decisions (USV-11, USV-07, USV-03, USV-09 held, USV-05 rejected); 7 of tomorrow's 8 sorties Covered, S-006 Uncovered. `tests/test_actions.py::test_scripted_demo_end_state` replays this without the UI.

## Evals

`labels_draft.csv` holds 10 hand-labeled reports. `evals.py` calls the assessment 3 times on each. A run passes when subsystem and software cause match exactly and severity is within 1. It reports two rates:

- **run-level**: passed runs out of 30;
- **report-level**: reports whose 3 runs all passed, out of 10.

R-0032 is an expected miss. It reads like an autonomy glitch, and the follow-up that found a cracked antenna mount (R-0034) was filed a day later, outside the window the model sees. Ten labels, three of them positive, in a file named "draft": the rates show the method; they are not a measurement.

## About `seeds.txt`

`seeds.txt` is the answer key for how the fault reports were generated: four PLANTED reports carry the 4.3.0 software fault (R-0042 and R-0050 on USV-07, R-0055 and R-0060 on USV-11), three DECOYs look like software but are not (R-0032 / R-0034 the cracked antenna mount, R-0024 water in an RF connector), and the rest are ROUTINE. The app never loads it. It is used only here and in one pipeline test that checks the planted narratives survive cleaning.

## Files

| File | Role |
|---|---|
| `config.py` | Constants (model, db path, `TOMORROW = 2026-12-13`, 14-day window, 15-minute dedup), `connect()`, `api_key()` |
| `pipeline.py` | CSVs -> cleaned object tables; hull normalization and dedup; cleaning stats |
| `queries.py` | Read-only queries: review queue, prior reports, exposed hulls, eligibility, fleet counts |
| `actions.py` | The four writes: confirm assessment, apply hold, reject hold, reassign sortie |
| `ai.py` | The two model functions; prompts loaded verbatim from `aip_prompts.md` |
| `app.py` | Streamlit UI |
| `graph_layout.py` | Fixed radial layout for the Explorer's neighborhood graph |
| `evals.py` | Labeled evals |
| `tests/` | pytest suite; each test builds a fresh db from the real CSVs |
| `.streamlit/config.toml` | Dark theme (neutral grays, one muted blue accent, compact type) |
| `DECISIONS.md` | Every decision and routine choice made during the build |
| `DESIGN.md` | Why it is built this way, and what was rejected |

## Foundry / AIP mapping

| This demo | Stands in for | What carries over | What does not |
|---|---|---|---|
| `pipeline.py` + the 4 CSVs | Pipeline Builder | Raw inputs -> cleaned, typed outputs; normalization and dedup as explicit steps; cleaning stats as checks | No lineage graph, scheduling, or incremental builds |
| `ontology.db` (5 object tables, 6 foreign keys) | Ontology | Object types (Vessel, Software Build, Fault Report, Sortie, Hold Decision), properties, link types | No permissions, no object history, single user |
| `actions.py` | Actions | Named, validated writes with rules checked before the edit; the only way state changes | No approval flows or per-user audit beyond `hold_decision` |
| `queries.py` | Object queries / functions on objects | Exposed hulls as a deterministic traversal: Fault Report -> Software Build -> Vessels -> Sorties; each hull's own recent reports as a linked-object lookup | |
| `ai.py` + `aip_prompts.md` | AIP Logic | LLM functions with typed inputs and outputs, grounded in ontology objects, output validated before use | Prompts live in a markdown file instead of a Logic board |
| `app.py` | Workshop | Operational app: queue, object views, buttons bound to actions and logic functions | Hand-built layout instead of widgets |
| `evals.py` + `labels_draft.csv` | AIP Evals | Labeled test cases, repeated runs, pass criteria per field, run-level and case-level pass rates | 10 cases, one evaluator, no run-over-run comparison UI |
