"""Constants, settings, the shared SQLite connection helper, and the API key lookup."""
import os
import sqlite3

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

MODEL = "claude-sonnet-5-5"
DB_PATH = "ontology.db"
TOMORROW = "2026-12-13"
HISTORY_DAYS = 14
DEDUP_MINUTES = 15
SUBSYSTEMS = [
    "Propulsion",
    "Power",
    "Comms",
    "Positioning",
    "Autonomy",
    "Sensors",
    "Hull/Mechanical",
    "Payload",
]
SEVERITIES = range(1, 5)
DEFAULT_DECIDER = "OPSO (demo)"
SCENARIO_START = "2026-12-12T19:00:00"  # scenario time when the db is built or Reset: the evening before TOMORROW
REVIEW_HISTORY = "review_history.csv"   # assessments of older reports, confirmed before the scenario starts  # who a decision is recorded as, unless the person types another name


# ---------------------------------------------------------------- settings

def setting(name, default=None):
    """A deployment setting: Streamlit secrets first, then the environment, then `default`.
    Secrets are read only if Streamlit is installed and a secrets file or hosted secrets exist."""
    try:
        import streamlit as st
        if name in st.secrets:
            return st.secrets[name]
    except Exception:  # no secrets file, or not running under Streamlit
        pass
    return os.environ.get(name, default)


def flag(name, default=False) -> bool:
    value = setting(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- database

_db_resolver = None  # set by the app in per-session mode: returns this browser session's db path, or None


def set_db_resolver(fn):
    global _db_resolver
    _db_resolver = fn


def current_db_path() -> str:
    """The db this call should use: the current browser session's copy in per-session mode, else DB_PATH."""
    if _db_resolver is not None:
        path = _db_resolver()
        if path:
            return path
    return DB_PATH


def connect(db_path=None):
    """Open SQLite with foreign keys on and dict-style rows."""
    conn = sqlite3.connect(db_path or current_db_path())
    conn.execute("PRAGMA foreign_keys = ON")
    conn.row_factory = sqlite3.Row
    return conn


def api_key(env_file=ENV_FILE):
    """ANTHROPIC_API_KEY from the environment, else from the git-ignored .env file.

    The value is returned to the caller (ai.py, for model calls only). It is never
    written to os.environ and never stored in code or the db. Returns None if absent.
    """
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    try:
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("export "):
                    line = line[len("export "):]
                name, sep, value = line.partition("=")
                if sep and name.strip() == "ANTHROPIC_API_KEY":
                    return value.strip().strip("'\"") or None
    except FileNotFoundError:
        pass
    return None
