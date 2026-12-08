"""Pipeline: read the 4 CSVs, clean, and rebuild the object tables in ontology.db.

Run as `python pipeline.py`. `build_db()` is also what the app's Reset calls.
Eval tables (`eval_run`, `eval_result`) are created if missing and never dropped.
"""
import csv
import os
import re
from datetime import datetime, timedelta

from config import DB_PATH, DEDUP_MINUTES, INCOMING_REPORTS, REVIEW_HISTORY, SUBSYSTEMS, connect

# Child-first, so foreign keys never block a drop.
DROP_ORDER = [
    "scenario_clock",
    "same_symptom_link",
    "related_proposal",
    "related_run",
    "hold_decision",
    "exposure_recommendation",
    "exposure_run",
    "ai_log",
    "cleaning_stat",
    "incoming_report",
    "sortie",
    "fault_report",
    "vessel",
    "software_build",
]

_SUBSYSTEM_CHECK = ", ".join("'" + s + "'" for s in SUBSYSTEMS)

OBJECT_SCHEMA = f"""
CREATE TABLE software_build (
    version            TEXT PRIMARY KEY,
    release_date       TEXT NOT NULL,
    components_changed TEXT NOT NULL,
    release_notes      TEXT NOT NULL,
    status             TEXT CHECK (status IS NULL OR status IN ('Implicated', 'Cleared')),
    cleared_reason     TEXT,
    cleared_by         TEXT,
    cleared_at         TEXT
);
CREATE TABLE vessel (
    hull_id           TEXT PRIMARY KEY,
    vessel_class      TEXT NOT NULL,
    detachment        TEXT NOT NULL,
    build_version     TEXT NOT NULL REFERENCES software_build(version),
    status            TEXT NOT NULL CHECK (status IN ('Ready', 'Held')),
    comms_dropouts_7d INTEGER NOT NULL
);
CREATE TABLE fault_report (
    report_id        TEXT PRIMARY KEY,
    reported_at      TEXT NOT NULL,
    hull_raw         TEXT NOT NULL,
    hull_id          TEXT NOT NULL REFERENCES vessel(hull_id),
    reporter_role    TEXT NOT NULL,
    narrative        TEXT NOT NULL,
    subsystem        TEXT CHECK (subsystem IS NULL OR subsystem IN ({_SUBSYSTEM_CHECK})),
    severity         INTEGER CHECK (severity IS NULL OR severity BETWEEN 1 AND 4),
    software_cause   INTEGER CHECK (software_cause IS NULL OR software_cause IN (0, 1)),
    rationale        TEXT,
    review_status    TEXT NOT NULL DEFAULT 'Unreviewed'
                     CHECK (review_status IN ('Unreviewed', 'Proposed', 'Confirmed')),
    implicated_build TEXT REFERENCES software_build(version),
    proposal_json    TEXT,
    confirmed_at     TEXT,
    received_at      TEXT  -- set when the report arrived during the scenario (Receive new report), else NULL
);
CREATE TABLE incoming_report (  -- filed but not yet received by the desk (config.INCOMING_REPORTS)
    report_id        TEXT PRIMARY KEY,
    reported_at      TEXT NOT NULL,
    hull_raw         TEXT NOT NULL,
    hull_id          TEXT NOT NULL REFERENCES vessel(hull_id),
    reporter_role    TEXT NOT NULL,
    narrative        TEXT NOT NULL
);
CREATE TABLE sortie (
    sortie_id        TEXT PRIMARY KEY,
    sortie_date      TEXT NOT NULL,
    required_class   TEXT NOT NULL,
    operating_area   TEXT NOT NULL,
    priority         INTEGER NOT NULL,
    sea_state        INTEGER NOT NULL,
    assigned_hull_id TEXT NOT NULL REFERENCES vessel(hull_id),
    coverage_status  TEXT NOT NULL CHECK (coverage_status IN ('Covered', 'Uncovered'))
);
CREATE TABLE hold_decision (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    hull_id     TEXT NOT NULL REFERENCES vessel(hull_id),
    report_id   TEXT NOT NULL REFERENCES fault_report(report_id),
    outcome     TEXT NOT NULL CHECK (outcome IN ('Accepted', 'Rejected')),
    reason      TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('AI', 'Manual')),
    decided_by  TEXT NOT NULL DEFAULT 'OPSO (demo)',
    decided_at  TEXT NOT NULL,
    lifted_at   TEXT,
    lifted_by   TEXT,
    lift_reason TEXT,
    UNIQUE (hull_id, report_id)
);
CREATE TABLE same_symptom_link (
    link_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id      TEXT NOT NULL REFERENCES fault_report(report_id),
    related_id     TEXT NOT NULL REFERENCES fault_report(report_id),
    outcome        TEXT NOT NULL CHECK (outcome IN ('Confirmed', 'Rejected')),
    source         TEXT NOT NULL CHECK (source IN ('AI', 'Manual')),
    matching_words TEXT,
    reason         TEXT,
    decided_by     TEXT NOT NULL,
    decided_at     TEXT NOT NULL,
    UNIQUE (report_id, related_id),
    CHECK (report_id != related_id)
);
CREATE TABLE scenario_clock (
    started_wall TEXT NOT NULL
);
CREATE TABLE cleaning_stat (
    stat   TEXT PRIMARY KEY,
    value  INTEGER NOT NULL,
    detail TEXT
);
CREATE TABLE exposure_run (
    report_id         TEXT PRIMARY KEY,
    build_version     TEXT NOT NULL,
    clearing_evidence TEXT NOT NULL,
    model             TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
CREATE TABLE exposure_recommendation (
    report_id      TEXT NOT NULL,
    hull_id        TEXT NOT NULL,
    recommendation TEXT NOT NULL CHECK (recommendation IN ('Hold', 'Monitor')),
    reason         TEXT NOT NULL,
    PRIMARY KEY (report_id, hull_id)
);
CREATE TABLE related_run (
    report_id     TEXT PRIMARY KEY,
    build_version TEXT NOT NULL,
    notes         TEXT NOT NULL,
    model         TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE related_proposal (
    report_id      TEXT NOT NULL,
    related_id     TEXT NOT NULL,
    matching_words TEXT NOT NULL,
    PRIMARY KEY (report_id, related_id)
);
CREATE TABLE ai_log (
    log_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    function   TEXT NOT NULL,
    report_id  TEXT,
    model      TEXT NOT NULL,
    attempt    INTEGER NOT NULL,
    outcome    TEXT NOT NULL CHECK (outcome IN
               ('ok', 'invalid_json', 'invalid_fields', 'dropped_hull', 'missing_hull', 'dropped_report',
                'trailing_text', 'extra_keys', 'api_error')),
    detail     TEXT
);
"""

EVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_run (
    run_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    model            TEXT NOT NULL,
    runs_per_report  INTEGER NOT NULL,
    runs_passed      INTEGER NOT NULL,
    runs_total       INTEGER NOT NULL,
    run_pass_rate    REAL NOT NULL,
    reports_passed   INTEGER NOT NULL,
    reports_total    INTEGER NOT NULL,
    report_pass_rate REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_result (
    run_id                  INTEGER NOT NULL REFERENCES eval_run(run_id),
    report_id               TEXT NOT NULL,
    run_number              INTEGER NOT NULL,
    expected_subsystem      TEXT,
    expected_severity       INTEGER,
    expected_software_cause INTEGER,
    got_subsystem           TEXT,
    got_severity            INTEGER,
    got_software_cause      INTEGER,
    subsystem_ok            INTEGER NOT NULL,
    severity_ok             INTEGER NOT NULL,
    software_cause_ok       INTEGER NOT NULL,
    passed                  INTEGER NOT NULL,
    error                   TEXT,
    PRIMARY KEY (run_id, report_id, run_number)
);
CREATE TABLE IF NOT EXISTS related_eval_run (
    run_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    model            TEXT NOT NULL,
    report_id        TEXT NOT NULL,
    iterations       INTEGER NOT NULL,
    candidates       INTEGER NOT NULL,
    positives        INTEGER NOT NULL,
    true_pos         INTEGER NOT NULL,
    false_pos        INTEGER NOT NULL,
    false_neg        INTEGER NOT NULL,
    precision        REAL,
    recall           REAL,
    iterations_exact INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS related_eval_result (
    run_id       INTEGER NOT NULL REFERENCES related_eval_run(run_id),
    iteration    INTEGER NOT NULL,
    candidate_id TEXT NOT NULL,
    tag          TEXT NOT NULL,
    expected     INTEGER NOT NULL,
    proposed     INTEGER,
    error        TEXT,
    PRIMARY KEY (run_id, iteration, candidate_id)
);
CREATE TABLE IF NOT EXISTS eval_call (  -- one row per API request an eval made (a resend is a second call)
    suite         TEXT NOT NULL CHECK (suite IN ('assess', 'related')),
    run_id        INTEGER NOT NULL,     -- eval_run.run_id (assess) or related_eval_run.run_id (related)
    report_id     TEXT NOT NULL,
    run_number    INTEGER NOT NULL,     -- the run (Function 1) or iteration (Function 3)
    call_number   INTEGER NOT NULL,
    latency_ms    REAL NOT NULL,
    input_tokens  INTEGER,
    output_tokens INTEGER,
    PRIMARY KEY (suite, run_id, report_id, run_number, call_number)
);
"""


def normalize_hull(hull_raw: str) -> str:
    """'07', 'Hull 7', 'USV-07' -> 'USV-07'. Raises ValueError if there are no digits."""
    digits = re.findall(r"\d+", hull_raw or "")
    if not digits:
        raise ValueError(f"No digits in hull value {hull_raw!r}")
    return f"USV-{int(''.join(digits)):02d}"


def _narrative_key(text: str) -> str:
    return " ".join(text.lower().split())


def drop_duplicates(reports: list[dict]) -> tuple[list, list]:
    """Return (kept, removed).

    Sorted by time. A duplicate has the same hull_id and narrative (lowercased,
    whitespace collapsed) and is at most DEDUP_MINUTES after a kept report.
    The earliest is kept.
    """
    ordered = sorted(reports, key=lambda r: (r["reported_at"], r["report_id"]))
    window = timedelta(minutes=DEDUP_MINUTES)
    kept, removed = [], []
    last_kept = {}  # (hull_id, narrative key) -> times of kept reports
    for r in ordered:
        key = (r["hull_id"], _narrative_key(r["narrative"]))
        t = datetime.fromisoformat(r["reported_at"])
        if any(timedelta(0) <= t - k <= window for k in last_kept.get(key, [])):
            removed.append(r)
        else:
            kept.append(r)
            last_kept.setdefault(key, []).append(t)
    return kept, removed


def _read_csv(data_dir, name):
    with open(os.path.join(data_dir, name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _load_inputs(data_dir):
    """Read and clean all inputs. Raises before any db change if the data is bad."""
    builds = _read_csv(data_dir, "software_builds.csv")
    vessels = _read_csv(data_dir, "vessels.csv")
    sorties = _read_csv(data_dir, "sorties.csv")
    raw_reports = _read_csv(data_dir, "fault_reports.csv")

    hull_ids = {v["hull_id"] for v in vessels}
    reports, unknown = [], []
    spellings_normalized = 0
    for row in raw_reports:
        hull_id = normalize_hull(row["hull_raw"])
        if hull_id != row["hull_raw"]:
            spellings_normalized += 1
        if hull_id not in hull_ids:
            unknown.append(f"{row['report_id']} ({row['hull_raw']!r} -> {hull_id})")
        reports.append(
            {
                "report_id": row["report_id"],
                "reported_at": row["timestamp"],
                "hull_raw": row["hull_raw"],
                "hull_id": hull_id,
                "reporter_role": row["reporter_role"],
                "narrative": row["narrative"],
            }
        )
    if unknown:
        raise ValueError("Fault reports reference hulls not in vessels.csv: " + ", ".join(unknown))

    kept, removed = drop_duplicates(reports)
    removed_ids = sorted(r["report_id"] for r in removed)
    stats = {
        "reports_read": len(raw_reports),
        "spellings_normalized": spellings_normalized,
        "duplicates_removed": len(removed),
        "removed_ids": removed_ids,
        "reports_kept": len(kept),
        "unknown_hulls": 0,
    }
    return builds, vessels, sorties, kept, stats


def _load_review_history(data_dir, reports):
    """Assessments recorded before the scenario starts (review_history.csv, made by
    tools/make_review_history.py). Every row must name a kept report and be a valid, non-software
    confirmation after the report was filed. Raises before any db change otherwise."""
    rows = _read_csv(data_dir, REVIEW_HISTORY)
    by_id = {r["report_id"]: r for r in reports}
    problems, out = [], []
    for row in rows:
        rid = row["report_id"]
        report = by_id.get(rid)
        if report is None:
            problems.append(f"{rid}: not a kept fault report")
            continue
        if row["subsystem"] not in SUBSYSTEMS:
            problems.append(f"{rid}: subsystem {row['subsystem']!r}")
        if row["severity"] not in ("1", "2", "3", "4"):
            problems.append(f"{rid}: severity {row['severity']!r}")
        if row["software_cause"] != "false":
            problems.append(f"{rid}: a pre-reviewed report must be closed without a software cause")
        if not row["rationale"].strip():
            problems.append(f"{rid}: empty rationale")
        if not row["confirmed_at"] >= report["reported_at"]:
            problems.append(f"{rid}: confirmed before it was filed")
        out.append((row["subsystem"], int(row["severity"]) if row["severity"].isdigit() else None,
                    row["rationale"].strip(), row["confirmed_at"], rid))
    if problems:
        raise ValueError(f"{REVIEW_HISTORY} is invalid: " + "; ".join(problems))
    return out


def ensure_eval_tables(conn):
    conn.executescript(EVAL_SCHEMA)


def _columns(conn):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"
                                         " AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in tables}


def schema_current(db_path=DB_PATH) -> bool:
    """True if the db has every table and column this code expects (object, support and eval tables).
    An ontology.db built by an older version is rebuilt by the app on start (eval rows are kept)."""
    import sqlite3
    if not os.path.exists(db_path):
        return False
    expected = sqlite3.connect(":memory:")
    for stmt in (OBJECT_SCHEMA + EVAL_SCHEMA).split(";"):
        if stmt.strip():
            expected.execute(stmt)
    want = _columns(expected)
    have = _columns(connect(db_path))
    return all(have.get(t) == cols for t, cols in want.items())


def build_db(db_path=DB_PATH, data_dir=".") -> dict:
    """Rebuild object and support tables; keep eval tables. Returns cleaning stats."""
    builds, vessels, sorties, reports, stats = _load_inputs(data_dir)
    history = _load_review_history(data_dir, reports)
    stats["reports_prereviewed"] = len(history)
    incoming = sorted(r["report_id"] for r in reports if r["report_id"] in INCOMING_REPORTS)

    conn = connect(db_path)
    conn.isolation_level = None  # explicit transaction below
    try:
        conn.execute("BEGIN")
        for table in DROP_ORDER:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        for stmt in OBJECT_SCHEMA.split(";"):
            if stmt.strip():
                conn.execute(stmt)
        for stmt in EVAL_SCHEMA.split(";"):
            if stmt.strip():
                conn.execute(stmt)

        conn.executemany(
            "INSERT INTO software_build (version, release_date, components_changed, release_notes) VALUES (?, ?, ?, ?)",
            [(b["version"], b["release_date"], b["components_changed"], b["release_notes"]) for b in builds],
        )
        conn.executemany(
            "INSERT INTO vessel VALUES (?, ?, ?, ?, ?, ?)",
            [
                (v["hull_id"], v["class"], v["detachment"], v["build_version"], v["status"],
                 int(v["comms_dropouts_7d"]))
                for v in vessels
            ],
        )
        for table, keep in (("fault_report", lambda rid: rid not in INCOMING_REPORTS),
                            ("incoming_report", lambda rid: rid in INCOMING_REPORTS)):
            conn.executemany(
                f"INSERT INTO {table} (report_id, reported_at, hull_raw, hull_id, reporter_role, narrative)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (r["report_id"], r["reported_at"], r["hull_raw"], r["hull_id"], r["reporter_role"], r["narrative"])
                    for r in sorted(reports, key=lambda r: r["report_id"]) if keep(r["report_id"])
                ],
            )
        conn.executemany(
            "INSERT INTO sortie VALUES (?, ?, ?, ?, ?, ?, ?, 'Covered')",
            [
                (s["sortie_id"], s["date"], s["required_class"], s["operating_area"], int(s["priority"]),
                 int(s["sea_state"]), s["assigned_hull_id"])
                for s in sorties
            ],
        )
        conn.executemany(
            "UPDATE fault_report SET subsystem = ?, severity = ?, software_cause = 0, rationale = ?,"
            " review_status = 'Confirmed', confirmed_at = ? WHERE report_id = ?",
            history,
        )
        conn.execute("INSERT INTO scenario_clock VALUES (?)", (datetime.now().isoformat(timespec="seconds"),))
        conn.executemany(
            "INSERT INTO cleaning_stat VALUES (?, ?, ?)",
            [
                ("reports_read", stats["reports_read"], None),
                ("spellings_normalized", stats["spellings_normalized"], None),
                ("duplicates_removed", stats["duplicates_removed"], ", ".join(stats["removed_ids"])),
                ("reports_kept", stats["reports_kept"], None),
                ("unknown_hulls", stats["unknown_hulls"], None),
                ("reports_prereviewed", stats["reports_prereviewed"],
                 "Confirmed before the scenario starts (review_history.csv)"),
                ("reports_incoming", len(incoming), ", ".join(incoming) + " (arrives with Receive new report)"
                 if incoming else None),
            ],
        )
        bad_links = conn.execute("PRAGMA foreign_key_check").fetchall()
        if bad_links:
            raise ValueError(f"Foreign key check failed: {[tuple(r) for r in bad_links]}")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    return stats


def main():
    stats = build_db()
    print(f"Built {DB_PATH}")
    print(f"  reports read:          {stats['reports_read']}")
    print(f"  spellings normalized:  {stats['spellings_normalized']}")
    print(f"  duplicates removed:    {stats['duplicates_removed']} ({', '.join(stats['removed_ids'])})")
    print(f"  reports kept:          {stats['reports_kept']}")
    print(f"  unknown hulls:         {stats['unknown_hulls']}")
    print(f"  pre-reviewed:          {stats['reports_prereviewed']} (Confirmed from {REVIEW_HISTORY})")
    conn = connect()
    for table in ["vessel", "software_build", "fault_report", "sortie", "hold_decision"]:
        n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"  {table:<15} {n} rows")
    conn.close()


if __name__ == "__main__":
    main()
