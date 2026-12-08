"""Layout settings for the hosted demo: readable type, and tables that wrap long text."""
import json
import os
import tomllib

import pytest
from streamlit.testing.v1 import AppTest

import config
from conftest import ROOT


def test_base_font_is_16px_so_widgets_and_tables_read_at_14px():
    with open(os.path.join(ROOT, ".streamlit", "config.toml"), "rb") as f:
        theme = tomllib.load(f)["theme"]
    assert theme["baseFontSize"] == 16  # Streamlit draws labels, buttons and table text at 0.875rem



@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    assert not at.exception
    return at


def test_tables_with_a_narrative_wrap_and_others_do_not(app):
    # Review queue: R-0060's earlier reports, with their narratives (the inbox is the first table)
    prior = next(d.proto for d in app.dataframe if "Narrative" in json.loads(d.proto.columns))
    assert prior.row_height > 64  # Streamlit wraps cell text only above 4rem
    assert json.loads(prior.columns)["Narrative"]["width"] == 320  # the widest that fits the report pane at 1280 px
    app.session_state["page"] = "Mission board"
    app.run()
    assert {d.proto.row_height for d in app.dataframe} == {35}
