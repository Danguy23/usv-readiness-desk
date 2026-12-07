"""Mapping honesty (review issue 3): AI output reaches objects only through an action, and no Claude call
is labeled AIP in the UI."""
import json
import os
import re

import pytest

import actions
import queries
from actions import ActionError
from conftest import ROOT
from test_ai import GOOD


def test_ai_module_writes_no_object_or_link_table():
    src = open(os.path.join(ROOT, "ai.py"), encoding="utf-8").read()
    for table in queries.OBJECT_TABLES + queries.LINK_TABLES:
        assert not re.search(rf"(INSERT\s+(OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+{table}\b", src, re.I), table
    assert "actions.stage_ai_proposal" in src


def test_stage_ai_proposal(conn):
    out = actions.stage_ai_proposal("R-0060", dict(GOOD), conn=conn)
    assert out["review_status"] == "Proposed"
    r = queries.get_report("R-0060", conn=conn)
    assert (r["review_status"], r["subsystem"], r["severity"], r["software_cause"]) == ("Proposed", "Autonomy", 3, 1)
    assert json.loads(r["proposal_json"]) == GOOD
    assert r["implicated_build"] is None and r["confirmed_at"] is None


@pytest.mark.parametrize("change,match", [
    ({"severity": 5}, "severity must be an integer from 1 to 4"),
    ({"subsystem": "Radar"}, "subsystem must be one of"),
    ({"software_cause": "true"}, "software_cause must be true or false"),
])
def test_stage_ai_proposal_rejects_bad_fields(conn, change, match):
    with pytest.raises(ActionError, match=match):
        actions.stage_ai_proposal("R-0060", {**GOOD, **change}, conn=conn)
    assert queries.get_report("R-0060", conn=conn)["review_status"] == "Unreviewed"


def test_stage_ai_proposal_refuses_a_confirmed_report(conn):
    actions.confirm_assessment("R-0060", dict(GOOD), conn=conn)
    with pytest.raises(ActionError, match="already Confirmed"):
        actions.stage_ai_proposal("R-0060", dict(GOOD), conn=conn)


def test_no_claude_call_is_labeled_aip_in_the_ui():
    for name in ("app.py", "labels_draft.csv"):
        text = open(os.path.join(ROOT, name), encoding="utf-8").read()
        assert "AIP" not in text, name
    assert queries.label_notes()["R-0032"].endswith("Expected software-cause miss.")
