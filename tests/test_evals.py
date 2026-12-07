import csv
import json
from types import SimpleNamespace

import pytest

import evals
import queries

EXPECTED = {"subsystem": "Autonomy", "severity": 2, "software_cause": True}


def test_score_exact_match():
    s = evals.score(EXPECTED, dict(EXPECTED))
    assert s == {"subsystem_ok": True, "severity_ok": True, "software_cause_ok": True, "passed": True}


@pytest.mark.parametrize("severity,ok", [(1, True), (3, True), (4, False)])
def test_score_severity_tolerance(severity, ok):
    s = evals.score(EXPECTED, {**EXPECTED, "severity": severity})
    assert s["severity_ok"] is ok and s["passed"] is ok


def test_score_wrong_subsystem():
    s = evals.score(EXPECTED, {**EXPECTED, "subsystem": "Comms"})
    assert not s["subsystem_ok"] and not s["passed"] and s["severity_ok"] and s["software_cause_ok"]


def test_score_wrong_software_cause():
    s = evals.score(EXPECTED, {**EXPECTED, "software_cause": False})
    assert not s["software_cause_ok"] and not s["passed"]


class LabelEcho:
    """Fake client that answers each report with its label, except the listed (report, call) misses."""

    def __init__(self, conn, misses=()):
        self.labels = {l["report_id"]: l for l in evals.load_labels()}
        self.by_narrative = {queries.get_report(rid, conn=conn)["narrative"]: rid for rid in self.labels}
        self.misses = set(misses)
        self.counts = {}
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        user = kwargs["messages"][0]["content"]
        narrative = user.split("\n")[1]
        rid = self.by_narrative[narrative]
        self.counts[rid] = self.counts.get(rid, 0) + 1
        label = self.labels[rid]
        reply = {"subsystem": label["subsystem"], "severity": label["severity"],
                 "software_cause": label["software_cause"], "rationale": "Echoes the label."}
        if (rid, self.counts[rid]) in self.misses:
            reply["software_cause"] = not reply["software_cause"]
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(reply))])


def test_run_evals_rates_with_one_miss(conn, tmp_path):
    csv_path = tmp_path / "evals_results.csv"
    client = LabelEcho(conn, misses={("R-0010", 2)})
    lines = []
    out = evals.run_evals(client=client, conn=conn, csv_path=str(csv_path), out=lines.append)

    assert (out["runs_passed"], out["runs_total"]) == (29, 30)
    assert (out["reports_passed"], out["reports_total"]) == (9, 10)
    assert out["run_pass_rate"] == pytest.approx(29 / 30)
    assert out["report_pass_rate"] == pytest.approx(0.9)

    rows = conn.execute("SELECT * FROM eval_result WHERE run_id = ?", (out["run_id"],)).fetchall()
    assert len(rows) == 30
    failed = [(r["report_id"], r["run_number"]) for r in rows if not r["passed"]]
    assert failed == [("R-0010", 2)]
    run = queries.latest_eval_run(conn=conn)
    assert (run["runs_passed"], run["reports_passed"], run["model"]) == (29, 9, "claude-sonnet-5-5")

    with open(csv_path, newline="") as f:
        data = list(csv.reader(f))
    assert len(data) == 1 + 30 + 1
    assert data[-1][0] == "SUMMARY" and "run_level=29/30" in data[-1] and "report_level=9/10" in data[-1]

    text = "\n".join(lines)
    assert "R-0010  2/3 passed   failed: software_cause" in text
    assert "R-0010 run 2: expected Positioning/1/not software, got Positioning/1/software" in text
    assert "Run-level pass rate:    29/30" in text and "Report-level pass rate: 9/10" in text


def test_run_evals_does_not_touch_review_queue(conn, tmp_path):
    before = [tuple(r) for r in conn.execute("SELECT * FROM fault_report ORDER BY report_id")]
    evals.run_evals(client=LabelEcho(conn), conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None)
    after = [tuple(r) for r in conn.execute("SELECT * FROM fault_report ORDER BY report_id")]
    assert after == before


def test_run_evals_records_errors_as_failed_runs(conn, tmp_path):
    class Broken:
        messages = SimpleNamespace(create=lambda **kw: SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text="not json")]))

    out = evals.run_evals(client=Broken(), conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None)
    assert out["runs_passed"] == 0 and out["reports_passed"] == 0
    rows = conn.execute("SELECT error FROM eval_result WHERE run_id = ?", (out["run_id"],)).fetchall()
    assert len(rows) == 30 and all("failed twice" in r["error"] for r in rows)
