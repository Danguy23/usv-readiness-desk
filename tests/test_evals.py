import csv
import json
from types import SimpleNamespace

import pytest

import evals
import queries

EXPECTED = {"subsystem": "Autonomy", "severity": 2, "software_cause": True}


def test_score_exact_match():
    s = evals.score(EXPECTED, dict(EXPECTED))
    assert s == {"subsystem_ok": True, "severity_ok": True, "severity_exact_ok": True, "software_cause_ok": True,
                 "passed": True}


@pytest.mark.parametrize("severity,ok", [(1, True), (3, True), (4, False)])
def test_score_severity_tolerance(severity, ok):
    s = evals.score(EXPECTED, {**EXPECTED, "severity": severity})
    assert s["severity_ok"] is ok and s["passed"] is ok
    assert s["severity_exact_ok"] is False  # within 1 and exact are scored separately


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
    assert (run["runs_passed"], run["reports_passed"], run["model"]) == (29, 9, "claude-opus-5-5")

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


def test_field_rates_and_confusion(conn, tmp_path):
    # The echo client answers each label, flipping software cause on the listed (report, call) misses:
    # R-0010 run 2 becomes a false positive, R-0042 run 1 a false negative.
    client = LabelEcho(conn, misses={("R-0010", 2), ("R-0042", 1)})
    lines = []
    out = evals.run_evals(client=client, conn=conn, csv_path=str(tmp_path / "e.csv"), out=lines.append)
    results = out["results"]
    rates = {(f["field"], f["evaluator"]): (f["runs_passed"], f["reports_passed"]) for f in evals.field_rates(results)}
    assert rates[("Software cause", "exact match")] == (28, 8)
    assert rates[("Severity", "exact")] == (30, 10) and rates[("Subsystem", "exact match")] == (30, 10)
    assert rates[("Whole run", "all three pass")] == (28, 8)
    assert evals.software_cause_confusion(results) == {"tp": 8, "fn": 1, "fp": 1, "tn": 20, "errors": 0}
    text = "\n".join(lines)
    assert "Severity (exact)" in text and "expected software                 8                 1" in text
    # A severity off by one passes within 1 but not exactly.
    conn.execute("UPDATE eval_result SET got_severity = got_severity - 1 WHERE report_id = 'R-0050'")
    rows = queries.eval_results(out["run_id"], conn=conn)
    rates = {(f["field"], f["evaluator"]): f["runs_passed"] for f in evals.field_rates(rows)}
    assert rates[("Severity", "exact")] == 27 and rates[("Severity", "within 1, the pass criterion")] == 30
    with open(tmp_path / "e.csv", newline="") as f:
        data = list(csv.reader(f))
    assert data[0][-1] == "severity_exact_ok" and all(row[-1] == "1" for row in data[1:-1])


def test_r0032_label_is_autonomy_with_a_hardware_cause():
    label = {l["report_id"]: l for l in evals.load_labels()}["R-0032"]
    assert (label["subsystem"], label["severity"], label["software_cause"]) == ("Autonomy", 3, False)
    assert label["note"].startswith("Subsystem is where it showed up (navigation acting weird)")


def test_labels_follow_the_new_severity_scale():
    labels = {l["report_id"]: l for l in evals.load_labels()}
    # R-0012 changed in revision 4 (DECISIONS.md lists why); R-0042 went to 3 and back to 2 in A.5.
    assert labels["R-0012"]["severity"] == 2 and labels["R-0042"]["severity"] == 2
    assert {r: l["severity"] for r, l in labels.items()} == {
        "R-0002": 2, "R-0005": 2, "R-0010": 1, "R-0012": 2, "R-0024": 2, "R-0027": 2, "R-0032": 3,
        "R-0042": 2, "R-0050": 3, "R-0055": 2}


class Usage(LabelEcho):
    """LabelEcho that also reports token usage and remembers the model each request named."""

    def __init__(self, conn):
        super().__init__(conn)
        self.models = []

    def _create(self, **kwargs):
        self.models.append(kwargs["model"])
        response = super()._create(**kwargs)
        response.usage = SimpleNamespace(input_tokens=1200, output_tokens=90)
        return response


def test_the_model_is_chosen_per_eval_run_and_each_call_is_metered(conn, tmp_path):
    import ai
    import config
    client = Usage(conn)
    out = evals.run_evals(client=client, conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None,
                          model="claude-sonnet-5-5")
    assert out["model"] == "claude-sonnet-5-5" and set(client.models) == {"claude-sonnet-5-5"} and len(client.models) == 30
    assert conn.execute("SELECT model FROM eval_run WHERE run_id = ?", (out["run_id"],)).fetchone()[0] == "claude-sonnet-5-5"
    calls = conn.execute("SELECT * FROM eval_call WHERE suite = 'assess' AND run_id = ?", (out["run_id"],)).fetchall()
    assert len(calls) == 30 and all(c["latency_ms"] >= 0 and c["input_tokens"] == 1200 and c["output_tokens"] == 90
                                    for c in calls)
    # The app's model is untouched; the eval run's model shows in its own ai_log rows.
    assert config.MODEL == "claude-opus-5-5" and ai.request_model(object()) == "claude-opus-5-5"
    assert {r["model"] for r in conn.execute("SELECT model FROM ai_log")} == {"claude-sonnet-5-5"}


def test_a_resend_is_a_second_metered_call(conn, tmp_path):
    class Flaky(LabelEcho):
        def _create(self, **kwargs):
            if not hasattr(self, "failed"):
                self.failed = True
                return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="not json")])
            return super()._create(**kwargs)

    out = evals.run_evals(client=Flaky(conn), conn=conn, csv_path=str(tmp_path / "e.csv"), out=lambda _: None)
    assert out["model"] == "claude-opus-5-5"
    rows = conn.execute("SELECT report_id, run_number, call_number FROM eval_call WHERE run_id = ?"
                        " ORDER BY rowid", (out["run_id"],)).fetchall()
    assert len(rows) == 31 and tuple(rows[1]) == (rows[0][0], 1, 2)  # the first run needed a resend
