"""Review queue regressions found in review/REVIEW.md: Reset vs the picker, the stale picker label
after Assess, and the dead end after Confirm. Rendered with AppTest; no model calls (fake client)."""
import os

import pytest
from streamlit.testing.v1 import AppTest

import ai
import config
import queries
from conftest import ROOT
from test_ai import GOOD, FakeClient


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "api_key", lambda *a, **k: "test-key")  # enables the AI buttons
    monkeypatch.setattr(ai, "get_client", lambda: FakeClient(GOOD))
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    assert not at.exception
    return at


def picker(at):
    return next(s for s in at.selectbox if s.key and s.key.startswith("queue_pick"))


def test_reset_gives_the_picker_a_new_key_and_it_agrees_with_the_body(app):
    picker(app).set_value("R-0058").run()
    assert app.subheader[0].value == "R-0058 · Unreviewed"
    app.sidebar.button(key="reset").click().run()
    assert not app.exception
    # A new key means the browser cannot send back the R-0058 it was showing before Reset.
    assert picker(app).key == "queue_pick~1"
    assert not [s for s in app.selectbox if s.key == "queue_pick"]
    assert picker(app).value == "R-0060"
    assert app.subheader[0].value == "R-0060 · Unreviewed"
    # A second Reset changes the key again.
    app.sidebar.button(key="reset").click().run()
    assert picker(app).key == "queue_pick~2" and picker(app).value == "R-0060"


def test_reset_rekeys_every_value_widget(app):
    app.sidebar.button(key="reset").click().run()
    keys = [w.key for w in list(app.selectbox) + list(app.text_area) + list(app.checkbox)]
    assert keys and all(k.endswith("~1") for k in keys), keys


def test_picker_label_refreshes_after_assess(app):
    assert picker(app).options[0].endswith("Unreviewed")
    app.button(key="assess").click().run()
    assert not app.exception
    assert queries.get_report("R-0060")["review_status"] == "Proposed"
    p = picker(app)
    assert p.value == "R-0060" and p.options[0].endswith("· Proposed")
    # The selection is set again through session state, which makes the browser redraw the label.
    assert p.proto.set_value is True
    assert app.subheader[0].value == "R-0060 · Proposed"


def test_confirm_moves_the_picker_and_offers_the_exposure_view(app):
    app.button(key="assess").click().run()
    app.button(key="confirm").click().run()  # the AI proposal: Autonomy / 3 / software
    assert not app.exception
    assert queries.get_report("R-0060")["review_status"] == "Confirmed"
    p = picker(app)
    assert p.value == "R-0058" and p.proto.set_value is True  # R-0060 left the queue
    assert app.subheader[0].value == "R-0058 · Unreviewed"
    button = app.button(key="open_exposure:R-0060")
    assert button.label == "Open Exposure view for R-0060"
    button.click().run()
    assert app.session_state["page"] == "Exposure view"
    assert app.selectbox(key="exposure_pick").value == "R-0060"
    assert not [b for b in app.button if b.key and b.key.startswith("open_exposure:")]


def test_no_exposure_button_after_a_non_software_confirm(app):
    k = "R-0060:Unreviewed:"
    app.selectbox(key=f"subsystem:{k}").set_value("Comms")
    app.selectbox(key=f"severity:{k}").set_value(2)
    app.text_area(key=f"rationale:{k}").input("Link loss only.")
    app.button(key="confirm").click().run()
    assert queries.get_report("R-0060")["implicated_build"] is None
    assert not [b for b in app.button if b.key and b.key.startswith("open_exposure:")]
