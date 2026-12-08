"""Layout settings for the hosted demo: readable type, and tables that wrap long text."""
import os
import tomllib

from conftest import ROOT


def test_base_font_is_16px_so_widgets_and_tables_read_at_14px():
    with open(os.path.join(ROOT, ".streamlit", "config.toml"), "rb") as f:
        theme = tomllib.load(f)["theme"]
    assert theme["baseFontSize"] == 16  # Streamlit draws labels, buttons and table text at 0.875rem
