"""Story realism (Batch A.5 item 5): older reports start reviewed, the three earlier sightings of the 4.3.0 fault
were each closed as a one-off, and audit timestamps use the scenario clock."""
import csv
import os
import shutil
import sys

import pytest

import actions
import ai
import config
import pipeline
import queries
from conftest import ROOT
from test_queries import confirm_r0060
from test_related import GOOD3, PLANTED

sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_review_history  # noqa: E402

CUTOFF = "2026-12-08T22:15"  # 72 hours before R-0060


def test_older_reports_start_confirmed(conn):
    rows = [dict(r) for r in conn.execute("SELECT * FROM fault_report ORDER BY reported_at")]
    confirmed = [r for r in rows if r["review_status"] == "Confirmed"]
    assert len(confirmed) == 53
    assert {r["report_id"] for r in rows if r["reported_at"] < CUTOFF} <= {r["report_id"] for r in confirmed}
    assert [r["report_id"] for r in rows if r["review_status"] == "Unreviewed"] == ["R-0056", "R-0057", "R-0058", "R-0060"]
    for r in confirmed:
        assert r["software_cause"] == 0 and r["implicated_build"] is None and r["proposal_json"] is None
        assert r["subsystem"] in config.SUBSYSTEMS and 1 <= r["severity"] <= 4 and r["rationale"]
        assert r["reported_at"] <= r["confirmed_at"] < "2026-12-11T22:15"
    assert queries.implicated_builds(conn=conn) == set()
    assert queries.confirmed_software_reports(conn=conn) == []
    assert queries.same_symptom_links(conn=conn) == []


def test_the_earlier_sightings_were_each_closed_as_one_offs(conn):
    got = {rid: (r["subsystem"], r["severity"], r["software_cause"], r["implicated_build"])
           for rid in ("R-0042", "R-0050", "R-0055") for r in [queries.get_report(rid, conn=conn)]}
    assert got == {"R-0042": ("Autonomy", 2, 0, None), "R-0050": ("Autonomy", 3, 0, None),
                   "R-0055": ("Comms", 2, 0, None)}
    assert queries.get_report("R-0032", conn=conn)["confirmed_at"] > queries.get_report("R-0034", conn=conn)["reported_at"]


def test_review_history_file_is_what_the_generator_makes():
    with open(os.path.join(ROOT, "review_history.csv"), newline="", encoding="utf-8") as f:
        stored = list(csv.DictReader(f))
    made = [{k: str(v) for k, v in r.items()} for r in make_review_history.build_rows()]
    assert stored == made


def test_invalid_review_history_fails_the_build(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    for name in ["vessels.csv", "software_builds.csv", "sorties.csv", "fault_reports.csv", "review_history.csv"]:
        shutil.copy(os.path.join(ROOT, name), data / name)
    text = (data / "review_history.csv").read_text().replace("R-0042,Autonomy,2,false", "R-0042,Autonomy,2,true")
    (data / "review_history.csv").write_text(text)
    with pytest.raises(ValueError, match="R-0042: a pre-reviewed report must be closed without a software cause"):
        pipeline.build_db(db_path=str(tmp_path / "x.db"), data_dir=str(data))
    assert not os.path.exists(tmp_path / "x.db") or not pipeline.schema_current(str(tmp_path / "x.db"))


def test_function3_candidates_include_already_confirmed_reports(conn):
    confirm_r0060(conn)
    statuses = {r["report_id"]: r["review_status"] for r in queries.build_reports("R-0060", conn=conn)}
    assert all(statuses[rid] == "Confirmed" for rid in PLANTED)
    client = __import__("test_ai").FakeClient(GOOD3)
    ai.find_related("R-0060", client=client, conn=conn)
    listed = [l.split()[1] for l in client.calls[0]["messages"][0]["content"].splitlines() if l.startswith("- ")]
    assert PLANTED <= set(listed) and len(listed) == 16
    # A report closed as a one-off can still be linked; its own assessment is left as it was.
    actions.confirm_related_link("R-0060", "R-0050", conn=conn)
    assert queries.get_report("R-0050", conn=conn)["software_cause"] == 0


def test_audit_timestamps_use_the_scenario_clock(conn):
    now = queries.scenario_now(conn=conn)
    assert now.startswith("2026-12-12T19:0")
    confirm_r0060(conn)
    ai.find_related("R-0060", client=__import__("test_ai").FakeClient(GOOD3), conn=conn)
    actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    actions.apply_hold("USV-03", "R-0060", "SS5", "Manual", conn=conn)
    actions.lift_hold("USV-03", "checked", "CO (demo)", conn=conn)
    actions.clear_build("4.3.0", "fixed", "CO (demo)", conn=conn)
    stamps = [queries.get_report("R-0060", conn=conn)["confirmed_at"],
              queries.same_symptom_links("R-0060", conn=conn)[0]["decided_at"],
              queries.hold_decisions("R-0060", conn=conn)[0]["decided_at"],
              queries.hold_decisions("R-0060", conn=conn)[0]["lifted_at"],
              queries.get_build("4.3.0", conn=conn)["cleared_at"],
              queries.get_related("R-0060", conn=conn)["created_at"]]
    stamps += [r[0] for r in conn.execute("SELECT created_at FROM ai_log")]
    assert all(s.startswith("2026-12-12T") and s >= "2026-12-12T19:00:00" for s in stamps), stamps


def test_reset_restarts_the_scenario_clock(db_path):
    c = config.connect(db_path)
    c.execute("UPDATE scenario_clock SET started_wall = '2000-01-01T00:00:00'")  # pretend a long session
    c.commit()
    assert queries.scenario_now(conn=c) > "2026-12-13"
    c.close()
    pipeline.build_db(db_path=db_path, data_dir=ROOT)
    c = config.connect(db_path)
    assert queries.scenario_now(conn=c).startswith("2026-12-12T19:0")
    c.close()
