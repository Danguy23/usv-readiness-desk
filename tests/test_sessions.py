"""Per-session data for public hosting: each browser session works on its own copy of the start-state db."""
import os
import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

import actions
import config
import queries
import sessions
from conftest import ROOT


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("SESSION_DB", "true")
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "local-ontology.db"))  # must stay untouched


def session(**kw):
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def receive_r0060(at):
    """R-0060 arrives in this session's copy (the receive action alone, without Function 1)."""
    c = config.connect(at.session_state["_session_db"])
    actions.receive_report(conn=c)
    c.close()
    at.session_state["inbox_selected"] = "R-0060"  # as the Receive button does
    at.run()


def confirm_r0060(at):
    receive_r0060(at)
    k = "R-0060:Unreviewed:"
    at.selectbox(key=f"subsystem:{k}").set_value("Autonomy")
    at.selectbox(key=f"severity:{k}").set_value(3)
    at.checkbox(key=f"software:{k}").check()
    at.text_area(key=f"rationale:{k}").input("Nav froze at the satcom switchover.")
    at.button(key="confirm").click().run()
    assert not at.exception


def status(path, rid="R-0060"):
    c = config.connect(path)
    try:
        return c.execute("SELECT review_status FROM fault_report WHERE report_id = ?", (rid,)).fetchone()[0]
    finally:
        c.close()


def test_two_sessions_do_not_see_each_others_actions(hosted, tmp_path):
    a, b = session(), session()
    path_a, path_b = a.session_state["_session_db"], b.session_state["_session_db"]
    assert path_a != path_b and os.path.exists(path_a) and os.path.exists(path_b)
    confirm_r0060(a)
    assert status(path_a) == "Confirmed"
    c = config.connect(path_b)
    assert [r["report_id"] for r in queries.incoming_reports(conn=c)] == ["R-0060"]  # b: not even received
    c.close()
    b.run()
    assert b.subheader[0].value == "R-0058 · Unreviewed"  # b still sees the start state
    assert not os.path.exists(tmp_path / "local-ontology.db")  # the local db is never used


def test_reset_recopies_only_this_session_and_restarts_its_clock(hosted):
    a, b = session(), session()
    confirm_r0060(a)
    confirm_r0060(b)
    path_a = a.session_state["_session_db"]
    c = config.connect(path_a)
    c.execute("UPDATE scenario_clock SET started_wall = '2000-01-01T00:00:00'")
    c.commit()
    assert queries.scenario_now(conn=c) > "2026-12-13"
    c.close()
    a.sidebar.button(key="reset").click().run()
    assert a.session_state["_session_db"] == path_a  # same file, recopied
    c = config.connect(path_a)
    assert [r["report_id"] for r in queries.incoming_reports(conn=c)] == ["R-0060"]  # waiting again
    c.close()
    c = config.connect(path_a)
    assert queries.scenario_now(conn=c).startswith("2026-12-12T19:0")
    c.close()
    assert status(b.session_state["_session_db"]) == "Confirmed"  # the other session is untouched


def test_every_copy_carries_the_committed_eval_history(hosted):
    a = session()
    c = sqlite3.connect(a.session_state["_session_db"])
    runs = c.execute("SELECT COUNT(*) FROM eval_run").fetchone()[0]
    related = c.execute("SELECT COUNT(*) FROM related_eval_run").fetchone()[0]
    c.close()
    assert runs >= 1 and related >= 1
    a.sidebar.button(key="nav:Evals").click().run()
    assert not a.exception and [m.label for m in a.metric][:2] == ["Run-level pass rate", "Report-level pass rate"]


def test_local_mode_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "ontology.db"))
    at = session()
    assert "_session_db" not in at.session_state
    assert os.path.exists(tmp_path / "ontology.db")


def test_session_copies_are_cleaned_up_after_a_while(tmp_path, monkeypatch):
    monkeypatch.setenv("USV_SESSION_DIR", str(tmp_path))
    pristine = sessions.build_pristine(str(tmp_path / "p.db"))
    old = sessions.new_session_db(pristine)
    os.utime(old, (0, 0))
    new = sessions.new_session_db(pristine)
    assert not os.path.exists(old) and os.path.exists(new)
