"""Decision lifecycle (review issue 2, minimum): decided_by, lift_hold, build status and clear_build."""
import pytest

import actions
import queries
from actions import ActionError
from test_actions import snapshot
from test_queries import R0060_FIELDS, confirm_r0060


def test_confirm_marks_the_build_implicated(conn):
    assert queries.get_build("4.3.0", conn=conn)["status"] is None
    actions.confirm_assessment("R-0058", {"subsystem": "Propulsion", "severity": 2, "software_cause": False,
                                          "rationale": "Overtemp."}, conn=conn)
    assert queries.get_build("4.1.0", conn=conn)["status"] is None  # not a software cause
    confirm_r0060(conn)
    assert queries.get_build("4.3.0", conn=conn)["status"] == "Implicated"
    assert queries.implicated_builds(conn=conn) == {"4.3.0"}


def test_decided_by_defaults_and_is_recorded(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "SS5", "AI", conn=conn)
    actions.reject_hold("USV-05", "R-0060", "Harbor", decided_by="CO (demo)", conn=conn)
    by_hull = {d["hull_id"]: d for d in queries.hold_decisions("R-0060", conn=conn)}
    assert by_hull["USV-03"]["decided_by"] == "OPSO (demo)"
    assert by_hull["USV-05"]["decided_by"] == "CO (demo)"
    with pytest.raises(ActionError, match="Decided by is required"):
        actions.apply_hold("USV-09", "R-0060", "SS5", "Manual", decided_by="  ", conn=conn)


def test_lift_hold_returns_the_hull_and_its_sortie(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "SS5", "AI", conn=conn)
    assert queries.get_sortie("S-005", conn=conn)["coverage_status"] == "Uncovered"
    out = actions.lift_hold("USV-03", "Handoff logs clean after inspection", "CO (demo)", conn=conn)
    assert out["sorties_covered"] == ["S-005"] and len(out["decisions_lifted"]) == 1
    assert queries.get_vessel("USV-03", conn=conn)["status"] == "Ready"
    s = queries.get_sortie("S-005", conn=conn)
    assert (s["assigned_hull_id"], s["coverage_status"]) == ("USV-03", "Covered")
    d = queries.hold_decisions("R-0060", conn=conn)[0]
    assert (d["outcome"], d["lifted_by"], d["lift_reason"]) == ("Accepted", "CO (demo)",
                                                                "Handoff logs clean after inspection")
    assert d["lifted_at"]
    # The decision stays one per (hull, report): the hull is not held again for R-0060.
    with pytest.raises(ActionError, match="already has a decision"):
        actions.apply_hold("USV-03", "R-0060", "again", "Manual", conn=conn)


def test_lift_hold_leaves_a_reassigned_sortie_alone(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "SS5", "AI", conn=conn)
    actions.reassign_sortie("S-005", "USV-02", conn=conn)
    assert actions.lift_hold("USV-03", "cleared", "CO (demo)", conn=conn)["sorties_covered"] == []
    assert queries.get_sortie("S-005", conn=conn)["assigned_hull_id"] == "USV-02"


@pytest.mark.parametrize("hull,reason,who,match", [
    ("USV-03", "x", "CO (demo)", "USV-03 is not Held"),
    ("USV-99", "x", "CO (demo)", "not found"),
    ("USV-09", " ", "CO (demo)", "A reason is required"),
    ("USV-09", "x", "", "Decided by is required"),
])
def test_lift_hold_rule_failures_write_nothing(conn, hull, reason, who, match):
    confirm_r0060(conn)
    actions.apply_hold("USV-09", "R-0060", "SS5", "AI", conn=conn)
    before = snapshot(conn)
    with pytest.raises(ActionError, match=match):
        actions.lift_hold(hull, reason, who, conn=conn)
    assert snapshot(conn) == before


def test_clear_build_lifts_remaining_holds_and_frees_its_hulls(conn):
    confirm_r0060(conn)
    for hull in ("USV-03", "USV-09", "USV-11"):
        actions.apply_hold(hull, "R-0060", "precaution", "Manual", conn=conn)
    actions.lift_hold("USV-11", "Reporting hull inspected", "CO (demo)", conn=conn)
    assert not any(h["eligible"] for h in queries.hull_eligibility("S-006", conn=conn))

    out = actions.clear_build("4.3.0", "Program office confirmed a ground-side fix", "CO (demo)", conn=conn)
    assert out == {"version": "4.3.0", "hulls_lifted": ["USV-03", "USV-09"], "sorties_covered": ["S-005", "S-006"]}
    b = queries.get_build("4.3.0", conn=conn)
    assert (b["status"], b["cleared_by"]) == ("Cleared", "CO (demo)")
    assert queries.fleet_status_counts(conn=conn) == {"Ready": 12, "Held": 0}
    assert queries.implicated_builds(conn=conn) == set()
    lifted = {d["hull_id"]: d["lift_reason"] for d in queries.hold_decisions("R-0060", conn=conn)}
    assert lifted["USV-03"] == "Build 4.3.0 cleared: Program office confirmed a ground-side fix"
    assert lifted["USV-11"] == "Reporting hull inspected"  # lifted earlier, kept as it was
    # 4.3.0 hulls are no longer blocked from reassignment by the build rule.
    assert queries.hull_eligibility_for("S-006", "USV-12", conn=conn)["eligible"]
    # No new hold decisions against a cleared build; clearing twice fails.
    with pytest.raises(ActionError, match="was cleared"):
        actions.apply_hold("USV-05", "R-0060", "x", "Manual", conn=conn)
    with pytest.raises(ActionError, match="already Cleared"):
        actions.clear_build("4.3.0", "again", "CO (demo)", conn=conn)


def test_a_new_software_report_implicates_a_cleared_build_again(conn):
    confirm_r0060(conn)
    actions.clear_build("4.3.0", "fixed", "CO (demo)", conn=conn)
    actions.confirm_assessment("R-0057", dict(R0060_FIELDS), conn=conn)  # USV-12, also on 4.3.0
    b = queries.get_build("4.3.0", conn=conn)
    assert (b["status"], b["cleared_at"]) == ("Implicated", None)


@pytest.mark.parametrize("version,reason,who,match", [
    ("4.2.0", "x", "CO (demo)", "Build 4.2.0 is not Implicated"),
    ("9.9.9", "x", "CO (demo)", "not found"),
    ("4.3.0", "", "CO (demo)", "A reason is required"),
    ("4.3.0", "x", " ", "Decided by is required"),
])
def test_clear_build_rule_failures_write_nothing(conn, version, reason, who, match):
    confirm_r0060(conn)
    before = snapshot(conn), queries.get_build("4.3.0", conn=conn)
    with pytest.raises(ActionError, match=match):
        actions.clear_build(version, reason, who, conn=conn)
    assert (snapshot(conn), queries.get_build("4.3.0", conn=conn)) == before
