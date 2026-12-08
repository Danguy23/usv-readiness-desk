"""Shared fixtures: every test gets a fresh db built from the real CSVs in a temp folder."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import pipeline  # noqa: E402


@pytest.fixture
def fresh_db_path(tmp_path):
    """The start state exactly as built: R-0060 not yet received (it arrives with Receive new report)."""
    path = str(tmp_path / "ontology.db")
    pipeline.build_db(db_path=path, data_dir=ROOT)
    return path


@pytest.fixture
def db_path(fresh_db_path):
    """The start state with the incoming report received (R-0060 Unreviewed in the queue), as most tests
    and the scripted demo need it. Receiving stamps received_at; nothing else differs from the files."""
    import actions
    c = config.connect(fresh_db_path)
    while c.execute("SELECT 1 FROM incoming_report").fetchone():
        actions.receive_report(conn=c)
    c.close()
    return fresh_db_path


@pytest.fixture
def conn(db_path):
    c = config.connect(db_path)
    yield c
    c.close()


@pytest.fixture(autouse=True)
def local_mode(monkeypatch, tmp_path_factory):
    """Tests run the app in local mode (one shared db, live AI) unless a test turns a hosting mode on.
    Session copies, if any, go to a temp folder."""
    monkeypatch.setenv("SESSION_DB", "false")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("USV_SESSION_DIR", str(tmp_path_factory.mktemp("sessions")))
