"""Evals: Function 1 (assess fault) on the labeled reports, 3 runs each, and Function 3 (find related
reports) on R-0060's candidate set, 3 iterations, scored against the seeds.txt tags.

Run as `python evals.py` (both suites) or `python evals.py --only assess|related`. Uses the no-write
variants ai.propose_assessment and ai.propose_related, so the review queue and links never change.
Results go to the eval tables (kept across Reset); Function 1 results also go to evals_results.csv.
"""
import argparse
import csv
import difflib
import os
import sys
import time
from datetime import datetime
from types import SimpleNamespace

import ai
import pipeline
import queries
from config import DB_PATH, MODEL, api_key, connect

ROOT = os.path.dirname(os.path.abspath(__file__))
LABELS_PATH = os.path.join(ROOT, "labels_draft.csv")
SEEDS_PATH = os.path.join(ROOT, "seeds.txt")
HISTORY_PATH = "eval_history.json"  # committed snapshot of the eval tables, shown by the hosted app
HISTORY_TABLES = ["eval_run", "eval_result", "related_eval_run", "related_eval_result", "eval_call"]
RELATED_REPORT = "R-0060"  # Function 3 eval: the confirmed report whose candidate set is scored
SEED_MATCH = 0.8           # a report takes the tag of the seed story it matches at this similarity or more
CSV_PATH = "evals_results.csv"
CHECKS = ("subsystem", "severity", "software_cause")
CSV_FIELDS = [
    "run_id", "report_id", "run_number",
    "expected_subsystem", "expected_severity", "expected_software_cause",
    "got_subsystem", "got_severity", "got_software_cause",
    "subsystem_ok", "severity_ok", "software_cause_ok", "passed", "error",
]
CSV_EXTRA = ["severity_exact_ok"]  # computed; written to the CSV, not stored in eval_result


def score(expected: dict, got: dict) -> dict:
    """One evaluator per field. Severity is scored two ways: within 1 (the pass criterion, decision 6)
    and exactly (reported beside it, so a severity that is always off by one is visible)."""
    subsystem_ok = got.get("subsystem") == expected["subsystem"]
    software_cause_ok = got.get("software_cause") is expected["software_cause"]
    sev = got.get("severity")
    is_int = isinstance(sev, int) and not isinstance(sev, bool)
    severity_ok = is_int and abs(sev - expected["severity"]) <= 1
    return {
        "subsystem_ok": subsystem_ok,
        "severity_ok": severity_ok,
        "severity_exact_ok": is_int and sev == expected["severity"],
        "software_cause_ok": software_cause_ok,
        "passed": subsystem_ok and severity_ok and software_cause_ok,
    }


FIELD_CHECKS = [  # (label, evaluator, result column or function of a result row)
    ("Subsystem", "exact match", "subsystem_ok"),
    ("Severity", "exact", "severity_exact_ok"),
    ("Severity", "within 1, the pass criterion", "severity_ok"),
    ("Software cause", "exact match", "software_cause_ok"),
    ("Whole run", "all three pass", "passed"),
]


def severity_exact(r) -> int:
    """Exact severity match for a stored eval_result row (computed from expected and got, not stored)."""
    return int(not r["error"] and r["got_severity"] == r["expected_severity"])


def field_rates(results: list[dict]) -> list[dict]:
    """Per-field pass rates: runs passed (of all runs) and reports whose every run passed."""
    per_report = {}
    for r in results:
        per_report.setdefault(r["report_id"], []).append(r)
    out = []
    for label, evaluator, col in FIELD_CHECKS:
        ok = (lambda r: severity_exact(r)) if col == "severity_exact_ok" else (lambda r, col=col: r[col])
        out.append({"field": label, "evaluator": evaluator,
                    "runs_passed": sum(ok(r) for r in results), "runs_total": len(results),
                    "reports_passed": sum(all(ok(r) for r in rs) for rs in per_report.values()),
                    "reports_total": len(per_report)})
    return out


def software_cause_confusion(results: list[dict]) -> dict:
    """Counts over runs: expected software / not software vs what the model answered (errors separate)."""
    m = {"tp": 0, "fn": 0, "fp": 0, "tn": 0, "errors": 0}
    for r in results:
        if r["error"]:
            m["errors"] += 1
        elif r["expected_software_cause"]:
            m["tp" if r["got_software_cause"] else "fn"] += 1
        else:
            m["fp" if r["got_software_cause"] else "tn"] += 1
    return m


def load_labels(path=LABELS_PATH) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    labels = []
    for r in rows:
        if r["software_cause"].strip().lower() not in ("true", "false"):
            raise ValueError(f"{r['report_id']}: software_cause must be true or false")
        labels.append({
            "report_id": r["report_id"],
            "subsystem": r["subsystem"],
            "severity": int(r["severity"]),
            "software_cause": r["software_cause"].strip().lower() == "true",
            "note": r["note"],
        })
    return labels


def _fmt(subsystem, severity, software_cause):
    sc = "software" if software_cause else "not software"
    return f"{subsystem}/{severity}/{sc}"


class MeteredClient:
    """Wraps a client for an eval run: sends every request to `model` and records each call's latency and
    token counts (one entry per API request, so a resend counts as a second call)."""

    def __init__(self, inner, model=MODEL):
        self.inner, self.model, self.calls = inner, model, []
        self.recorded = getattr(inner, "recorded", False)
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **request):
        request["model"] = self.model
        start = time.perf_counter()
        try:
            response = self.inner.messages.create(**request)
        except Exception:
            self.calls.append({"latency_ms": (time.perf_counter() - start) * 1000, "input_tokens": None,
                               "output_tokens": None})
            raise
        usage = getattr(response, "usage", None)
        self.calls.append({"latency_ms": (time.perf_counter() - start) * 1000,
                           "input_tokens": getattr(usage, "input_tokens", None),
                           "output_tokens": getattr(usage, "output_tokens", None)})
        return response

    def since(self, n, suite, report_id, run_number):
        """eval_call rows for the calls made after the first `n` (run_id is filled in when it is known)."""
        return [{"suite": suite, "report_id": report_id, "run_number": run_number, "call_number": i, **call}
                for i, call in enumerate(self.calls[n:], start=1)]


def _save_calls(c, run_id, calls):
    c.executemany(
        "INSERT INTO eval_call (suite, run_id, report_id, run_number, call_number, latency_ms, input_tokens,"
        " output_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(k["suite"], run_id, k["report_id"], k["run_number"], k["call_number"], k["latency_ms"],
          k["input_tokens"], k["output_tokens"]) for k in calls])


def run_evals(runs_per_report=3, client=None, conn=None, csv_path=CSV_PATH, labels_path=LABELS_PATH,
              out=print, progress=None, model=MODEL) -> dict:
    """Function 1 on every labeled report, `runs_per_report` times, against `model` (default: the app's)."""
    labels = load_labels(labels_path)
    own = conn is None
    c = connect() if own else conn
    try:
        pipeline.ensure_eval_tables(c)
        client = MeteredClient(client or ai.get_client(), model)
        calls = []
        started_at = datetime.now().isoformat(timespec="seconds")
        results = []
        for label in labels:
            rid = label["report_id"]
            for n in range(1, runs_per_report + 1):
                row = {
                    "report_id": rid, "run_number": n,
                    "expected_subsystem": label["subsystem"], "expected_severity": label["severity"],
                    "expected_software_cause": int(label["software_cause"]),
                    "got_subsystem": None, "got_severity": None, "got_software_cause": None,
                    "subsystem_ok": 0, "severity_ok": 0, "software_cause_ok": 0, "passed": 0, "error": None,
                }
                before = len(client.calls)
                try:
                    got = ai.propose_assessment(rid, client=client, conn=c)
                except ai.AIError as e:
                    row["error"] = str(e)
                else:
                    row.update({"got_subsystem": got["subsystem"], "got_severity": got["severity"],
                                "got_software_cause": int(got["software_cause"])})
                    row.update({k: int(v) for k, v in score(label, got).items() if k != "severity_exact_ok"})
                finally:
                    calls += client.since(before, "assess", rid, n)
                results.append(row)
                if progress:
                    progress(f"{rid} run {n}: {'pass' if row['passed'] else 'FAIL'}")

        runs_total = len(results)
        runs_passed = sum(r["passed"] for r in results)
        per_report = {}
        for r in results:
            per_report.setdefault(r["report_id"], []).append(r)
        reports_total = len(per_report)
        reports_passed = sum(all(r["passed"] for r in rs) for rs in per_report.values())
        summary = {
            "started_at": started_at, "model": client.model, "runs_per_report": runs_per_report,
            "runs_passed": runs_passed, "runs_total": runs_total,
            "run_pass_rate": runs_passed / runs_total if runs_total else 0.0,
            "reports_passed": reports_passed, "reports_total": reports_total,
            "report_pass_rate": reports_passed / reports_total if reports_total else 0.0,
        }

        with c:
            cur = c.execute(
                "INSERT INTO eval_run (started_at, model, runs_per_report, runs_passed, runs_total, run_pass_rate,"
                " reports_passed, reports_total, report_pass_rate) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                tuple(summary[k] for k in ("started_at", "model", "runs_per_report", "runs_passed", "runs_total",
                                           "run_pass_rate", "reports_passed", "reports_total",
                                           "report_pass_rate")),
            )
            run_id = cur.lastrowid
            for r in results:
                r["run_id"] = run_id
            c.executemany(
                f"INSERT INTO eval_result ({', '.join(CSV_FIELDS)}) VALUES ({', '.join('?' * len(CSV_FIELDS))})",
                [tuple(r[k] for k in CSV_FIELDS) for r in results],
            )
            _save_calls(c, run_id, calls)
    finally:
        if own:
            c.close()

    summary["run_id"] = run_id
    _write_csv(csv_path, results, summary)
    _print_report(out, labels, per_report, summary, results)
    return {**summary, "results": results}


def _write_csv(path, results, summary):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(CSV_FIELDS + CSV_EXTRA)
        for r in results:
            w.writerow([r[k] for k in CSV_FIELDS] + [severity_exact(r)])
        w.writerow([
            "SUMMARY", f"run_id={summary['run_id']}", f"model={summary['model']}",
            f"run_level={summary['runs_passed']}/{summary['runs_total']}",
            f"run_pass_rate={summary['run_pass_rate']:.3f}",
            f"report_level={summary['reports_passed']}/{summary['reports_total']}",
            f"report_pass_rate={summary['report_pass_rate']:.3f}",
        ])


def _failed_checks(r):
    if r["error"]:
        return ["error"]
    return [k for k in CHECKS if not r[f"{k}_ok"]]


def _print_report(out, labels, per_report, s, results):
    notes = {l["report_id"]: l["note"] for l in labels}
    out(f"Eval run {s['run_id']} · model {s['model']} · {s['runs_per_report']} runs per report")
    out("")
    for rid, rs in per_report.items():
        failed = sorted({k for r in rs for k in _failed_checks(r)})
        line = f"  {rid}  {sum(r['passed'] for r in rs)}/{len(rs)} passed"
        if failed:
            line += f"   failed: {', '.join(failed)}"
        out(line)
    misses = [r for rs in per_report.values() for r in rs if not r["passed"]]
    out("")
    out(f"Per-report misses ({len(misses)} runs):" if misses else "Per-report misses: none")
    for r in misses:
        expected = _fmt(r["expected_subsystem"], r["expected_severity"], r["expected_software_cause"])
        if r["error"]:
            got = f"error: {r['error']}"
        else:
            got = _fmt(r["got_subsystem"], r["got_severity"], r["got_software_cause"])
        out(f"  {r['report_id']} run {r['run_number']}: expected {expected}, got {got}"
            f"  [{', '.join(_failed_checks(r))}]  note: {notes.get(r['report_id'], '')}")
    out("")
    out(f"Run-level pass rate:    {s['runs_passed']}/{s['runs_total']} ({s['run_pass_rate']:.1%})")
    out(f"Report-level pass rate: {s['reports_passed']}/{s['reports_total']} ({s['report_pass_rate']:.1%})"
        " (a report passes only if all its runs pass)")
    out("")
    out(f"{'Per field':<48}runs     reports (all runs pass)")
    for f in field_rates(results):
        out(f"  {f['field'] + ' (' + f['evaluator'] + ')':<46}{f['runs_passed']:>2}/{f['runs_total']:<6}"
            f"{f['reports_passed']:>2}/{f['reports_total']}")
    m = software_cause_confusion(results)
    out("")
    out("Software cause over runs     model: software   model: not software")
    out(f"  expected software          {m['tp']:>8}          {m['fn']:>8}")
    out(f"  expected not software      {m['fp']:>8}          {m['tn']:>8}")
    if m["errors"]:
        out(f"  errors: {m['errors']}")


# ---------------------------------------------------------------- Function 3: find related reports

def _norm(text):
    return " ".join(text.lower().split())


def load_seed_tags(path=SEEDS_PATH) -> list[tuple[str, str]]:
    """(tag, narrative) per line of seeds.txt: PLANTED, DECOY or ROUTINE."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            tag, sep, text = line.partition("|")
            if sep:
                out.append((tag.strip(), text.strip()))
    return out


def seed_tag(narrative, seeds) -> str:
    """The tag of the seed story a report was generated from (best match at SEED_MATCH or more), else 'none'.
    Reports reuse seed stories with typos, case changes and sign-offs, so the match is by similarity."""
    best, ratio = "none", 0.0
    for tag, text in seeds:
        r = difflib.SequenceMatcher(None, _norm(text), _norm(narrative)).ratio()
        if r > ratio:
            best, ratio = tag, r
    return best if ratio >= SEED_MATCH else "none"


def related_labels(report_id=RELATED_REPORT, conn=None, seeds_path=SEEDS_PATH) -> tuple[str, list[dict]]:
    """The candidate set Function 3 sees for `report_id` (reporting hull's build), each with its seeds.txt
    tag; expected = PLANTED (the same planted software fault). Returns (build_version, candidates)."""
    seeds = load_seed_tags(seeds_path)
    c = conn or connect()
    try:
        report = queries.get_report(report_id, conn=c)
        build = queries.get_vessel(report["hull_id"], conn=c)["build_version"]
        cands = queries.candidate_reports(report_id, build, conn=c)
    finally:
        if conn is None:
            c.close()
    for r in cands:
        r["tag"] = seed_tag(r["narrative"], seeds)
        r["expected"] = r["tag"] == "PLANTED"
    return build, cands


def with_incoming(c):
    """An in-memory copy of the db with every incoming report received. Evals look at the whole dataset;
    the copy keeps them from changing the review queue (R-0060 arrives only with Receive new report)."""
    import actions
    scratch = connect(":memory:")
    c.backup(scratch)
    while queries.incoming_reports(conn=scratch):
        actions.receive_report(conn=scratch)
    return scratch


def run_related_evals(iterations=3, report_id=RELATED_REPORT, client=None, conn=None, out=print,
                      progress=None, seeds_path=SEEDS_PATH, model=MODEL) -> dict:
    """Call Function 3 `iterations` times on the report's candidate set; score precision and recall
    against the seeds.txt tags. Uses ai.propose_related, so no proposal or link is written."""
    own = conn is None
    c = connect() if own else conn
    try:
        pipeline.ensure_eval_tables(c)
        data = c if queries.get_report(report_id, conn=c) else with_incoming(c)
        build, cands = related_labels(report_id, conn=data, seeds_path=seeds_path)
        client = MeteredClient(client or ai.get_client(), model)
        calls = []
        started_at = datetime.now().isoformat(timespec="seconds")
        rows = []
        tp = fp = fn = exact = 0
        expected = {r["report_id"] for r in cands if r["expected"]}
        for n in range(1, iterations + 1):
            error, proposed = None, set()
            before = len(client.calls)
            try:
                proposed = set(ai.propose_related(report_id, build_version=build, client=client, conn=data)["related"])
            except ai.AIError as e:
                error = str(e)
            finally:
                calls += client.since(before, "related", report_id, n)
            for r in cands:
                rows.append({"iteration": n, "candidate_id": r["report_id"], "tag": r["tag"],
                             "expected": int(r["expected"]),
                             "proposed": None if error else int(r["report_id"] in proposed), "error": error})
            tp += len(proposed & expected)
            fp += len(proposed - expected)
            fn += len(expected - proposed)
            exact += int(error is None and proposed == expected)
            if progress:
                progress(f"{report_id} iteration {n}: proposed {sorted(proposed) if not error else 'error'}")
        summary = {
            "started_at": started_at, "model": client.model, "report_id": report_id, "iterations": iterations,
            "candidates": len(cands), "positives": len(expected), "true_pos": tp, "false_pos": fp, "false_neg": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "iterations_exact": exact,
        }
        cols = list(summary)
        with c:
            run_id = c.execute(
                f"INSERT INTO related_eval_run ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                tuple(summary[k] for k in cols),
            ).lastrowid
            c.executemany(
                "INSERT INTO related_eval_result (run_id, iteration, candidate_id, tag, expected, proposed, error)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(run_id, r["iteration"], r["candidate_id"], r["tag"], r["expected"], r["proposed"], r["error"])
                 for r in rows],
            )
            _save_calls(c, run_id, calls)
    finally:
        if own:
            c.close()
    summary["run_id"] = run_id
    _print_related(out, summary, cands, rows)
    return {**summary, "results": rows}


def _pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def _print_related(out, s, cands, rows):
    out(f"Function 3 eval run {s['run_id']} · model {s['model']} · {s['report_id']} · {s['iterations']} iterations")
    out(f"  candidate set: {s['candidates']} reports from build hulls in the 14 days before; "
        f"{s['positives']} tagged PLANTED in seeds.txt (the expected matches)")
    for r in cands:
        got = "".join("?" if x["proposed"] is None else ("x" if x["proposed"] else ".")
                      for x in rows if x["candidate_id"] == r["report_id"])
        out(f"  {r['report_id']}  {r['tag']:<8} expected {'yes' if r['expected'] else 'no ':<3}  proposed per iteration: {got}")
    out(f"  precision {_pct(s['precision'])} ({s['true_pos']}/{s['true_pos'] + s['false_pos']}), "
        f"recall {_pct(s['recall'])} ({s['true_pos']}/{s['true_pos'] + s['false_neg']}), "
        f"exact set in {s['iterations_exact']}/{s['iterations']} iterations")


# ---------------------------------------------------------------- eval history snapshot

def export_history(conn, path=os.path.join(ROOT, HISTORY_PATH)) -> dict:
    """Write every eval run and result to a JSON file (for the hosted app, which has no local db)."""
    import json
    pipeline.ensure_eval_tables(conn)
    data = {t: [dict(zip([d[0] for d in cur.description], row)) for row in cur.fetchall()]
            for t in HISTORY_TABLES for cur in [conn.execute(f"SELECT * FROM {t} ORDER BY rowid")]}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    return {t: len(rows) for t, rows in data.items()}


def import_history(conn, path) -> dict:
    """Load an exported eval history into a db's eval tables (replacing rows with the same keys)."""
    import json
    pipeline.ensure_eval_tables(conn)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    with conn:
        for t in HISTORY_TABLES:
            for row in data.get(t, []):
                cols = list(row)
                conn.execute(f"INSERT OR REPLACE INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [row[k] for k in cols])
    return {t: len(data.get(t, [])) for t in HISTORY_TABLES}


# ---------------------------------------------------------------- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the labeled evals (Function 1 and Function 3).")
    parser.add_argument("--only", choices=["assess", "related"], help="run one suite only")
    parser.add_argument("--model", default=MODEL,
                        help=f"the model to evaluate (default: {MODEL}, the app's; the app's model does not change)")
    parser.add_argument("--export-history", action="store_true",
                        help=f"no model calls: write the db's eval history to {HISTORY_PATH} (shown by the hosted app)")
    args = parser.parse_args(argv)
    if args.export_history:
        c = connect()
        counts = export_history(c)
        c.close()
        print(f"Wrote {HISTORY_PATH}: " + ", ".join(f"{t} {n}" for t, n in counts.items()))
        return
    if not api_key():
        sys.exit("ANTHROPIC_API_KEY is not set (environment or .env). Evals need the model.")
    if not pipeline.schema_current(DB_PATH):  # missing or built by an older version (eval rows are kept)
        pipeline.build_db()
    progress = lambda msg: print(f"  ... {msg}", file=sys.stderr, flush=True)
    if args.only in (None, "assess"):
        run_evals(progress=progress, model=args.model)
        print(f"\nSaved to {DB_PATH} (eval_run, eval_result) and {CSV_PATH}\n")
    if args.only in (None, "related"):
        run_related_evals(progress=progress, model=args.model)
        print(f"\nSaved to {DB_PATH} (related_eval_run, related_eval_result)")


if __name__ == "__main__":
    main()
