"""Hold decisions on the Exposure view: accept the AI's recommendation (source AI) or override it with your own
reason (source Manual); the reason box is pre-filled only with an AI Hold reason. No model calls."""
import os

import pytest
from streamlit.testing.v1 import AppTest

import actions
import ai
import config
import queries
from conftest import ROOT
from test_ai import ALL5, FakeClient, exposure_reply
from test_queries import confirm_r0060


@pytest.fixture
def app(conn, db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    confirm_r0060(conn)
    ai.explain_exposure("R-0060", client=FakeClient(exposure_reply(ALL5)), conn=conn)  # 03, 09 Hold; others Monitor
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    at.sidebar.button(key="nav:Exposure view").click().run()
    assert not at.exception
    return at


def box(at, hid):
    return next(t for t in at.text_area if t.key and t.key.startswith(f"reason:R-0060:{hid}:"))


def buttons(at, hid):
    return {b.key.split(":")[0]: b.label for b in at.button if b.key and b.key.endswith(f":{hid}:R-0060")}


def decision(hid):
    return next((d for d in queries.hold_decisions("R-0060") if d["hull_id"] == hid), None)


def test_buttons_and_prefill_follow_the_recommendation(app):
    assert buttons(app, "USV-03") == {"accept_rec": "Accept recommendation", "release": "Override: don't hold"}
    assert buttons(app, "USV-05") == {"accept_rec": "Accept recommendation", "hold": "Override: hold"}
    assert box(app, "USV-03").value == "USV-03 reason"  # AI said Hold: pre-filled
    assert box(app, "USV-05").value == ""                # AI said Monitor: never pre-filled


def test_accept_hold_recommendation_records_ai(app):
    app.button(key="accept_rec:USV-03:R-0060").click().run()
    d = decision("USV-03")
    assert (d["outcome"], d["source"], d["reason"]) == ("Accepted", "AI", "USV-03 reason")
    assert queries.get_vessel("USV-03")["status"] == "Held"


def test_accept_monitor_recommendation_records_ai_and_its_reason(app):
    app.button(key="accept_rec:USV-05:R-0060").click().run()
    d = decision("USV-05")
    assert (d["outcome"], d["source"], d["reason"]) == ("Rejected", "AI", "USV-05 reason")
    assert queries.get_vessel("USV-05")["status"] == "Ready"


def test_override_dont_hold_needs_your_own_reason(app):
    app.button(key="release:USV-03:R-0060").click().run()  # box still holds the AI's Hold reason
    assert [e.value for e in app.error] == ["To override the recommendation, type your own reason."]
    assert decision("USV-03") is None
    box(app, "USV-03").input("Mission can run on line-of-sight only; handoff disabled.").run()
    app.button(key="release:USV-03:R-0060").click().run()
    d = decision("USV-03")
    assert (d["outcome"], d["source"]) == ("Rejected", "Manual")
    assert d["reason"] == "Mission can run on line-of-sight only; handoff disabled."


def test_override_hold_needs_a_typed_reason(app):
    app.button(key="hold:USV-05:R-0060").click().run()
    assert [e.value for e in app.error] == ["To override the recommendation, type your own reason."]
    assert decision("USV-05") is None
    box(app, "USV-05").input("Precaution: same build as the reporting hull.").run()
    app.button(key="hold:USV-05:R-0060").click().run()
    d = decision("USV-05")
    assert (d["outcome"], d["source"], d["reason"]) == ("Accepted", "Manual", "Precaution: same build as the reporting hull.")


def test_without_a_recommendation_both_choices_are_manual(conn, db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    confirm_r0060(conn)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    at.sidebar.button(key="nav:Exposure view").click().run()
    assert buttons(at, "USV-03") == {"hold": "Hold", "release": "Don't hold"}
    assert box(at, "USV-03").value == ""
    at.button(key="release:USV-03:R-0060").click().run()
    assert [e.value for e in at.error] == ["A reason is required"]


def test_reject_hold_source_is_checked(conn):
    confirm_r0060(conn)
    with pytest.raises(actions.ActionError, match="source must be AI or Manual"):
        actions.reject_hold("USV-05", "R-0060", "x", source="Model", conn=conn)
