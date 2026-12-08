# DECISIONS.md

Decisions for the USV Readiness Desk (notional data). Sections 1 to 3 are copied from PLAN.md section 7 (revision 3). Section 4 lists routine choices made during the build.

## 1. Decisions made (2026-12-06)

| # | Question | Decision |
|---|---|---|
| 1 | Which hulls are exposed? | Written rule with a left join: for R-0060 that is 03, 05, 07, 09, 12. 07 and 12 show "no sortie tomorrow". No `already_reported` flag. The Exposure view shows "own reports (14d)" per exposed hull (count, expandable to ids and narratives), computed on read and not sent to the model |
| 2 | Reassignment rules | Four rules: Ready, class match, not on an implicated build, not already assigned to another sortie that day |
| 3 | JSON output and verbatim prompts | `aip_prompts.md` carries the two "Respond with only a JSON object" blocks. Prompts load fully verbatim; no format block in code |
| 4 | Reset and eval results | Reset keeps `eval_run` and `eval_result` |
| 5 | Reporting hull | "Hold reporting hull" button on the Exposure view. No automatic holds anywhere |
| 6 | Pass rate definition | Report both run-level (of 30) and report-level (of 10, all 3 runs must pass) |
| 7 | Priority scale | 1 is highest |

## 2. Accepted defaults (from revision 1)

- Columns renamed: `class` -> `vessel_class`, `date` -> `sortie_date`, `timestamp` -> `reported_at`.
- `proposal_json` and `confirmed_at` added to `fault_report`.
- Exposure recommendations persisted in two small tables, not Streamlit session state.
- A held hull stays as `assigned_hull_id` on its sortie; only coverage flips.
- One decision per (hull, report). To change one, use Reset.
- `confirm_assessment` works on an Unreviewed report.
- "Tomorrow" is the constant `2026-12-13`. The app never reads the system clock for demo logic.
- Sampling settings left at the model default.
- Single `app.py` with sidebar navigation.
- Past sorties load as `Covered` and are not shown on the board.
- `config.py` and `queries.py` as separate files.

## 3. Defaults introduced by the decisions

- Placeholders filled by text replacement, never `str.format()` (decision 3).
- Retry is an identical resend, with no corrective text (decision 3).
- An enclosing code fence around otherwise valid JSON is stripped, not treated as a failure.
- "Own reports (14d)" uses the 14 days before the selected confirmed report, the same window `assess_fault` uses for history. It is computed on read, not stored, and not sent to the model (decision 1).
- The Function 2 example in `aip_prompts.md` names USV-03. If a confirmed report ever comes from USV-03, the model may echo it; the drop-and-log filter removes it (decision 3).
- `apply_hold` requires the hull to be `Ready` (decision 5).
- Reset drops and recreates tables instead of deleting the db file; `eval_result.report_id` is not a foreign key (decision 4).
- Eligibility reasons are reported in a fixed order: status, class, build, assignment (decision 2).
- USV-07 and USV-12 get no decision in the scripted demo.

## 4. Routine choices made during the build

### Setup and keys
- Files live in the repo root (`usv-readiness-desk/`) rather than a `usv-desk/` subfolder; the repo already existed, so `git init` was skipped.
- System Python had no venv module; `python3.14-venv` was installed by the user before Step 0 completed. The README names the package.
- `ANTHROPIC_API_KEY` is read by `config.api_key()`: the environment variable if set, otherwise the git-ignored `.env` file. It is passed straight to the client for model calls only, never exported to `os.environ`, never in code or the db.

### Data and rules
- `build_db()` reads and validates all CSVs before touching the db, then drops and recreates in one transaction, so a bad input leaves the existing db intact.
- `spellings_normalized` counts reports whose `hull_raw` differs from the normalized id (33 of 60).
- `queries.py` also holds the plain read helpers the app needs (get report/vessel/sortie/build, saved exposure, decisions, fleet, tomorrow's sorties, cleaning stats, row counts, ai_log, latest eval run, dropped hulls, label notes), so `app.py` never runs SQL.
- `hull_eligibility(sortie_id)` lists same-class hulls; `queries.hull_eligibility_for(sortie_id, hull_id)` applies the same four checks to any hull, so `reassign_sortie` can report "wrong class" for a hull outside the list.
- `apply_hold` checks, in order: hull and report exist, report is a Confirmed software cause, reason non-empty, no existing decision, build matches, hull is Ready. `source` is checked before anything else.
- Audit timestamps (`confirmed_at`, `decided_at`, `ai_log.created_at`, `eval_run.started_at`) use the wall clock; demo logic never does (it uses `TOMORROW`).

### Model calls
- Model calls use `max_tokens=16000` and otherwise the model defaults (thinking, effort, sampling), consistent with "sampling settings left at the model default".
- The server-side refusal fallback is not enabled: it could answer from a model other than `config.MODEL` and blur `eval_run.model`. A refusal (`stop_reason=refusal`) is logged as `api_error` and counts as a failed attempt.
- Any failed attempt (API error, refusal, invalid JSON, invalid fields) triggers the one identical resend. The SDK's own transport retries (429/5xx) happen inside an attempt.
- Function 1 user message labels: "Fault report narrative", "Comms dropouts, last 7 days", "Other fault reports from this hull, last 14 days" (id, time, narrative, newest first, or "none"). Report id, hull id and time are not sent.
- Function 2 user message: `USV-03: sortie S-005, operating area Offshore Box A, sea state 5` or `USV-07: no sortie tomorrow`. Priority is not sent (the prompt names sea state and operating area only).
- Exposure replies are validated strictly (exactly `hulls` and `clearing_evidence`; each hull exactly `hull_id`, `recommendation`, `reason`) before the drop/missing filter runs. Re-running `explain_exposure` for the same report replaces the saved run.

### App
- The app builds `ontology.db` on first start if the file is missing; otherwise it never rebuilds except on Reset.
- Action and AI errors are shown as messages that survive the rerun after a click; nothing in the UI catches broader exceptions.
- Review queue widgets are keyed on report id, status and proposal, so the fields refill after "Assess with AI" and reset when switching reports. Unreviewed reports show empty subsystem and severity pickers; Confirm with an empty field shows the action's error.
- Exposure view per hull: "not requested yet" before the AI is asked, "No recommendation" when the model skipped the hull. The dropped-hull notice reads `dropped_hull` rows from `ai_log` for the latest successful `explain_exposure` call.
- `st.graphviz_chart` renders the DOT string in the browser; no `graphviz` package or system binary is installed or needed (checked in Step 4).

### Evals
- `evals.py` exits with a message if no API key is found, instead of recording 30 errored runs.
- Results are written to the db in one transaction after all calls finish; a crash mid-run writes nothing.
- `evals_results.csv` has one row per run (same columns as `eval_result`) plus a final `SUMMARY` line with run id, model, both pass rates. It is overwritten on each run; the db keeps every run.
- Progress (one line per call) goes to stderr; the report goes to stdout.
- The evals call `propose_assessment`, which logs to `ai_log` under the function name `assess_fault`.

### Verification
- The UI was checked headlessly with Streamlit's `AppTest` (clicking the real buttons, live model calls for Assess and Explain) and by booting `streamlit run` and hitting its health endpoint. This harness is not part of the repo; the plan's test list stays as written.
- Table cells that can be empty (exposed hulls' sea state and priority, from the left join) are shown as integer text or blank via `app.int_or_blank`, never NaN; `tests/test_app.py` renders every page with data behind every table and fails on any float or NaN column.

### Explorer (added after Step 7)
- Explorer logic lives in the existing layers: `queries.list_objects`, `object_links` and `neighborhood` (read-only) and `actions.available_actions`. `app.py` only renders. No schema changes.
- Availability uses the same check as the actions: `apply_hold` and `reject_hold` now both call `actions._hold_problem`, which returns the first failing rule. Error messages and their order are unchanged.
- Links follow the requested directions exactly: Vessel <-> Software Build, Fault Report -> Vessel, Fault Report -> implicated Software Build, Sortie <-> Vessel, Hold Decision -> Vessel and Fault Report. Reverse links that were not asked for (Vessel -> its reports, Build -> reports implicating it, Vessel/Report -> decisions) are not added.
- Actions offered per object: Fault Report: Confirm assessment while not Confirmed; Hold reporting hull when Confirmed with a software cause and the hold is allowed. Vessel: Apply hold / Reject hold for each confirmed software report that implicates the hull's build and has no decision for it yet. Sortie: Reassign only when Uncovered and at least one hull is eligible (as on the Sortie board), so past sorties never offer it. Software Build and Hold Decision: none (decisions are changed only by Reset).
- `reject_hold` itself does not check the build (unchanged from the plan); the Explorer offers it only for hulls on the implicated build.
- In the Explorer, Apply hold pre-fills the AI's reason when one exists and records `source = AI` only for an unedited AI Hold, the same rule as the Exposure view.
- Graph: `streamlit-agraph` 0.0.45 installed cleanly (it pulls in `networkx` and `rdflib`), so the neighborhood is a clickable graph. If the import fails, the page falls back to `st.graphviz_chart` plus the link buttons. The component keeps returning its last click, so each click is acted on once per selected object.
- Navigation: link buttons, clickable id cells in tables (single-cell selection on Hull, Assigned hull, Build, Report, Sortie and Tomorrow columns) and graph clicks all queue a pending open that `main()` applies before any widget is created. Tables are re-keyed after each navigation so an old cell selection never fires again.
- The Explorer keeps a short trail of visited objects (last 8, no repeats) as link buttons.
- The fleet table's build marker moved from the Build cell ("4.3.0 ⚠ implicated") to its own "Implicated build" column, so the Build cell holds a clean id that opens the build.
- Reset and first-start builds pass `DB_PATH` explicitly to `pipeline.build_db`, so the app always rebuilds the db it reads.

### Restyle (added after Step 7)
- Theme in `.streamlit/config.toml`: neutral dark grays (`#1A1C1F` page, `#24272B` panels), light gray text (`#D5D8DC`), one muted blue accent (`#5A8DBE`), Streamlit's own sans-serif at 13 px with smaller headings. No vendor logos, names, fonts or color schemes in the UI.
- Status pills use one color map everywhere: Ready/Covered green, Held/Uncovered red, Unreviewed gray, Proposed orange, Confirmed blue; hold outcomes Accepted red, Rejected gray; AI recommendations Hold red, Monitor orange. Tables show them with read-only `MultiselectColumn` pills (cell value `[status]`), text with Streamlit badges, HTML panels with CSS pills.
- Dense tables: 28 px rows, sized to their rows (up to 20) so short tables never scroll. Key/value property panels (escaped HTML) replace bold-label lines on the Review queue, Exposure view and Explorer. Small uppercase section headings mark "Actions" and other sections.
- Pass-rate and fleet metrics show no delta arrow (the arrow read as an improvement).
- The ontology diagram on Data & model is styled for the dark background.
- The graph component's page is transparent, so it sits directly on the dark theme with no special handling. Node tooltips are omitted because the component opens a node's tooltip text as a URL on double-click. The graph fills its column.
- The look was checked in a real browser: headless Chromium via Playwright in a scratch venv (with `libasound` unpacked locally, no system install), with screenshots of every page and real clicks on the link buttons and on graph nodes. This harness is not part of the repo.

### UI polish (added after the restyle)
- Navigation is an icon rail: a 72 px sidebar of icon-only `st.button`s (Material Symbols that ship with Streamlit: rate_review, crisis_alert, sailing, hub, database, fact_check). The page name is the button's `help` tooltip; the active page is a `primary` button (theme accent fill with a light inner edge). Reset demo (restart_alt icon, tooltip) and the model name are pinned to the bottom of the rail.
- Why not `st.navigation` / `st.Page`: its sidebar menu shows text labels and has no hover tooltips, so a tooltip rail would mean hiding its labels through internal markup; and switching pages through it (`st.switch_page`) would replace the session-state navigation that deep links, the pending-open mechanism and the AppTest-driven tests rely on. Icon buttons with `help` tooltips give the rail with Streamlit's own widgets, so no label fallback was needed.
- The page is still held in `st.session_state["page"]` (now plain state, set by the rail's callbacks and by deep links). Tests that chose pages through the old radio now click the rail buttons; a new test checks one icon and tooltip per page, exactly one highlighted active page, and Reset and the model in the rail.
- The missing-API-key warning moved from the sidebar to the top of the main area (the rail is too narrow for it).
- Neighborhood graph: physics is off and node positions come from `graph_layout.radial_layout` (selected object in the center, linked objects evenly on a ring sized to their number, a build's sorties fanned out beyond their hull). Nothing moves after load; a dragged node stays where it is dropped and nothing else moves. Edges are straight, edge labels sit horizontally at the edge midpoint on a background patch, and fonts are larger because the viewer scales the drawing to fit its frame. `tests/test_graph_layout.py` checks, for every object in a demo-state db, that no two edge labels overlap and no two nodes are closer than 100 px.
- The graph `Config` width is set to "100%" after construction: the component turns a `width` argument into "<width>px".
- Review queue: "Assess with AI" and "Confirm" sit side by side, left-aligned, in a horizontal container under the Actions heading (the Explorer's Apply/Reject hold buttons use the same pattern).

## 5. Revision 4: Batch A from design review notes (not included in this repo)

### A1: review queue bugs
- Reset bug reproduced in headless Chromium before fixing: pick R-0058, Reset, and the picker still showed R-0058 while the body showed R-0060; the next click acted on R-0058. Cause: the browser keeps a widget's last value under its key and sends it back on the next click, and clearing session state does not reach the browser.
- Fix: every widget that holds a value (pickers, text boxes, checkboxes, table selections) takes its key from `app.vkey(name)`, which appends `~<n>` after the n-th Reset (no suffix before the first, so existing keys and tests are unchanged). Reset keeps only the counter when it clears session state. Buttons keep fixed keys; they hold no value.
- Stale picker label after Assess, also reproduced on the old code (picker "Unreviewed", body "Proposed"). Fix: after Assess the selection is set again through session state, which makes Streamlit send the value to the browser and redraw the label. After Confirm the picker moves to the new top of the queue the same way.
- After a Confirm with a software cause (from the Review queue or the Object view), a primary button "Open Exposure view for <id>" appears and opens that report in the Exposure view. It disappears once used or when another page is chosen from the rail.

### A2: find related reports
- `queries.build_reports(report_id)` is the computed traversal Build -> Vessels -> Fault Reports over the hulls' current builds (there is no install history). It includes the reporting hull's own earlier reports (R-0055 for R-0060) and uses the same 14-day window as Function 1's history and "own reports". `queries.candidate_reports(report_id, build)` is the same list for a given build, so evals can score Function 3 without confirming R-0060.
- Function 3's prompt follows Functions 1 and 2: role and inputs, one line per output field, the "Only use ... Do not add" rule, the JSON-only line. The example id is `R-0000` so it cannot anchor on a real report. User message: the confirmed report's narrative, then one line per candidate with id, hull and time.
- Filter, as for Function 2: an id outside the computed list (including the confirmed report itself) is dropped and logged as `dropped_report`; a repeated id keeps the first quote. There is no "missing" case: the model is expected to return a subset. The page flags a quote that does not appear word for word in the report, but keeps the proposal.
- Proposals are saved in support tables (`related_run`, `related_proposal`), replaced on each run. A link exists only after a person decides: `confirm_related_link` / `reject_related_link` write `same_symptom_link` (outcome, source AI or Manual, the AI's quote, reason for a rejection, decided by, time). A person may also link a report the AI did not propose, if it is in the computed list (source Manual); one decision per pair, either direction.
- Link actions are offered in the Exposure view for each undecided proposal and in the Object view on the proposed report.
- Function 2's message adds, under each exposed hull, its reports confirmed as the same symptom: id, date and the narrative cut to 120 characters at a word boundary. Unconfirmed own reports are still not sent. One sentence was added to the Function 2 prompt to say what these lines are and that such a hull is a strong Hold candidate; without it the model would see data the prompt does not describe.
- The Function 3 eval labels R-0060's 15 candidates from `seeds.txt`: each narrative takes the tag of the seed story it matches (similarity 0.8 or more; reports reuse stories with typos, case changes, "repeat:" and sign-offs). Expected = PLANTED (R-0042, R-0050, R-0055). The three DECOY stories are on USV-04 (4.1.0) and USV-08 (4.2.0), so none is in R-0060's candidate set; the eval measures planted against routine reports only. Precision and recall are pooled over the 3 iterations; "exact set" counts iterations that returned exactly the planted reports. An iteration that errors counts as proposing nothing.
- `python evals.py` now runs both suites (33 calls); `--only assess` or `--only related` runs one.
- The scripted demo now holds USV-11 (reporting hull) and USV-07 as well, per the instructions. Neither has a sortie tomorrow, so the board still ends with S-006 uncovered; S-006's reason for USV-11 changes from "implicated build" to "Held".

### A3: decision lifecycle (minimum)
- `software_build.status` is NULL until a confirmed software-cause report implicates the build, then `Implicated`, then `Cleared` by `clear_build`. A new confirmed software report on a cleared build implicates it again (the clearing fields are reset). `queries.implicated_builds()`, used by the reassignment rule, now means status `Implicated`, so a cleared build's hulls can be reassigned again.
- `decided_by` is free text with default `OPSO (demo)`, required non-empty, on hold decisions, lifts, clears and same-symptom links. One "Decided by" field per page applies to every decision made there.
- `lift_hold(hull_id, reason, decided_by)` needs the hull to be Held. It records `lifted_at`, `lifted_by`, `lift_reason` on the hull's active (Accepted, not lifted) decisions rather than adding a row, so the rule "one decision per (hull, report)" stands: a lifted hull is not held again for the same report. The hull returns to Ready, and tomorrow's sorties still assigned to it and Uncovered go back to Covered; a sortie that was reassigned meanwhile stays with its new hull.
- `clear_build(version, reason, decided_by)` needs status `Implicated`. It lifts every remaining hold on hulls of that build with the reason "Build <v> cleared: <reason>"; holds lifted earlier keep their own record. After clearing, `apply_hold` and `reject_hold` refuse decisions against reports on that build, and the Exposure view hides the hold buttons.
- Object view actions: Lift hold on a Held vessel; Clear build on an Implicated build. Hold Decisions still have no actions of their own (a hold is lifted from its vessel).
- The OPSO/CO roles are copy only (README, Exposure view and Object view captions); there is no approval step or user model. The wording follows the review's inference; no public source names the billets.
- The app checks the db schema on start (`pipeline.schema_current`) and rebuilds an `ontology.db` built by an older version, keeping eval rows. Before this, it rebuilt only when the file was missing.

### A4: mapping honesty
- The Explorer page is renamed **Object view** (page name, rail tooltip, link help text, tests, docs). Its graph section is titled "Search Around", with a caption saying it is a Search Around-style one-hop neighborhood. Widget keys (`ex_*`) and the test file's contents are unchanged apart from the name; `tests/test_explorer.py` became `tests/test_object_view.py`.
- Reverse links: `queries.object_links` now returns every link type from both sides, each with the link type's name and its schema direction, which the graph uses for its arrows. Added: Vessel -> fault reports ("has fault report") and hold decisions ("has hold decision"); Build -> reports implicating it ("implicated by report"); Fault Report -> its hold decisions and confirmed same-symptom reports (both directions; rejected links are not links). A test walks every link of every object and checks the other side lists it back. This replaces the revision 3 choice "reverse links not added".
- With more links per object, the graph ring now grows (20 px at a time) until no two edge labels overlap, instead of relying on a fixed size; the overlap test runs over every object in a demo-state db. Largest ring: build 4.3.0 (15 nodes).
- `actions.stage_ai_proposal(report_id, proposal)` is the only write of an AI assessment (same field validation as Confirm; refuses a Confirmed report). `ai.assess_fault` calls it. `ai.py` writes only support tables (ai_log, exposure_*, related_*); a test scans its source for any INSERT, UPDATE or DELETE on an object or link table.
- "AIP" is no longer used for Claude calls: the R-0032 note in `labels_draft.csv` reads "... Expected miss" (a note change, not a label change), `ai.py`'s docstring describes Claude calls that stand in for Logic functions, and `aip_prompts.md`'s title is "Prompt drafts for the Claude calls" (file name unchanged). A test checks `app.py` and `labels_draft.csv` contain no "AIP". "AIP" remains in the README and DESIGN mapping, where it names what is being stood in for.
- Object view properties use readable labels (Hull, Comms dropouts (7d), Hull as filed, Implicated build, Decided by, ...); severity shows its scale text; a hold decision's source reads "AI recommendation, accepted unedited" or "Manual"; a build with no status reads "Not implicated". The raw `proposal_json` is hidden from the panel and shown, pretty-printed, in an expander "AI proposal as returned (raw JSON)".
- README mapping table rewritten with the review's terminology: action types with parameters, submission criteria vs rules, Logic functions called from an action and staged as proposals, evaluation suite with evaluators and iterations, Drop duplicates, data expectations, Object View vs Object Explorer, action log vs the hand-made decision objects. A separate terminology table follows it.
- Data & model's diagram adds the same-symptom link type and draws every link as two-sided.
- Not done from review issue 3: a filterable queue table (Object Table) and Automate-style triggering; both are outside Batch A.

### A5: evals
- Function 1's severity line in `aip_prompts.md` is now: 1 cosmetic, no mission impact; 2 degraded, can sail with limits; 3 cannot sail until fixed, including loss of propulsion or navigation control at sea (dead in water, uncommanded loiter); 4 immediate safety risk (collision, fire, flooding, loss of the vessel). The app's severity picker uses the same scale, shortened.
- Label changes in `labels_draft.csv` (severity only; each conflicted with the new scale):
  - **R-0012** (radar blanking a starboard sector, fixed by cleaning the dome): 1 -> 2. A radar intermittently blind in a sector is a sensing loss while it lasts, not "cosmetic, no mission impact"; "degraded, can sail with limits" fits.
  - **R-0042** (USV-07 "brief nav hold during comms handoff ... maybe 40 sec, recovered on its own"): 2 -> 3. A 40-second nav hold at sea is an uncommanded loiter, which the new scale puts under 3. This is a judgment call: it recovered on its own.
  - Kept: R-0055 at 2 (one-second nav pauses are not a loiter or loss of control); R-0010 at 1 (a few seconds of GNSS jump near the pier, no action); R-0032 and R-0050 at 3; the rest at 2. Subsystem and software-cause labels are unchanged. The R-0032 note changed in A4 ("Expected miss"), not its label.
- Scoring: `evals.score` returns `severity_exact_ok` beside `severity_ok` (within 1). A run still passes with severity within 1, as decision 6 and section 3 define it, so the headline rates stay comparable with run 1; exact severity is shown beside them. `severity_exact_ok` is computed from expected and got (in `evals.severity_exact`), written to `evals_results.csv`, and not stored in `eval_result`, so the kept eval tables keep their shape.
- Per-field pass rates (runs of 30 and reports with all runs passing, of 10) for subsystem, severity exact, severity within 1, software cause and the whole run; a software-cause confusion table over runs (errors counted apart). Both are printed by `evals.py` and shown on the Evals page.
- The Evals page explains R-0055 next to R-0032. Its text states the latest run's result for R-0055 and the latest Function 3 eval's result for it, read from the db rather than written in.
- The per-report table gets a "Severity exact" column and fixed widths for its short columns. Fixed widths alone did not stop the Note column being cut off (checked in a browser), so label notes moved to their own full-width table under it.
- `python evals.py` (and the app) rebuild an `ontology.db` with an older schema before running; eval rows are kept.

### Verification after A5
- Headless walk of the revision 4 demo with live model calls reached the documented end state. With confirmed same-symptom reports in its input, Function 2 recommended Hold for USV-07 only and Monitor for USV-03, USV-05, USV-09 and USV-12; the script still holds USV-03 and USV-09 as instructed, so those holds are recorded as Manual. The README demo step says to type a reason for them, because the reason box is pre-filled with the model's Monitor reason.

## 6. Batch A.5

### 1. Function 2 grounding
- `queries.fault_pattern(report_id)` computes the confirmed fault pattern: the confirmed report plus every report a person confirmed as the same symptom (rejected links are left out). For each: hull, date, the conditions it happened in (that hull's sortie on the report's date: id, operating area, sea state, or "no sortie that day"), and the symptom in the report's words (the person-confirmed quote for a linked report, the narrative for the confirmed report itself; quoted in full). It also lists the distinct sea states and operating areas. Conditions come from the sortie data, not from words like "SS5" in narratives; for R-0060's pattern every report falls on a sortie of its hull that day (S-001 to S-004).
- The Function 2 user message now starts with that pattern, then "Hulls on the same build, with tomorrow's sortie:" and the hull lines as before.
- The Function 2 prompt was rewritten to describe both blocks and to weigh two things per hull: its own confirmed history, and whether tomorrow's mission conditions match the pattern. Either makes a Hold candidate; neither makes a Monitor candidate. The reason must say which it rests on. The earlier "strong Hold candidate" sentence is folded into this.
- Live check on R-0060 with R-0042, R-0050 and R-0055 confirmed, 3 calls: all three returned Hold for USV-03, USV-07, USV-09 and Monitor for USV-05, USV-12, with no dropped or missing hulls.

### 2. Decision UX
- One form per hull, shared by the Exposure view and the Object view (`app.hold_decision_form`). With an AI recommendation: **Accept recommendation** records the AI's call with source AI (Hold -> `apply_hold`; Monitor -> `reject_hold`, i.e. not held) and the single override that goes against it: **Override: hold** or **Override: don't hold**, source Manual. Without a recommendation (not requested, or the model skipped the hull): **Hold** / **Don't hold**, source Manual.
- The reason box is pre-filled only with an AI Hold reason. Accept uses the box text if any (the AI's reason, possibly edited), else the AI's reason, so accepting Monitor records the Monitor reason on a not-held decision, where it belongs. An override needs the person's own reason: blank, or the AI's text left unchanged, is refused with "To override the recommendation, type your own reason." and nothing is written. That check is in the UI because it compares against the AI's text; the actions still enforce a non-blank reason.
- `reject_hold` takes `source` (AI or Manual, default Manual) so an accepted Monitor is recorded as the AI's. Decisions show "Held" / "Not held" instead of "Hold rejected".
- An edited AI Hold reason still records source AI when accepted: the person accepted the recommendation and refined its wording. (Before, any edit made it Manual.)
- The scripted demo now accepts the Monitor recommendation for USV-05 (recorded Rejected, source AI) instead of typing a rejection reason; the end state is unchanged.

### 3. Labels and scale
- R-0012 stays at severity 2; R-0042 is back to 2 (its revision 4 change to 3 is undone). No other label changes.
- Function 1's severity 3 now reads "cannot sail until fixed, including loss of propulsion or navigation control lasting minutes or requiring intervention" (it replaces "at sea (dead in water, uncommanded loiter)"). Levels 1, 2 and 4 are unchanged. The app's severity picker follows.
- Function 1 eval re-run (eval run 3, 30 calls): run-level 21/30, report-level 6/10. Severity exact 22/30 (R-0042 now matches; R-0012 got 1 against its 2 in all runs; R-0010 got 2 against its 1 in all runs). The drop from 24/30 is in subsystem: R-0050 got Comms in 2 runs and R-0042 in 1, where run 2 gave Autonomy every time; the subsystem text did not change, and one run of 3 iterations cannot separate this from run-to-run variation. Software cause is unchanged (6/9 found, 3 false positives on R-0032, R-0055 missed 3/3).

### 4. Function 3 eval realism
- There is no data generator or validator script in the repo or its git history (searching outside the repo was not permitted). The decoy was added by hand: one row in `fault_reports.csv` (CRLF line endings kept) and one DECOY line in `seeds.txt`. The pipeline's own checks (every hull known, foreign keys, dedup) and the test suite serve as the validator; `python pipeline.py` now prints 61 read, 34 spellings normalized, 4 duplicates removed, 57 kept, 0 unknown hulls.
- The row: `R-0061, 2026-12-08T10:20, hull "05" (USV-05, build 4.3.0), Det Chief`: "05 link dropped in and out over and over on transit, nav held the planned track fine the whole time. post sortie found antenna mount loose at the base, retorqued". It is inside R-0060's 14-day window. Report ids were in time order; R-0061 is the one exception (the next free id; renumbering would break every story id). Nothing in the code depends on id order.
- Knock-on counts: R-0060's candidate set is 16 (was 15); USV-05 has 5 own reports in the window (was 4). Function 1's labeled reports are unaffected (none is a later USV-05 report).
- With the decoy in the set, Function 3 started writing its reasoning before the JSON, which the parser rejects (eval run 2: all 3 iterations failed with invalid JSON, kept in the eval history). A prompt that forbade the reasoning returned valid JSON but missed R-0055 in 6 of 6 calls, also after adding a rule to match on the faulty behavior rather than its trigger. The fix that worked: a `notes` field inside the JSON, written before `related`, for the model's brief check of the candidates (6 of 6 valid, R-0042, R-0050, R-0055 proposed, R-0061 left out). Function 3's output is now `{"notes", "related"}`; the notes are saved with the proposals (`related_run.notes`) and shown in an expander on the Exposure view. The behavior-not-trigger sentence stays in the prompt.
- Function 3 eval run 3 (3 calls): precision 9/9, recall 9/9, exactly the planted set in 3 of 3 iterations; R-0061 was never proposed.

### 5. Story realism
- **Pre-reviewed reports.** `review_history.csv` (new input, 53 rows) holds the assessments recorded at the time: every kept report filed more than 72 hours before R-0060 (before 2026-12-08 22:15), plus R-0055. It is generated by `tools/make_review_history.py`, which runs the pipeline's own cleaning, takes each report's assessment from the seed story it was generated from (matched by similarity, as the Function 3 eval does), and applies the instructed one-offs: R-0042 Autonomy/2/not software, R-0050 Autonomy/3/not software, R-0055 Comms/2/not software. Every row is a non-software confirmation, so no build is implicated and there are no links at start. A test checks the file equals what the generator makes.
- The per-story assessments are mine (one line each in the generator): e.g. thruster overtemp Propulsion/2, GNSS jump Positioning/1, scrape Hull/Mechanical/1, camera fog Payload/2, AIS Comms/2. Where a story has a label in `labels_draft.csv`, the stored assessment matches it (R-0032 Comms/3; R-0012 Sensors/2), except the three planted reports, which are closed wrongly on purpose.
- `confirmed_at` is the report time plus 3 hours (the next watch); R-0032 is confirmed at 2026-11-29 11:00, after its follow-up R-0034 was filed. `pipeline.build_db` validates the file before touching the db (kept report, valid subsystem and severity, no software cause, non-empty rationale, confirmed after filed) and applies it in the same transaction. Cleaning stats gain `reports_prereviewed` (53).
- Effects: the review queue starts with R-0060, R-0058, R-0057, R-0056. Function 3's candidates are not filtered by review status (a test checks the 16 include the confirmed R-0042, R-0050, R-0055), and its message does not include the stored assessments, so a past "not software" does not steer it. Linking a closed report leaves its own assessment unchanged. The candidate table on the Exposure view shows "Reviewed as" for each.
- Tests that confirmed or assessed R-0050 or R-0055 (now already Confirmed) use R-0057 or R-0058 instead.
- **Scenario clock.** `config.SCENARIO_START = 2026-12-12T19:00:00`. `queries.scenario_now()` is that time plus the real time elapsed since the db was built or Reset (stored in a new support table `scenario_clock`), so timestamps keep their order and Reset starts the evening again. All audit timestamps in the scenario db use it: `confirmed_at`, `decided_at`, `lifted_at`, `cleared_at`, link `decided_at`, `exposure_run` / `related_run` `created_at`, and `ai_log.created_at`. A long-running session will pass midnight; that is accepted.
- Eval run times (`eval_run.started_at`, `related_eval_run.started_at`) stay on the wall clock: they record when an eval was run, outside the scenario, and those tables outlive Reset. ai_log rows written during an eval use scenario time like all ai_log rows.

### Follow-up: subsystem definitions and temperature
- `aip_prompts.md`: the Subsystems section and Function 1's subsystem field now define Autonomy (navigation behavior went wrong: freeze, hold, loiter, unexpected mode change, recovers after an autonomy/software restart, regardless of the trigger), Comms (the link failed but navigation behaved normally) and Positioning (wrong position or heading data: GPS jumps, compass drift). The other five subsystems are unchanged. Only Function 1's copy is sent to the model; the Subsystems section is reference.
- Labels were not changed. Under the new Autonomy definition, R-0032's label (Comms; the narrative says "nav acting weird", a cracked antenna mount found later) reads against the prompt; it stays an expected miss.
- **Temperature stays at the default for all three functions.** It is not thinking that prevents it: the installed SDK (anthropic 2.17) no longer accepts a `temperature` argument, and sending it through `extra_body` returns 400 "temperature: Extra inputs are not permitted" for both 0 and 1 (checked live on `claude-sonnet-5-5`, request ids req_011Chmk96ydLzp6kueqVmFzQ and req_011Chmk97gngpXmjEU67qYRZ). The skill reference also lists Sonnet 5.5 as rejecting non-default sampling values. No request settings changed.
- Function 1 eval run 4 (30 calls): run-level 24/30, report-level 8/10. Subsystem 25/30, severity exact 24/30, severity within 1 30/30, software cause 24/30. Misses: R-0032 (Autonomy/2/software x3) and R-0055 (not software x3; subsystem Autonomy once, Comms twice); R-0010 severity 2 against its 1. `assess_fault` on R-0060, 5 calls: Autonomy / 3 / software every time.

### Follow-up: R-0032 label
- `labels_draft.csv`: R-0032 is now Autonomy / 3 / not software (was Comms), with the note "Subsystem is where it showed up (navigation acting weird); cause is hardware (cracked antenna mount found in the follow-up report, outside the model's view). Expected software-cause miss." CRLF line endings kept.
- The Evals page and README explanations say the same: subsystem and severity are gettable, software cause is not. `tools/make_review_history.py` records R-0032's stored assessment as Autonomy / 3 too, so the stored assessment still matches its label; `review_history.csv` was regenerated (one row changed). The follow-up R-0034 stays Comms / 3.
- The evals code has no re-scoring path (each `eval_result` row stores the labels it was scored against), so Function 1 was re-run (eval run 5, 30 calls) rather than re-scoring run 4.
- Run 5: run-level 23/30, report-level 7/10. Subsystem 26/30, severity exact 21/30, severity within 1 29/30, software cause 23/30. R-0032 now fails only on software cause (Autonomy / 2 / software x3). R-0002 run 3 is an error: both attempts broke the JSON contract (extra text after the object, then an extra `rationale_note` key), so it counts as a failed run on every field.

## 7. Parsing robustness and public hosting

### 0. Parsing robustness
- `ai.parse_json_reply(text)` parses the first JSON value (after whitespace and an optional opening code fence) with `json.JSONDecoder.raw_decode` and returns it with any trailing text; a closing fence alone is not trailing text. Text before the JSON is still invalid. `parse_reply` keeps its old signature (value only).
- `ai.drop_extra_keys(obj, function)` removes keys outside each function's schema, at the top level and in list items (`hulls[i]`, `related[i]`), and returns the dropped paths. Validation then runs as before on the cleaned object, so a missing required key or a bad value still fails and triggers the identical resend.
- Both are logged to `ai_log` on the attempt they happen, before its `ok` row: `trailing_text` (character count and the first 300 characters) and `extra_keys` ("dropped rationale_note", "dropped confidence, hulls[0].risk_score"). The `ai_log.outcome` CHECK gains both values; an older db is rebuilt on start by the schema check.
- Eval run 5's R-0002 error (JSON followed by text, then an extra `rationale_note` key) would now pass parsing. Evals were not re-run, as instructed.

### 1. Per-session data
- `SESSION_DB` (Streamlit secrets, then environment; off by default, so local use is unchanged) turns on per-session data. Item 2 turns it on with the public demo.
- `sessions.py` builds a pristine start-state db once per server process (`st.cache_resource`, rebuilt if its temp file disappears) and gives each browser session its own copy, made with SQLite's backup API, in `$USV_SESSION_DIR` or the system temp folder. Copies older than 12 hours are deleted when a new session starts.
- The copy's path lives in the session's state. `config.connect()` asks a resolver the app registers (`config.set_db_resolver`) for the current session's path; outside a Streamlit script run, or in local mode, it falls back to `DB_PATH`. The resolver reads `st.session_state`, which is per session, so one process serves many sessions without sharing a global path, including in widget callbacks that run before the page script.
- Reset in per-session mode recopies the pristine db over the same file and resets the copy's `scenario_clock`, so the scenario evening starts again; other sessions are not touched. Locally, Reset rebuilds `ontology.db` as before. Copies also get a fresh scenario clock when made (the pristine db's clock started when the server did).
- Eval history: a fresh clone has no `ontology.db`, so the history is committed as `eval_history.json` (all eval runs and results; `python evals.py --export-history` rewrites it from the local db, no model calls). The pristine db loads it, so every session copy shows the same history. Nothing in the app writes eval tables, which keeps the history read-only.
- Tests run in local mode by default (an autouse fixture sets `SESSION_DB=false`, `DEMO_MODE=false` and a temp session folder), so they no longer depend on whether `.env` exists.

### 2. Demo mode
- `DEMO_MODE` (secrets, then environment) wins when set. Otherwise demo mode is on when no API key is found, or when `ACCESS_PASSWORD` is configured: a hosted app that has a key must not spend it for anonymous visitors. Locally (key in `.env`, no password) it is off and nothing changes. `SESSION_DB` now defaults to follow demo mode, so the public demo always has per-session data.
- Recordings: `demo_recordings.json`, made by `tools/record_demo.py` from 7 real calls on a scratch db: Function 1 for every report in the start-state queue (R-0060, R-0058, R-0057, R-0056); Function 2 on R-0060 before any link and after the links Function 3 proposed are confirmed; Function 3 on R-0060. Recorded with the current prompts on 2026-12-07; Function 3 proposed R-0042, R-0050, R-0055 and Function 2 (with links) gave Hold for USV-03, USV-07, USV-09 and Monitor for USV-05, USV-12.
- A recording is keyed by a SHA-256 of exactly what is sent (model, system prompt, messages), so it replays only for a byte-identical request. `replay.ReplayClient` returns the recorded text through the same parse, validate, filter and log path as a live reply; ai_log rows and the exposure/related run rows record the model as "claude-sonnet-5-5 (recorded)". The Object view walk needs no extra recordings: confirming R-0060 there gives the same Function 2 and 3 inputs (they do not include the confirmed fields).
- Anything without a recording (for example Find related after confirming R-0058 as software, or Explain exposure after confirming only some links) raises `ai.NoRecording`; the page shows "Live AI is off in the public demo: there is no recorded response for this request." as information, and nothing is written.
- Labels: the review queue caption reads "Proposed by AI, not confirmed · Recorded AI response"; the Exposure view marks recorded AI matches and recommendations "Recorded AI response". A banner at the top of each page explains the demo.
- Live AI in the demo: a lock icon in the rail (shown only when both a key and `ACCESS_PASSWORD` exist) opens a popover with a password field. The entered password is compared with `hmac.compare_digest`; on success, this session's AI buttons call Claude live. The unlock survives Reset; it is per session.
- If a prompt changes, the recordings stop matching and every AI button in the demo shows the "Live AI is off" message; `tests/test_demo_mode.py` replays the whole scripted path, so it fails first. Re-record with `python tools/record_demo.py`.

### 3. Key handling
- `config.api_key()` reads `ANTHROPIC_API_KEY` from Streamlit secrets, then the environment, then `.env`. Secrets are read through `config._secret`, which returns None when no secrets are configured (no `secrets.toml`, or not under Streamlit), so CLI use (`evals.py`, the tools) works as before. The key is passed only to the Anthropic client; the app only checks that one exists. It is never shown, logged or stored, and our code never writes it to `os.environ`. Streamlit itself does: when it loads a secrets file (the app's Secrets on Streamlit Community Cloud, or a local `.streamlit/secrets.toml`), it copies top-level string and number values into `os.environ`, so on Community Cloud the key is in the process environment. A test renders every page with a dummy key and checks it appears nowhere; another checks the lookup order and that `config.api_key()` writes nothing to the environment.
- `.streamlit/secrets.toml` is git-ignored (item 4), like `.env`.

### 4. Deployment files
- `requirements.txt` pins the four direct dependencies to the versions every test and live run used (streamlit 1.68.0, streamlit-agraph 0.0.45, anthropic 2.17.0, pytest 9.2.0). Their own dependencies are left to the resolver. pytest stays in the one file because Community Cloud reads only one dependency file and the README's setup uses it.
- No Python version file: per the Community Cloud docs (checked 2026-12-07), the version is chosen only in the deploy form's Advanced settings (default 3.12); the docs do not mention `runtime.txt` or `.python-version`, and adding one would change nothing there and mislead local tools (this machine runs 3.14). DEPLOY.md says to choose 3.12. Only Python 3.14 is installed here, so 3.12 was checked rather than run: all code parses with the 3.12 grammar, and the pinned packages and their key dependencies declare Python >= 3.12 or lower (numpy and networkx need >= 3.12).
- `.streamlit/config.toml` was already committed at the repo root, where Community Cloud reads it.
- `DEPLOY.md` gives the Community Cloud steps (Create app; repository, branch `main`, main file `app.py`; Advanced settings for Python and Secrets), the two secret setups, the optional settings, and how to refresh recordings and eval history.

### 5. Public-repo pass
- Git history (all 33 commits, every diff) was searched for API keys and `.env` content: the real key from `.env` occurs 0 times; `.env` and `.streamlit/secrets.toml` were never tracked; the only `sk-ant-` strings are placeholders (`sk-ant-...` in README, PLAN and DEPLOY) and the test's dummy key in `tests/test_keys.py`. No commit message carries an attribution line.
- `review/` and `.env` are not tracked and are git-ignored (as is `.streamlit/secrets.toml`).
- Content findings were reported to the user rather than edited (see the batch report): references to design review notes that are not in the repo (since reworded), the scratch-environment notes in DECISIONS.md, and commit metadata (author name and personal email on every commit).
- The README now opens with what the app is, that the data is notional, why it is built on open tools to mirror a Foundry / AIP workflow (AIP Developer Tier signups are paused), and placeholders for the live demo and video links. Its "without a key" sentence now describes the public demo.

## 8. Render web service

- `render.yaml` is a Blueprint with one Python web service on the `starter` plan, branch `main`, `autoDeployTrigger: commit` (Render's current field; `autoDeploy: true` is the older form), the build and start commands as given, `PYTHON_VERSION=3.13.18` and `DEMO_MODE=true`, no API key. It validates against Render's published Blueprint schema (render.com/schema/render.yaml.json, checked 2026-12-07).
- Python 3.13.18: Render requires a fully qualified version in `PYTHON_VERSION`; 3.13.18 is the newest 3.13 release on python.org (checked 2026-12-07). streamlit 1.68.0 needs >= 3.11, the other pins less. 3.13 is not installed here, so it was checked rather than run: `pip download -r requirements.txt` for CPython 3.13 / manylinux x86_64, binary wheels only, resolved every package (54 files, including numpy, pandas, pyarrow, pillow, jiter and pydantic-core cp313 wheels).
- Added `healthCheckPath: /_stcore/health` (Streamlit's health endpoint), so Render only routes to an instance once Streamlit answers.
- The custom domain is added in the Render Dashboard, not under `domains:` in `render.yaml`, so DEPLOY.md follows one path (add in Render, CNAME `usv` in Porkbun, Verify).
- `.streamlit/config.toml`: `client.toolbarMode` was already `"minimal"`, which hides more than `"viewer"`; kept. Added `browser.gatherUsageStats = false`. Theme unchanged.
- Env-vars-only check: the only Community Cloud-specific code is `config._secret`, which returns None when no secrets file exists (Streamlit raises; it is caught and nothing is shown), so every setting falls through to the environment. No code uses Community Cloud paths. New `tests/test_deploy.py` checks the Blueprint, the config file and the env-only lookup. The exact start command was run from a clean copy of the tracked files (no `.env`, no db, no key in the environment) with `PORT=8765 DEMO_MODE=true`: `/_stcore/health` answered `ok`, the page loaded with the public-demo banner and no main menu or deploy button, and **Assess with AI** on R-0060 showed "Recorded AI response".
- DEPLOY.md is now "Deploying the public demo", with a Community Cloud section (unchanged steps) and a Render section. The README's live demo link is https://usv.danielhansoljones.com.

## 9. Hosted demo: performance and layout

Measured first (the exact Render start command, `DEMO_MODE=true`, clean copy of the repo, headless Chromium, this machine; medians of 5 cycles): server up 0.35 s; first session after start 1.87 s; each further new session 1.32 s; page switch 0.18 s; Assess (recorded) 0.33 s; Evals 0.21 s; Object view with its graph 0.31 s; server memory 233 MB. Server-side script work is about 10 ms per rerun (AppTest with cProfile; SQL under 1 ms). Building the pristine db takes 4 ms and was already cached per process (`st.cache_resource`); a session copy takes 0.6 ms; recordings were already cached. The largest cost was importing the app's modules (0.58 s), almost all of it the Anthropic SDK (about 60 MB of memory too), which the recorded demo never uses; then streamlit-agraph (0.11 s), which only the Object view uses.

- The Anthropic SDK is imported in `ai.get_client()`, on the first live call. `_call_validated` catches the SDK's `APIError` through `_api_errors()`, which returns it when the SDK has been imported (always, once a live client exists) and an empty tuple (matches nothing) otherwise. streamlit-agraph is imported in `app.graph_component()` when the Object view draws its graph. `tests/test_performance.py` checks neither is imported by the app's modules.
- Not done: caching read-only queries per session. All queries in a rerun take under 1 ms together, so a cache would save nothing measurable and could show stale state after an action.
- Static files are read once: recordings (`st.cache_resource`, already) and eval history (loaded into the pristine db, already); now also the prompts (`ai.load_prompt`) and the label notes on the Evals page (`queries.label_notes`), each cached by path and modification time, so an edited file is read again. Both were read on every use before (well under 1 ms each).
- Wide layout and larger type: `layout="wide"` was already set. The content area is capped at 1760 px (was 1560) with 2.25rem side padding, so it spans 1760 px at 1920 wide and the whole width less padding at 1280. Theme `baseFontSize` 13 → 16: body text is 16 px, and Streamlit draws widget labels, buttons, captions, text areas and table text at 0.875rem, so those go from 11.4 to 14 px (a 15 px base would leave them at 13). Headings 1.45 / 1.18 / 1.04rem; property panels .93rem, pills .82rem, link buttons .93rem (their inner paragraph inherits it). Phones (640 px or less) get less padding. The icon rail already worked on a phone (Streamlit's » button opens it, a tap outside closes it) and is unchanged.
- Link rows (`link_row`) are one wrapping horizontal row (`st.container(horizontal=True)`) instead of an 8-column grid, whose fixed columns spread two links across half the screen at wide widths. Relation names ("has fault report") get a fixed 10.5rem so stacked rows line up; "Open:" and "Visited:" do not. Streamlit gives markdown blocks a -16 px bottom margin, which in a row pulled the prefix out of line with its links; it is reset for prefixes.
- Tables: rows are 35 px (was 28) for the 14 px table text. Streamlit wraps cell text only when the row height is above 4rem (64 px), so tables with a narrative or label-note column use 66 px rows (three lines) and give that column the most room: narratives read in full instead of ending in an ellipsis. The per-report eval table wraps at 88 px so an error message fits, with fixed widths that fit 1280 px. The exposed-hulls table has twelve columns, and at 1280 px Sea state and Priority sat behind a horizontal scroll, so three headers are shorter ("Dropouts 7d", "Reports 14d", "Same symptom") with the full meaning on hover; the data and column keys are unchanged. In the build-reports table the AI's quoted words get 250 px so they no longer overflow. The AI log's detail column (raw replies, up to 2000 characters) stays one line.
- Search Around graph: canvas 640 px tall (was 420); nodes 30 / 19 / 13 px (was 24 / 15 / 10); node labels 19 / 16 px (was 15 / 13); edge labels 15 px (was 12). `graph_layout` sizes its label collision boxes from the edge-label font (`LABEL_FONT_PX`), so labels still never overlap.
- Screenshots of every page at 1920x1080, 1280x720 and 390x844 (headless Chromium, demo mode, after Assess, Confirm, Find related and Explain): no page scrolls sideways, no text box overflows, tables show every column at 1280 and 1920 (phones scroll wide tables inside the table), narratives wrap.

## 10. Batch C: UI polish and visual restyle

Work is on the `restyle` branch; `main` is tagged `pre-restyle`. Audit method (scratch scripts, not in the repo): every page at 1920x1080, 1280x720 and 390x844, in the start state and in the demo's end state (built with the recorded AI responses), with a DOM check for overlapping sibling elements (controls, tables, rules, section labels and the tight boxes of rendered text; content of collapsed expanders excluded), clipped text, buttons of different heights in one row and sideways page overflow, plus a look at every screenshot.

### Step 1: bug audit on the current design
- Section labels (Actions, Properties, Links, Search Around, Per field, Per report, Software cause): what followed each label sat 3 px over its rule, the reported Actions bug on the Review queue among them. Cause: Streamlit gives markdown blocks a -1rem bottom margin, which pulled the next element up. Section labels now reset it and keep 6 px below the rule. Found on 7 page states at every size.
- Heading rows with an action (Exposure view: "Reports from build ..." with Find related reports, "Exposed hulls" with Explain exposure): the button floated mid-column, off the heading's line. `heading_row` centres the button on the heading and puts it at the right edge; the "Recorded AI response" caption moved below the row.
- Touch screens: a table's toolbar (search, download, full screen) is always visible there and sits above the table's top edge, covering the line before it (Review queue on a phone). Tables get 2.4rem of room above them on devices without hover.
- Not fixable without changing table data: in rows tall enough to wrap, Streamlit draws pill cells (the Link column) at the top of the row while text is centred. The cells hold lists that the tests and the link logic read, so they stay pills.

### Step 2: visual restyle
- Aesthetic only, after the look of modern developer dashboards; no product's name, logo, wordmark or assets, and no Palantir or Foundry look-alikes. No behaviour changed: the same widgets, keys, values and actions; every test passes unchanged.
- Fonts: Inter (UI) and JetBrains Mono (ids, hull numbers, build versions, timestamps, section and group labels, the model name), both under the SIL Open Font License, self-hosted from `static/fonts` (latin subsets, about 90 KB together, licences beside them) through Streamlit's `theme.fontFaces` and `server.enableStaticServing`. Self-hosting keeps visitors' browsers from calling a font CDN. Glyphs outside the latin subset (✓, ●, ◆, ▲) fall back to system fonts.
- Theme: near-black page `#0A0A0C`, panels `#111114`, inputs `#16161A`, 1px borders `#232329`, 6–8 px radii, no shadows or gradients. One accent, soft purple `#A895F9`, for links, focus, the checked box and the active nav item (filled `#241C3E`). Status colours: green `#4FBF8B`, amber `#E3A64B`, red `#E8706B`, gray `#8D8D99`; Confirmed moved from blue to green, so blue is gone.
- Header: the app name is a small monospace kicker over the page title (`st.title` and `st.header` unchanged), ending in a hairline.
- Sidebar: a labelled nav (icon + name) with WORK (Review queue, Exposure view, Sortie board) and DATA (Object view, Data & model, Evals) group labels in small spaced monospace capitals, the active page filled in muted purple, Reset demo and the model at the bottom. The nav buttons keep an empty label and the page name as tooltip (as the tests require), so the names are drawn by CSS (`nav_label_css`). From 768 to 1439 px wide it collapses to a 64 px icon rail with the names as tooltips: at 1280 the labelled sidebar would take the room the twelve-column tables need. Phones keep Streamlit's overlay sidebar.
- Settings-style sections (title and one-line description left, content right, hairline and generous padding between) on Data & model. Elsewhere the content is too wide for a left column, so sections keep their headings.
- Panels: bordered containers get a key (`panel(...)`, class `st-key-panel-*`) so the stylesheet can give them the panel colour; metrics, expanders and alerts (neutral panel with a 3 px status-coloured left edge) match.
- Buttons: primary is a solid light fill with dark text, secondary is outlined, both 2.3rem high; object links are accent-coloured monospace.
- Status pills (HTML and Streamlit badges): small, rounded, tinted, with a check for green states and a dot for the rest. Pills inside tables are Streamlit's and take the theme's status colours (no icon).
- Tables: no zebra stripes (Streamlit draws none), thin dividers, header labels in capitals (`upper_headers`, through `column_config` labels so the data keys stay) on a dark header in muted text. Limits of Streamlit's canvas tables: header and cell text share one font and size, cells cannot be set in monospace, and vertical cell borders cannot be removed. Row heights stay 35 and 66 px (a test fixes them).
- Search Around graph: on a page-coloured panel; node colour is the object's status (status palette), node shape its type (dot vessel, diamond build, square report, triangle sortie, hexagon hold decision); the selected node has an accent ring; thin gray edges with small arrows; monospace node labels. The legend explains shape and colour. The graphviz fallback uses the same rules.
- Ontology diagram on Data & model: neutral nodes and thin edges in the new palette.

### Step 3: audit of the restyled UI
The audit gained three checks for this round: values that overflow their input (a picker shows its choice in an input), tables wider than their column (a sideways scroll inside a table hides columns or cuts text; phones excluded, where it is expected), and hover tooltips kept out of the screenshots. The end-state run now loads the eval history, as the hosted demo does. Fixes:
- Severity picker at 1280: option 3's label ran past the picker (Inter is wider than the old font). The picker shows "3 cannot sail until fixed" and the rest of the definition sits under it as a caption; property panels keep the full label.
- Review queue at 1280: the earlier-reports table was 50 px wider than its column. The detail panel's columns are 1.2 : 1 (the table side is wider), with fixed Report and Time widths beside the 400 px narrative.
- Exposure view at 1280: Exposed hulls (139 px over, the capital headers are wider) and Reports from build (44 px over) get fixed column widths sized to each capitalised header (1172 and 1114 px in all), which stretch on wider screens; "AI recommendation" shows as "AI rec." with the full name on hover. Laptop widths (768–1439 px) use 1.25rem side padding. A table's scroll width does not always show a cut-off last column, so these were checked in the screenshots as well.
- Data & model: Streamlit shares a stretched table's spare width evenly, not by content, so the Cleaning stats detail ("Confirmed before the scenario starts (review_history.csv)") was cut off; its columns now have widths (detail 420 px).
- Data & model: the AI log (eight columns) overflowed a settings-style right column at every width. It now spans the full width under its title and description, with fixed column widths. Its detail column (raw replies, up to 2000 characters) stays one line, as before.
- Phones: the report picker's "id · time · hull · status" overflowed by 23 px; pickers use 0.8rem text on phones and the side padding is 0.75rem. The page title sat under Streamlit's top bar (the » button); the page starts 3.25rem down.
- Icon rail: a stray rule above the first group; the first group label draws none.

## 11. Batch B (on main, after the restyle merge)

### 0. Housekeeping
- Links: the README's live demo link was already https://usv.danielhansoljones.com; no doc linked a streamlit.app address. DEPLOY.md's Render check step no longer names an onrender.com URL (it says to open the service URL Render shows, then the custom domain); onrender.com stays only in the custom-domain steps, where it is the CNAME target.
- Model name at the bottom of the sidebar: headless Chromium at 1920x1080 drew it whole, but a 1920x1080 screen at 150 % scaling is a 1280x720 viewport, where the sidebar is the 64 px icon rail and the name broke mid-word ("sonnet-" / "5-5"). The rail now shows family and version on two lines ("sonnet" / "5.5"), the full sidebar shows "claude-sonnet-5-5" on one line (no breaking), the block sits 18 px from the bottom with more line height, and the full name stays in the tooltip.

### 1. Inbox
- The Review queue's dropdown is now an inbox: an "Inbox" section label, a hull filter (All hulls or one hull), a status filter (segmented control, several at once) whose labels carry the counts for the chosen hull ("Unreviewed 4", "Proposed 0", "Confirmed 53"), and a table of reports newest first: Report, Time, Hull, Status pill, and a 27-character narrative preview. The open work (Unreviewed and Proposed) is chosen by default; choosing nothing shows every status. The table shows 12 rows before it scrolls.
- The selected report's detail and assessment panel is on the right, the same content as before stacked in one column (filed report, what the model is given, then Assessment and Actions). A Confirmed report can be selected through the filter; its assessment shows read-only, with no Assess or Confirm.
- Selection lives in `st.session_state["inbox_selected"]`. A click on a row's checkbox or on any of its cells selects it (the table's event keeps its default row when a cell is clicked, so the new choice is the row that differs). The table's key includes the selected report, so a selection made in code (after Assess, after Confirm, or when a filter hides the selected report) mounts a table with that row highlighted. Default: the newest open report in the list, else the newest; that is R-0060 once it has arrived (item 2), and R-0058 before.
- After Confirm the selection falls to the newest open report and the "Open Exposure view for ..." button appears, as before.
- Widths at 1280 px: the panes are 1.15 : 1 (inbox 612 px, report 532 px); the inbox columns are fixed (606 px with the checkbox column) and the earlier-reports table's narrative is 320 px (526 px in all). `tests/test_layout.py` now expects that 320 px narrative instead of Streamlit's 400 px "large", which no longer fits the narrower report pane.
- Tests: `tests/test_review_flow.py` is rewritten for the inbox (default selection, selection and Reset, re-keyed filters, status and hull filters with counts, read-only Confirmed, Assess, Confirm and the Exposure button). `test_app.py` counts one more table; `test_demo_mode.py` selects R-0058 through `inbox_selected`.

### 2. Receive new report (simulated automated trigger)
- Start state: R-0060 is not received. `config.INCOMING_REPORTS = ("R-0060",)`; the pipeline cleans it with the rest and stores it in a new support table, `incoming_report`, instead of `fault_report`. Cleaning stats gain `reports_incoming` (1, "R-0060 (arrives with Receive new report)"); `reports_kept` stays 57 because R-0060 passed cleaning. Reset puts it back in `incoming_report`.
- `actions.receive_report` moves the oldest incoming report into `fault_report` as Unreviewed, stamped with the scenario time in a new `received_at` column (NULL for reports already in the desk; the Object view shows "Received" only when it is set). `reported_at` stays when the crew filed it (2026-12-11 22:15), so Function 1's inputs (narrative, dropouts, the hull's prior reports) and the 14-day windows are unchanged and the recorded responses still match.
- `ai.receive_new_report` is the trigger: receive, then run Function 1 at once, staging the result as Proposed through `stage_ai_proposal` (via `assess_fault`). A failed call leaves the report Unreviewed with a warning to assess it by hand. In the demo the call replays the recording.
- The control: a panel at the top of the inbox with the primary button **Receive new report (simulated trigger)** and a caption saying it simulates an automated trigger on new reports. It shows while a report is waiting, in every mode: locally R-0060 also arrives only this way. After receiving, R-0060 is selected and a success line states the time and the proposal. **Assess with AI** stays for every other report.
- Evals look at the whole dataset: the Function 3 eval, scored on R-0060's candidates, runs on an in-memory copy with incoming reports received (`evals.with_incoming`), so running evals never changes the review queue.
- Tests: the shared `db_path` fixture receives R-0060 (the previous start state, so existing tests hold); a new `fresh_db_path` fixture is the start state as built. `tests/test_receive.py` covers the start state, the action, the trigger with a fake and a failing client, the replay, the button and the eval copy. Pipeline, session and review-flow tests follow the new start state (56 reports plus 1 incoming; a session receives R-0060 before confirming it; after Reset R-0058 is selected and the button is back).
- `tools/record_demo.py` records Function 1 on R-0060 through the trigger, then the other queue reports.

### 3. Data realism: comms dropouts
- `vessels.csv` comms_dropouts_7d no longer separates builds: 4.3.0 hulls 10 (USV-03), 3 (USV-05), 7 (USV-07), 12 (USV-09), 6 (USV-11), 2 (USV-12); other hulls 0 (USV-01), 5 (USV-02), 4 (USV-04, the hull with the cracked antenna mount), 1 (USV-06), 2 (USV-08), 6 (USV-10). The highest non-4.3.0 count (6) is above the lowest 4.3.0 counts (2, 3). USV-11 keeps 6, so R-0060's inputs and story are unchanged; USV-05 and USV-12 (the Monitor hulls) are now low.
- Only Function 1 sees the figure (the reporting hull's count). Function 2 does not, so the exposure recommendations cannot move with it; checked anyway, live, three times on R-0060 after the three links are confirmed: USV-03, USV-07, USV-09 Hold and USV-05, USV-12 Monitor every time.
- Function 1's inputs changed for R-0058 (USV-04) and R-0057 (USV-12), so the demo recordings were regenerated (`tools/record_demo.py`, 7 live calls). The new ones keep the story: R-0060 Autonomy / 3 / software on arrival; Function 3 proposes R-0042, R-0050, R-0055; Function 2 Holds 03, 07, 09 and Monitors 05, 12 after the links (before them, USV-07 is Monitor, as before).
- Function 1's eval inputs changed too (R-0032 is on USV-04), so its evals were re-run (run 6, 30 calls): 24/30 runs, 8/10 reports; subsystem 27/30, severity exact 21/30, within 1 30/30, software cause 24/30. The misses are R-0032 (hardware cause outside the model's view) and R-0055 (Comms, not software), 3 of 3 each, as documented. Function 3's inputs do not include the figure; its latest run stands (precision 9/9, recall 9/9, exact set 3/3). `eval_history.json` re-exported.
- No test pinned a changed value (the one check, USV-11's 6, still holds).

### 4. Wording: sortie -> mission
- Every user-facing "sortie" is now "mission": the nav and page title (**Mission board**), the object type (Object view picker, headers such as "Mission · S-005", link labels "assigned to mission", graph legend "▲ Mission"), table headers ("Mission"; "Tomorrow's missions"), captions, warnings, success lines ("Missions uncovered: S-005."), the Exposure view ("no mission tomorrow"), property labels and the ontology diagram.
- The Function 2 prompt and the data lines Function 2 receives say "mission" too ("Hulls on the same build, with tomorrow's mission:", "mission S-005, operating area ..."), so the model's reasons, which the app shows, use the same word. Rechecked live three times: Hold 03, 07, 09 and Monitor 05, 12 every time. Demo recordings regenerated (7 calls); after the links they give the same recommendations. Function 1 and 3 prompts never mentioned sorties, so their evals stand.
- Internal names stay: the `sortie` table and its columns (`sortie_id`, `sortie_date`), `sorties.csv`, `reassign_sortie` and other function names, result keys (`sorties_uncovered`), widget keys, and the "Object tables" list on Data & model, which shows table names as stored. Mission ids keep their `S-` prefix (S-005).
- The object type itself is renamed in code (`queries.OBJECT_TYPES["Mission"]`, node ids `Mission|S-005`), not mapped at display time, so the Object view, links, graph and actions cannot disagree.
- Docs: README and DESIGN use "mission" (code spans and file names kept). DECISIONS and PLAN keep "sortie" in their earlier entries as the record of what was built then.
- Tests updated for the new wording (object type, link labels, node ids, page name, model input lines).

## 12. Batch D

### 1a. Demo banner and tags only with DEMO_MODE=true
- Finding: they were not gated on DEMO_MODE alone. Demo mode, and with it the banner, came on implicitly when no API key was configured or when an access password was set, even with DEMO_MODE unset. The "Recorded AI response" tags followed the stored model label, so a db holding replayed answers showed them in any mode.
- Now `demo_mode()` is `DEMO_MODE=true` and nothing else; the banner shows only in demo mode (and not after live AI is unlocked), and tags show only in demo mode for replayed answers (`is_recorded`). Replay and per-session data follow demo mode as before. Without DEMO_MODE and without a key the app is local mode with the AI buttons disabled and the "key is missing" warning.
- Render sets `DEMO_MODE=true` in `render.yaml`, so the live site is unchanged. A Community Cloud recorded-only demo now needs the secret `DEMO_MODE = true` (DEPLOY.md updated, also for the password setup); the README says the same.
- Tests: the demo fixture sets DEMO_MODE=true; new tests check that neither a missing key nor an access password turns the demo on, and that a replayed answer is tagged only in demo mode.

### 1b. HIDE_DEMO_BANNER
- `HIDE_DEMO_BANNER=true` (secret or environment, default false) hides the public-demo banner only; the "Recorded AI response" tags, replay and everything else in demo mode stay. It is never set in `render.yaml` (a test checks). Documented in DEPLOY.md's optional settings and RECORDING.md.

### 1c. RECORDING.md
- Two ways to run on port 8503, bound to 0.0.0.0, from a fresh start state: (i) live, `DEMO_MODE=false SESSION_DB=false`, after `pipeline.build_db()` (start state, eval history kept), with `env -u ANTHROPIC_API_KEY` so the key comes from `.env` through `config.api_key()` and a key exported in the shell is not used; (ii) demo mode with `DEMO_MODE=true HIDE_DEMO_BANNER=true`, where each browser session copies the start state built at server start, so no db preparation is needed and no model calls are made.
- Both commands were run as written: live mode loaded the key (AI buttons enabled, no warning, no banner); demo mode showed no banner and tagged the replayed answer after Receive new report.
- The file names no machine or tailnet: the URL is `http://<this-machine>:8503`.

### 2a. Model per eval run
- `python evals.py --model claude-opus-5-5` (and `run_evals(model=...)`, `run_related_evals(model=...)`) evaluates another model; the default is `config.MODEL` (claude-sonnet-5-5), which the app keeps using. Same labels, prompts, request settings and run counts; only the model differs.
- How: a client may name its model (`ai.request_model(client)`; the app's clients do not, so they use `config.MODEL`). Evals wrap their client in `evals.MeteredClient`, which sets the model and records every API request's latency and input/output tokens. The run tables and the ai_log rows of an eval record the model it actually used.
- Each request is stored in a new eval table, `eval_call` (suite, run, report, run number, call number, latency, tokens), so a resend counts as a second call and medians are per call. `eval_call` is exported with the rest of the history (`eval_history.json`). Runs before this change have no call rows.
- Tests: a run on another model sends every request to it and records it; a resend is a second metered call; the app's model is unchanged.

### 2b. claude-opus-5-5 against claude-sonnet-5-5
- Same configuration as the latest Sonnet run: Function 1 on the 10 labeled reports, 3 runs each (30), and Function 3 on R-0060's 16 candidates, 3 iterations; same labels, prompts, `max_tokens` and request shape. The earlier Sonnet runs predate call metering, so Sonnet was run again just before Opus, back to back, for latency and tokens measured the same way. Both are in `eval_history.json` (eval runs 7 and 8, Function 3 runs 4 and 5), each with its model name and per-call rows.
- Function 1: Sonnet 24/30 runs, 8/10 reports (subsystem 27/30, severity exact 22/30, within 1 30/30, software cause 24/30); Opus 25/30 runs, 8/10 reports (subsystem 30/30, severity exact 28/30, within 1 30/30, software cause 25/30). Both miss R-0032 in all 3 runs (software cause; the hardware cause is outside the model's view). Sonnet misses R-0055 in all 3 (Comms, not software); Opus gets its subsystem right every time and misses its software cause in 2 of 3.
- Function 3: Sonnet precision 8/8, recall 8/9, exact set 2/3; Opus 9/9, 9/9, 3/3. Neither proposed the decoy R-0061.
- Calls and cost drivers: Function 1 median latency per call 2.5 s (Sonnet) vs 3.9 s (Opus), 738 input tokens per call for both, output 280 vs 427; Function 3 3.6 s vs 3.7 s, 1,433 input, output 434 vs 387. The Opus run made 33 API calls (30 + 3, no resends); the Sonnet run 33 as well.
- The demo default stays claude-sonnet-5-5 and the demo recordings were not regenerated. The Evals page's detail sections show the app's model; the comparison is in 2c.

### 2c. Model comparison on the Evals page
- A "Model comparison" section opens the Evals page whenever a second model has a metered run: the app's model (claude-sonnet-5-5) first, then each other model, from each model's latest metered run per function (`queries.latest_metered_run`).
- Per function (one table): Function 1 runs passed, reports passed, subsystem, severity exact, severity within 1, software cause; Function 3 precision, recall, exact set; for both, API calls, median latency per call and mean input and output tokens per call (from `eval_call`; a resend is a call).
- Per report (second table): Function 1 reports where a model's answer differs from the label in any field, grouped by answer with run counts and whether the run still passes (severity within 1); Function 3 candidates a model missed or wrongly proposed. Reports every model got right in every run are left out and say so.
- The detail sections below the comparison (Function 1 and Function 3) stay on the app's model; `latest_eval_run` and `latest_related_eval_run` take the model, so another model's newer run never replaces them.
- Layout follows DESIGN.md: section labels, capitalised muted table headers, fixed widths that fit 1280 px, wrapped rows for the disagreement text. Tests: `tests/test_model_comparison.py` builds two metered runs with fake clients and checks both tables and that the details stay on the app's model.
- Visual audit of every page (the Evals page included) at 1920x1080 and 1280x720: clean; the comparison tables fit 1280 px without a sideways scroll.

## 13. Batch E: claude-opus-5-5 as the default model

### 1. Default model
- `config.MODEL = "claude-opus-5-5"`. Everything that names the app's model reads it: the request, the ai_log and run rows, the sidebar label (the icon rail now shows "opus" / "5.5"), the Evals page. README says Opus and that `python evals.py --model claude-sonnet-5-5` evaluates another model; DESIGN.md and RECORDING.md name no model, so they needed no change. Earlier DECISIONS and PLAN entries keep the model they were written about.
- Replay recordings are keyed by the exact request, model included, so the Sonnet recordings stop replaying once the model changes. To keep the public demo from running on a build with no matching recordings, the live checks (2) and the new recordings (3) were made before this commit was pushed, and the two commits were pushed back to back. This commit on its own fails the 6 tests that replay recordings; the next one passes all 241.

### 2. Live checks on R-0060 before regenerating
- Function 1 on R-0060 three times with claude-opus-5-5 (Receive new report on a fresh scratch db each time): Autonomy / 3 / software cause in 3 of 3.
- Function 2 three times with R-0060 confirmed (Autonomy / 3 / software) and R-0042, R-0050, R-0055 confirmed as the same symptom: Hold for USV-03, USV-07, USV-09 and Monitor for USV-05, USV-12 in 3 of 3; no hull dropped or missing.
- 6 API calls, no resends. Both checks passed, so the recordings were regenerated.
- Separately, 2 calls (one per model) asked Function 1 for R-0032 to see each model's reasoning, since eval runs store fields, not rationales. Both said Autonomy / 3 / software, citing "nav acting weird in chop" settling after "rebooted pkg". Opus added that the link drops, the 4 comms dropouts and R-0030's GNSS jump "could point to a physical comms or positioning cause and should be checked before confirming a software fault"; Sonnet called the autonomy symptom the primary fault.

### 3. Demo recordings with claude-opus-5-5
- `tools/record_demo.py` (7 calls, no resends) recorded the same 7 requests as before: Function 1 on R-0060 at arrival and on R-0058, R-0057, R-0056; Function 2 before and after the links; Function 3. Opus proposed R-0060 as Autonomy / 3 / software, Function 3 proposed R-0042, R-0050, R-0055 (not the decoy R-0061), and Function 2 after the links gave Hold for USV-03/07/09 and Monitor for USV-05/12, so the README demo script reads the same. Replayed rows say "claude-opus-5-5 (recorded)".
- Demo-mode walk from Reset: 3 links, 5 decisions (USV-03/07/09/11 Accepted, USV-05 Rejected), Ready 8 / Held 4, S-005 reassigned to USV-02, S-006 Uncovered. Unchanged.
