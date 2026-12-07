"""Shared fixtures: every test gets a fresh db built from the real CSVs in a temp folder."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import pipeline  # noqa: E402


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "ontology.db")
    pipeline.build_db(db_path=path, data_dir=ROOT)
    return path


@pytest.fixture
def conn(db_path):
    c = config.connect(db_path)
    yield c
    c.close()
