"""Actions: the only functions that change object state.

Each validates its rules first, writes in one transaction, and raises ActionError
with a readable message (writing nothing) when a rule fails.
"""
import json
from contextlib import contextmanager
from datetime import datetime

import queries
from config import DEFAULT_DECIDER, SUBSYSTEMS, TOMORROW, connect


class ActionError(Exception):
    pass


@contextmanager
def _tx(conn):
    """Yield a connection inside one transaction; commit on success, roll back on error."""
    own = conn is None
    c = connect() if own else conn
    try:
        with c:
            yield c
    finally:
        if own:
            c.close()


def _now(c):
    """Audit timestamps use the scenario clock (queries.scenario_now), never the wall clock."""
    return queries.scenario_now(conn=c)


def validate_fields(fields) -> list[str]:
    """Problems with a confirm payload; empty list = valid."""
    expected = {"subsystem", "severity", "software_cause", "rationale"}
    if not isinstance(fields, dict):
        return ["fields must be a dict"]
    problems = []
    if set(fields) != expected:
        problems.append(f"fields must be exactly {sorted(expected)}, got {sorted(fields)}")
    if fields.get("subsystem") not in SUBSYSTEMS:
        problems.append(f"subsystem must be one of {', '.join(SUBSYSTEMS)}")
    sev = fields.get("severity")
    if not (isinstance(sev, int) and not isinstance(sev, bool) and 1 <= sev <= 4):
        problems.append("severity must be an integer from 1 to 4")
    if not isinstance(fields.get("software_cause"), bool):
        problems.append("software_cause must be true or false")
    rationale = fields.get("rationale")
    if not (isinstance(rationale, str) and rationale.strip()):
        problems.append("rationale must be a non-empty string")
    return problems


def confirm_assessment(report_id: str, fields: dict, conn=None) -> dict:
    problems = validate_fields(fields)
    if problems:
        raise ActionError("Cannot confirm: " + "; ".join(problems))
    with _tx(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise ActionError(f"Report {report_id} not found")
        if report["review_status"] == "Confirmed":
            raise ActionError(f"Report {report_id} is already Confirmed")
        implicated = None
        if fields["software_cause"]:
            implicated = queries.get_vessel(report["hull_id"], conn=c)["build_version"]
            # The build is Implicated from now on (again, if it had been cleared) until clear_build.
            c.execute("UPDATE software_build SET status = 'Implicated', cleared_reason = NULL, cleared_by = NULL,"
                      " cleared_at = NULL WHERE version = ?", (implicated,))
        c.execute(
            "UPDATE fault_report SET subsystem = ?, severity = ?, software_cause = ?, rationale = ?,"
            " review_status = 'Confirmed', implicated_build = ?, confirmed_at = ? WHERE report_id = ?",
            (fields["subsystem"], fields["severity"], int(fields["software_cause"]),
             fields["rationale"].strip(), implicated, _now(c), report_id),
        )
    return {"report_id": report_id, "review_status": "Confirmed", "implicated_build": implicated}


def _decider_problem(decided_by):
    if not (isinstance(decided_by, str) and decided_by.strip()):
        return "Decided by is required"
    return None


def receive_report(conn=None) -> dict:
    """A new report arrives: the oldest incoming report moves into the review queue as Unreviewed, stamped
    with the scenario time it was received. Stands in for a feed of new reports (see ai.receive_new_report,
    which then runs Function 1 on it, as an automated trigger would)."""
    with _tx(conn) as c:
        incoming = queries.incoming_reports(conn=c)
        if not incoming:
            raise ActionError("No new report is waiting")
        r = incoming[0]
        c.execute(
            "INSERT INTO fault_report (report_id, reported_at, hull_raw, hull_id, reporter_role, narrative, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (r["report_id"], r["reported_at"], r["hull_raw"], r["hull_id"], r["reporter_role"], r["narrative"], _now(c)),
        )
        c.execute("DELETE FROM incoming_report WHERE report_id = ?", (r["report_id"],))
        return {"report_id": r["report_id"], "received_at": _now(c)}


def stage_ai_proposal(report_id: str, proposal: dict, conn=None) -> dict:
    """Stage the AI's assessment on a report for human review (status Proposed). The only way an AI
    assessment reaches an object: ai.py calls this action and never writes object tables itself.
    The original proposal is kept in proposal_json, so a person's edits before Confirm stay visible."""
    problems = validate_fields(proposal)
    if problems:
        raise ActionError("Cannot stage proposal: " + "; ".join(problems))
    with _tx(conn) as c:
        report = queries.get_report(report_id, conn=c)
        if report is None:
            raise ActionError(f"Report {report_id} not found")
        if report["review_status"] == "Confirmed":
            raise ActionError(f"Report {report_id} is already Confirmed")
        c.execute(
            "UPDATE fault_report SET subsystem = ?, severity = ?, software_cause = ?, rationale = ?,"
            " proposal_json = ?, review_status = 'Proposed' WHERE report_id = ?",
            (proposal["subsystem"], proposal["severity"], int(proposal["software_cause"]),
             proposal["rationale"], json.dumps(proposal), report_id),
        )
    return {"report_id": report_id, "review_status": "Proposed", **proposal}


def _hold_problem(c, hull_id, report_id, reason, accept, decided_by=DEFAULT_DECIDER):
    """The first hold rule that fails, as a message, or None. Shared by the actions and by
    available_actions, so the Explorer never offers what the action would refuse.

    reason=None skips the reason check (used for availability, before a reason is typed).
    accept=True adds the apply_hold rules: hull runs the implicated build and is Ready.
    """
    vessel = queries.get_vessel(hull_id, conn=c)
    if vessel is None:
        return f"Hull {hull_id} not found"
    report = queries.get_report(report_id, conn=c)
    if report is None:
        return f"Report {report_id} not found"
    if report["review_status"] != "Confirmed" or report["software_cause"] != 1:
        return f"Report {report_id} is not a Confirmed software-cause report"
    if reason is not None and not (isinstance(reason, str) and reason.strip()):
        return "A reason is required"
    existing = c.execute(
        "SELECT outcome FROM hold_decision WHERE hull_id = ? AND report_id = ?", (hull_id, report_id)
    ).fetchone()
    if existing is not None:
        return f"{hull_id} already has a decision ({existing[0]}) for {report_id}"
    build = queries.get_build(report["implicated_build"], conn=c)
    if build["status"] == "Cleared":
        return f"Build {build['version']} was cleared; no hold decisions are taken against it"
    if _decider_problem(decided_by):
        return _decider_problem(decided_by)
    if accept:
        if vessel["build_version"] != report["implicated_build"]:
            return f"{hull_id} runs {vessel['build_version']}, not implicated build {report['implicated_build']}"
        if vessel["status"] != "Ready":
            return f"{hull_id} is already {vessel['status']}"
    return None


def apply_hold(hull_id: str, report_id: str, reason: str, source: str, decided_by: str = DEFAULT_DECIDER,
               conn=None) -> dict:
    """Hold a hull on a confirmed software-cause report. Precautionary, pending program-office direction.
    `source` says whether the AI recommended this hold unedited; `decided_by` is the person who decided."""
    if source not in ("AI", "Manual"):
        raise ActionError("source must be AI or Manual")
    if reason is None:
        raise ActionError("A reason is required")
    with _tx(conn) as c:
        problem = _hold_problem(c, hull_id, report_id, reason, accept=True, decided_by=decided_by)
        if problem:
            raise ActionError(problem)
        cur = c.execute(
            "INSERT INTO hold_decision (hull_id, report_id, outcome, reason, source, decided_by, decided_at)"
            " VALUES (?, ?, 'Accepted', ?, ?, ?, ?)",
            (hull_id, report_id, reason.strip(), source, decided_by.strip(), _now(c)),
        )
        decision_id = cur.lastrowid
        c.execute("UPDATE vessel SET status = 'Held' WHERE hull_id = ?", (hull_id,))
        uncovered = [r[0] for r in c.execute(
            "SELECT sortie_id FROM sortie WHERE assigned_hull_id = ? AND sortie_date = ? ORDER BY sortie_id",
            (hull_id, TOMORROW),
        )]
        c.execute(
            "UPDATE sortie SET coverage_status = 'Uncovered' WHERE assigned_hull_id = ? AND sortie_date = ?",
            (hull_id, TOMORROW),
        )
    return {"decision_id": decision_id, "hull_id": hull_id, "sorties_uncovered": uncovered}


def reject_hold(hull_id: str, report_id: str, reason: str, decided_by: str = DEFAULT_DECIDER,
                source: str = "Manual", conn=None) -> dict:
    """Decide not to hold a hull. `source` is AI when the person accepted an AI Monitor recommendation."""
    if source not in ("AI", "Manual"):
        raise ActionError("source must be AI or Manual")
    if reason is None:
        raise ActionError("A reason is required")
    with _tx(conn) as c:
        problem = _hold_problem(c, hull_id, report_id, reason, accept=False, decided_by=decided_by)
        if problem:
            raise ActionError(problem)
        cur = c.execute(
            "INSERT INTO hold_decision (hull_id, report_id, outcome, reason, source, decided_by, decided_at)"
            " VALUES (?, ?, 'Rejected', ?, ?, ?, ?)",
            (hull_id, report_id, reason.strip(), source, decided_by.strip(), _now(c)),
        )
    return {"decision_id": cur.lastrowid, "hull_id": hull_id}


def _lift_problem(c, hull_id, reason, decided_by):
    vessel = queries.get_vessel(hull_id, conn=c)
    if vessel is None:
        return f"Hull {hull_id} not found"
    if vessel["status"] != "Held":
        return f"{hull_id} is not Held"
    if reason is not None and not (isinstance(reason, str) and reason.strip()):
        return "A reason is required"
    return _decider_problem(decided_by)


def _lift(c, hull_id, reason, decided_by):
    """Mark the hull's active holds lifted, set it Ready, re-cover its sorties tomorrow it still holds."""
    now = _now(c)
    lifted = [r[0] for r in c.execute(
        "SELECT decision_id FROM hold_decision WHERE hull_id = ? AND outcome = 'Accepted' AND lifted_at IS NULL"
        " ORDER BY decision_id", (hull_id,))]
    c.execute("UPDATE hold_decision SET lifted_at = ?, lifted_by = ?, lift_reason = ?"
              " WHERE hull_id = ? AND outcome = 'Accepted' AND lifted_at IS NULL",
              (now, decided_by.strip(), reason.strip(), hull_id))
    c.execute("UPDATE vessel SET status = 'Ready' WHERE hull_id = ?", (hull_id,))
    covered = [r[0] for r in c.execute(
        "SELECT sortie_id FROM sortie WHERE assigned_hull_id = ? AND sortie_date = ? AND coverage_status = 'Uncovered'"
        " ORDER BY sortie_id", (hull_id, TOMORROW))]
    c.execute("UPDATE sortie SET coverage_status = 'Covered' WHERE assigned_hull_id = ? AND sortie_date = ?"
              " AND coverage_status = 'Uncovered'", (hull_id, TOMORROW))
    return lifted, covered


def lift_hold(hull_id: str, reason: str, decided_by: str, conn=None) -> dict:
    """Return a Held hull to Ready. Its active hold decisions record who lifted them, when and why;
    tomorrow's sorties still assigned to it go back to Covered (a reassigned sortie stays reassigned)."""
    if reason is None:
        raise ActionError("A reason is required")
    with _tx(conn) as c:
        problem = _lift_problem(c, hull_id, reason, decided_by)
        if problem:
            raise ActionError(problem)
        lifted, covered = _lift(c, hull_id, reason, decided_by)
    return {"hull_id": hull_id, "decisions_lifted": lifted, "sorties_covered": covered}


def _clear_problem(c, version, reason, decided_by):
    build = queries.get_build(version, conn=c)
    if build is None:
        return f"Build {version} not found"
    if build["status"] != "Implicated":
        return f"Build {version} is not Implicated" + (" (already Cleared)" if build["status"] == "Cleared" else "")
    if reason is not None and not (isinstance(reason, str) and reason.strip()):
        return "A reason is required"
    return _decider_problem(decided_by)


def clear_build(version: str, reason: str, decided_by: str, conn=None) -> dict:
    """Mark an implicated build Cleared and lift the remaining holds on its hulls. Its hulls can then be
    reassigned again. Rolling back to an earlier build is the program office's call and not an action here."""
    if reason is None:
        raise ActionError("A reason is required")
    with _tx(conn) as c:
        problem = _clear_problem(c, version, reason, decided_by)
        if problem:
            raise ActionError(problem)
        c.execute("UPDATE software_build SET status = 'Cleared', cleared_reason = ?, cleared_by = ?, cleared_at = ?"
                  " WHERE version = ?", (reason.strip(), decided_by.strip(), _now(c), version))
        hulls, covered = [], []
        for (hull_id,) in c.execute("SELECT hull_id FROM vessel WHERE build_version = ? AND status = 'Held'"
                                    " ORDER BY hull_id", (version,)).fetchall():
            _, cov = _lift(c, hull_id, f"Build {version} cleared: {reason.strip()}", decided_by)
            hulls.append(hull_id)
            covered += cov
    return {"version": version, "hulls_lifted": hulls, "sorties_covered": covered}


def reassign_sortie(sortie_id: str, new_hull_id: str, conn=None) -> dict:
    with _tx(conn) as c:
        sortie = queries.get_sortie(sortie_id, conn=c)
        if sortie is None:
            raise ActionError(f"Mission {sortie_id} not found")
        if queries.get_vessel(new_hull_id, conn=c) is None:
            raise ActionError(f"Hull {new_hull_id} not found")
        check = queries.hull_eligibility_for(sortie_id, new_hull_id, conn=c)
        if not check["eligible"]:
            raise ActionError(check["reason"])
        c.execute(
            "UPDATE sortie SET assigned_hull_id = ?, coverage_status = 'Covered' WHERE sortie_id = ?",
            (new_hull_id, sortie_id),
        )
    return {"sortie_id": sortie_id, "previous_hull_id": sortie["assigned_hull_id"], "new_hull_id": new_hull_id}


# ---------------------------------------------------------------- same-symptom links

def _link_problem(c, report_id, related_id, reason, decided_by):
    """The first link rule that fails, as a message, or None (reason=None skips the reason check)."""
    report = queries.get_report(report_id, conn=c)
    if report is None:
        return f"Report {report_id} not found"
    if report["review_status"] != "Confirmed" or report["software_cause"] != 1:
        return f"Report {report_id} is not a Confirmed software-cause report"
    if queries.get_report(related_id, conn=c) is None:
        return f"Report {related_id} not found"
    if related_id not in {r["report_id"] for r in queries.build_reports(report_id, conn=c)}:
        return (f"{related_id} is not a report from a hull on build {report['implicated_build']} "
                f"in the 14 days before {report_id}")
    existing = c.execute(
        "SELECT outcome FROM same_symptom_link WHERE (report_id = ? AND related_id = ?)"
        " OR (report_id = ? AND related_id = ?)",
        (report_id, related_id, related_id, report_id),
    ).fetchone()
    if existing is not None:
        return f"The link between {report_id} and {related_id} is already {existing[0]}"
    if reason is not None and not (isinstance(reason, str) and reason.strip()):
        return "A reason is required"
    if not (isinstance(decided_by, str) and decided_by.strip()):
        return "Decided by is required"
    return None


def _record_link(report_id, related_id, outcome, reason, decided_by, conn):
    with _tx(conn) as c:
        problem = _link_problem(c, report_id, related_id, reason if outcome == "Rejected" else None, decided_by)
        if problem:
            raise ActionError(problem)
        proposed = c.execute(
            "SELECT matching_words FROM related_proposal WHERE report_id = ? AND related_id = ?",
            (report_id, related_id),
        ).fetchone()
        cur = c.execute(
            "INSERT INTO same_symptom_link (report_id, related_id, outcome, source, matching_words, reason,"
            " decided_by, decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (report_id, related_id, outcome, "AI" if proposed else "Manual", proposed[0] if proposed else None,
             reason.strip() if reason else None, decided_by.strip(), _now(c)),
        )
    return {"link_id": cur.lastrowid, "report_id": report_id, "related_id": related_id, "outcome": outcome,
            "source": "AI" if proposed else "Manual"}


def confirm_related_link(report_id: str, related_id: str, decided_by: str = DEFAULT_DECIDER, conn=None) -> dict:
    """A person confirms that `related_id` shows the same symptom as the confirmed report `report_id`.
    `related_id` must be in the computed list (queries.build_reports). Source is AI when the AI proposed it."""
    return _record_link(report_id, related_id, "Confirmed", None, decided_by, conn)


def reject_related_link(report_id: str, related_id: str, reason: str, decided_by: str = DEFAULT_DECIDER,
                        conn=None) -> dict:
    """A person rejects a proposed link; the rejection is recorded with its reason."""
    if reason is None:
        raise ActionError("A reason is required")
    return _record_link(report_id, related_id, "Rejected", reason, decided_by, conn)


# ---------------------------------------------------------------- availability (read-only)

def available_actions(object_type: str, object_id, conn=None) -> list[dict]:
    """The actions that are valid right now for one object, using the same checks as the actions.

    Each item: {action, label, and the arguments the action needs except user input (reason, fields)}.
    Hold Decisions have no actions of their own (a hold is lifted from its Vessel).
    """
    own = conn is None
    c = connect() if own else conn
    try:
        out = []
        if object_type == "Fault Report":
            report = queries.get_report(object_id, conn=c)
            if report is None:
                return []
            for p in queries.pending_link_proposals(report["report_id"], conn=c):
                if _link_problem(c, p["report_id"], report["report_id"], None, DEFAULT_DECIDER) is None:
                    for action, label in (("confirm_related_link", "Confirm link"), ("reject_related_link", "Reject link")):
                        out.append({"action": action, "label": f"{label} to {p['report_id']}",
                                    "report_id": p["report_id"], "related_id": report["report_id"],
                                    "matching_words": p["matching_words"]})
            if report["review_status"] != "Confirmed":
                out.append({"action": "confirm_assessment", "label": "Confirm assessment", "report_id": report["report_id"]})
            elif report["software_cause"] == 1 and _hold_problem(c, report["hull_id"], report["report_id"], None, True) is None:
                out.append({"action": "apply_hold", "label": f"Hold reporting hull {report['hull_id']}",
                            "hull_id": report["hull_id"], "report_id": report["report_id"]})
        elif object_type == "Vessel":
            vessel = queries.get_vessel(object_id, conn=c)
            if vessel is None:
                return []
            for report in reversed(queries.confirmed_software_reports(conn=c)):  # oldest first
                if report["implicated_build"] != vessel["build_version"]:
                    continue  # holds are only about hulls on the implicated build
                rid, hid = report["report_id"], vessel["hull_id"]
                if _hold_problem(c, hid, rid, None, True) is None:
                    out.append({"action": "apply_hold", "label": f"Apply hold (re {rid})", "hull_id": hid, "report_id": rid})
                if _hold_problem(c, hid, rid, None, False) is None:
                    out.append({"action": "reject_hold", "label": f"Reject hold (re {rid})", "hull_id": hid, "report_id": rid})
            if _lift_problem(c, vessel["hull_id"], None, DEFAULT_DECIDER) is None:
                out.append({"action": "lift_hold", "label": "Lift hold", "hull_id": vessel["hull_id"]})
        elif object_type == "Software Build":
            if _clear_problem(c, object_id, None, DEFAULT_DECIDER) is None:
                out.append({"action": "clear_build", "label": "Clear build", "version": object_id})
        elif object_type == "Mission":
            sortie = queries.get_sortie(object_id, conn=c)
            if sortie is None or sortie["coverage_status"] != "Uncovered":
                return []
            options = [h["hull_id"] for h in queries.hull_eligibility(sortie["sortie_id"], conn=c) if h["eligible"]]
            if options:
                out.append({"action": "reassign_sortie", "label": "Reassign", "sortie_id": sortie["sortie_id"],
                            "options": options})
        return out
    finally:
        if own:
            c.close()
