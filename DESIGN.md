# DESIGN.md

Why the USV Readiness Desk is built the way it is. Each decision lists what was rejected and why. The full log, including routine choices, is in [DECISIONS.md](DECISIONS.md).

## The two decisions that matter

### 1. The exposed-hull list is computed; the model only comments on it

`queries.compute_exposed_hulls(report_id)` is a fixed traversal: confirmed Fault Report -> its implicated Software Build -> every other Vessel on that build -> that vessel's Sortie tomorrow (left join, so hulls with no sortie stay in the list). `ai.explain_exposure` receives that list and returns one Hold/Monitor recommendation per hull. Its answer is then filtered against the list: a hull the model adds is dropped and logged (`dropped_hull`); a hull it leaves out is shown as "No recommendation" and logged (`missing_hull`), and nothing is filled in for it. The page says so: "This list is computed from the data. The model does not choose which hulls appear."

**Rejected: give the model the fleet and ask which hulls are exposed.** Exposure here is a fact about the data (same build), not a judgment. Asking a model would turn a fact into a guess that can be wrong in either direction, and the person reading would have no way to tell. The model's job is the part that is judgment: what tomorrow's conditions mean for each hull.

### 2. Every AI output is a proposal; a person commits it through an action

`ai.assess_fault` stages the model's four fields through the action `actions.stage_ai_proposal`, which keeps the original in `proposal_json` and sets the report to `Proposed`; `ai.py` itself writes no object table (a test checks its source). Nothing sets `Confirmed` or `implicated_build` except `actions.confirm_assessment`, with the person's (possibly edited) fields. Function 3's proposed links are saved as proposals and become links only through `confirm_related_link`. No hold is ever applied automatically: `actions.apply_hold` and `actions.reject_hold` run only from a button, and each decision records whether it was the AI's unedited Hold (`source = AI`) or the person's own (`Manual`), and who decided (`decided_by`). In Foundry terms each Claude call is a Logic function run from an action whose edits are staged as a proposal.

**Rejected: auto-apply confident AI assessments, or auto-hold every hull the AI marks Hold.** The evals show why: R-0032 reads like the 4.3.0 software fault but was a cracked antenna mount, found in a report filed a day later. A model given the prior 14 days cannot know that. A human confirmation step is where that knowledge enters.

## Other decisions

| Decision | Chosen | Rejected alternative, and why |
|---|---|---|
| Hull history on the Exposure view | "Own reports (14d)": a count per exposed hull, expandable to the report ids, times and narratives, computed on read. Function 2 receives only the reports a person confirmed as the same symptom. | An `already_reported` yes/no flag. Every 4.3.0 hull has routine reports in the window (camera, AIS, bilge, battery), so the flag would be true for all five and say nothing. |
| Finding the same fault on other hulls (revision 4) | The list of candidates is computed (`build_reports`: Build -> Vessels -> Fault Reports, 14 days); Function 3 proposes which describe the same symptom and quotes the words; its answer is filtered against the list like Function 2's; a person confirms or rejects each link, and only confirmed links reach Function 2. | Leaving the link to a person reading expanders (revision 3). It put the model on the easy job and left the hard one, spotting that R-0042 and R-0050 on USV-07 are the same fault as R-0060, to whoever opened the third of five expanders. Letting the model link reports directly was also rejected: a wrong link would change Hold recommendations with no one having agreed to it. |
| Reassignment eligibility | Four rules, checked in a fixed order so the reason shown is the first that fails: Ready, class matches, not on an implicated build, not already on another sortie that day. `reassign_sortie` reuses the same check, so the UI and the action cannot disagree. | Ready + class only. That would offer USV-11/USV-12 (on the faulty build) or USV-10 (already flying S-012) for S-006. |
| Reporting hull | A separate **Hold reporting hull** button on the Exposure view. | Auto-hold the reporting hull on Confirm. Holds are decisions with reasons; automating one would break "no automatic holds anywhere". |
| Prompts | Loaded verbatim from `aip_prompts.md` at runtime, including the "Respond with only a JSON object" lines. `ai.py` holds no instruction text; placeholders are filled by text replacement, never `str.format()` (the JSON example's braces would break it). | A JSON-format block appended in code, or API structured outputs. Both would make the prompt the model sees differ from the prompt the reviewer reads. Validation plus one identical resend keeps the contract visible and logged. |
| Retry | One identical resend on any failure (API error, refusal, invalid JSON, invalid fields), then `AIError`. Every attempt goes to `ai_log`. A code fence around otherwise valid JSON is stripped, not counted as a failure. | A corrective follow-up ("your JSON was invalid, try again"). It adds instruction text outside `aip_prompts.md` and changes the request between attempts, which makes failures harder to compare. |
| What the model sees for Function 1 | The narrative, the hull's 7-day comms dropouts, and the hull's reports from the 14 days before, as plain labeled data. | Report id, hull, reporter or the hull's build. None is in the prompt's input list, and the build would hand the model the answer to "software cause". |
| Reset and eval results | Reset drops and recreates the object and support tables in child-first order and rebuilds them from the CSVs. `eval_run` / `eval_result` are created only if missing, so they survive; `eval_result.report_id` is plain text, not a foreign key. | Delete `ontology.db`. Simpler, but it would erase the eval history the Evals page exists to show. |
| Pass rate | Both run-level (of 30) and report-level (of 10, all 3 runs must pass). | Run-level only. It hides inconsistency: a report that passes 2 of 3 runs looks almost fine at run level, but a person cannot rely on it. |
| "Tomorrow" | The constant `2026-12-13`. Demo logic never reads the clock. | The system date. The data is a fixed scenario; a moving "tomorrow" would empty the sortie board. |
| Storage and dependencies | SQLite through stdlib `sqlite3` with `PRAGMA foreign_keys = ON`; stdlib `csv`; no pandas or ORM in our code. | An ORM or dataframes. More machinery than five small tables need, and it hides the schema the Ontology mapping is meant to show. |
| Where rules live | All business rules in `actions.py` (each action's submission criteria) and `queries.py`; `app.py` only calls them and shows their errors. The Object view offers an action only when the same check passes. | Validation in the UI. It would let the UI and the rules drift, and tests would need the UI to check them. |
| Links in the Object view (revision 4) | Every link type is shown from both sides: a vessel lists its fault reports and hold decisions, a build the reports implicating it, a report its hold decisions and confirmed same-symptom reports. | One-way links (revision 3). In an ontology a link type has two sides; a Held vessel with no link to the decision that held it hides the reason. |

## Known limits

- Function 3 sees only reports from hulls on the implicated build in the 14 days before. A same-symptom report from a hull that was on that build earlier, or filed outside the window, is not a candidate.
- `comms_dropouts_7d` is a snapshot of now, so evals on November reports feed the model today's figure.
- The JSON examples in `aip_prompts.md` (severity 1, software cause true; USV-03 Hold) may anchor the model. If evals skew that way, the prompt file is the first place to look.
- Ten draft labels, three positive: the pass rates demonstrate the method; they are not a measurement.
