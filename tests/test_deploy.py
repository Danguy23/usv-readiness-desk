"""Deployment files: the Render Blueprint and the Streamlit config, and that the app needs only env vars."""
import os
import re
import tomllib

import config
from conftest import ROOT


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_render_blueprint():
    text = read("render.yaml")
    for line in ("type: web", "runtime: python", "plan: starter", "branch: main", "autoDeployTrigger: commit",
                 "buildCommand: pip install -r requirements.txt",
                 "startCommand: streamlit run app.py --server.port $PORT --server.address 0.0.0.0 "
                 "--server.headless true"):
        assert re.search(rf"^\s*-?\s*{re.escape(line)}\s*$", text, re.M), line
    version = re.search(r"key: PYTHON_VERSION\n\s+value: (\S+)", text).group(1)
    assert re.fullmatch(r"3\.1[23]\.\d+", version)  # Render needs a full version; streamlit 1.68 needs >= 3.11
    assert re.search(r'key: DEMO_MODE\n\s+value: "true"', text)
    assert "ANTHROPIC_API_KEY" not in text and "ACCESS_PASSWORD" not in text and "sk-ant" not in text


def test_streamlit_config_hides_developer_menus_and_usage_stats():
    cfg = tomllib.loads(read(".streamlit/config.toml"))
    assert cfg["client"]["toolbarMode"] in ("viewer", "minimal")
    assert cfg["browser"]["gatherUsageStats"] is False
    assert cfg["theme"]["base"] == "dark"


def test_settings_come_from_the_environment_without_a_secrets_file(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "_secret", lambda name: None)  # what _secret returns with no secrets file
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("ACCESS_PASSWORD", "pw")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert config.flag("DEMO_MODE") is True
    assert config.setting("ACCESS_PASSWORD") == "pw"
    assert config.api_key(str(tmp_path / "no.env")) is None


def test_secret_lookup_without_a_secrets_file_is_none():
    # Under a plain Python process (no Streamlit runtime, no secrets file) the lookup must not raise.
    assert config._secret("SOME_SETTING_THAT_IS_NOT_SET") is None
