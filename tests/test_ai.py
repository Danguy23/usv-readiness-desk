import json
from types import SimpleNamespace

import pytest

import ai
import queries
from test_queries import confirm_r0060

GOOD = {"subsystem": "Autonomy", "severity": 3, "software_cause": True,
        "rationale": "Nav froze at the switchover. It recovered after an autonomy restart."}


class FakeClient:
    """Returns the queued replies in order and records every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


def log_rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM ai_log ORDER BY log_id")]


# ---------------------------------------------------------------- prompts

def test_load_prompt_sections_end_with_json_line():
    f1 = ai.load_prompt("Function 1: Assess fault")
    f2 = ai.load_prompt("## Function 2: Explain exposure")
    assert f1.startswith("You are assisting the operations officer")
    assert f1.splitlines()[-1] == '{"subsystem": "...", "severity": 1, "software_cause": true, "rationale": "..."}'
    assert f2.startswith("A fault with a software cause was confirmed")
    assert f2.splitlines()[-1] == (
        '{"hulls": [{"hull_id": "USV-03", "recommendation": "Hold", "reason": "..."}], "clearing_evidence": "..."}'
    )
    assert "## " not in f1 and "Function 2" not in f1


def test_fill_prompt_replaces_placeholders_and_keeps_braces():
    text = ai.fill_prompt(ai.load_prompt(ai.EXPOSURE_HEADING),
                          {"version": "4.3.0", "components_changed": "nav-comms handoff; satcom failover logic"})
    assert "build 4.3.0, which changed: nav-comms handoff; satcom failover logic." in text
    assert "{version}" not in text and "{components_changed}" not in text
    assert '{"hulls": [{"hull_id": "USV-03"' in text


def test_fill_prompt_raises_if_placeholder_remains():
    with pytest.raises(ai.AIError):
        ai.fill_prompt("x {version} {components_changed}", {"version": "{version}", "components_changed": "y"})


# ---------------------------------------------------------------- validation and parsing

def test_validate_assessment_accepts_good():
    assert ai.validate_assessment(dict(GOOD)) == []


@pytest.mark.parametrize(
    "change",
    [
        {"subsystem": "Navigation"},
        {"severity": 0},
        {"severity": 5},
        {"severity": "3"},
        {"severity": 2.5},
        {"software_cause": "true"},
        {"software_cause": 1},
        {"rationale": ""},
        {"rationale": None},
        {"confidence": 0.9},
    ],
)
def test_validate_assessment_rejects_each_bad_field(change):
    assert ai.validate_assessment({**GOOD, **change})


def test_validate_assessment_rejects_non_object():
    assert ai.validate_assessment([GOOD])


def test_parse_reply_strips_enclosing_fence():
    assert ai.parse_reply("  ```json\n" + json.dumps(GOOD) + "\n```  ") == GOOD
    assert ai.parse_reply("```\n" + json.dumps(GOOD) + "\n```") == GOOD
    with pytest.raises(ValueError):
        ai.parse_reply("Here is the JSON: " + json.dumps(GOOD))


# ---------------------------------------------------------------- Function 1

def test_propose_valid_reply(conn):
    client = FakeClient(GOOD)
    assert ai.propose_assessment("R-0060", client=client, conn=conn) == GOOD
    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["model"] == "claude-sonnet-5-5"
    assert call["system"] == ai.load_prompt(ai.ASSESS_HEADING)
    user = call["messages"][0]["content"]
    assert "nav froze right at comms switchover" in user
    assert "Comms dropouts, last 7 days: 6" in user
    for rid in ("R-0036", "R-0037", "R-0054", "R-0055"):
        assert rid in user
    assert queries.get_report("R-0060", conn=conn)["review_status"] == "Unreviewed"  # no write
    assert [r["outcome"] for r in log_rows(conn)] == ["ok"]


def test_propose_bad_then_good_resends_identical_request(conn):
    client = FakeClient("not json at all", GOOD)
    assert ai.propose_assessment("R-0060", client=client, conn=conn) == GOOD
    assert len(client.calls) == 2
    assert client.calls[0] == client.calls[1]
    rows = log_rows(conn)
    assert [(r["attempt"], r["outcome"]) for r in rows] == [(1, "invalid_json"), (2, "ok")]


def test_assess_bad_twice_raises_and_leaves_report_unreviewed(conn):
    client = FakeClient({**GOOD, "software_cause": "true"}, "nope")
    with pytest.raises(ai.AIError):
        ai.assess_fault("R-0060", client=client, conn=conn)
    assert queries.get_report("R-0060", conn=conn)["review_status"] == "Unreviewed"
    assert [r["outcome"] for r in log_rows(conn)] == ["invalid_fields", "invalid_json"]


def test_assess_fault_stores_proposal(conn):
    ai.assess_fault("R-0060", client=FakeClient(GOOD), conn=conn)
    row = queries.get_report("R-0060", conn=conn)
    assert row["review_status"] == "Proposed"
    assert (row["subsystem"], row["severity"], row["software_cause"]) == ("Autonomy", 3, 1)
    assert json.loads(row["proposal_json"]) == GOOD
    assert row["implicated_build"] is None and row["confirmed_at"] is None


def test_assess_fault_refuses_confirmed(conn):
    confirm_r0060(conn)
    client = FakeClient(GOOD)
    with pytest.raises(ai.AIError, match="already Confirmed"):
        ai.assess_fault("R-0060", client=client, conn=conn)
    assert client.calls == []


def test_api_error_counts_as_attempt(conn):
    import anthropic
    import httpx2

    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://example.invalid"))
    client = FakeClient(err, GOOD)
    assert ai.propose_assessment("R-0060", client=client, conn=conn) == GOOD
    assert [r["outcome"] for r in log_rows(conn)] == ["api_error", "ok"]


# ---------------------------------------------------------------- Function 2

def exposure_reply(hulls, clearing="A week of handoffs without nav freezes on 4.3.0 would clear it."):
    return {"hulls": [{"hull_id": h, "recommendation": rec, "reason": f"{h} reason"} for h, rec in hulls],
            "clearing_evidence": clearing}


ALL5 = [("USV-03", "Hold"), ("USV-05", "Monitor"), ("USV-07", "Monitor"), ("USV-09", "Hold"), ("USV-12", "Monitor")]


def test_exposure_user_message_has_no_own_reports(conn):
    confirm_r0060(conn)
    client = FakeClient(exposure_reply(ALL5))
    out = ai.explain_exposure("R-0060", client=client, conn=conn)
    call = client.calls[0]
    user = call["messages"][0]["content"]
    lines = user.splitlines()
    assert lines[:2] == [
        "Confirmed fault pattern:",
        '- R-0060 (confirmed report), USV-11, 2026-12-11, mission S-004, operating area Offshore Box A, sea state 5: '
        '"USV-11 2215 nav froze right at comms switchover to satcom, DIW ~8 min in SS5. cycled autonomy stack remote, '
        'recovered. RTB early, hull and thrusters look fine"']
    assert lines[2:5] == ["Sea states in the pattern: 5. Operating areas in the pattern: Offshore Box A.", "",
                          "Hulls on the same build, with tomorrow's mission:"]
    assert lines[5:] == [
        "USV-03: mission S-005, operating area Offshore Box A, sea state 5",
        "USV-05: mission S-007, operating area Harbor, sea state 1",
        "USV-07: no mission tomorrow",
        "USV-09: mission S-006, operating area Offshore Box B, sea state 5",
        "USV-12: no mission tomorrow",
    ]
    for rid in ("R-0042", "R-0050"):
        narrative = queries.get_report(rid, conn=conn)["narrative"]
        assert narrative not in user and narrative not in call["system"]
        assert rid not in user
    assert "build 4.3.0" in call["system"]
    assert out["dropped"] == [] and out["missing"] == []
    saved = queries.get_exposure("R-0060", conn=conn)
    assert set(saved["recommendations"]) == {h for h, _ in ALL5}
    assert saved["clearing_evidence"].startswith("A week of handoffs")


def test_exposure_out_of_list_hull_dropped_and_logged(conn):
    confirm_r0060(conn)
    reply = exposure_reply(ALL5 + [("USV-11", "Hold"), ("USV-02", "Hold")])
    out = ai.explain_exposure("R-0060", client=FakeClient(reply), conn=conn)
    assert out["dropped"] == ["USV-11", "USV-02"]
    assert [h["hull_id"] for h in out["hulls"]] == [h for h, _ in ALL5]
    saved = queries.get_exposure("R-0060", conn=conn)["recommendations"]
    assert "USV-11" not in saved and "USV-02" not in saved
    assert [r["outcome"] for r in log_rows(conn)].count("dropped_hull") == 2


def test_exposure_missing_hull_not_invented(conn):
    confirm_r0060(conn)
    reply = exposure_reply([h for h in ALL5 if h[0] != "USV-07"])
    out = ai.explain_exposure("R-0060", client=FakeClient(reply), conn=conn)
    assert out["missing"] == ["USV-07"]
    usv07 = next(h for h in out["hulls"] if h["hull_id"] == "USV-07")
    assert usv07["recommendation"] is None and usv07["reason"] is None
    assert "USV-07" not in queries.get_exposure("R-0060", conn=conn)["recommendations"]
    assert [r["outcome"] for r in log_rows(conn)].count("missing_hull") == 1


def test_exposure_duplicate_hull_keeps_first(conn):
    confirm_r0060(conn)
    reply = exposure_reply(ALL5 + [("USV-03", "Monitor")])
    out = ai.explain_exposure("R-0060", client=FakeClient(reply), conn=conn)
    assert next(h for h in out["hulls"] if h["hull_id"] == "USV-03")["recommendation"] == "Hold"


def test_exposure_bad_recommendation_resends(conn):
    confirm_r0060(conn)
    bad = exposure_reply([("USV-03", "Ground")] + ALL5[1:])
    client = FakeClient(bad, exposure_reply(ALL5))
    ai.explain_exposure("R-0060", client=client, conn=conn)
    assert len(client.calls) == 2 and client.calls[0] == client.calls[1]


def test_exposure_empty_list_makes_no_call(conn):
    # Move USV-10 off 4.1.0 so USV-04 is alone on its build, then confirm a
    # software report on USV-04: the exposed list is empty.
    conn.execute("UPDATE vessel SET build_version = '4.2.0' WHERE hull_id = 'USV-10'")
    conn.commit()
    from actions import confirm_assessment
    confirm_assessment("R-0058", {"subsystem": "Propulsion", "severity": 2, "software_cause": True,
                                  "rationale": "test"}, conn=conn)  # USV-04 is alone on 4.1.0 now
    assert queries.compute_exposed_hulls("R-0058", conn=conn) == []
    client = FakeClient()
    out = ai.explain_exposure("R-0058", client=client, conn=conn)
    assert client.calls == [] and out["hulls"] == [] and out["build_version"] == "4.1.0"


def test_exposure_requires_confirmed_software_report(conn):
    client = FakeClient()
    with pytest.raises(queries.QueryError):
        ai.explain_exposure("R-0060", client=client, conn=conn)
    assert client.calls == []
