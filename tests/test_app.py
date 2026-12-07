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

PAGES = ["Review queue", "Exposure view", "Sortie board", "Explorer", "Data & model", "Evals"]


@pytest.fixture
def app(conn, db_path, tmp_path, monkeypatch):
    # app.py, queries and actions read config.DB_PATH at call time.
    monkeypatch.setattr(config, "DB_PATH", db_path)

    # Put data behind every table: a proposal, a confirmed report with AI recommendations,
    # holds, an uncovered sortie, ai_log rows, and an eval run.
    ai.assess_fault("R-0055", client=FakeClient(GOOD), conn=conn)
    confirm_r0060(conn)
    ai.explain_exposure("R-0060", client=FakeClient(exposure_reply(ALL5)), conn=conn)
    actions.apply_hold("USV-03", "R-0060", "Offshore SS5", "AI", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "Offshore SS5", "AI", conn=conn)
    evals.run_evals(client=LabelEcho(conn), conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None)

    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    assert not at.exception
    return at


def render(at, page):
    at.sidebar.button(key=f"nav:{page}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return [d.value for d in at.dataframe]


def test_exposed_hulls_show_integers_and_blanks(app):
    table = render(app, "Exposure view")[0]
    assert list(table["Hull"]) == ["USV-03", "USV-05", "USV-07", "USV-09", "USV-12"]
    assert list(table["Sea state"]) == ["5", "1", "", "5", ""]
    assert list(table["Priority"]) == ["1", "2", "", "3", ""]
    assert list(table["Tomorrow"]) == ["S-005", "S-007", "no sortie tomorrow", "S-006", "no sortie tomorrow"]


def test_no_table_on_any_page_displays_floats(app):
    seen = 0
    for page in PAGES:
        for table in render(app, page):
            seen += 1
            floats = [c for c in table.columns if table[c].dtype.kind == "f"]
            assert not floats, f"{page}: float columns {floats}"
            assert not table.isna().any().any(), f"{page}: missing values shown as NaN/None"
    # Review queue history, exposed hulls, fleet, tomorrow's sorties, cleaning stats,
    # row counts, ai_log, eval results.
    assert seen == 8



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
