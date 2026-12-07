"""AI functions (AIP Logic stand-in).

Prompts are loaded verbatim from aip_prompts.md at runtime; this module contains no
instruction text of its own. User messages carry data only, with plain labels.
Every model reply is validated; on failure the identical request is sent once more.
Every attempt is written to ai_log.
"""
import json
import os
from contextlib import contextmanager
from datetime import datetime

import anthropic

import queries
from config import MODEL, SUBSYSTEMS, api_key, connect

PROMPTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aip_prompts.md")
ASSESS_HEADING = "Function 1: Assess fault"
EXPOSURE_HEADING = "Function 2: Explain exposure"
MAX_TOKENS = 16000


class AIError(Exception):
    pass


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


def _now():
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------- prompts

def load_prompt(heading: str, path=PROMPTS_PATH) -> str:
    """Text under `## <heading>` up to the next `## ` heading or end of file, trimmed."""
    heading = heading.removeprefix("## ").strip()
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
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

def parse_reply(text: str):
    """Parse JSON after trimming whitespace; an enclosing code fence is stripped."""
    s = text.strip()
    if s.startswith("```") and s.endswith("```") and len(s) >= 6:
        s = s[3:-3]
        first_newline = s.find("\n")
        if first_newline != -1 and s[:first_newline].strip().isalpha():
            s = s[first_newline + 1:]  # language tag such as ```json
        elif s[:4].lower() == "json":
            s = s[4:]
        s = s.strip()
    return json.loads(s)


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


# ---------------------------------------------------------------- model call with one resend

def get_client():
    key = api_key()
    if not key:
        raise AIError("ANTHROPIC_API_KEY is not set (environment or .env)")
    return anthropic.Anthropic(api_key=key)


def _log(c, function, report_id, attempt, outcome, detail=None):
    c.execute(
        "INSERT INTO ai_log (created_at, function, report_id, model, attempt, outcome, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_now(), function, report_id, MODEL, attempt, outcome, detail),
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
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    errors = []
    for attempt in (1, 2):
        try:
            response = client.messages.create(**request)
        except anthropic.APIError as e:
            detail = f"{type(e).__name__}: {e}"
            _log(c, function, report_id, attempt, "api_error", detail)
            errors.append(detail)
            continue
        try:
            text = _reply_text(response)
        except ValueError as e:
            _log(c, function, report_id, attempt, "api_error", str(e))
            errors.append(str(e))
            continue
        try:
            obj = parse_reply(text)
        except (json.JSONDecodeError, ValueError) as e:
            detail = f"{e}; reply: {text[:500]}"
            _log(c, function, report_id, attempt, "invalid_json", detail)
            errors.append(f"invalid JSON ({e})")
            continue
        problems = validate(obj)
        if problems:
            detail = "; ".join(problems) + f"; reply: {text[:500]}"
            _log(c, function, report_id, attempt, "invalid_fields", detail)
            errors.append("invalid fields (" + "; ".join(problems) + ")")
            continue
        _log(c, function, report_id, attempt, "ok", text[:2000])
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


def assess_fault(report_id: str, client=None, conn=None) -> dict:
    """Store the model's proposal on the report (status Proposed). Never confirms."""
    with _conn(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise AIError(f"Report {report_id} not found")
        if report["review_status"] == "Confirmed":
            raise AIError(f"Report {report_id} is already Confirmed")
        proposal = propose_assessment(report_id, client=client, conn=c)
        with c:
            c.execute(
                "UPDATE fault_report SET subsystem = ?, severity = ?, software_cause = ?, rationale = ?,"
                " proposal_json = ?, review_status = 'Proposed'"
                " WHERE report_id = ? AND review_status != 'Confirmed'",
                (proposal["subsystem"], proposal["severity"], int(proposal["software_cause"]),
                 proposal["rationale"], json.dumps(proposal), report_id),
            )
    return {"report_id": report_id, "review_status": "Proposed", **proposal}


# ---------------------------------------------------------------- Function 2: explain exposure

def exposure_message(exposed: list[dict]) -> str:
    """One data line per exposed hull. Own reports are deliberately not included."""
    lines = []
    for h in exposed:
        if h["sortie_id"]:
            lines.append(
                f"{h['hull_id']}: sortie {h['sortie_id']}, operating area {h['operating_area']},"
                f" sea state {h['sea_state']}"
            )
        else:
            lines.append(f"{h['hull_id']}: no sortie tomorrow")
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
        user = exposure_message(exposed)
        client = client or get_client()
        obj, attempt = _call_validated(client, c, "explain_exposure", report_id, system, user, validate_exposure)

        # Filter: the computed list is authoritative.
        exposed_ids = [h["hull_id"] for h in exposed]
        recs = {}
        for h in obj["hulls"]:
            hid = h["hull_id"].strip()
            if hid not in exposed_ids:
                result["dropped"].append(hid)
                _log(c, "explain_exposure", report_id, attempt, "dropped_hull", f"{hid} is not in the computed list")
            elif hid not in recs:  # duplicates: keep the first
                recs[hid] = {"recommendation": h["recommendation"], "reason": h["reason"].strip()}
        for hid in exposed_ids:
            if hid not in recs:
                result["missing"].append(hid)
                _log(c, "explain_exposure", report_id, attempt, "missing_hull", f"{hid} had no recommendation")

        clearing = obj["clearing_evidence"].strip()
        with c:
            c.execute("DELETE FROM exposure_recommendation WHERE report_id = ?", (report_id,))
            c.execute(
                "INSERT OR REPLACE INTO exposure_run (report_id, build_version, clearing_evidence, model, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (report_id, build["version"], clearing, MODEL, _now()),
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
