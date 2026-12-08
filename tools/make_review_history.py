"""Generate review_history.csv: the assessments the watch recorded for older reports, so the demo starts
the way a squadron would, with the backlog already reviewed.

Rule: every report (after cleaning) filed more than 72 hours before R-0060 is Confirmed, plus R-0055, which
was confirmed on its own at the time. Each report takes the assessment of the seed story it was generated
from (seeds.txt, matched by similarity as in evals.py); the three earlier sightings of the 4.3.0 fault were
each closed as a one-off, with no software cause, no implicated build and no links. R-0060 and the reports
of the last 72 hours stay Unreviewed.

Run from the repo root: `python tools/make_review_history.py`. Deterministic; `pipeline.build_db` loads the file.
"""
import csv
import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import evals  # noqa: E402  (seed matching)
import pipeline  # noqa: E402  (the same cleaning as the db)

ANCHOR = "R-0060"
WINDOW = timedelta(hours=72)
CONFIRM_DELAY = timedelta(hours=3)  # reviewed on the next watch
FIELDS = ["report_id", "subsystem", "severity", "software_cause", "rationale", "confirmed_at"]

# Seed story (start of its text) -> (subsystem, severity, rationale). None of these is a software cause.
STORIES = {
    "minor scrape port bow": ("Hull/Mechanical", 1, "Cosmetic scrape from pier contact; no effect on the boat."),
    "range came in short": ("Power", 2, "Battery range short of plan; consumption or battery health, nothing points to software."),
    "payload mast wouldnt fully deploy": ("Payload", 2, "Payload mast stuck part way; a manual reset cleared it."),
    "heading drift ~5 deg": ("Positioning", 2, "Compass drift over the sortie; recalibrated."),
    "stbd thruster temp alarm": ("Propulsion", 2, "Starboard thruster overtemperature; sailed at reduced RPM."),
    "EO/IR camera fogged": ("Payload", 2, "Camera housing fogged; seal check needed. Hardware."),
    "port thruster grinding": ("Propulsion", 2, "Port thruster fouled with line and kelp; cleared."),
    "GNSS position jumped": ("Positioning", 1, "Brief GNSS jump near the pier from multipath; no action."),
    "radar blanking stbd sector": ("Sensors", 2, "Radar blanked a starboard sector until the dome was cleaned."),
    "dock charger faulted": ("Power", 2, "Dock charger fault left the boat at 60%; launch delayed."),
    "batt pack 2 cell imbalance": ("Power", 2, "Cell imbalance on battery pack 2; pack swapped."),
    "lost SATCOM ~20 min": ("Comms", 2, "SATCOM loss traced to water in the RF connector; nav unaffected."),
    "bilge pump running longer": ("Hull/Mechanical", 2, "Shaft seal seep; can sail, monitor the bilge."),
    "AIS not transmitting": ("Comms", 2, "AIS stopped transmitting; a power cycle fixed it."),
    "04 nav acting weird": ("Autonomy", 3, "Link and nav trouble in chop; the follow-up (R-0034) found a cracked antenna mount."),
    "follow up on 04": ("Comms", 3, "Cracked antenna mount, flexing in the chop; replaced."),
    "link dropped in and out over and over": ("Comms", 2, "Repeated link drops with nav unaffected; loose antenna mount retorqued."),
}

# The 4.3.0 fault, seen three times before R-0060 and each time closed alone as a one-off: nothing connected them.
ONE_OFFS = {
    "R-0042": ("Autonomy", 2, "Brief nav hold during a comms handoff that cleared on its own; logged as a one-off, no cause found."),
    "R-0050": ("Autonomy", 3, "Nav froze 6 min at the LOS-to-satcom handoff and needed an autonomy restart; no hardware fault found. Closed as a one-off; watch for recurrence."),
    "R-0055": ("Comms", 2, "Link dropped a few times on the outbound leg with momentary nav pauses; treated as link quality, not seen on return."),
}
CONFIRMED_AT = {"R-0032": "2026-11-29T11:00"}  # closed after its follow-up R-0034 was filed


def story_for(narrative, seeds):
    """The stored assessment of the seed story this report was generated from (best similarity match,
    which tolerates the reports' typos, case changes and sign-offs)."""
    import difflib
    ratio, text = max((difflib.SequenceMatcher(None, evals._norm(t), evals._norm(narrative)).ratio(), t)
                      for _, t in seeds)
    if ratio < evals.SEED_MATCH:
        raise ValueError(f"No seed story matches {narrative!r}")
    for start, assessment in STORIES.items():
        if text.startswith(start):
            return assessment
    raise ValueError(f"No stored assessment for seed story {text!r}")


def build_rows(data_dir=ROOT):
    _, _, _, reports, _ = pipeline._load_inputs(data_dir)
    seeds = evals.load_seed_tags(os.path.join(data_dir, "seeds.txt"))
    anchor = next(r for r in reports if r["report_id"] == ANCHOR)
    cutoff = datetime.fromisoformat(anchor["reported_at"]) - WINDOW
    rows = []
    for r in sorted(reports, key=lambda r: r["report_id"]):
        at = datetime.fromisoformat(r["reported_at"])
        if r["report_id"] not in ONE_OFFS and at >= cutoff:
            continue
        subsystem, severity, rationale = ONE_OFFS.get(r["report_id"]) or story_for(r["narrative"], seeds)
        confirmed = CONFIRMED_AT.get(r["report_id"]) or (at + CONFIRM_DELAY).isoformat(timespec="minutes")
        rows.append({"report_id": r["report_id"], "subsystem": subsystem, "severity": severity,
                     "software_cause": "false", "rationale": rationale, "confirmed_at": confirmed})
    return rows


def main():
    rows = build_rows()
    path = os.path.join(ROOT, "review_history.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} confirmed assessments to {path}")


if __name__ == "__main__":
    main()
