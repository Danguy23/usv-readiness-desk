"""Per-session data for public hosting (no Streamlit here; app.py wires it in).

A pristine start-state db is built once per server process. Each browser session gets its own copy, so
visitors never see each other's actions. Reset recopies only that session's db and restarts its scenario
clock. Eval history comes from the committed eval_history.json into the pristine db, so every copy shows
the same history; nothing in the app writes eval tables.
"""
import glob
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from datetime import datetime

import evals
import pipeline

ROOT = os.path.dirname(os.path.abspath(__file__))
MAX_AGE_HOURS = 12  # session copies older than this are deleted when a new session starts


def session_dir() -> str:
    path = os.environ.get("USV_SESSION_DIR") or os.path.join(tempfile.gettempdir(), "usv-desk-sessions")
    os.makedirs(path, exist_ok=True)
    return path


def build_pristine(path=None, data_dir=ROOT) -> str:
    """Build the start-state db from the input files and load the committed eval history."""
    path = path or os.path.join(session_dir(), f"pristine-{os.getpid()}-{uuid.uuid4().hex[:8]}.db")
    if os.path.exists(path):
        os.remove(path)
    pipeline.build_db(db_path=path, data_dir=data_dir)
    history = os.path.join(data_dir, evals.HISTORY_PATH)
    if os.path.exists(history):
        c = sqlite3.connect(path)
        try:
            evals.import_history(c, history)
        finally:
            c.close()
    return path


def _copy(pristine, path):
    src, dst = sqlite3.connect(pristine), sqlite3.connect(path)
    try:
        src.backup(dst)
        # The copy's scenario clock starts now, not when the pristine db was built.
        dst.execute("UPDATE scenario_clock SET started_wall = ?", (datetime.now().isoformat(timespec="seconds"),))
        dst.commit()
    finally:
        src.close()
        dst.close()


def new_session_db(pristine) -> str:
    """A fresh copy of the pristine db for one browser session. Old copies are cleaned up first."""
    cleanup()
    path = os.path.join(session_dir(), f"session-{uuid.uuid4().hex}.db")
    _copy(pristine, path)
    return path


def reset_session_db(pristine, path) -> str:
    """Recopy the pristine db over this session's copy (Reset in per-session mode)."""
    tmp = path + ".tmp"
    _copy(pristine, tmp)
    shutil.move(tmp, path)
    return path


def cleanup(max_age_hours=MAX_AGE_HOURS):
    cutoff = time.time() - max_age_hours * 3600
    for f in glob.glob(os.path.join(session_dir(), "session-*.db")):
        try:
            if os.path.getmtime(f) < cutoff:
                os.remove(f)
        except OSError:
            pass
