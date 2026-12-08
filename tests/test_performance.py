"""Startup work the public demo does not need stays out of the import path."""
import subprocess
import sys

from conftest import ROOT


def test_modules_import_without_the_sdk_or_the_graph_component():
    # app.py's imports, minus Streamlit's script run: neither the Anthropic SDK (only live calls need it)
    # nor streamlit-agraph (only the Object view draws a graph) is imported.
    code = ("import sys; import actions, ai, config, evals, graph_layout, pipeline, queries, replay, sessions; "
            "print('anthropic' in sys.modules, 'streamlit_agraph' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "False"]


def test_a_live_client_imports_the_sdk(monkeypatch):
    import ai
    monkeypatch.setattr(ai, "api_key", lambda *a, **k: "test-key")
    client = ai.get_client()
    import anthropic
    assert isinstance(client, anthropic.Anthropic)
    assert ai._api_errors() == (anthropic.APIError,)
