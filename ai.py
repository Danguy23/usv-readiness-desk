"""The three Claude calls: assess a fault (Function 1), explain exposure (Function 2), find related
reports (Function 3). In Foundry terms each would be a Logic function called from an action and
staged as a proposal; here they are direct Claude API calls.

This module never writes object tables: an assessment is staged through actions.stage_ai_proposal,
and Functions 2 and 3 save their filtered output to support tables only.
Prompts are loaded verbatim from aip_prompts.md at runtime; this module contains no
instruction text of its own. User messages carry data only, with plain labels.
Every model reply is validated; on failure the identical request is sent once more.
Every attempt is written to ai_log.
"""
import functools
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime


import actions
import queries
import replay
from config import MODEL, SUBSYSTEMS, api_key, connect

PROMPTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aip_prompts.md")
ASSESS_HEADING = "Function 1: Assess fault"
EXPOSURE_HEADING = "Function 2: Explain exposure"
RELATED_HEADING = "Function 3: Find related reports"
SHORT_TEXT = 120  # characters of a confirmed same-symptom report sent with Function 2
MAX_TOKENS = 16000


class AIError(Exception):
    pass


class NoRecording(AIError):
    """Demo mode: no recorded response exists for this request (and live AI is off)."""


def request_model(client) -> str:
    """The model a request goes to: the client's own `model` if it names one (evals compare models this
    way), else config.MODEL, the app's model."""
    return getattr(client, "model", None) or MODEL


def model_label(client) -> str:
    """What ai_log and the run tables record as the model: marked when the reply was a recording."""
    return f"{request_model(client)} (recorded)" if getattr(client, "recorded", False) else request_model(client)


@contextmanager
def _conn(conn):
    if conn is not None:
        yield conn
    else:
        c = connect()
        try:
            yield c
        finally:
            c.close()


def _now(c):
    """Audit timestamps use the scenario clock (queries.scenario_now), never the wall clock."""
    return queries.scenario_now(conn=c)


# ---------------------------------------------------------------- prompts

@functools.lru_cache(maxsize=8)
def _prompt_lines(path: str, mtime: float) -> tuple:
    """The prompt file's lines, read once per version of the file (the key includes its mtime)."""
    with open(path, encoding="utf-8") as f:
        return tuple(f.read().splitlines())


def load_prompt(heading: str, path=PROMPTS_PATH) -> str:
    """Text under `## <heading>` up to the next `## ` heading or end of file, trimmed."""
    heading = heading.removeprefix("## ").strip()
    lines = _prompt_lines(path, os.path.getmtime(path))
    start = None
    for i, line in enumerate(lines):
        if line.strip() == f"## {heading}":
            start = i + 1
            break
    if start is None:
        raise AIError(f"Heading '## {heading}' not found in {path}")
    body = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip()


def fill_prompt(text: str, values: dict) -> str:
    """Replace {version} and {components_changed} by plain text replacement (never str.format)."""
    for name in ("version", "components_changed"):
        text = text.replace("{" + name + "}", str(values[name]))
    for name in ("version", "components_changed"):
        if "{" + name + "}" in text:
            raise AIError(f"Placeholder {{{name}}} still present after filling")
    return text


# ---------------------------------------------------------------- parsing and validation

def parse_json_reply(text: str) -> tuple:
    """Parse the first JSON value in a reply. Returns (value, trailing_text).

    The reply must start with the JSON (after whitespace and an optional opening code fence such as
    ```json). Anything after the first complete JSON value is returned as trailing text (a closing fence
    alone does not count), so the caller can log it instead of failing. Text before the JSON is still
    invalid."""
    s = text.strip()
    if s.startswith("```"):
        first_newline = s.find("\n")
        tag = s[3:first_newline].strip() if first_newline != -1 else ""
        s = s[first_newline + 1:] if first_newline != -1 and (tag == "" or tag.isalpha()) else s[3:]
        if s[:4].lower() == "json" and not s[4:5].isalpha():
            s = s[4:]
        s = s.strip()
    value, end = json.JSONDecoder().raw_decode(s)
    trailing = s[end:].strip()
    if trailing.startswith("```"):
        trailing = trailing[3:].strip()
    return value, trailing


def parse_reply(text: str):
    """The parsed JSON value only (see parse_json_reply)."""
    return parse_json_reply(text)[0]


# Expected keys per function: the top level and, for a list field, each item. Unknown keys are dropped
# (and logged as extra_keys) before validation; required keys and values stay strict.
SCHEMAS = {
    "assess_fault": ({"subsystem", "severity", "software_cause", "rationale"}, None, None),
    "explain_exposure": ({"hulls", "clearing_evidence"}, "hulls", {"hull_id", "recommendation", "reason"}),
    "find_related": ({"notes", "related"}, "related", {"report_id", "matching_words"}),
}


def drop_extra_keys(obj, function) -> tuple:
    """(object without unknown keys, ["path.key", ...] dropped). Non-dict values are returned as they are,
    for validation to reject."""
    top, list_key, item_keys = SCHEMAS[function]
    if not isinstance(obj, dict):
        return obj, []
    dropped = [k for k in obj if k not in top]
    clean = {k: v for k, v in obj.items() if k in top}
    if list_key and isinstance(clean.get(list_key), list):
        items = []
        for i, item in enumerate(clean[list_key]):
            if isinstance(item, dict):
                dropped += [f"{list_key}[{i}].{k}" for k in item if k not in item_keys]
                item = {k: v for k, v in item.items() if k in item_keys}
            items.append(item)
        clean[list_key] = items
    return clean, dropped


def validate_assessment(obj) -> list[str]:
    """Empty list = valid."""
    if not isinstance(obj, dict):
        return ["reply is not a JSON object"]
    problems = []
    expected = {"subsystem", "severity", "software_cause", "rationale"}
    if set(obj) != expected:
        problems.append(f"keys must be exactly {sorted(expected)}, got {sorted(obj)}")
    if obj.get("subsystem") not in SUBSYSTEMS:
        problems.append(f"subsystem {obj.get('subsystem')!r} is not one of the 8")
    sev = obj.get("severity")
    if not (isinstance(sev, int) and not isinstance(sev, bool) and 1 <= sev <= 4):
        problems.append(f"severity {sev!r} is not an integer 1 to 4")
    if not isinstance(obj.get("software_cause"), bool):
        problems.append(f"software_cause {obj.get('software_cause')!r} is not a boolean")
    rationale = obj.get("rationale")
    if not (isinstance(rationale, str) and rationale.strip()):
        problems.append("rationale is not a non-empty string")
    return problems


def validate_exposure(obj) -> list[str]:
    """Empty list = valid. Hull membership is checked later by the filter, not here."""
    if not isinstance(obj, dict):
        return ["reply is not a JSON object"]
    problems = []
    if set(obj) != {"hulls", "clearing_evidence"}:
        problems.append(f"keys must be exactly ['clearing_evidence', 'hulls'], got {sorted(obj)}")
    ce = obj.get("clearing_evidence")
    if not (isinstance(ce, str) and ce.strip()):
        problems.append("clearing_evidence is not a non-empty string")
    hulls = obj.get("hulls")
    if not isinstance(hulls, list):
        problems.append("hulls is not a list")
        return problems
    for i, h in enumerate(hulls):
        if not isinstance(h, dict) or set(h) != {"hull_id", "recommendation", "reason"}:
            problems.append(f"hulls[{i}] must have exactly hull_id, recommendation, reason")
            continue
        if not (isinstance(h["hull_id"], str) and h["hull_id"].strip()):
            problems.append(f"hulls[{i}].hull_id is not a non-empty string")
        if h["recommendation"] not in ("Hold", "Monitor"):
            problems.append(f"hulls[{i}].recommendation {h['recommendation']!r} is not Hold or Monitor")
        if not (isinstance(h["reason"], str) and h["reason"].strip()):
            problems.append(f"hulls[{i}].reason is not a non-empty string")
    return problems


def validate_related(obj) -> list[str]:
    """Empty list = valid. Membership in the computed list is checked later by the filter."""
    if not isinstance(obj, dict):
        return ["reply is not a JSON object"]
    problems = []
    if set(obj) != {"notes", "related"}:
        problems.append(f"keys must be exactly ['notes', 'related'], got {sorted(obj)}")
    if not isinstance(obj.get("notes"), str):
        problems.append("notes is not a string")
    related = obj.get("related")
    if not isinstance(related, list):
        problems.append("related is not a list")
        return problems
    for i, r in enumerate(related):
        if not isinstance(r, dict) or set(r) != {"report_id", "matching_words"}:
            problems.append(f"related[{i}] must have exactly report_id, matching_words")
            continue
        if not (isinstance(r["report_id"], str) and r["report_id"].strip()):
            problems.append(f"related[{i}].report_id is not a non-empty string")
        if not (isinstance(r["matching_words"], str) and r["matching_words"].strip()):
            problems.append(f"related[{i}].matching_words is not a non-empty string")
    return problems


# ---------------------------------------------------------------- model call with one resend

def get_client():
    key = api_key()
    if not key:
        raise AIError("ANTHROPIC_API_KEY is not set (environment or .env)")
    import anthropic  # imported on first live call: the SDK takes most of a second to import, and the
    # public demo (recorded responses) never needs it
    return anthropic.Anthropic(api_key=key)


def _api_errors() -> tuple:
    """The SDK's API error class, if the SDK has been imported (it always has when a live client exists).
    An empty tuple matches nothing in an `except` clause."""
    sdk = sys.modules.get("anthropic")
    return (sdk.APIError,) if sdk else ()


def _log(c, function, report_id, attempt, outcome, detail=None, model=MODEL):
    c.execute(
        "INSERT INTO ai_log (created_at, function, report_id, model, attempt, outcome, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_now(c), function, report_id, model, attempt, outcome, detail),
    )
    c.commit()


def _reply_text(response) -> str:
    if getattr(response, "stop_reason", None) == "refusal":
        raise ValueError("stop_reason=refusal")
    return "".join(b.text for b in response.content if getattr(b, "type", None) == "text")


def _call_validated(client, c, function, report_id, system, user, validate):
    """Send the request; on any failure send the identical request once more.

    Returns (parsed object, attempt number). Raises AIError after two failures.
    """
    request = {
        "model": request_model(client),
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    errors = []
    model = model_label(client)
    log = lambda *a: _log(c, function, report_id, *a, model=model)
    for attempt in (1, 2):
        try:
            response = client.messages.create(**request)
        except replay.NoRecording as e:
            raise NoRecording(str(e)) from None
        except _api_errors() as e:
            detail = f"{type(e).__name__}: {e}"
            log(attempt, "api_error", detail)
            errors.append(detail)
            continue
        try:
            text = _reply_text(response)
        except ValueError as e:
            log(attempt, "api_error", str(e))
            errors.append(str(e))
            continue
        try:
            obj, trailing = parse_json_reply(text)
        except (json.JSONDecodeError, ValueError) as e:
            detail = f"{e}; reply: {text[:500]}"
            log(attempt, "invalid_json", detail)
            errors.append(f"invalid JSON ({e})")
            continue
        if trailing:  # tolerated: the first JSON object is the answer
            log(attempt, "trailing_text", f"{len(trailing)} characters dropped: {trailing[:300]}")
        obj, dropped = drop_extra_keys(obj, function)
        if dropped:  # tolerated: unknown keys are ignored, required ones are still checked
            log(attempt, "extra_keys", "dropped " + ", ".join(dropped))
        problems = validate(obj)
        if problems:
            detail = "; ".join(problems) + f"; reply: {text[:500]}"
            log(attempt, "invalid_fields", detail)
            errors.append("invalid fields (" + "; ".join(problems) + ")")
            continue
        log(attempt, "ok", text[:2000])
        return obj, attempt
    raise AIError(f"{function} failed twice for {report_id}: " + " | ".join(errors))


# ---------------------------------------------------------------- Function 1: assess fault

def assessment_message(report_id, conn=None) -> str:
    """The data-only user message for Function 1."""
    with _conn(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise AIError(f"Report {report_id} not found")
        vessel = queries.get_vessel(report["hull_id"], conn=c)
        prior = queries.prior_reports(report_id, conn=c)
    lines = [
        "Fault report narrative:",
        report["narrative"],
        "",
        f"Comms dropouts, last 7 days: {vessel['comms_dropouts_7d']}",
        "",
        "Other fault reports from this hull, last 14 days:",
    ]
    if prior:
        lines += [f"- {p['report_id']} ({p['reported_at']}): {p['narrative']}" for p in prior]
    else:
        lines.append("none")
    return "\n".join(lines)


def propose_assessment(report_id: str, client=None, conn=None) -> dict:
    """Ask the model for an assessment. No write to fault_report (used by evals)."""
    with _conn(conn) as c:
        user = assessment_message(report_id, conn=c)
        system = load_prompt(ASSESS_HEADING)
        client = client or get_client()
        obj, _ = _call_validated(client, c, "assess_fault", report_id, system, user, validate_assessment)
    return {k: obj[k] for k in ("subsystem", "severity", "software_cause", "rationale")}


def receive_new_report(client=None, conn=None) -> dict:
    """Simulated automated trigger on new reports: the next incoming report arrives (actions.receive_report)
    and Function 1 runs on it at once, staging its assessment as Proposed through stage_ai_proposal. A person
    still confirms. If the model call fails, the report stays Unreviewed for a manual Assess."""
    received = actions.receive_report(conn=conn)
    try:
        proposal = assess_fault(received["report_id"], client=client, conn=conn)
        return {**received, "proposal": proposal, "error": None}
    except AIError as e:
        return {**received, "proposal": None, "error": str(e)}


def assess_fault(report_id: str, client=None, conn=None) -> dict:
    """Ask the model for an assessment and stage it as a proposal through actions.stage_ai_proposal
    (status Proposed). Never confirms, and never writes object tables itself."""
    with _conn(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise AIError(f"Report {report_id} not found")
        if report["review_status"] == "Confirmed":
            raise AIError(f"Report {report_id} is already Confirmed")
        proposal = propose_assessment(report_id, client=client, conn=c)
        try:
            return actions.stage_ai_proposal(report_id, proposal, conn=c)
        except actions.ActionError as e:
            raise AIError(str(e)) from e


# ---------------------------------------------------------------- Function 2: explain exposure

def short_text(text, limit=SHORT_TEXT) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + " ..."


def pattern_lines(pattern: dict) -> list[str]:
    """The computed confirmed fault pattern as plain data lines."""
    lines = ["Confirmed fault pattern:"]
    for r in pattern["reports"]:
        where = (f"mission {r['sortie_id']}, operating area {r['operating_area']}, sea state {r['sea_state']}"
                 if r["sortie_id"] else "no mission that day")
        lines.append(f"- {r['report_id']} ({r['role']}), {r['hull_id']}, {r['reported_at'][:10]}, {where}: "
                     f"\"{' '.join(r['symptom'].split())}\"")
    lines.append("Sea states in the pattern: " + (", ".join(str(x) for x in pattern["sea_states"]) or "unknown")
                 + ". Operating areas in the pattern: " + (", ".join(pattern["areas"]) or "unknown") + ".")
    return lines


def exposure_message(exposed: list[dict], pattern: dict | None = None) -> str:
    """The computed fault pattern, then one data line per exposed hull followed by the hull's reports that
    a person confirmed as the same symptom (id, date, short text). Other own reports are not included."""
    lines = []
    if pattern:
        lines += pattern_lines(pattern) + ["", "Hulls on the same build, with tomorrow's mission:"]
    for h in exposed:
        if h["sortie_id"]:
            lines.append(
                f"{h['hull_id']}: mission {h['sortie_id']}, operating area {h['operating_area']},"
                f" sea state {h['sea_state']}"
            )
        else:
            lines.append(f"{h['hull_id']}: no mission tomorrow")
        for r in h.get("same_symptom", []):
            lines.append(f"  confirmed same symptom: {r['report_id']} ({r['reported_at'][:10]}): {short_text(r['narrative'])}")
    return "\n".join(lines)


def explain_exposure(report_id: str, client=None, conn=None) -> dict:
    with _conn(conn) as c:
        report = queries.get_report(report_id, conn=c)
        exposed = queries.compute_exposed_hulls(report_id, conn=c)
        build = queries.get_build(report["implicated_build"], conn=c)
        result = {
            "report_id": report_id,
            "build_version": build["version"],
            "components_changed": build["components_changed"],
            "hulls": [],
            "clearing_evidence": None,
            "dropped": [],
            "missing": [],
        }
        if not exposed:
            return result

        system = fill_prompt(load_prompt(EXPOSURE_HEADING),
                             {"version": build["version"], "components_changed": build["components_changed"]})
        user = exposure_message(exposed, queries.fault_pattern(report_id, conn=c))
        client = client or get_client()
        obj, attempt = _call_validated(client, c, "explain_exposure", report_id, system, user, validate_exposure)

        # Filter: the computed list is authoritative.
        exposed_ids = [h["hull_id"] for h in exposed]
        recs = {}
        for h in obj["hulls"]:
            hid = h["hull_id"].strip()
            if hid not in exposed_ids:
                result["dropped"].append(hid)
                _log(c, "explain_exposure", report_id, attempt, "dropped_hull", f"{hid} is not in the computed list", model=model_label(client))
            elif hid not in recs:  # duplicates: keep the first
                recs[hid] = {"recommendation": h["recommendation"], "reason": h["reason"].strip()}
        for hid in exposed_ids:
            if hid not in recs:
                result["missing"].append(hid)
                _log(c, "explain_exposure", report_id, attempt, "missing_hull", f"{hid} had no recommendation", model=model_label(client))

        clearing = obj["clearing_evidence"].strip()
        with c:
            c.execute("DELETE FROM exposure_recommendation WHERE report_id = ?", (report_id,))
            c.execute(
                "INSERT OR REPLACE INTO exposure_run (report_id, build_version, clearing_evidence, model, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (report_id, build["version"], clearing, model_label(client), _now(c)),
            )
            c.executemany(
                "INSERT INTO exposure_recommendation (report_id, hull_id, recommendation, reason) VALUES (?, ?, ?, ?)",
                [(report_id, hid, r["recommendation"], r["reason"]) for hid, r in recs.items()],
            )
        result["clearing_evidence"] = clearing
        result["hulls"] = [
            {"hull_id": hid,
             "recommendation": recs.get(hid, {}).get("recommendation"),
             "reason": recs.get(hid, {}).get("reason")}
            for hid in exposed_ids
        ]
    return result


# ---------------------------------------------------------------- Function 3: find related reports

def related_message(report: dict, candidates: list[dict]) -> str:
    """The data-only user message for Function 3."""
    lines = ["Confirmed report narrative:", report["narrative"], "",
             "Other fault reports from hulls on the same build, last 14 days:"]
    if candidates:
        lines += [f"- {r['report_id']} ({r['hull_id']}, {r['reported_at']}): {r['narrative']}" for r in candidates]
    else:
        lines.append("none")
    return "\n".join(lines)


def propose_related(report_id: str, build_version=None, client=None, conn=None) -> dict:
    """Ask the model which computed candidates describe the same symptom; filter its answer.

    `build_version` defaults to the confirmed report's implicated build (evals pass the reporting
    hull's build so the report need not be confirmed). Writes only ai_log. Returns
    {report_id, build_version, candidates, related: {id: words}, dropped: [id]}.
    """
    with _conn(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise AIError(f"Report {report_id} not found")
        if build_version is None:
            queries.build_reports(report_id, conn=c)  # raises unless Confirmed with a software cause
            build_version = report["implicated_build"]
        candidates = queries.candidate_reports(report_id, build_version, conn=c)
        result = {"report_id": report_id, "build_version": build_version, "candidates": candidates,
                  "related": {}, "dropped": [], "notes": ""}
        if not candidates:
            return result
        build = queries.get_build(build_version, conn=c)
        system = fill_prompt(load_prompt(RELATED_HEADING),
                             {"version": build["version"], "components_changed": build["components_changed"]})
        user = related_message(report, candidates)
        client = client or get_client()
        obj, attempt = _call_validated(client, c, "find_related", report_id, system, user, validate_related)

        result["notes"] = obj["notes"].strip()
        # Filter: the computed list is authoritative, exactly as for Function 2.
        known = {r["report_id"] for r in candidates}
        for r in obj["related"]:
            rid = r["report_id"].strip()
            if rid not in known:
                result["dropped"].append(rid)
                _log(c, "find_related", report_id, attempt, "dropped_report", f"{rid} is not in the computed list", model=model_label(client))
            elif rid not in result["related"]:  # duplicates: keep the first
                result["related"][rid] = r["matching_words"].strip()
    return result


def find_related(report_id: str, client=None, conn=None) -> dict:
    """Function 3 for a confirmed software-cause report. Saves the filtered proposals; links nothing.
    A person confirms or rejects each proposed link through an action."""
    with _conn(conn) as c:
        client = client or get_client()
        result = propose_related(report_id, client=client, conn=c)
        with c:
            c.execute("DELETE FROM related_proposal WHERE report_id = ?", (report_id,))
            c.execute(
                "INSERT OR REPLACE INTO related_run (report_id, build_version, notes, model, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (report_id, result["build_version"], result["notes"], model_label(client), _now(c)),
            )
            c.executemany(
                "INSERT INTO related_proposal (report_id, related_id, matching_words) VALUES (?, ?, ?)",
                [(report_id, rid, words) for rid, words in result["related"].items()],
            )
    return result
