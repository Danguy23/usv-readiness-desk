"""Constants, the shared SQLite connection helper, and the API key lookup."""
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


def connect(db_path=None):
    """Open SQLite with foreign keys on and dict-style rows."""
    conn = sqlite3.connect(db_path or DB_PATH)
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
