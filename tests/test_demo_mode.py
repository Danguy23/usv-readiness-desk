"""Public demo: recorded responses replay for all three functions on the scripted path; anything else says
live AI is off; live AI needs a key and the access password."""
import json
import os

import pytest
from streamlit.testing.v1 import AppTest

import actions
import ai
import config
import queries
import replay
from conftest import ROOT


@pytest.fixture
def client():
    return replay.ReplayClient()


def test_recordings_cover_the_scripted_path_for_all_three_functions(conn, client):
    # Function 1 for every report in the start-state queue
    queue = [r["report_id"] for r in queries.review_queue(conn=conn)]
    assert queue == ["R-0060", "R-0058", "R-0057", "R-0056"]
    for rid in queue:
        out = ai.assess_fault(rid, client=client, conn=conn)
        assert out["review_status"] == "Proposed"
        assert queries.ai_model("assess_fault", rid, conn=conn) == "claude-sonnet-5-5 (recorded)"
    proposal = json.loads(queries.get_report("R-0060", conn=conn)["proposal_json"])
    assert proposal["subsystem"] == "Autonomy" and proposal["software_cause"] is True
    actions.confirm_assessment("R-0060", proposal, conn=conn)

    # Function 2 before any link, Function 3, then Function 2 with the confirmed links
    before = ai.explain_exposure("R-0060", client=client, conn=conn)
    assert before["dropped"] == [] and before["missing"] == []
    related = ai.find_related("R-0060", client=client, conn=conn)
    assert set(related["related"]) == {"R-0042", "R-0050", "R-0055"}
    assert queries.get_related("R-0060", conn=conn)["model"].endswith("(recorded)")
    for rid in related["related"]:
        actions.confirm_related_link("R-0060", rid, conn=conn)
    after = ai.explain_exposure("R-0060", client=client, conn=conn)
    recs = {h["hull_id"]: h["recommendation"] for h in after["hulls"]}
    assert recs == {"USV-03": "Hold", "USV-05": "Monitor", "USV-07": "Hold", "USV-09": "Hold", "USV-12": "Monitor"}
    assert queries.get_exposure("R-0060", conn=conn)["model"] == "claude-sonnet-5-5 (recorded)"


def test_a_request_without_a_recording_says_live_ai_is_off(conn, client):
    with pytest.raises(ai.NoRecording, match="Live AI is off in the public demo"):
        ai.propose_assessment("R-0042", client=client, conn=conn)  # not in the start-state queue
    actions.confirm_assessment("R-0057", {"subsystem": "Autonomy", "severity": 2, "software_cause": True,
                                          "rationale": "test"}, conn=conn)
    with pytest.raises(ai.NoRecording):
        ai.find_related("R-0057", client=client, conn=conn)
    assert queries.get_related("R-0057", conn=conn) is None
    assert [r["outcome"] for r in conn.execute("SELECT outcome FROM ai_log")] == []


def test_recordings_file_is_real_and_complete():
    with open(replay.RECORDINGS_PATH, encoding="utf-8") as f:
        data = json.load(f)
    assert data["model"] == config.MODEL
    functions = [r["function"] for r in data["recordings"]]
    assert functions.count("assess_fault") == 4 and functions.count("explain_exposure") == 2
    assert functions.count("find_related") == 1
    assert all(r["stop_reason"] == "end_turn" for r in data["recordings"])


@pytest.fixture
def demo(monkeypatch, tmp_path):
    monkeypatch.delenv("SESSION_DB", raising=False)   # follows demo mode
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setattr(config, "api_key", lambda *a, **k: None)  # no key: replay only
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "unused.db"))
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert not at.exception
    return at


def test_demo_mode_replays_in_the_app(demo, tmp_path):
    assert "_session_db" in demo.session_state  # per-session data comes with the demo
    assert any(i.value.startswith("Public demo") for i in demo.info)
    assert not demo.button(key="assess").disabled
    demo.button(key="assess").click().run()
    assert any(c.value == "Proposed by AI, not confirmed · Recorded AI response" for c in demo.caption)
    assert not os.path.exists(tmp_path / "unused.db")


def test_demo_mode_message_for_an_unrecorded_request(demo):
    k = "R-0058:Unreviewed:"
    demo.session_state["inbox_selected"] = "R-0058"  # a click on its inbox row
    demo.run()
    demo.selectbox(key=f"subsystem:{k}").set_value("Propulsion")
    demo.selectbox(key=f"severity:{k}").set_value(2)
    demo.checkbox(key=f"software:{k}").check()
    demo.text_area(key=f"rationale:{k}").input("test")
    demo.button(key="confirm").click().run()  # R-0058 as software: nothing recorded for its exposure
    demo.button(key="open_exposure:R-0058").click().run()
    demo.button(key="find_related").click().run()
    assert [i.value for i in demo.info if i.value.startswith("Live AI is off")] == [
        "Live AI is off in the public demo: there is no recorded response for this request."]


def test_without_demo_mode_there_is_no_banner_and_no_replay(monkeypatch, tmp_path):
    # Neither a missing key nor an access password turns the demo on: only DEMO_MODE=true does.
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "ontology.db"))
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("SESSION_DB", raising=False)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: None)
    for password in (None, "correct horse"):
        if password:
            monkeypatch.setenv("ACCESS_PASSWORD", password)
        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
        assert not any(i.value.startswith("Public demo") for i in at.info)
        assert "_session_db" not in at.session_state
        assert [w.value for w in at.warning] == ["ANTHROPIC_API_KEY is missing. AI buttons are disabled; everything else works."]
        assert at.button(key="assess").disabled


def test_recorded_tags_show_only_in_demo_mode(fresh_db_path, monkeypatch):
    conn = config.connect(fresh_db_path)
    out = ai.receive_new_report(client=replay.ReplayClient(), conn=conn)  # a replayed answer in the log
    assert queries.ai_model("assess_fault", out["report_id"], conn=conn).endswith("(recorded)")
    conn.close()
    monkeypatch.setattr(config, "DB_PATH", fresh_db_path)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: "sk-test")
    for demo, tagged in (("false", False), ("true", True)):
        monkeypatch.setenv("DEMO_MODE", demo)
        monkeypatch.setenv("SESSION_DB", "false")
        at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
        at.session_state["inbox_selected"] = "R-0060"
        at.run()
        captions = [c.value for c in at.caption if c.value.startswith("Proposed by AI")]
        assert captions == ["Proposed by AI, not confirmed" + (" · Recorded AI response" if tagged else "")]


def test_live_ai_needs_the_access_password(monkeypatch, tmp_path):
    monkeypatch.delenv("SESSION_DB", raising=False)
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("ACCESS_PASSWORD", "correct horse")
    monkeypatch.setattr(config, "api_key", lambda *a, **k: "sk-test")  # a key exists, but the demo stays on
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert "_session_db" in at.session_state and any(i.value.startswith("Public demo") for i in at.info)
    at.text_input(key="access_pw").input("wrong").run()
    at.button(key="unlock").click().run()
    assert [e.value for e in at.error] == ["Wrong access password."]
    assert "live_unlocked" not in at.session_state or not at.session_state["live_unlocked"]
    at.text_input(key="access_pw").input("correct horse").run()
    at.button(key="unlock").click().run()
    assert at.session_state["live_unlocked"] is True
    assert not any(i.value.startswith("Public demo") for i in at.info)


def test_local_mode_with_a_key_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "ontology.db"))
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("SESSION_DB", raising=False)
    monkeypatch.delenv("ACCESS_PASSWORD", raising=False)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: "sk-test")
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert "_session_db" not in at.session_state and os.path.exists(tmp_path / "ontology.db")
    assert not any(i.value.startswith("Public demo") for i in at.info)
    assert not [p for p in at.sidebar.get("popover")]  # no unlock control locally


def test_hide_demo_banner_hides_only_the_banner(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("HIDE_DEMO_BANNER", "true")
    monkeypatch.delenv("SESSION_DB", raising=False)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: None)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert not any(i.value.startswith("Public demo") for i in at.info)
    at.button(key="receive").click().run()  # R-0060 arrives; Function 1 replays
    assert any(c.value == "Proposed by AI, not confirmed · Recorded AI response" for c in at.caption)


def test_render_never_sets_hide_demo_banner():
    with open(os.path.join(ROOT, "render.yaml"), encoding="utf-8") as f:
        assert "HIDE_DEMO_BANNER" not in f.read()
