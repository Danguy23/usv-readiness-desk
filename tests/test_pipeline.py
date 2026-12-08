import csv
import os
import shutil
import sqlite3

import pytest

import config
import pipeline
from conftest import ROOT


@pytest.mark.parametrize(
    "raw,expected",
    [("07", "USV-07"), ("Hull 7", "USV-07"), ("USV-07", "USV-07"), ("Hull 11", "USV-11")],
)
def test_normalize_hull(raw, expected):
    assert pipeline.normalize_hull(raw) == expected


def test_normalize_hull_without_digits_raises():
    with pytest.raises(ValueError):
        pipeline.normalize_hull("Hull")


def _raw_reports():
    with open(os.path.join(ROOT, "fault_reports.csv"), newline="") as f:
        rows = list(csv.DictReader(f))
    return [
        {
            "report_id": r["report_id"],
            "reported_at": r["timestamp"],
            "hull_id": pipeline.normalize_hull(r["hull_raw"]),
            "narrative": r["narrative"],
        }
        for r in rows
    ]


def test_dedup_removes_exactly_four_and_keeps_week_apart_pair():
    kept, removed = pipeline.drop_duplicates(_raw_reports())
    assert sorted(r["report_id"] for r in removed) == ["R-0007", "R-0017", "R-0020", "R-0059"]
    kept_ids = {r["report_id"] for r in kept}
    assert {"R-0028", "R-0039"} <= kept_ids
    assert {"R-0006", "R-0016", "R-0019", "R-0058"} <= kept_ids


def test_stats_and_row_counts(fresh_db_path):
    stats = pipeline.build_db(db_path=fresh_db_path, data_dir=ROOT)
    assert (stats["reports_read"], stats["spellings_normalized"], stats["duplicates_removed"],
            stats["reports_kept"], stats["unknown_hulls"]) == (61, 34, 4, 57, 0)
    conn = config.connect(fresh_db_path)
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ["vessel", "software_build", "fault_report", "incoming_report", "sortie", "hold_decision"]}
    # R-0060 is kept but not yet received: it waits in incoming_report until Receive new report.
    assert counts == {"vessel": 12, "software_build": 4, "fault_report": 56, "incoming_report": 1, "sortie": 12,
                      "hold_decision": 0}
    stored = {r["stat"]: (r["value"], r["detail"]) for r in conn.execute("SELECT * FROM cleaning_stat")}
    assert stored["duplicates_removed"] == (4, "R-0007, R-0017, R-0020, R-0059")
    assert stored["reports_incoming"] == (1, "R-0060 (arrives with Receive new report)")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_planted_narratives_present(conn):
    with open(os.path.join(ROOT, "seeds.txt")) as f:
        planted = [line.split("|", 1)[1].strip() for line in f if line.startswith("PLANTED")]
    assert len(planted) == 4
    narratives = {r["narrative"] for r in conn.execute("SELECT narrative FROM fault_report")}
    for text in planted:
        assert text in narratives


def test_unknown_hull_fails_build(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for name in ["vessels.csv", "software_builds.csv", "sorties.csv", "fault_reports.csv"]:
        shutil.copy(os.path.join(ROOT, name), data / name)
    with open(data / "fault_reports.csv", "a", newline="") as f:
        csv.writer(f).writerow(["R-9999", "2026-12-11T23:00", "Hull 13", "Operator", "test"])
    with pytest.raises(ValueError, match="R-9999"):
        pipeline.build_db(db_path=str(tmp_path / "x.db"), data_dir=str(data))


def test_rebuild_is_deterministic_and_keeps_eval_rows(fresh_db_path):
    db_path = fresh_db_path
    conn = sqlite3.connect(db_path)
    before = list(conn.iterdump())
    conn.execute(
        "INSERT INTO eval_run (started_at, model, runs_per_report, runs_passed, runs_total, run_pass_rate,"
        " reports_passed, reports_total, report_pass_rate) VALUES ('t', 'm', 3, 30, 30, 1, 10, 10, 1)"
    )
    conn.execute(
        "INSERT INTO eval_result (run_id, report_id, run_number, subsystem_ok, severity_ok,"
        " software_cause_ok, passed) VALUES (1, 'R-0002', 1, 1, 1, 1, 1)"
    )
    conn.commit()
    conn.close()

    pipeline.build_db(db_path=db_path, data_dir=ROOT)

    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM eval_run").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM eval_result").fetchone()[0] == 1
    after = list(conn.iterdump())
    conn.close()

    def object_lines(dump):
        return [line for line in dump
                if "eval_run" not in line and "eval_result" not in line and "sqlite_sequence" not in line
                and "scenario_clock" not in line]  # the clock restarts on every build

    assert object_lines(after) == object_lines(before)
    # 4 builds + 12 vessels + 56 reports + 1 incoming report + 12 sorties + 7 cleaning stats
    assert sum(line.startswith("INSERT") for line in object_lines(before)) == 92  # with the reports_incoming stat


def test_foreign_keys_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE vessel SET build_version = '9.9.9' WHERE hull_id = 'USV-01'")


def test_schema_current_detects_an_older_db(db_path, tmp_path):
    assert pipeline.schema_current(db_path)
    assert not pipeline.schema_current(str(tmp_path / "missing.db"))
    c = config.connect(db_path)
    c.execute("INSERT INTO eval_run (started_at, model, runs_per_report, runs_passed, runs_total, run_pass_rate,"
              " reports_passed, reports_total, report_pass_rate) VALUES ('t', 'm', 3, 1, 1, 1.0, 1, 1, 1.0)")
    c.execute("ALTER TABLE hold_decision DROP COLUMN lift_reason")  # as built by an older version
    c.commit()
    c.close()
    assert not pipeline.schema_current(db_path)
    pipeline.build_db(db_path=db_path, data_dir=ROOT)  # what the app does on start in that case
    assert pipeline.schema_current(db_path)
    c = config.connect(db_path)
    assert c.execute("SELECT COUNT(*) FROM eval_run").fetchone()[0] == 1  # eval rows kept
    c.close()
