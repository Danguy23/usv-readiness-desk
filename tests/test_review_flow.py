"""Review queue (the inbox): filters, selection, Reset, and the way on after Confirm.
Rendered with AppTest; no model calls (fake client)."""
import json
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


def inbox(at):
    """The inbox table's rows (the first table on the page)."""
    return at.dataframe[0].value


def status_filter(at):
    return next(b for b in at.segmented_control if b.key and b.key.startswith("inbox_status"))


def filter_labels(at):
    return [o.content for o in status_filter(at).proto.options]


def test_inbox_lists_open_reports_newest_first_and_selects_the_newest(app):
    rows = inbox(app)
    assert list(rows["Report"]) == ["R-0060", "R-0058", "R-0057", "R-0056"]
    assert list(rows.columns) == ["Report", "Time", "Hull", "Status", "Preview"]
    assert all(len(p) <= 56 for p in rows["Preview"])
    assert app.session_state["inbox_selected"] == "R-0060"
    assert app.subheader[0].value == "R-0060 · Unreviewed"
    # The status filter shows a count per status; the open work is chosen by default.
    f = status_filter(app)
    assert f.value == ["Unreviewed", "Proposed"]
    assert filter_labels(app) == ["Unreviewed  4", "Proposed  0", "Confirmed  53"]
    # The table is mounted with the selected row highlighted.
    assert json.loads(app.dataframe[0].proto.selection_default)["selection"]["rows"] == [0]


def test_selecting_a_report_shows_it_and_reset_starts_over(app):
    app.session_state["inbox_selected"] = "R-0058"  # what a click on its row sets
    app.run()
    assert app.subheader[0].value == "R-0058 · Unreviewed"
    assert json.loads(app.dataframe[0].proto.selection_default)["selection"]["rows"] == [1]
    app.sidebar.button(key="reset").click().run()
    assert not app.exception
    # The start state: R-0060 has not arrived yet, so the newest open report is R-0058.
    assert app.subheader[0].value == "R-0058 · Unreviewed"
    assert app.button(key="receive").label == "Receive new report (simulated trigger)"
    assert status_filter(app).key == "inbox_status~1"


def test_reset_rekeys_every_value_widget(app):
    app.sidebar.button(key="reset").click().run()
    keys = [w.key for w in list(app.selectbox) + list(app.text_area) + list(app.checkbox) + list(app.segmented_control)]
    assert keys and all(k.endswith("~1") for k in keys), keys


def test_filters_by_status_and_hull(app):
    status_filter(app).set_value(["Confirmed"]).run()
    rows = inbox(app)
    assert len(rows) == 53 and set(rows["Status"].map(tuple)) == {("Confirmed",)}
    # No open report in the list: the newest one is selected, read-only.
    assert app.subheader[0].value == f"{rows['Report'][0]} · Confirmed"
    assert not [b for b in app.button if b.key in ("assess", "confirm")]
    assert any(c.value.startswith("Confirmed. Assessments are not edited") for c in app.caption)
    next(s for s in app.selectbox if s.key.startswith("inbox_hull")).set_value("USV-04").run()
    rows = inbox(app)
    assert set(rows["Hull"]) == {"USV-04"} and set(rows["Status"].map(tuple)) == {("Confirmed",)}  # counts changed,
    assert status_filter(app).value == ["Confirmed"]  # the chosen statuses stay
    status_filter(app).set_value(["Unreviewed", "Proposed"]).run()
    assert list(inbox(app)["Report"]) == ["R-0058"] and app.subheader[0].value == "R-0058 · Unreviewed"
    assert filter_labels(app) == ["Unreviewed  1", "Proposed  0",
                                  f"Confirmed  {queries.status_counts('USV-04')['Confirmed']}"]


def test_assess_keeps_the_report_selected_and_updates_its_row(app):
    app.button(key="assess").click().run()
    assert not app.exception
    assert queries.get_report("R-0060")["review_status"] == "Proposed"
    assert app.subheader[0].value == "R-0060 · Proposed"
    assert list(inbox(app)["Status"][0]) == ["Proposed"]


def test_confirm_moves_to_the_newest_open_report_and_offers_the_exposure_view(app):
    app.button(key="assess").click().run()
    app.button(key="confirm").click().run()  # the AI proposal: Autonomy / 3 / software
    assert not app.exception
    assert queries.get_report("R-0060")["review_status"] == "Confirmed"
    assert "R-0060" not in list(inbox(app)["Report"])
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
