"""Read-only queries shared by the app, ai.py and evals.py. No writes, no model calls."""
from contextlib import contextmanager
from datetime import datetime, timedelta

from config import HISTORY_DAYS, TOMORROW, connect


class QueryError(Exception):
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


def _rows(cursor):
    return [dict(r) for r in cursor.fetchall()]


# ---------------------------------------------------------------- reports

def get_report(report_id, conn=None) -> dict | None:
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM fault_report WHERE report_id = ?", (report_id,)).fetchone()
        return dict(row) if row else None


def review_queue(limit=20, conn=None) -> list[dict]:
    """Reports with status Unreviewed or Proposed, newest first."""
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM fault_report WHERE review_status IN ('Unreviewed', 'Proposed')"
            " ORDER BY reported_at DESC, report_id DESC LIMIT ?",
            (limit,),
        ))


def hull_reports_before(hull_id, before, days=HISTORY_DAYS, conn=None) -> list[dict]:
    """That hull's reports with reported_at in the `days` days strictly before `before`, newest first."""
    start = (datetime.fromisoformat(before) - timedelta(days=days)).isoformat(timespec="minutes")
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT report_id, reported_at, narrative FROM fault_report"
            " WHERE hull_id = ? AND reported_at >= ? AND reported_at < ?"
            " ORDER BY reported_at DESC, report_id DESC",
            (hull_id, start, before),
        ))


def prior_reports(report_id, conn=None) -> list[dict]:
    """hull_reports_before for the report's own hull and time."""
    with _conn(conn) as c:
        report = get_report(report_id, conn=c)
        if report is None:
            raise QueryError(f"Report {report_id} not found")
        return hull_reports_before(report["hull_id"], report["reported_at"], conn=c)


def confirmed_software_reports(conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM fault_report WHERE review_status = 'Confirmed' AND software_cause = 1"
            " ORDER BY reported_at DESC, report_id DESC"
        ))


# ---------------------------------------------------------------- builds and exposure

def get_build(version, conn=None) -> dict | None:
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM software_build WHERE version = ?", (version,)).fetchone()
        return dict(row) if row else None


def implicated_builds(conn=None) -> set[str]:
    """Distinct implicated_build over Confirmed reports."""
    with _conn(conn) as c:
        return {
            r[0]
            for r in c.execute(
                "SELECT DISTINCT implicated_build FROM fault_report"
                " WHERE review_status = 'Confirmed' AND implicated_build IS NOT NULL"
            )
        }


def compute_exposed_hulls(report_id, conn=None) -> list[dict]:
    """Hulls on the report's implicated build, other than the reporting hull,
    left-joined to their sortie tomorrow, each with its own reports from the 14 days
    before the confirmed report. Raises unless the report is Confirmed with a software cause."""
    with _conn(conn) as c:
        report = get_report(report_id, conn=c)
        if report is None:
            raise QueryError(f"Report {report_id} not found")
        if report["review_status"] != "Confirmed" or report["software_cause"] != 1:
            raise QueryError(f"Report {report_id} is not a Confirmed software-cause report")
        hulls = _rows(c.execute(
            "SELECT v.hull_id, v.vessel_class, v.detachment, v.status, v.comms_dropouts_7d,"
            "       s.sortie_id, s.operating_area, s.sea_state, s.priority"
            " FROM vessel v"
            " LEFT JOIN sortie s ON s.assigned_hull_id = v.hull_id AND s.sortie_date = ?"
            " WHERE v.build_version = ? AND v.hull_id != ?"
            " ORDER BY v.hull_id, s.sortie_id",
            (TOMORROW, report["implicated_build"], report["hull_id"]),
        ))
        for h in hulls:
            h["own_reports"] = hull_reports_before(h["hull_id"], report["reported_at"], conn=c)
        return hulls


def get_exposure(report_id, conn=None) -> dict | None:
    """The saved explain_exposure result for a report, or None."""
    with _conn(conn) as c:
        run = c.execute("SELECT * FROM exposure_run WHERE report_id = ?", (report_id,)).fetchone()
        if run is None:
            return None
        recs = _rows(c.execute(
            "SELECT hull_id, recommendation, reason FROM exposure_recommendation WHERE report_id = ?",
            (report_id,),
        ))
        return {**dict(run), "recommendations": {r["hull_id"]: r for r in recs}}


def hold_decisions(report_id=None, conn=None) -> list[dict]:
    with _conn(conn) as c:
        if report_id is None:
            return _rows(c.execute("SELECT * FROM hold_decision ORDER BY decision_id"))
        return _rows(c.execute(
            "SELECT * FROM hold_decision WHERE report_id = ? ORDER BY decision_id", (report_id,)
        ))


# ---------------------------------------------------------------- fleet and sorties

def get_vessel(hull_id, conn=None) -> dict | None:
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM vessel WHERE hull_id = ?", (hull_id,)).fetchone()
        return dict(row) if row else None


def get_sortie(sortie_id, conn=None) -> dict | None:
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM sortie WHERE sortie_id = ?", (sortie_id,)).fetchone()
        return dict(row) if row else None


def fleet(conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM vessel ORDER BY hull_id"))


def sorties_on(date=TOMORROW, conn=None) -> list[dict]:
    """Sorties on a date, sorted by priority (1 = highest), then id."""
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM sortie WHERE sortie_date = ? ORDER BY priority, sortie_id", (date,)
        ))


def fleet_status_counts(conn=None) -> dict:
    with _conn(conn) as c:
        counts = {"Ready": 0, "Held": 0}
        for r in c.execute("SELECT status, COUNT(*) FROM vessel GROUP BY status"):
            counts[r[0]] = r[1]
        return counts


def _eligibility(sortie, vessel, implicated, c) -> tuple[bool, str | None]:
    """The four rules, in fixed order; the reason is the first that fails."""
    if vessel["status"] != "Ready":
        return False, f"{vessel['hull_id']} is {vessel['status']}"
    if vessel["vessel_class"] != sortie["required_class"]:
        return False, f"{vessel['hull_id']} is {vessel['vessel_class']}; {sortie['sortie_id']} needs {sortie['required_class']}"
    if vessel["build_version"] in implicated:
        return False, f"{vessel['hull_id']} runs implicated build {vessel['build_version']}"
    other = c.execute(
        "SELECT sortie_id FROM sortie WHERE assigned_hull_id = ? AND sortie_date = ? AND sortie_id != ?"
        " ORDER BY sortie_id",
        (vessel["hull_id"], sortie["sortie_date"], sortie["sortie_id"]),
    ).fetchone()
    if other is not None:
        return False, f"{vessel['hull_id']} is already assigned to {other[0]} on {sortie['sortie_date']}"
    return True, None


def hull_eligibility_for(sortie_id, hull_id, conn=None) -> dict:
    """Eligibility of one hull (of any class) for a sortie."""
    with _conn(conn) as c:
        sortie = get_sortie(sortie_id, conn=c)
        if sortie is None:
            raise QueryError(f"Sortie {sortie_id} not found")
        vessel = get_vessel(hull_id, conn=c)
        if vessel is None:
            raise QueryError(f"Hull {hull_id} not found")
        ok, reason = _eligibility(sortie, vessel, implicated_builds(conn=c), c)
        return {**vessel, "eligible": ok, "reason": reason}


def hull_eligibility(sortie_id, conn=None) -> list[dict]:
    """Every hull of the sortie's required class, with `eligible` and `reason`."""
    with _conn(conn) as c:
        sortie = get_sortie(sortie_id, conn=c)
        if sortie is None:
            raise QueryError(f"Sortie {sortie_id} not found")
        implicated = implicated_builds(conn=c)
        out = []
        for vessel in _rows(c.execute(
            "SELECT * FROM vessel WHERE vessel_class = ? ORDER BY hull_id", (sortie["required_class"],)
        )):
            ok, reason = _eligibility(sortie, vessel, implicated, c)
            out.append({**vessel, "eligible": ok, "reason": reason})
        return out


# ---------------------------------------------------------------- data, logs, evals

OBJECT_TABLES = ["vessel", "software_build", "fault_report", "sortie", "hold_decision"]


def cleaning_stats(conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM cleaning_stat ORDER BY rowid"))


def table_counts(conn=None) -> dict:
    with _conn(conn) as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in OBJECT_TABLES}


def recent_ai_log(limit=20, conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM ai_log ORDER BY log_id DESC LIMIT ?", (limit,)))


def latest_eval_run(conn=None) -> dict | None:
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM eval_run ORDER BY run_id DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def eval_results(run_id, conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM eval_result WHERE run_id = ? ORDER BY report_id, run_number", (run_id,)
        ))


def dropped_hulls(report_id, conn=None) -> list[str]:
    """Hulls the model returned outside the computed list, in its latest explain_exposure run."""
    with _conn(conn) as c:
        last_ok = c.execute(
            "SELECT MAX(log_id) FROM ai_log WHERE function = 'explain_exposure' AND report_id = ? AND outcome = 'ok'",
            (report_id,),
        ).fetchone()[0]
        if last_ok is None:
            return []
        rows = c.execute(
            "SELECT detail FROM ai_log WHERE function = 'explain_exposure' AND report_id = ?"
            " AND outcome = 'dropped_hull' AND log_id > ? ORDER BY log_id",
            (report_id, last_ok),
        )
        return [r[0].split()[0] for r in rows]


def label_notes(path=None) -> dict:
    """report_id -> note from labels_draft.csv (shown on the Evals page)."""
    import csv
    import os

    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "labels_draft.csv")
    with open(path, newline="", encoding="utf-8") as f:
        return {r["report_id"]: r["note"] for r in csv.DictReader(f)}
