"""Renders the Streamlit app against a temp db and checks how tables display numbers.

No model calls: AI results are created with fake clients before the app is rendered.
"""
import os

import pytest
from streamlit.testing.v1 import AppTest

import actions
import ai
import config
import evals
from conftest import ROOT
from test_ai import ALL5, GOOD, FakeClient, exposure_reply
from test_evals import LabelEcho
from test_queries import confirm_r0060
from test_related import GOOD3

PAGES = ["Review queue", "Exposure view", "Mission board", "Object view", "Data & model", "Evals"]


@pytest.fixture
def app(conn, db_path, tmp_path, monkeypatch):
    # app.py, queries and actions read config.DB_PATH at call time.
    monkeypatch.setattr(config, "DB_PATH", db_path)

    # Put data behind every table: a proposal, a confirmed report with AI recommendations,
    # holds, an uncovered mission, ai_log rows, and an eval run.
    ai.assess_fault("R-0058", client=FakeClient(GOOD), conn=conn)
    confirm_r0060(conn)
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    actions.reject_related_link("R-0060", "R-0055", "Different symptom", conn=conn)
    ai.explain_exposure("R-0060", client=FakeClient(exposure_reply(ALL5)), conn=conn)
    actions.apply_hold("USV-03", "R-0060", "Offshore SS5", "AI", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "Offshore SS5", "AI", conn=conn)
    evals.run_evals(client=LabelEcho(conn), conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None)
    evals.run_related_evals(client=FakeClient(GOOD3, GOOD3, {"notes": "", "related": []}), conn=conn, out=lambda _: None)

    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    assert not at.exception
    return at


def render(at, page):
    at.sidebar.button(key=f"nav:{page}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return [d.value for d in at.dataframe]


def test_exposed_hulls_show_integers_and_blanks(app):
    table = next(t for t in render(app, "Exposure view") if "Sea state" in t.columns)
    assert list(table["Hull"]) == ["USV-03", "USV-05", "USV-07", "USV-09", "USV-12"]
    assert list(table["Sea state"]) == ["5", "1", "", "5", ""]
    assert list(table["Priority"]) == ["1", "2", "", "3", ""]
    assert list(table["Tomorrow"]) == ["S-005", "S-007", "no mission tomorrow", "S-006", "no mission tomorrow"]
    assert list(table["Same symptom (confirmed)"]) == ["", "", "R-0042", "", ""]


def test_build_reports_panel(app):
    table = next(t for t in render(app, "Exposure view") if "AI: same symptom" in t.columns)
    assert len(table) == 16
    reviewed = dict(zip(table["Report"], table["Reviewed as"]))
    assert reviewed["R-0042"] == "Autonomy / 2 / not software" and reviewed["R-0057"] == "Unreviewed"
    by_id = {r["Report"]: r for _, r in table.iterrows()}
    assert list(by_id["R-0042"]["Link"]) == ["Confirmed"] and list(by_id["R-0055"]["Link"]) == ["Rejected"]
    assert by_id["R-0050"]["AI: same symptom"].startswith("lost link on handoff") and list(by_id["R-0050"]["Link"]) == []
    assert by_id["R-0047"]["AI: same symptom"] == ""
    # Only the undecided proposal (R-0050) still offers Confirm / Reject.
    assert {b.key for b in app.button if b.key and b.key.startswith("link_")} == {
        "link_confirm:R-0050", "link_reject:R-0050"}


def test_no_table_on_any_page_displays_floats(app):
    seen = 0
    for page in PAGES:
        for table in render(app, page):
            seen += 1
            floats = [c for c in table.columns if table[c].dtype.kind == "f"]
            assert not floats, f"{page}: float columns {floats}"
            assert not table.isna().any().any(), f"{page}: missing values shown as NaN/None"
    # Review queue inbox and history, build reports, exposed hulls, fleet, tomorrow's missions, cleaning stats,
    # row counts, ai_log, eval per-field rates, software-cause confusion, eval results, label notes,
    # Function 3 results.
    assert seen == 14


def test_evals_page_per_field_confusion_and_r0055(app):
    tables = render(app, "Evals")
    fields = next(t for t in tables if "Evaluator" in t.columns)
    assert list(fields["Field"]) == ["Subsystem", "Severity", "Severity", "Software cause", "Whole run"]
    assert list(fields["Evaluator"])[1:3] == ["exact", "within 1, the pass criterion"]
    confusion = next(t for t in tables if "Model: software" in t.columns)
    assert list(confusion["Expected"]) == ["software", "not software"]
    assert sum(confusion["Model: software"]) + sum(confusion["Model: not software"]) == 30
    per_report = next(t for t in tables if "Severity exact" in t.columns)
    assert len(per_report) == 10
    infos = [i.value for i in app.info]
    assert any(v.startswith("Why R-0055 is hard") for v in infos)
    notes = next(t for t in tables if "Label note (labels_draft.csv)" in t.columns)
    assert len(notes) == 10 and "Note" not in per_report.columns
    assert not any("AIP" in v for v in infos + list(notes["Label note (labels_draft.csv)"]))



def test_icon_rail(app):
    """One icon button per page, page name as tooltip, active page highlighted; Reset at the bottom."""
    icons = {}
    for page in PAGES:
        render(app, page)
        rail = {b.key: b for b in app.sidebar.button if b.key and b.key.startswith("nav:")}
        assert list(rail) == [f"nav:{p}" for p in PAGES]
        assert all(b.label == "" and b.help == b.key[4:] for b in rail.values())
        assert [k for k, b in rail.items() if b.proto.type == "primary"] == [f"nav:{page}"]
        assert app.session_state["page"] == page
        assert app.header[0].value == page
        icons = {k: b.proto.icon for k, b in rail.items()}
    assert all(i.startswith(":material/") for i in icons.values()) and len(set(icons.values())) == len(PAGES)
    reset = app.sidebar.button(key="reset")
    assert reset.help.startswith("Reset demo") and reset.proto.icon == ":material/restart_alt:"
    assert any("claude-sonnet-5-5" in m.value.replace("<br>", "") for m in app.sidebar.markdown)
