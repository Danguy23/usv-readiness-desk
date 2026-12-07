import pytest

import actions
import queries

R0060_FIELDS = {
    "subsystem": "Autonomy",
    "severity": 3,
    "software_cause": True,
    "rationale": "Nav froze at the comms switchover and recovered after an autonomy restart.",
}


def confirm_r0060(conn):
    return actions.confirm_assessment("R-0060", dict(R0060_FIELDS), conn=conn)


def test_review_queue_newest_first(conn):
    # Only the last 72 hours before R-0060 are waiting: older reports and R-0055 were reviewed at the time.
    queue = queries.review_queue(conn=conn)
    assert [r["report_id"] for r in queue] == ["R-0060", "R-0058", "R-0057", "R-0056"]
    times = [r["reported_at"] for r in queue]
    assert times == sorted(times, reverse=True)


def test_prior_reports_r0060(conn):
    ids = [r["report_id"] for r in queries.prior_reports("R-0060", conn=conn)]
    assert sorted(ids) == ["R-0036", "R-0037", "R-0054", "R-0055"]
    assert ids == ["R-0055", "R-0054", "R-0037", "R-0036"]  # newest first


def test_exposed_hulls_r0060(conn):
    confirm_r0060(conn)
    hulls = queries.compute_exposed_hulls("R-0060", conn=conn)
    by_id = {h["hull_id"]: h for h in hulls}
    assert list(by_id) == ["USV-03", "USV-05", "USV-07", "USV-09", "USV-12"]
    assert "USV-11" not in by_id
    assert by_id["USV-03"]["sortie_id"] == "S-005"
    assert by_id["USV-05"]["sortie_id"] == "S-007"
    assert by_id["USV-09"]["sortie_id"] == "S-006"
    for hull in ("USV-07", "USV-12"):
        h = by_id[hull]
        assert (h["sortie_id"], h["operating_area"], h["sea_state"], h["priority"]) == (None, None, None, None)
    assert {h: len(by_id[h]["own_reports"]) for h in by_id} == {
        "USV-03": 2, "USV-05": 5, "USV-07": 3, "USV-09": 1, "USV-12": 1,  # USV-05 includes the decoy R-0061
    }
    assert [r["report_id"] for r in by_id["USV-07"]["own_reports"]] == ["R-0050", "R-0047", "R-0042"]
    assert "already_reported" not in by_id["USV-07"]


def test_exposed_hulls_requires_confirmed_software_report(conn):
    with pytest.raises(queries.QueryError):
        queries.compute_exposed_hulls("R-0060", conn=conn)  # Unreviewed
    actions.confirm_assessment(
        "R-0058",
        {"subsystem": "Propulsion", "severity": 2, "software_cause": False, "rationale": "Thruster overtemp."},
        conn=conn,
    )
    with pytest.raises(queries.QueryError):
        queries.compute_exposed_hulls("R-0058", conn=conn)  # Confirmed, not software


def test_implicated_builds(conn):
    assert queries.implicated_builds(conn=conn) == set()
    confirm_r0060(conn)
    assert queries.implicated_builds(conn=conn) == {"4.3.0"}


def test_eligibility_after_demo_holds(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "Offshore SS5 tomorrow", "Manual", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "Offshore SS5 tomorrow", "Manual", conn=conn)

    s005 = queries.hull_eligibility("S-005", conn=conn)
    assert [h["hull_id"] for h in s005 if h["eligible"]] == ["USV-02"]
    assert all(h["vessel_class"] == "Class A" for h in s005)

    s006 = {h["hull_id"]: h for h in queries.hull_eligibility("S-006", conn=conn)}
    assert list(s006) == ["USV-09", "USV-10", "USV-11", "USV-12"]
    assert not any(h["eligible"] for h in s006.values())
    assert "Held" in s006["USV-09"]["reason"]
    assert "S-012" in s006["USV-10"]["reason"]
    assert "implicated build 4.3.0" in s006["USV-11"]["reason"]
    assert "implicated build 4.3.0" in s006["USV-12"]["reason"]


def test_eligibility_reason_order(conn):
    # USV-03 is Held, Class A and on the implicated build: status is reported first.
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "test", "Manual", conn=conn)
    check = queries.hull_eligibility_for("S-006", "USV-03", conn=conn)
    assert not check["eligible"] and "Held" in check["reason"]
    check = queries.hull_eligibility_for("S-006", "USV-05", conn=conn)
    assert "needs Class B" in check["reason"]


def test_fleet_status_counts(conn):
    assert queries.fleet_status_counts(conn=conn) == {"Ready": 12, "Held": 0}
