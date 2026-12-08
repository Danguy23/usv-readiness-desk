"""Read-only queries shared by the app, ai.py and evals.py. No writes, no model calls."""
import csv
import functools
import os
from contextlib import contextmanager
from datetime import datetime, timedelta

from config import HISTORY_DAYS, SCENARIO_START, TOMORROW, connect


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


# ---------------------------------------------------------------- scenario clock

def scenario_now(conn=None) -> str:
    """Scenario time: SCENARIO_START plus the real time elapsed since the db was built (or Reset), so audit
    timestamps read as the evening of 2026-12-12 and keep their order. Falls back to SCENARIO_START."""
    start = datetime.fromisoformat(SCENARIO_START)
    with _conn(conn) as c:
        try:
            row = c.execute("SELECT started_wall FROM scenario_clock").fetchone()
        except Exception:  # an older db without the table
            row = None
    if row is None:
        return start.isoformat(timespec="seconds")
    elapsed = max(timedelta(0), datetime.now() - datetime.fromisoformat(row[0]))
    return (start + elapsed).isoformat(timespec="seconds")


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


REVIEW_STATUSES = ("Unreviewed", "Proposed", "Confirmed")


def incoming_reports(conn=None) -> list[dict]:
    """Reports filed but not yet received by the desk, oldest first (the next to arrive is first)."""
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM incoming_report ORDER BY reported_at, report_id"))


def inbox(statuses=REVIEW_STATUSES, hull_id=None, conn=None) -> list[dict]:
    """Every received report with one of `statuses` (and on `hull_id`, if given), newest first."""
    statuses = tuple(statuses) or REVIEW_STATUSES
    sql = (f"SELECT * FROM fault_report WHERE review_status IN ({', '.join('?' * len(statuses))})"
           + (" AND hull_id = ?" if hull_id else "") + " ORDER BY reported_at DESC, report_id DESC")
    with _conn(conn) as c:
        return _rows(c.execute(sql, statuses + ((hull_id,) if hull_id else ())))


def status_counts(hull_id=None, conn=None) -> dict:
    """Reports per review status (on `hull_id`, if given)."""
    with _conn(conn) as c:
        rows = c.execute("SELECT review_status, COUNT(*) FROM fault_report" + (" WHERE hull_id = ?" if hull_id else "")
                         + " GROUP BY review_status", (hull_id,) if hull_id else ()).fetchall()
    counts = dict.fromkeys(REVIEW_STATUSES, 0)
    counts.update({r[0]: r[1] for r in rows})
    return counts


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
    """Builds with status Implicated: implicated by a confirmed software-cause report and not cleared."""
    with _conn(conn) as c:
        return {r[0] for r in c.execute("SELECT version FROM software_build WHERE status = 'Implicated'")}


def compute_exposed_hulls(report_id, conn=None) -> list[dict]:
    """Hulls on the report's implicated build, other than the reporting hull,
    left-joined to their sortie tomorrow, each with its own reports from the 14 days
    before the confirmed report. Raises unless the report is Confirmed with a software cause."""
    with _conn(conn) as c:
        report = get_report(report_id, conn=c)
        if report is None:
            raise QueryError(f"Report {report_id} not found")
        _confirmed_software_report(report_id, c)
        hulls = _rows(c.execute(
            "SELECT v.hull_id, v.vessel_class, v.detachment, v.status, v.comms_dropouts_7d,"
            "       s.sortie_id, s.operating_area, s.sea_state, s.priority"
            " FROM vessel v"
            " LEFT JOIN sortie s ON s.assigned_hull_id = v.hull_id AND s.sortie_date = ?"
            " WHERE v.build_version = ? AND v.hull_id != ?"
            " ORDER BY v.hull_id, s.sortie_id",
            (TOMORROW, report["implicated_build"], report["hull_id"]),
        ))
        same = confirmed_same_symptom(report_id, conn=c)
        for h in hulls:
            h["own_reports"] = hull_reports_before(h["hull_id"], report["reported_at"], conn=c)
            h["same_symptom"] = [r for r in same if r["hull_id"] == h["hull_id"]]
        return hulls


def _confirmed_software_report(report_id, c):
    report = get_report(report_id, conn=c)
    if report is None:
        raise QueryError(f"Report {report_id} not found")
    if report["review_status"] != "Confirmed" or report["software_cause"] != 1:
        raise QueryError(f"Report {report_id} is not a Confirmed software-cause report")
    return report


def candidate_reports(report_id, build_version, days=HISTORY_DAYS, conn=None) -> list[dict]:
    """Every report from hulls on `build_version` in the `days` days strictly before `report_id`,
    excluding that report, newest first. The reporting hull's own reports are included."""
    with _conn(conn) as c:
        report = get_report(report_id, conn=c)
        if report is None:
            raise QueryError(f"Report {report_id} not found")
        start = (datetime.fromisoformat(report["reported_at"]) - timedelta(days=days)).isoformat(timespec="minutes")
        return _rows(c.execute(
            "SELECT f.report_id, f.reported_at, f.hull_id, f.narrative, f.review_status,"
            "       f.subsystem, f.severity, f.software_cause"
            " FROM fault_report f JOIN vessel v ON v.hull_id = f.hull_id"
            " WHERE v.build_version = ? AND f.reported_at >= ? AND f.reported_at < ? AND f.report_id != ?"
            " ORDER BY f.reported_at DESC, f.report_id DESC",
            (build_version, start, report["reported_at"], report_id),
        ))


def build_reports(report_id, conn=None) -> list[dict]:
    """Computed traversal Build -> Vessels -> Fault Reports: all reports from hulls on the confirmed
    report's implicated build in the 14 days before it, excluding the report itself.
    Raises unless the report is Confirmed with a software cause."""
    with _conn(conn) as c:
        report = _confirmed_software_report(report_id, c)
        return candidate_reports(report_id, report["implicated_build"], conn=c)


def get_related(report_id, conn=None) -> dict | None:
    """The saved find_related result for a report (proposed related ids with quotes), or None."""
    with _conn(conn) as c:
        run = c.execute("SELECT * FROM related_run WHERE report_id = ?", (report_id,)).fetchone()
        if run is None:
            return None
        props = _rows(c.execute(
            "SELECT related_id, matching_words FROM related_proposal WHERE report_id = ?", (report_id,)))
        return {**dict(run), "proposals": {p["related_id"]: p["matching_words"] for p in props}}


def same_symptom_links(report_id=None, conn=None) -> list[dict]:
    """Decided same-symptom links (Confirmed or Rejected) for one confirmed report, or all."""
    with _conn(conn) as c:
        if report_id is None:
            return _rows(c.execute("SELECT * FROM same_symptom_link ORDER BY link_id"))
        return _rows(c.execute(
            "SELECT * FROM same_symptom_link WHERE report_id = ? ORDER BY link_id", (report_id,)))


def confirmed_same_symptom(report_id, conn=None) -> list[dict]:
    """Reports a person confirmed as the same symptom as `report_id`, oldest first, with their hull and text."""
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT f.report_id, f.reported_at, f.hull_id, f.narrative, l.matching_words, l.source"
            " FROM same_symptom_link l JOIN fault_report f ON f.report_id = l.related_id"
            " WHERE l.report_id = ? AND l.outcome = 'Confirmed' ORDER BY f.reported_at, f.report_id",
            (report_id,),
        ))


def fault_pattern(report_id, conn=None) -> dict:
    """The confirmed fault pattern for a confirmed software-cause report, computed from the data: the
    report itself plus every report a person confirmed as the same symptom, each with the conditions it
    happened in (that hull's sortie on the report's date: operating area, sea state) and the symptom in
    the report's words (the confirmed quote for a linked report, the narrative for the report itself)."""
    with _conn(conn) as c:
        report = _confirmed_software_report(report_id, c)
        rows = [{**{k: report[k] for k in ("report_id", "hull_id", "reported_at", "narrative")},
                 "role": "confirmed report", "symptom": report["narrative"]}]
        for r in confirmed_same_symptom(report_id, conn=c):
            rows.append({**{k: r[k] for k in ("report_id", "hull_id", "reported_at", "narrative")},
                         "role": "confirmed same symptom", "symptom": r["matching_words"] or r["narrative"]})
        for r in rows:
            s = c.execute("SELECT sortie_id, operating_area, sea_state FROM sortie"
                          " WHERE assigned_hull_id = ? AND sortie_date = ? ORDER BY sortie_id",
                          (r["hull_id"], r["reported_at"][:10])).fetchone()
            r.update(dict(s) if s else {"sortie_id": None, "operating_area": None, "sea_state": None})
        return {
            "reports": rows,
            "sea_states": sorted({r["sea_state"] for r in rows if r["sea_state"] is not None}),
            "areas": sorted({r["operating_area"] for r in rows if r["operating_area"]}),
        }


def pending_link_proposals(related_id, conn=None) -> list[dict]:
    """AI-proposed links naming `related_id` that no one has decided yet: [{report_id, matching_words}]."""
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT p.report_id, p.matching_words FROM related_proposal p"
            " WHERE p.related_id = ? AND NOT EXISTS (SELECT 1 FROM same_symptom_link l"
            "   WHERE l.report_id = p.report_id AND l.related_id = p.related_id)"
            " ORDER BY p.report_id",
            (related_id,),
        ))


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
            raise QueryError(f"Mission {sortie_id} not found")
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
            raise QueryError(f"Mission {sortie_id} not found")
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
LINK_TABLES = ["same_symptom_link"]  # Fault Report <-> Fault Report, decided by a person


def cleaning_stats(conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM cleaning_stat ORDER BY rowid"))


def table_counts(conn=None) -> dict:
    with _conn(conn) as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in OBJECT_TABLES + LINK_TABLES}


def recent_ai_log(limit=20, conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute("SELECT * FROM ai_log ORDER BY log_id DESC LIMIT ?", (limit,)))


def latest_eval_run(model=None, conn=None) -> dict | None:
    """The latest Function 1 eval run (of `model`, if given)."""
    with _conn(conn) as c:
        row = c.execute("SELECT * FROM eval_run" + (" WHERE model = ?" if model else "")
                        + " ORDER BY run_id DESC LIMIT 1", (model,) if model else ()).fetchone()
        return dict(row) if row else None


def eval_results(run_id, conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM eval_result WHERE run_id = ? ORDER BY report_id, run_number", (run_id,)
        ))


def latest_related_eval_run(model=None, conn=None) -> dict | None:
    """The latest Function 3 eval run (of `model`, if given)."""
    with _conn(conn) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'related_eval_run'").fetchone():
            return None
        row = c.execute("SELECT * FROM related_eval_run" + (" WHERE model = ?" if model else "")
                        + " ORDER BY run_id DESC LIMIT 1", (model,) if model else ()).fetchone()
        return dict(row) if row else None


def eval_models(conn=None) -> list[str]:
    """Models with at least one metered eval run (calls recorded), by name."""
    with _conn(conn) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'eval_call'").fetchone():
            return []
        rows = c.execute(
            "SELECT model, MIN(started_at) AS first FROM ("
            " SELECT r.model, r.started_at FROM eval_run r JOIN eval_call k ON k.suite = 'assess' AND k.run_id = r.run_id"
            " UNION ALL"
            " SELECT r.model, r.started_at FROM related_eval_run r"
            " JOIN eval_call k ON k.suite = 'related' AND k.run_id = r.run_id)"
            " GROUP BY model ORDER BY model").fetchall()
        return [r[0] for r in rows]


def latest_metered_run(suite, model, conn=None) -> dict | None:
    """The latest eval run of `model` for a suite ('assess' = Function 1, 'related' = Function 3) whose
    calls were recorded, with call stats: calls, median latency per call, mean tokens per call."""
    table = {"assess": "eval_run", "related": "related_eval_run"}[suite]
    with _conn(conn) as c:
        row = c.execute(f"SELECT * FROM {table} r WHERE model = ? AND EXISTS (SELECT 1 FROM eval_call k"
                        " WHERE k.suite = ? AND k.run_id = r.run_id) ORDER BY run_id DESC LIMIT 1",
                        (model, suite)).fetchone()
        if row is None:
            return None
        calls = _rows(c.execute("SELECT latency_ms, input_tokens, output_tokens FROM eval_call"
                                " WHERE suite = ? AND run_id = ?", (suite, row["run_id"])))
    lat = sorted(k["latency_ms"] for k in calls)
    mid = len(lat) // 2
    mean = lambda key: (sum(k[key] for k in calls if k[key] is not None) / n
                        if (n := sum(k[key] is not None for k in calls)) else None)
    return {**dict(row), "calls": len(calls),
            "median_latency_ms": (lat[mid] if len(lat) % 2 else (lat[mid - 1] + lat[mid]) / 2) if lat else None,
            "input_tokens_per_call": mean("input_tokens"), "output_tokens_per_call": mean("output_tokens")}


def related_eval_results(run_id, conn=None) -> list[dict]:
    with _conn(conn) as c:
        return _rows(c.execute(
            "SELECT * FROM related_eval_result WHERE run_id = ? ORDER BY candidate_id DESC, iteration", (run_id,)))


def ai_model(function, report_id, conn=None) -> str | None:
    """The model label of the latest successful call of a function for a report ("... (recorded)" for a
    replayed recording), or None."""
    with _conn(conn) as c:
        row = c.execute("SELECT model FROM ai_log WHERE function = ? AND report_id = ? AND outcome = 'ok'"
                        " ORDER BY log_id DESC LIMIT 1", (function, report_id)).fetchone()
        return row[0] if row else None


def related_dropped(report_id, conn=None) -> list[str]:
    """Report ids the model returned outside the computed list, in its latest find_related run."""
    return _dropped_since_ok("find_related", "dropped_report", report_id, conn)


def _dropped_since_ok(function, outcome, report_id, conn):
    with _conn(conn) as c:
        last_ok = c.execute(
            "SELECT MAX(log_id) FROM ai_log WHERE function = ? AND report_id = ? AND outcome = 'ok'",
            (function, report_id),
        ).fetchone()[0]
        if last_ok is None:
            return []
        rows = c.execute(
            "SELECT detail FROM ai_log WHERE function = ? AND report_id = ? AND outcome = ? AND log_id > ?"
            " ORDER BY log_id",
            (function, report_id, outcome, last_ok),
        )
        return [r[0].split()[0] for r in rows]


def dropped_hulls(report_id, conn=None) -> list[str]:
    """Hulls the model returned outside the computed list, in its latest explain_exposure run."""
    return _dropped_since_ok("explain_exposure", "dropped_hull", report_id, conn)


def label_notes(path=None) -> dict:
    """report_id -> note from labels_draft.csv (shown on the Evals page). Read once per version of the file."""
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "labels_draft.csv")
    return dict(_label_notes(path, os.path.getmtime(path)))


@functools.lru_cache(maxsize=4)
def _label_notes(path, mtime) -> tuple:
    with open(path, newline="", encoding="utf-8") as f:
        return tuple((r["report_id"], r["note"]) for r in csv.DictReader(f))


# ---------------------------------------------------------------- Explorer: objects, links, neighborhood

# Object type -> (table, primary key column)
OBJECT_TYPES = {
    "Vessel": ("vessel", "hull_id"),
    "Software Build": ("software_build", "version"),
    "Fault Report": ("fault_report", "report_id"),
    "Mission": ("sortie", "sortie_id"),  # shown as Mission; the table keeps its name
    "Hold Decision": ("hold_decision", "decision_id"),
}


def _pk_value(object_type, object_id):
    return int(object_id) if object_type == "Hold Decision" else str(object_id)


def object_label(object_type, obj) -> str:
    if object_type == "Vessel":
        return f"{obj['hull_id']} · {obj['vessel_class']} · {obj['build_version']} · {obj['status']}"
    if object_type == "Software Build":
        return f"{obj['version']} · {obj['release_date']}"
    if object_type == "Fault Report":
        return f"{obj['report_id']} · {obj['hull_id']} · {obj['reported_at'].replace('T', ' ')} · {obj['review_status']}"
    if object_type == "Mission":
        return f"{obj['sortie_id']} · {obj['sortie_date']} · {obj['operating_area']} · {obj['coverage_status']}"
    return f"#{obj['decision_id']} · {obj['hull_id']} · {obj['report_id']} · {obj['outcome']}"


def list_objects(object_type, conn=None) -> list[dict]:
    """Every object of a type as {id, label}, in a stable order (reports newest first)."""
    table, pk = OBJECT_TYPES[object_type]
    order = "reported_at DESC, report_id DESC" if object_type == "Fault Report" else pk
    with _conn(conn) as c:
        rows = _rows(c.execute(f"SELECT * FROM {table} ORDER BY {order}"))
    return [{"id": str(r[pk]), "label": object_label(object_type, r)} for r in rows]


def get_object(object_type, object_id, conn=None) -> dict | None:
    table, pk = OBJECT_TYPES[object_type]
    with _conn(conn) as c:
        row = c.execute(f"SELECT * FROM {table} WHERE {pk} = ?", (_pk_value(object_type, object_id),)).fetchone()
        return dict(row) if row else None


def _link(relation, object_type, object_id, edge, outward):
    """A linked object; `edge` is the link type's name, `outward` whether it points away from the
    selected object in the schema (e.g. Fault Report -> Vessel is "about hull")."""
    return {"relation": relation, "type": object_type, "id": str(object_id), "edge": edge, "outward": outward}


def object_links(object_type, object_id, conn=None) -> list[dict]:
    """Directly linked objects as {relation, type, id, edge, outward}. Every link type is shown from
    both sides (as in an ontology, where a link type has two sides):

    Vessel <-> Software Build ("runs build"), Fault Report <-> Vessel ("about hull"),
    Fault Report <-> Software Build ("implicates build"), Sortie <-> Vessel ("assigned hull"),
    Hold Decision <-> Vessel ("about hull"), Hold Decision <-> Fault Report ("triggered by report"),
    Fault Report <-> Fault Report ("same symptom", confirmed links only).
    """
    with _conn(conn) as c:
        obj = get_object(object_type, object_id, conn=c)
        if obj is None:
            raise QueryError(f"{object_type} {object_id} not found")
        links = []
        if object_type == "Vessel":
            hid = obj["hull_id"]
            links.append(_link("runs build", "Software Build", obj["build_version"], "runs build", True))
            for (sid,) in c.execute("SELECT sortie_id FROM sortie WHERE assigned_hull_id = ?"
                                    " ORDER BY sortie_date, sortie_id", (hid,)):
                links.append(_link("assigned to mission", "Mission", sid, "assigned hull", False))
            for (rid,) in c.execute("SELECT report_id FROM fault_report WHERE hull_id = ?"
                                    " ORDER BY reported_at DESC, report_id DESC", (hid,)):
                links.append(_link("has fault report", "Fault Report", rid, "about hull", False))
            for (did,) in c.execute("SELECT decision_id FROM hold_decision WHERE hull_id = ? ORDER BY decision_id",
                                    (hid,)):
                links.append(_link("has hold decision", "Hold Decision", did, "about hull", False))
        elif object_type == "Software Build":
            for (hid,) in c.execute("SELECT hull_id FROM vessel WHERE build_version = ? ORDER BY hull_id",
                                    (obj["version"],)):
                links.append(_link("run by hull", "Vessel", hid, "runs build", False))
            for (rid,) in c.execute("SELECT report_id FROM fault_report WHERE implicated_build = ?"
                                    " ORDER BY reported_at DESC, report_id DESC", (obj["version"],)):
                links.append(_link("implicated by report", "Fault Report", rid, "implicates build", False))
        elif object_type == "Fault Report":
            rid = obj["report_id"]
            links.append(_link("about hull", "Vessel", obj["hull_id"], "about hull", True))
            if obj["implicated_build"]:
                links.append(_link("implicates build", "Software Build", obj["implicated_build"], "implicates build", True))
            for (did,) in c.execute("SELECT decision_id FROM hold_decision WHERE report_id = ? ORDER BY decision_id",
                                    (rid,)):
                links.append(_link("has hold decision", "Hold Decision", did, "triggered by report", False))
            for other, outward in c.execute(
                    "SELECT related_id, 1 FROM same_symptom_link WHERE report_id = ? AND outcome = 'Confirmed'"
                    " UNION ALL SELECT report_id, 0 FROM same_symptom_link WHERE related_id = ? AND outcome = 'Confirmed'"
                    " ORDER BY 1", (rid, rid)):
                links.append(_link("same symptom as", "Fault Report", other, "same symptom", bool(outward)))
        elif object_type == "Mission":
            links.append(_link("assigned hull", "Vessel", obj["assigned_hull_id"], "assigned hull", True))
        elif object_type == "Hold Decision":
            links.append(_link("about hull", "Vessel", obj["hull_id"], "about hull", True))
            links.append(_link("triggered by report", "Fault Report", obj["report_id"], "triggered by report", True))
        return links


def node_id(object_type, object_id) -> str:
    return f"{object_type}|{object_id}"


def parse_node_id(value) -> tuple[str, str] | None:
    object_type, sep, object_id = str(value or "").partition("|")
    return (object_type, object_id) if sep and object_type in OBJECT_TYPES else None


def neighborhood(object_type, object_id, conn=None) -> dict:
    """A Search Around from the selected object: it and its directly linked objects (one hop). For a
    Software Build, one more hop: Build -> Vessels -> their Sorties. Edges follow the link direction
    of the schema and carry the link type's name."""
    with _conn(conn) as c:
        center = node_id(object_type, object_id)
        nodes = {center: {"id": center, "type": object_type, "object_id": str(object_id), "hop": 0}}
        edges = []

        def add(t, oid, hop):
            nid = node_id(t, oid)
            nodes.setdefault(nid, {"id": nid, "type": t, "object_id": str(oid), "hop": hop})
            return nid

        for link in object_links(object_type, object_id, conn=c):
            nid = add(link["type"], link["id"], 1)
            source, target = (center, nid) if link["outward"] else (nid, center)
            edges.append({"source": source, "target": target, "label": link["edge"]})
            if object_type == "Software Build" and link["type"] == "Vessel":
                for (sid,) in c.execute("SELECT sortie_id FROM sortie WHERE assigned_hull_id = ?"
                                        " ORDER BY sortie_date, sortie_id", (link["id"],)):
                    edges.append({"source": add("Mission", sid, 2), "target": nid, "label": "assigned hull"})
        return {"nodes": list(nodes.values()), "edges": edges}
