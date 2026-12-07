"""Actions: the only functions that change object state.

Each validates its rules first, writes in one transaction, and raises ActionError
with a readable message (writing nothing) when a rule fails.
"""
from contextlib import contextmanager
from datetime import datetime

import queries
from config import SUBSYSTEMS, TOMORROW, connect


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


def _now():
    return datetime.now().isoformat(timespec="seconds")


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
        c.execute(
            "UPDATE fault_report SET subsystem = ?, severity = ?, software_cause = ?, rationale = ?,"
            " review_status = 'Confirmed', implicated_build = ?, confirmed_at = ? WHERE report_id = ?",
            (fields["subsystem"], fields["severity"], int(fields["software_cause"]),
             fields["rationale"].strip(), implicated, _now(), report_id),
        )
    return {"report_id": report_id, "review_status": "Confirmed", "implicated_build": implicated}


def _check_hold_inputs(c, hull_id, report_id, reason):
    vessel = queries.get_vessel(hull_id, conn=c)
    if vessel is None:
        raise ActionError(f"Hull {hull_id} not found")
    report = queries.get_report(report_id, conn=c)
    if report is None:
        raise ActionError(f"Report {report_id} not found")
    if report["review_status"] != "Confirmed" or report["software_cause"] != 1:
        raise ActionError(f"Report {report_id} is not a Confirmed software-cause report")
    if not (isinstance(reason, str) and reason.strip()):
        raise ActionError("A reason is required")
    existing = c.execute(
        "SELECT outcome FROM hold_decision WHERE hull_id = ? AND report_id = ?", (hull_id, report_id)
    ).fetchone()
    if existing is not None:
        raise ActionError(f"{hull_id} already has a decision ({existing[0]}) for {report_id}")
    return vessel, report


def apply_hold(hull_id: str, report_id: str, reason: str, source: str, conn=None) -> dict:
    if source not in ("AI", "Manual"):
        raise ActionError("source must be AI or Manual")
    with _tx(conn) as c:
        vessel, report = _check_hold_inputs(c, hull_id, report_id, reason)
        if vessel["build_version"] != report["implicated_build"]:
            raise ActionError(
                f"{hull_id} runs {vessel['build_version']}, not implicated build {report['implicated_build']}"
            )
        if vessel["status"] != "Ready":
            raise ActionError(f"{hull_id} is already {vessel['status']}")
        cur = c.execute(
            "INSERT INTO hold_decision (hull_id, report_id, outcome, reason, source, decided_at)"
            " VALUES (?, ?, 'Accepted', ?, ?, ?)",
            (hull_id, report_id, reason.strip(), source, _now()),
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


def reject_hold(hull_id: str, report_id: str, reason: str, conn=None) -> dict:
    with _tx(conn) as c:
        _check_hold_inputs(c, hull_id, report_id, reason)
        cur = c.execute(
            "INSERT INTO hold_decision (hull_id, report_id, outcome, reason, source, decided_at)"
            " VALUES (?, ?, 'Rejected', ?, 'Manual', ?)",
            (hull_id, report_id, reason.strip(), _now()),
        )
    return {"decision_id": cur.lastrowid, "hull_id": hull_id}


def reassign_sortie(sortie_id: str, new_hull_id: str, conn=None) -> dict:
    with _tx(conn) as c:
        sortie = queries.get_sortie(sortie_id, conn=c)
        if sortie is None:
            raise ActionError(f"Sortie {sortie_id} not found")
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
