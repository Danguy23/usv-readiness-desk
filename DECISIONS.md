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
