"""API key lookup: Streamlit secrets, then the environment, then .env. The key is never shown or logged."""
import os

import pytest
from streamlit.testing.v1 import AppTest

import config
from conftest import ROOT

PAGES = ["Review queue", "Exposure view", "Mission board", "Object view", "Data & model", "Evals"]


@pytest.fixture
def env_file(tmp_path):
    p = tmp_path / ".env"
    p.write_text("ANTHROPIC_API_KEY=sk-from-dotenv\n")
    return str(p)


def test_secrets_then_environment_then_dotenv(monkeypatch, env_file):
    secrets = {}
    monkeypatch.setattr(config, "_secret", lambda name: secrets.get(name))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert config.api_key(env_file) == "sk-from-dotenv"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-from-env")
    assert config.api_key(env_file) == "sk-from-env"
    secrets["ANTHROPIC_API_KEY"] = "sk-from-secrets"
    assert config.api_key(env_file) == "sk-from-secrets"
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-from-env"  # nothing is written to the environment


def test_no_key_anywhere(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_secret", lambda name: None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert config.api_key(str(tmp_path / "missing.env")) is None


def test_secrets_are_read_from_streamlit_secrets_in_the_app(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "ontology.db"))
    monkeypatch.delenv("DEMO_MODE", raising=False)
    monkeypatch.delenv("SESSION_DB", raising=False)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60)
    at.secrets["DEMO_MODE"] = True  # a secret switches demo mode on, over the environment
    at.run()
    assert not at.exception and "_session_db" in at.session_state


def test_the_key_never_appears_on_any_page(monkeypatch, tmp_path):
    secret = "sk-ant-test-DO-NOT-SHOW-0123456789"
    monkeypatch.setattr(config, "api_key", lambda *a, **k: secret)
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "ontology.db"))
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    for page in PAGES:
        at.sidebar.button(key=f"nav:{page}").click().run()
        assert not at.exception
        shown = [e.value for kind in ("markdown", "caption", "text", "info", "warning", "error", "success")
                 for e in getattr(at, kind)] + [str(t.value) for t in at.dataframe]
        assert not any(secret in str(v) for v in shown), page
