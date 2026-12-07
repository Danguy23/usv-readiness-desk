"""Parsing robustness for all three functions: trailing text after the first JSON object and unknown extra
keys are tolerated (dropped and logged); required keys and values stay strict."""
import json

import pytest

import ai
from test_ai import ALL5, GOOD, FakeClient, exposure_reply, log_rows
from test_queries import confirm_r0060
from test_related import GOOD3, PLANTED


def outcomes(conn):
    return [(r["function"], r["attempt"], r["outcome"]) for r in log_rows(conn)]


@pytest.mark.parametrize("text,trailing", [
    (json.dumps(GOOD), ""),
    (json.dumps(GOOD) + "\n\nNote: severity is a best estimate.", "Note: severity is a best estimate."),
    ("```json\n" + json.dumps(GOOD) + "\n```", ""),
    ("```json\n" + json.dumps(GOOD) + "\n```\nHope this helps.", "Hope this helps."),
    (json.dumps(GOOD) + "\n" + json.dumps({"second": 1}), json.dumps({"second": 1})),
])
def test_parse_json_reply_returns_the_first_object_and_the_rest(text, trailing):
    value, rest = ai.parse_json_reply(text)
    assert value == GOOD and rest == trailing


@pytest.mark.parametrize("text", ["Here is the JSON: " + json.dumps(GOOD), "", "not json", "```json\n{\"a\": \n```"])
def test_text_before_the_json_or_no_json_is_still_invalid(text):
    with pytest.raises(ValueError):
        ai.parse_json_reply(text)


def test_function1_trailing_text_and_extra_keys_are_dropped_and_logged(conn):
    # The R-0002 failure of eval run 5: JSON, then more text; and an extra "rationale_note" key.
    reply = json.dumps({**GOOD, "rationale_note": "best estimate"}) + "\n\n(severity could be 3)"
    client = FakeClient(reply)
    out = ai.propose_assessment("R-0060", client=client, conn=conn)
    assert out == {k: GOOD[k] for k in ("subsystem", "severity", "software_cause", "rationale")}
    assert len(client.calls) == 1  # no resend
    assert outcomes(conn) == [("assess_fault", 1, "trailing_text"), ("assess_fault", 1, "extra_keys"),
                              ("assess_fault", 1, "ok")]
    details = {r["outcome"]: r["detail"] for r in log_rows(conn)}
    assert details["extra_keys"] == "dropped rationale_note"
    assert details["trailing_text"].endswith("(severity could be 3)")


def test_function1_missing_or_bad_required_values_still_fail(conn):
    missing = {k: v for k, v in GOOD.items() if k != "rationale"}
    bad = {**GOOD, "severity": "3", "confidence": 0.9}
    client = FakeClient(missing, bad)
    with pytest.raises(ai.AIError):
        ai.propose_assessment("R-0060", client=client, conn=conn)
    assert [o for _, _, o in outcomes(conn)] == ["invalid_fields", "extra_keys", "invalid_fields"]


def test_function2_extra_keys_at_both_levels_are_dropped(conn):
    confirm_r0060(conn)
    reply = exposure_reply(ALL5)
    reply["confidence"] = "high"
    reply["hulls"][0]["risk_score"] = 7
    out = ai.explain_exposure("R-0060", client=FakeClient(json.dumps(reply) + " Done."), conn=conn)
    assert [h["hull_id"] for h in out["hulls"]] == [h for h, _ in ALL5] and out["dropped"] == []
    details = {r["outcome"]: r["detail"] for r in log_rows(conn)}
    assert details["extra_keys"] == "dropped confidence, hulls[0].risk_score"
    assert details["trailing_text"].endswith("Done.")


def test_function2_item_without_reason_still_fails(conn):
    confirm_r0060(conn)
    reply = exposure_reply(ALL5)
    del reply["hulls"][1]["reason"]
    with pytest.raises(ai.AIError):
        ai.explain_exposure("R-0060", client=FakeClient(reply, reply), conn=conn)


def test_function3_extra_keys_and_trailing_text(conn):
    confirm_r0060(conn)
    reply = dict(GOOD3, confidence="high")
    reply["related"] = [dict(r, hull="x") for r in GOOD3["related"]]
    out = ai.find_related("R-0060", client=FakeClient(json.dumps(reply) + "\nThose three match."), conn=conn)
    assert set(out["related"]) == PLANTED
    assert {r["outcome"] for r in log_rows(conn)} == {"trailing_text", "extra_keys", "ok"}
    assert "related[2].hull" in {r["outcome"]: r["detail"] for r in log_rows(conn)}["extra_keys"]


def test_drop_extra_keys_leaves_non_objects_for_validation():
    assert ai.drop_extra_keys([1, 2], "assess_fault") == ([1, 2], [])
    clean, dropped = ai.drop_extra_keys({"notes": "", "related": ["R-0042"], "x": 1}, "find_related")
    assert clean == {"notes": "", "related": ["R-0042"]} and dropped == ["x"]
    assert ai.validate_related(clean)  # a bare string item is still rejected
