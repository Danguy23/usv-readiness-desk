"""Evals page: the app's model against another model, from metered eval runs (fake clients, no API calls)."""
import json
import os
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

import config
import evals
import queries
from conftest import ROOT
from test_evals import LabelEcho


class Model(LabelEcho):
    """Echoes the labels (with the given misses), reports usage, and answers Function 3 with a fixed set."""

    def __init__(self, conn, misses=(), related=("R-0042", "R-0050", "R-0055"), tokens=(1000, 100)):
        super().__init__(conn, misses)
        self.related, self.tokens = related, tokens

    def _create(self, **kwargs):
        if "Function 3" in kwargs["system"] or '"related"' in kwargs["system"]:
            text = json.dumps({"notes": "n", "related": [{"report_id": r, "matching_words": "nav"} for r in self.related]})
            response = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])
        else:
            response = super()._create(**kwargs)
        response.usage = SimpleNamespace(input_tokens=self.tokens[0], output_tokens=self.tokens[1])
        return response


def test_comparison_table_and_disagreements(fresh_db_path, tmp_path, monkeypatch):
    c = config.connect(fresh_db_path)
    quiet = dict(conn=c, out=lambda _: None)
    evals.run_evals(client=Model(c), csv_path=str(tmp_path / "a.csv"), **quiet)  # the app's model, no misses
    evals.run_related_evals(client=Model(c), **quiet)
    evals.run_evals(client=Model(c, misses={("R-0010", 1), ("R-0010", 2)}, tokens=(1500, 300)),
                    csv_path=str(tmp_path / "b.csv"), model="claude-sonnet-5-5", **quiet)
    evals.run_related_evals(client=Model(c, related=("R-0042", "R-0050")), model="claude-sonnet-5-5", **quiet)
    assert queries.eval_models(conn=c) == ["claude-opus-5-5", "claude-sonnet-5-5"]  # by name; the page puts the app's first
    other = queries.latest_metered_run("assess", "claude-sonnet-5-5", conn=c)
    assert other["calls"] == 30 and other["input_tokens_per_call"] == 1500 and other["output_tokens_per_call"] == 300
    c.close()

    monkeypatch.setattr(config, "DB_PATH", fresh_db_path)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    at.sidebar.button(key="nav:Evals").click().run()
    assert not at.exception
    assert at.subheader[0].value == "Model comparison"
    table = at.dataframe[0].value
    assert list(table.columns) == ["Function", "Metric", "claude-opus-5-5", "claude-sonnet-5-5"]
    row = lambda metric: table[table["Metric"] == metric].iloc[0]
    assert row("Runs passed")["claude-opus-5-5"] == "30/30 (100%)"
    assert row("Runs passed")["claude-sonnet-5-5"] == "28/30 (93%)"
    assert row("Recall")["claude-sonnet-5-5"] == "67% (6/9)"
    assert row("Input tokens per call")["claude-sonnet-5-5"] == "1,500"
    assert table[table["Metric"] == "API calls"]["claude-sonnet-5-5"].tolist() == ["30", "3"]
    per = at.dataframe[1].value
    assert list(per["Report"]) == ["R-0010", "R-0055"]
    assert per.iloc[0]["claude-opus-5-5"] == "agrees (3/3)" and "×2 (fails)" in per.iloc[0]["claude-sonnet-5-5"]
    assert per.iloc[1]["claude-sonnet-5-5"] == "missed in 3 of 3 iterations"
    # The detail sections below stay on the app's model.
    assert any(m.value.startswith("**Model:** claude-opus-5-5") for m in at.markdown)


def test_the_committed_history_shows_the_default_model_in_detail(fresh_db_path, monkeypatch):
    # eval_history.json (what the hosted app shows): Sonnet and Opus on the same cases. The comparison
    # puts the default model first; the detail sections show the default model's latest run.
    c = config.connect(fresh_db_path)
    evals.import_history(c, os.path.join(ROOT, evals.HISTORY_PATH))
    c.close()
    monkeypatch.setattr(config, "DB_PATH", fresh_db_path)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    at.sidebar.button(key="nav:Evals").click().run()
    assert not at.exception and config.MODEL == "claude-opus-5-5"
    table = at.dataframe[0].value
    assert list(table.columns) == ["Function", "Metric", "claude-opus-5-5", "claude-sonnet-5-5"]
    runs = table[table["Metric"] == "Runs passed"].iloc[0]
    assert (runs["claude-opus-5-5"], runs["claude-sonnet-5-5"]) == ("25/30 (83%)", "24/30 (80%)")
    details = [m.value for m in at.markdown if m.value.startswith("**Model:**")]
    assert len(details) == 2 and all(d.startswith("**Model:** claude-opus-5-5") for d in details)
