"""Receive new report: a simulated automated trigger. R-0060 is not received in the start state; receiving it
stamps the scenario time and runs Function 1 at once, staging a Proposed assessment."""
import os

import pytest
from streamlit.testing.v1 import AppTest

import actions
import ai
import config
import evals
import queries
import replay
from conftest import ROOT
from test_ai import GOOD, FakeClient


@pytest.fixture
def fresh(fresh_db_path):
    c = config.connect(fresh_db_path)
    yield c
    c.close()


def test_r0060_waits_until_received(fresh):
    assert queries.get_report("R-0060", conn=fresh) is None
    assert [r["report_id"] for r in queries.incoming_reports(conn=fresh)] == ["R-0060"]
    assert [r["report_id"] for r in queries.review_queue(conn=fresh)] == ["R-0058", "R-0057", "R-0056"]


def test_receive_report_stamps_the_scenario_time(fresh):
    out = actions.receive_report(conn=fresh)
    r = queries.get_report("R-0060", conn=fresh)
    assert out["report_id"] == "R-0060" and r["review_status"] == "Unreviewed"
    assert r["received_at"] == out["received_at"] and r["received_at"].startswith("2026-12-12T19:0")
    assert r["reported_at"] == "2026-12-11T22:15"  # when the crew filed it; the model's inputs are unchanged
    assert queries.incoming_reports(conn=fresh) == []
    with pytest.raises(actions.ActionError, match="No new report"):
        actions.receive_report(conn=fresh)


def test_receive_new_report_runs_function_1_and_stages_a_proposal(fresh):
    client = FakeClient(GOOD)
    out = ai.receive_new_report(client=client, conn=fresh)
    assert out["report_id"] == "R-0060" and out["error"] is None and out["proposal"]["subsystem"] == "Autonomy"
    r = queries.get_report("R-0060", conn=fresh)
    assert r["review_status"] == "Proposed" and r["confirmed_at"] is None  # staged, not confirmed
    assert len(client.calls) == 1


def test_a_failed_call_leaves_the_received_report_unreviewed(fresh):
    out = ai.receive_new_report(client=FakeClient("not json", "still not json"), conn=fresh)
    assert out["proposal"] is None and "failed twice" in out["error"]
    assert queries.get_report("R-0060", conn=fresh)["review_status"] == "Unreviewed"


def test_the_demo_replays_function_1_on_arrival(fresh):
    out = ai.receive_new_report(client=replay.ReplayClient(), conn=fresh)
    assert out["error"] is None and out["proposal"]["software_cause"] is True
    assert queries.ai_model("assess_fault", "R-0060", conn=fresh) == "claude-sonnet-5-5 (recorded)"


def test_the_receive_button_in_the_app(fresh_db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", fresh_db_path)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: "test-key")
    monkeypatch.setattr(ai, "get_client", lambda: FakeClient(GOOD))
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    button = at.button(key="receive")
    assert button.label == "Receive new report (simulated trigger)"
    assert any(c.value.startswith("Simulates an automated trigger on new reports") for c in at.caption)
    button.click().run()
    assert not at.exception
    assert at.subheader[0].value == "R-0060 · Proposed"
    assert at.session_state["inbox_selected"] == "R-0060"
    assert any("R-0060 received at 2026-12-12 19:0" in s.value and "Function 1 ran on arrival" in s.value
               for s in at.success)
    assert not [b for b in at.button if b.key == "receive"]  # nothing else is waiting
    assert at.button(key="assess").label == "Assess with AI"  # the manual Assess stays


def test_related_evals_do_not_receive_r0060_into_the_app_db(fresh):
    build, cands = evals.related_labels(conn=evals.with_incoming(fresh))
    assert build == "4.3.0" and len(cands) == 16
    assert queries.get_report("R-0060", conn=fresh) is None  # the copy received it, not the app's db
