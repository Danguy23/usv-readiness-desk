import pytest

import actions
import queries
from actions import ActionError
from test_queries import R0060_FIELDS, confirm_r0060

NON_SOFTWARE = {"subsystem": "Propulsion", "severity": 2, "software_cause": False, "rationale": "Overtemp."}


def snapshot(conn):
    return (
        [tuple(r) for r in conn.execute("SELECT * FROM vessel ORDER BY hull_id")],
        [tuple(r) for r in conn.execute("SELECT * FROM sortie ORDER BY sortie_id")],
        [tuple(r) for r in conn.execute("SELECT * FROM hold_decision ORDER BY decision_id")],
        [tuple(r) for r in conn.execute("SELECT * FROM fault_report ORDER BY report_id")],
    )


# ---------------------------------------------------------------- confirm

def test_confirm_software_sets_implicated_build(conn):
    out = confirm_r0060(conn)
    assert out == {"report_id": "R-0060", "review_status": "Confirmed", "implicated_build": "4.3.0"}
    row = queries.get_report("R-0060", conn=conn)
    assert row["review_status"] == "Confirmed" and row["confirmed_at"]
    assert (row["subsystem"], row["severity"], row["software_cause"]) == ("Autonomy", 3, 1)


def test_confirm_non_software_leaves_build_null(conn):
    out = actions.confirm_assessment("R-0058", dict(NON_SOFTWARE), conn=conn)
    assert out["implicated_build"] is None
    assert queries.get_report("R-0058", conn=conn)["implicated_build"] is None


@pytest.mark.parametrize(
    "change",
    [
        {"subsystem": "Engine"},
        {"severity": 0},
        {"severity": 5},
        {"severity": "3"},
        {"severity": True},
        {"software_cause": "true"},
        {"software_cause": 1},
        {"rationale": "   "},
        {"extra": "x"},
    ],
)
def test_confirm_rejects_bad_fields(conn, change):
    before = snapshot(conn)
    with pytest.raises(ActionError):
        actions.confirm_assessment("R-0060", {**R0060_FIELDS, **change}, conn=conn)
    assert snapshot(conn) == before


def test_confirm_rejects_missing_field(conn):
    fields = dict(R0060_FIELDS)
    del fields["rationale"]
    with pytest.raises(ActionError):
        actions.confirm_assessment("R-0060", fields, conn=conn)


def test_confirm_twice_rejected(conn):
    confirm_r0060(conn)
    with pytest.raises(ActionError, match="already Confirmed"):
        confirm_r0060(conn)


def test_confirm_unknown_report(conn):
    with pytest.raises(ActionError, match="not found"):
        actions.confirm_assessment("R-9999", dict(R0060_FIELDS), conn=conn)


# ---------------------------------------------------------------- hold

def test_hold_uncovers_only_tomorrows_sortie(conn):
    confirm_r0060(conn)
    out = actions.apply_hold("USV-03", "R-0060", "SS5 offshore tomorrow", "AI", conn=conn)
    assert out["hull_id"] == "USV-03" and out["sorties_uncovered"] == ["S-005"]
    assert queries.get_vessel("USV-03", conn=conn)["status"] == "Held"
    s005 = queries.get_sortie("S-005", conn=conn)
    assert s005["coverage_status"] == "Uncovered" and s005["assigned_hull_id"] == "USV-03"
    uncovered = [r[0] for r in conn.execute("SELECT sortie_id FROM sortie WHERE coverage_status = 'Uncovered'")]
    assert uncovered == ["S-005"]
    d = queries.hold_decisions("R-0060", conn=conn)[0]
    assert (d["hull_id"], d["outcome"], d["source"]) == ("USV-03", "Accepted", "AI")


def test_hold_leaves_past_sorties_untouched(conn):
    # USV-07 flew S-001 and S-002 (past) and has nothing tomorrow.
    confirm_r0060(conn)
    out = actions.apply_hold("USV-07", "R-0060", "Same fault seen on R-0050", "Manual", conn=conn)
    assert out["sorties_uncovered"] == []
    for sid in ("S-001", "S-002"):
        assert queries.get_sortie(sid, conn=conn)["coverage_status"] == "Covered"


def test_hold_on_reporting_hull(conn):
    confirm_r0060(conn)
    out = actions.apply_hold("USV-11", "R-0060", "Reporting hull", "Manual", conn=conn)
    assert out["sorties_uncovered"] == []
    assert queries.fleet_status_counts(conn=conn) == {"Ready": 11, "Held": 1}


def test_hold_fails_on_unconfirmed_report(conn):
    with pytest.raises(ActionError, match="not a Confirmed software-cause"):
        actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)


def test_hold_fails_on_non_software_report(conn):
    actions.confirm_assessment("R-0058", dict(NON_SOFTWARE), conn=conn)
    with pytest.raises(ActionError, match="not a Confirmed software-cause"):
        actions.apply_hold("USV-04", "R-0058", "x", "Manual", conn=conn)


@pytest.mark.parametrize(
    "hull,reason,source,match",
    [
        ("USV-02", "x", "Manual", "not implicated build"),
        ("USV-03", "   ", "Manual", "reason is required"),
        ("USV-03", "x", "Robot", "source must be"),
        ("USV-99", "x", "Manual", "not found"),
    ],
)
def test_hold_rule_failures_write_nothing(conn, hull, reason, source, match):
    confirm_r0060(conn)
    before = snapshot(conn)
    with pytest.raises(ActionError, match=match):
        actions.apply_hold(hull, "R-0060", reason, source, conn=conn)
    assert snapshot(conn) == before


def test_hold_fails_when_already_held(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    # Second confirmed software report on the same build, so only the Held rule can fail.
    actions.confirm_assessment("R-0057", {**R0060_FIELDS, "severity": 2}, conn=conn)  # USV-12, also 4.3.0
    with pytest.raises(ActionError, match="already Held"):
        actions.apply_hold("USV-03", "R-0057", "x", "Manual", conn=conn)


def test_hold_fails_on_duplicate_decision(conn):
    confirm_r0060(conn)
    actions.reject_hold("USV-05", "R-0060", "Harbor, SS1", conn=conn)
    with pytest.raises(ActionError, match="already has a decision"):
        actions.apply_hold("USV-05", "R-0060", "changed my mind", "Manual", conn=conn)


# ---------------------------------------------------------------- reject

def test_reject_blank_reason_fails(conn):
    confirm_r0060(conn)
    with pytest.raises(ActionError, match="reason is required"):
        actions.reject_hold("USV-05", "R-0060", "  ", conn=conn)


def test_reject_leaves_vessel_and_sorties(conn):
    confirm_r0060(conn)
    vessels, sorties, _, _ = snapshot(conn)
    out = actions.reject_hold("USV-05", "R-0060", "Harbor sortie in SS1", conn=conn)
    assert out["hull_id"] == "USV-05"
    after_vessels, after_sorties, decisions, _ = snapshot(conn)
    assert (after_vessels, after_sorties) == (vessels, sorties)
    d = queries.hold_decisions("R-0060", conn=conn)[0]
    assert (d["outcome"], d["source"], d["reason"]) == ("Rejected", "Manual", "Harbor sortie in SS1")


def test_reject_twice_fails(conn):
    confirm_r0060(conn)
    actions.reject_hold("USV-05", "R-0060", "x", conn=conn)
    with pytest.raises(ActionError, match="already has a decision"):
        actions.reject_hold("USV-05", "R-0060", "y", conn=conn)


# ---------------------------------------------------------------- reassign

def _demo_holds(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "x", "Manual", conn=conn)


@pytest.mark.parametrize(
    "sortie,hull,match",
    [
        ("S-006", "USV-09", "Held"),
        ("S-005", "USV-10", "needs Class A"),
        ("S-005", "USV-05", "implicated build 4.3.0"),
        ("S-005", "USV-01", "already assigned to S-008"),
        ("S-006", "USV-10", "already assigned to S-012"),
    ],
)
def test_reassign_rule_failures(conn, sortie, hull, match):
    _demo_holds(conn)
    before = snapshot(conn)
    with pytest.raises(ActionError, match=match):
        actions.reassign_sortie(sortie, hull, conn=conn)
    assert snapshot(conn) == before


def test_reassign_success_sets_covered(conn):
    _demo_holds(conn)
    out = actions.reassign_sortie("S-005", "USV-02", conn=conn)
    assert out == {"sortie_id": "S-005", "previous_hull_id": "USV-03", "new_hull_id": "USV-02"}
    s = queries.get_sortie("S-005", conn=conn)
    assert (s["assigned_hull_id"], s["coverage_status"]) == ("USV-02", "Covered")


# ---------------------------------------------------------------- scripted demo

def test_scripted_demo_end_state(conn):
    """The README demo script end to end, without the UI (the AI steps use fake replies)."""
    from test_ai import ALL5, FakeClient, exposure_reply
    from test_related import GOOD3
    import ai

    confirm_r0060(conn)
    assert queries.get_report("R-0060", conn=conn)["implicated_build"] == "4.3.0"

    # Find related: the AI proposes R-0042, R-0050 (USV-07) and R-0055 (USV-11); a person confirms each.
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    assert set(queries.get_related("R-0060", conn=conn)["proposals"]) == {"R-0042", "R-0050", "R-0055"}
    for rid in ("R-0042", "R-0050", "R-0055"):
        actions.confirm_related_link("R-0060", rid, conn=conn)
    ai.explain_exposure("R-0060", client=FakeClient(exposure_reply(ALL5)), conn=conn)

    actions.apply_hold("USV-11", "R-0060", "Reporting hull: nav froze at the satcom switchover", "Manual", conn=conn)
    actions.apply_hold("USV-07", "R-0060", "Same fault twice (R-0042, R-0050)", "Manual", conn=conn)
    actions.apply_hold("USV-03", "R-0060", "Offshore Box A in SS5 tomorrow", "AI", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "Offshore Box B in SS5 tomorrow", "AI", conn=conn)
    actions.reject_hold("USV-05", "R-0060", "Harbor sortie in SS1, LOS link the whole way", conn=conn)
    assert queries.fleet_status_counts(conn=conn) == {"Ready": 8, "Held": 4}
    uncovered = [s["sortie_id"] for s in queries.sorties_on(conn=conn) if s["coverage_status"] == "Uncovered"]
    assert sorted(uncovered) == ["S-005", "S-006"]

    assert [h["hull_id"] for h in queries.hull_eligibility("S-005", conn=conn) if h["eligible"]] == ["USV-02"]
    actions.reassign_sortie("S-005", "USV-02", conn=conn)
    s006 = {h["hull_id"]: h["reason"] for h in queries.hull_eligibility("S-006", conn=conn)}
    assert not any(h["eligible"] for h in queries.hull_eligibility("S-006", conn=conn))
    assert "Held" in s006["USV-09"] and "Held" in s006["USV-11"]
    assert "S-012" in s006["USV-10"] and "implicated build 4.3.0" in s006["USV-12"]

    links = [(l["related_id"], l["outcome"]) for l in queries.same_symptom_links("R-0060", conn=conn)]
    assert links == [("R-0042", "Confirmed"), ("R-0050", "Confirmed"), ("R-0055", "Confirmed")]
    decisions = {(d["hull_id"], d["outcome"]) for d in queries.hold_decisions(conn=conn)}
    assert decisions == {("USV-11", "Accepted"), ("USV-07", "Accepted"), ("USV-03", "Accepted"),
                         ("USV-09", "Accepted"), ("USV-05", "Rejected")}
    held = {v["hull_id"] for v in queries.fleet(conn=conn) if v["status"] == "Held"}
    assert held == {"USV-03", "USV-07", "USV-09", "USV-11"}
    tomorrow = {s["sortie_id"]: s for s in queries.sorties_on(conn=conn)}
    assert len(tomorrow) == 8
    assert [sid for sid, s in tomorrow.items() if s["coverage_status"] == "Uncovered"] == ["S-006"]
    assert sum(s["coverage_status"] == "Covered" for s in tomorrow.values()) == 7
    assert tomorrow["S-005"]["assigned_hull_id"] == "USV-02"
    assert (tomorrow["S-007"]["assigned_hull_id"], tomorrow["S-007"]["coverage_status"]) == ("USV-05", "Covered")
    # Neither new hold uncovered a sortie: USV-07 and USV-11 have none tomorrow.
