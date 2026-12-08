"""Record real Claude responses for the public demo (demo_recordings.json).

Runs the reachable AI steps of the scripted demo and the Object view walk against live Claude on a
scratch db, capturing each exact request and reply:
- Function 1 (assess fault) on R-0060 as it arrives (Receive new report), then on every other report in
  the start-state review queue (Assess with AI);
- Function 2 (explain exposure) on R-0060 before any link is confirmed, and after the links Function 3
  proposed are confirmed;
- Function 3 (find related reports) on R-0060.
R-0060 is confirmed with the recorded proposal, which must name a software cause. Run from the repo root
with ANTHROPIC_API_KEY available: `python tools/record_demo.py` (about 7 calls).
"""
import json
import os
import sys
import tempfile
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import actions  # noqa: E402
import ai  # noqa: E402
import config  # noqa: E402
import pipeline  # noqa: E402
import queries  # noqa: E402
import replay  # noqa: E402


def main():
    rec = replay.RecordingClient(ai.get_client())
    db = os.path.join(tempfile.mkdtemp(), "record.db")
    pipeline.build_db(db_path=db, data_dir=ROOT)
    c = config.connect(db)
    captured = []

    def capture(function, report_id, case, call):
        start = len(rec.records)
        result = call()
        for r in rec.records[start:]:
            captured.append({"function": function, "report_id": report_id, "case": case, **r})
        return result

    arrived = capture("assess_fault", "R-0060", "Receive new report: Function 1 on arrival",
                      lambda: ai.receive_new_report(client=rec, conn=c))
    if arrived["error"]:
        sys.exit(f"Function 1 failed on arrival: {arrived['error']}. Re-run.")
    for r in queries.review_queue(conn=c):
        rid = r["report_id"]
        if rid == arrived["report_id"]:
            continue
        capture("assess_fault", rid, "Review queue / Object view: Assess with AI",
                lambda: ai.assess_fault(rid, client=rec, conn=c))
    proposal = json.loads(queries.get_report("R-0060", conn=c)["proposal_json"])
    if not proposal["software_cause"]:
        sys.exit("The recorded R-0060 proposal has no software cause; the scripted demo cannot continue. Re-run.")
    actions.confirm_assessment("R-0060", proposal, conn=c)
    capture("explain_exposure", "R-0060", "Explain exposure before any same-symptom link",
            lambda: ai.explain_exposure("R-0060", client=rec, conn=c))
    related = capture("find_related", "R-0060", "Find related reports",
                      lambda: ai.find_related("R-0060", client=rec, conn=c))
    for rid in related["related"]:
        actions.confirm_related_link("R-0060", rid, conn=c)
    capture("explain_exposure", "R-0060", f"Explain exposure after confirming {', '.join(sorted(related['related']))}",
            lambda: ai.explain_exposure("R-0060", client=rec, conn=c))

    by_key = {}
    for r in captured:  # an identical resend overwrites: the last reply for a request is the one that passed
        by_key[r["request_key"]] = r
    out = {
        "note": "Real Claude responses recorded for the public demo by tools/record_demo.py. Replayed only for "
                "byte-identical requests; anything else shows 'Live AI is off in the public demo'.",
        "model": config.MODEL,
        "recorded_on": date.today().isoformat(),
        "recordings": list(by_key.values()),
    }
    with open(replay.RECORDINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {len(by_key)} recordings ({len(captured)} calls) to {replay.RECORDINGS_PATH}")
    for r in by_key.values():
        print(f"  {r['function']:<17} {r['report_id']}  {r['case']}")
    print("Function 3 proposed:", sorted(related["related"]))


if __name__ == "__main__":
    main()
