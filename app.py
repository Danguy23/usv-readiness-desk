"""USV Readiness Desk (notional data). Streamlit UI.

Reads through queries.py; writes only by calling actions.py and ai.py.
Run with `streamlit run app.py`.
"""
import os

import streamlit as st

import actions
import ai
import pipeline
import queries
from config import DB_PATH, MODEL, SUBSYSTEMS, TOMORROW, api_key

HEADER = "USV Readiness Desk (notional data)"
PAGES = ["Review queue", "Exposure view", "Sortie board", "Data & model", "Evals"]
SEVERITY_LABELS = {1: "1 cosmetic", 2: "2 degraded but can sail", 3: "3 cannot sail until fixed", 4: "4 safety risk"}

ONTOLOGY_DOT = """
digraph ontology {
  rankdir=LR;
  node [shape=box, style=rounded];
  SoftwareBuild [label="Software Build"];
  Vessel; FaultReport [label="Fault Report"]; Sortie; HoldDecision [label="Hold Decision"];
  Vessel -> SoftwareBuild [label="runs build"];
  FaultReport -> Vessel [label="about hull"];
  FaultReport -> SoftwareBuild [label="implicates build"];
  Sortie -> Vessel [label="assigned hull"];
  HoldDecision -> Vessel [label="about hull"];
  HoldDecision -> FaultReport [label="triggered by"];
}
"""


# ---------------------------------------------------------------- helpers

def flash(kind, message):
    st.session_state.setdefault("flash", []).append((kind, message))


def show_flash():
    for kind, message in st.session_state.pop("flash", []):
        getattr(st, kind)(message)


def run_action(fn, *args, success=None):
    """Call an action or AI function; report its error instead of crashing. Returns True on success."""
    try:
        out = fn(*args)
    except (actions.ActionError, ai.AIError, queries.QueryError) as e:
        flash("error", str(e))
        return False
    if success:
        flash("success", success(out) if callable(success) else success)
    return True


def int_or_blank(value):
    """Integer as text, or "" for None, so a column with gaps never displays as floats."""
    return "" if value is None else str(int(value))


def fmt_time(ts):
    return ts.replace("T", " ") if ts else ""


# ---------------------------------------------------------------- page 1

def page_review_queue(key_ok):
    queue = queries.review_queue()
    if not queue:
        st.info("No reports are waiting for review.")
        return
    by_id = {r["report_id"]: r for r in queue}
    rid = st.selectbox(
        "Report (newest first)",
        list(by_id),
        format_func=lambda i: f"{i} · {fmt_time(by_id[i]['reported_at'])} · {by_id[i]['hull_id']} · "
                              f"{by_id[i]['review_status']}",
        key="queue_pick",
    )
    report = by_id[rid]
    vessel = queries.get_vessel(report["hull_id"])
    left, right = st.columns(2)

    with left:
        st.subheader(f"{rid} · {report['review_status']}")
        st.markdown(
            f"**Time:** {fmt_time(report['reported_at'])}  \n"
            f"**Hull:** {report['hull_id']} (filed as “{report['hull_raw']}”)  \n"
            f"**Reporter:** {report['reporter_role']}"
        )
        st.markdown("**Narrative**")
        st.text(report["narrative"])
        st.markdown("**What the model is given**")
        st.markdown(f"Comms dropouts (7d): **{vessel['comms_dropouts_7d']}**")
        prior = queries.prior_reports(rid)
        st.markdown(f"{report['hull_id']}'s reports in the 14 days before this one: **{len(prior)}**")
        if prior:
            st.dataframe(
                [{"Report": p["report_id"], "Time": fmt_time(p["reported_at"]), "Narrative": p["narrative"]}
                 for p in prior],
                hide_index=True,
            )

    with right:
        proposed = report["review_status"] == "Proposed"
        st.subheader("Assessment")
        if proposed:
            st.caption("Proposed by AI, not confirmed")
        else:
            st.caption("Unreviewed. Assess with AI, or fill in the fields and confirm.")
        # Keys include the proposal so the widgets refill after Assess with AI.
        k = f"{rid}:{report['review_status']}:{report['proposal_json'] or ''}"
        subsystem = st.selectbox(
            "Subsystem", SUBSYSTEMS,
            index=SUBSYSTEMS.index(report["subsystem"]) if proposed else None,
            placeholder="Choose a subsystem", key=f"subsystem:{k}",
        )
        severity = st.selectbox(
            "Severity", [1, 2, 3, 4], format_func=SEVERITY_LABELS.get,
            index=report["severity"] - 1 if proposed else None,
            placeholder="Choose a severity", key=f"severity:{k}",
        )
        software_cause = st.checkbox(
            "Software cause", value=bool(report["software_cause"]) if proposed else False, key=f"software:{k}"
        )
        rationale = st.text_area("Rationale", value=report["rationale"] if proposed else "", key=f"rationale:{k}")

        b1, b2 = st.columns(2)
        if b1.button("Assess with AI", key="assess", disabled=not key_ok):
            with st.spinner("Asking the model..."):
                run_action(ai.assess_fault, rid,
                           success=lambda o: f"{rid}: proposal stored, status Proposed. Review it, then Confirm.")
            st.rerun()
        if b2.button("Confirm", key="confirm", type="primary"):
            fields = {"subsystem": subsystem, "severity": severity,
                      "software_cause": software_cause, "rationale": rationale}
            run_action(actions.confirm_assessment, rid, fields,
                       success=lambda o: f"{rid} Confirmed. Implicated build: {o['implicated_build'] or 'none'}.")
            st.rerun()


# ---------------------------------------------------------------- page 2

def page_exposure(key_ok):
    reports = queries.confirmed_software_reports()
    if not reports:
        st.info("Confirm a software-cause report first")
        return
    by_id = {r["report_id"]: r for r in reports}
    rid = st.selectbox(
        "Confirmed software-cause report", list(by_id),
        format_func=lambda i: f"{i} · {by_id[i]['hull_id']} · build {by_id[i]['implicated_build']}",
        key="exposure_pick",
    )
    report = by_id[rid]
    build = queries.get_build(report["implicated_build"])
    decisions = {d["hull_id"]: d for d in queries.hold_decisions(rid)}

    c1, c2 = st.columns(2)
    with c1:
        st.subheader(f"Build {build['version']}")
        st.markdown(f"**Released:** {build['release_date']}")
        st.markdown("**Changed components**")
        st.markdown("\n".join(f"- {c.strip()}" for c in build["components_changed"].split(";")))
        st.markdown(f"**Release notes:** {build['release_notes']}")
    with c2:
        hull = report["hull_id"]
        vessel = queries.get_vessel(hull)
        st.subheader(f"Reporting hull {hull}")
        st.markdown(f"**Status:** {vessel['status']}  \n**Report:** {report['narrative']}")
        if hull in decisions:
            show_decision(decisions[hull])
        else:
            reason = st.text_input("Reason", key=f"rh_reason:{rid}")
            if st.button("Hold reporting hull", key="hold_reporting"):
                run_action(actions.apply_hold, hull, rid, reason, "Manual",
                           success=lambda o: f"{hull} Held. Sorties uncovered: {', '.join(o['sorties_uncovered']) or 'none'}.")
                st.rerun()

    st.divider()
    exposed = queries.compute_exposed_hulls(rid)
    exposure = queries.get_exposure(rid)
    head, button = st.columns([3, 1])
    head.subheader(f"Exposed hulls ({len(exposed)})")
    if button.button("Explain exposure with AI", key="explain", disabled=not key_ok or not exposed):
        with st.spinner("Asking the model..."):
            run_action(ai.explain_exposure, rid, success="Recommendations saved.")
        st.rerun()

    if not exposed:
        st.info(f"No other hull runs build {build['version']}.")
        return
    st.dataframe(
        [
            {
                "Hull": h["hull_id"], "Class": h["vessel_class"], "Detachment": h["detachment"],
                "Status": h["status"], "Comms dropouts (7d)": h["comms_dropouts_7d"],
                "Own reports (14d)": len(h["own_reports"]),
                "Tomorrow": h["sortie_id"] or "no sortie tomorrow",
                "Area": h["operating_area"] or "",
                # Left join: hulls with no sortie have no sea state or priority. Shown blank,
                # never as NaN, which would turn the whole column into floats (5.0).
                "Sea state": int_or_blank(h["sea_state"]), "Priority": int_or_blank(h["priority"]),
            }
            for h in exposed
        ],
        hide_index=True,
    )
    st.caption("This list is computed from the data. The model does not choose which hulls appear.")
    st.caption(f"Own reports (14d): each hull's reports in the 14 days before {rid}. Shown to you only; "
               "not sent to the model. Open a hull below to read them.")

    for h in exposed:
        hid = h["hull_id"]
        with st.container(border=True):
            sortie = (f"{h['sortie_id']}, {h['operating_area']}, sea state {h['sea_state']}, priority {h['priority']}"
                      if h["sortie_id"] else "no sortie tomorrow")
            st.markdown(f"**{hid}** · {h['status']} · tomorrow: {sortie}")
            with st.expander(f"Own reports (14d): {len(h['own_reports'])}"):
                for r in h["own_reports"]:
                    st.markdown(f"**{r['report_id']}** · {fmt_time(r['reported_at'])}  \n{r['narrative']}")
            rec = exposure["recommendations"].get(hid) if exposure else None
            if exposure is None:
                st.markdown("AI recommendation: _not requested yet_")
            elif rec is None:
                st.markdown("AI recommendation: **No recommendation**")
            else:
                st.markdown(f"AI recommendation: **{rec['recommendation']}**: {rec['reason']}")
            if hid in decisions:
                show_decision(decisions[hid])
                continue
            ai_reason = rec["reason"] if rec else ""
            stamp = exposure["created_at"] if exposure else "none"
            reason = st.text_area("Reason", value=ai_reason, key=f"reason:{rid}:{hid}:{stamp}")
            a, r = st.columns(2)
            if a.button("Accept hold", key=f"accept:{hid}"):
                source = "AI" if rec and rec["recommendation"] == "Hold" and reason.strip() == ai_reason.strip() else "Manual"
                run_action(actions.apply_hold, hid, rid, reason, source,
                           success=lambda o: f"{hid} Held ({source}). Sorties uncovered: "
                                             f"{', '.join(o['sorties_uncovered']) or 'none'}.")
                st.rerun()
            if r.button("Reject hold", key=f"reject:{hid}"):
                run_action(actions.reject_hold, hid, rid, reason, success=f"Hold on {hid} rejected.")
                st.rerun()

    if exposure:
        st.divider()
        st.markdown(f"**What would clear build {build['version']}:** {exposure['clearing_evidence']}")
        dropped = queries.dropped_hulls(rid)
        if dropped:
            st.warning(f"The model also named {', '.join(dropped)}, which are not in the computed list. "
                       "They were dropped and logged.")


def show_decision(d):
    icon = "Held" if d["outcome"] == "Accepted" else "Hold rejected"
    st.markdown(f"**Decision: {icon}** ({d['source']}, {fmt_time(d['decided_at'])}): {d['reason']}")


# ---------------------------------------------------------------- page 3

def page_sortie_board():
    counts = queries.fleet_status_counts()
    c1, c2 = st.columns(2)
    c1.metric("Ready", counts["Ready"])
    c2.metric("Held", counts["Held"])

    implicated = queries.implicated_builds()
    st.subheader("Fleet")
    st.dataframe(
        [
            {"Hull": v["hull_id"], "Class": v["vessel_class"], "Detachment": v["detachment"],
             "Build": v["build_version"] + (" ⚠ implicated" if v["build_version"] in implicated else ""),
             "Status": v["status"], "Comms dropouts (7d)": v["comms_dropouts_7d"]}
            for v in queries.fleet()
        ],
        hide_index=True,
    )

    sorties = queries.sorties_on(TOMORROW)
    st.subheader(f"Tomorrow's sorties ({TOMORROW})")
    st.dataframe(
        [
            {"Sortie": s["sortie_id"], "Area": s["operating_area"], "Required class": s["required_class"],
             "Priority (1 = highest)": s["priority"], "Sea state": s["sea_state"],
             "Assigned hull": s["assigned_hull_id"], "Coverage": s["coverage_status"]}
            for s in sorties
        ],
        hide_index=True,
    )

    for s in [s for s in sorties if s["coverage_status"] == "Uncovered"]:
        sid = s["sortie_id"]
        with st.container(border=True):
            st.markdown(f"**{sid}** · Uncovered · {s['operating_area']} · {s['required_class']} · "
                        f"priority {s['priority']} · sea state {s['sea_state']} · held hull {s['assigned_hull_id']}")
            hulls = queries.hull_eligibility(sid)
            eligible = [h["hull_id"] for h in hulls if h["eligible"]]
            if eligible:
                pick = st.selectbox("Eligible hulls", eligible, key=f"reassign_pick:{sid}")
                if st.button("Reassign", key=f"reassign:{sid}"):
                    run_action(actions.reassign_sortie, sid, pick,
                               success=lambda o: f"{sid} reassigned from {o['previous_hull_id']} to {o['new_hull_id']}. Covered.")
                    st.rerun()
            else:
                st.warning("No eligible hull, sortie stays uncovered")
                st.markdown("\n".join(f"- {h['reason']}" for h in hulls))


# ---------------------------------------------------------------- page 4

def page_data_model():
    st.subheader("Cleaning stats")
    st.dataframe(
        [{"Stat": r["stat"], "Value": r["value"], "Detail": r["detail"] or ""} for r in queries.cleaning_stats()],
        hide_index=True,
    )
    st.subheader("Object tables")
    st.dataframe([{"Table": t, "Rows": n} for t, n in queries.table_counts().items()], hide_index=True)
    st.subheader("Object types and links")
    st.graphviz_chart(ONTOLOGY_DOT)
    st.subheader("AI log (last 20)")
    log = queries.recent_ai_log(20)
    if log:
        st.dataframe(log, hide_index=True)
    else:
        st.caption("No model calls yet.")


# ---------------------------------------------------------------- page 5

def page_evals():
    run = queries.latest_eval_run()
    if run is None:
        st.info("No eval run yet. Run `python evals.py` from the terminal.")
        return
    st.markdown(f"**Model:** {run['model']} · **Run at:** {fmt_time(run['started_at'])} · "
                f"**Runs per report:** {run['runs_per_report']}")
    c1, c2 = st.columns(2)
    c1.metric("Run-level pass rate", f"{run['runs_passed']}/{run['runs_total']}", f"{run['run_pass_rate']:.0%}",
              delta_color="off")
    c2.metric("Report-level pass rate", f"{run['reports_passed']}/{run['reports_total']}",
              f"{run['report_pass_rate']:.0%}", delta_color="off")
    st.caption("Run-level: each of the 30 calls scored on its own. Report-level: a report passes only if all 3 "
               "of its runs pass. A run passes when subsystem and software cause match exactly and severity is "
               "within 1.")

    notes = queries.label_notes()
    results = queries.eval_results(run["run_id"])
    rows = []
    for rid in sorted({r["report_id"] for r in results}):
        rs = [r for r in results if r["report_id"] == rid]
        e = rs[0]
        row = {
            "Report": rid,
            "Expected": f"{e['expected_subsystem']} / {e['expected_severity']} / "
                        f"{'software' if e['expected_software_cause'] else 'not software'}",
        }
        for r in rs:
            if r["error"]:
                got = f"error: {r['error'][:80]}"
            else:
                got = (f"{r['got_subsystem']} / {r['got_severity']} / "
                       f"{'software' if r['got_software_cause'] else 'not software'}")
            row[f"Run {r['run_number']}"] = ("✓ " if r["passed"] else "✗ ") + got
        failed = set()
        for r in rs:
            if r["error"]:
                failed.add("error")
            for check in ("subsystem", "severity", "software_cause"):
                if not r[f"{check}_ok"] and not r["error"]:
                    failed.add(check)
        row["Passed"] = f"{sum(r['passed'] for r in rs)}/{len(rs)}"
        row["Failed checks"] = ", ".join(sorted(failed)) or ""
        row["Note"] = notes.get(rid, "")
        rows.append(row)
    st.dataframe(rows, hide_index=True)
    st.info(
        "Why R-0032 is an expected miss: the narrative reads like an autonomy glitch, and the follow-up that "
        "found a cracked antenna mount (R-0034) was filed a day later, outside the \"prior 14 days\" the model "
        "sees. The model cannot know it. This is the case for a person confirming every assessment."
    )
    st.caption("Eval results are kept when the demo is Reset.")


# ---------------------------------------------------------------- main

def main():
    st.set_page_config(page_title="USV Readiness Desk", layout="wide")
    if not os.path.exists(DB_PATH):
        pipeline.build_db()

    key_ok = bool(api_key())
    with st.sidebar:
        page = st.radio("Page", PAGES, key="page")
        st.caption(f"Model: {MODEL}")
        if not key_ok:
            st.warning("ANTHROPIC_API_KEY is missing. AI buttons are disabled; everything else works.")
        if st.button("Reset demo", key="reset"):
            pipeline.build_db()
            st.session_state.clear()
            flash("success", "Demo reset to the start state.")
            st.rerun()
        st.caption("Reset rebuilds the data from the CSVs. Eval results are kept.")

    st.title(HEADER)
    st.header(page)
    show_flash()
    if page == "Review queue":
        page_review_queue(key_ok)
    elif page == "Exposure view":
        page_exposure(key_ok)
    elif page == "Sortie board":
        page_sortie_board()
    elif page == "Data & model":
        page_data_model()
    else:
        page_evals()


main()
