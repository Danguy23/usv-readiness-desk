"""Recorded AI responses for the public demo.

A request is identified by a hash of exactly what is sent (model, system prompt, messages). The recording
client wraps a live client and keeps every reply; the replay client answers only requests it has a
recording for, through the same parse/validate/filter path as a live call, and raises NoRecording
otherwise. Recordings live in demo_recordings.json, made by tools/record_demo.py from real calls.
"""
import hashlib
import json
import os
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.abspath(__file__))
RECORDINGS_PATH = os.path.join(ROOT, "demo_recordings.json")
NO_RECORDING = "Live AI is off in the public demo"


class NoRecording(Exception):
    """No recorded response for this exact request."""


def request_key(request: dict) -> str:
    body = {k: request[k] for k in ("model", "system", "messages")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _response(text):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


class RecordingClient:
    """Passes requests to a live client and records each reply text with its request key."""

    recorded = False

    def __init__(self, live):
        self.live = live
        self.records = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **request):
        response = self.live.messages.create(**request)
        text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
        self.records.append({"request_key": request_key(request), "reply": text,
                             "stop_reason": getattr(response, "stop_reason", None)})
        return response


class ReplayClient:
    """Answers from recordings only. `recorded = True` makes ai.py label what it stores as recorded."""

    recorded = True

    def __init__(self, recordings=None, path=RECORDINGS_PATH):
        self.recordings = load(path) if recordings is None else recordings
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **request):
        rec = self.recordings.get(request_key(request))
        if rec is None:
            raise NoRecording(NO_RECORDING)
        return _response(rec["reply"])


def load(path=RECORDINGS_PATH) -> dict:
    """request key -> recording."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {r["request_key"]: r for r in json.load(f)["recordings"]}
