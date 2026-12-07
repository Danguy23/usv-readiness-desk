"""Find related reports (review issue 1): the computed list, Function 3 and its filter, the link actions,
Function 2's new input, and the Function 3 eval. No model calls (fake clients)."""
import pytest

import actions
import ai
import evals
import queries
from actions import ActionError
from test_ai import ALL5, FakeClient, exposure_reply, log_rows
from test_queries import confirm_r0060

R0060_CANDIDATES = ["R-0057", "R-0055", "R-0054", "R-0053", "R-0061", "R-0050", "R-0049", "R-0048", "R-0047",
                    "R-0046", "R-0045", "R-0042", "R-0039", "R-0038", "R-0037", "R-0036"]
PLANTED = {"R-0042", "R-0050", "R-0055"}


def related_reply(*items, notes="Checked each candidate against the confirmed symptom."):
    return {"notes": notes, "related": [{"report_id": rid, "matching_words": words} for rid, words in items]}


GOOD3 = related_reply(("R-0042", "brief nav hold during comms handoff"),
                      ("R-0050", "lost link on handoff LOS to satcom ~0340, nav froze"),
                      ("R-0055", "link dropped 3 or 4 times on outbound leg, each time nav paused a sec"))


# ---------------------------------------------------------------- computed list

def test_build_reports_r0060(conn):
    confirm_r0060(conn)
    rows = queries.build_reports("R-0060", conn=conn)
    assert [r["report_id"] for r in rows] == R0060_CANDIDATES  # newest first
    assert "R-0060" not in {r["report_id"] for r in rows}
    assert PLANTED <= {r["report_id"] for r in rows}
    assert {r["hull_id"] for r in rows} == {"USV-03", "USV-05", "USV-07", "USV-09", "USV-11", "USV-12"}
    # Nothing from hulls on other builds (the DECOY stories are on USV-04 and USV-08).
    assert not {"R-0024", "R-0032", "R-0034"} & {r["report_id"] for r in rows}


def test_build_reports_requires_confirmed_software_report(conn):
    with pytest.raises(queries.QueryError):
        queries.build_reports("R-0060", conn=conn)


# ---------------------------------------------------------------- Function 3

def test_find_related_prompt_and_message(conn):
    confirm_r0060(conn)
    client = FakeClient(GOOD3)
    out = ai.find_related("R-0060", client=client, conn=conn)
    call = client.calls[0]
    assert call["system"] == ai.fill_prompt(ai.load_prompt("Function 3: Find related reports"),
                                            {"version": "4.3.0",
                                             "components_changed": "nav-comms handoff; satcom failover logic"})
    assert call["system"].splitlines()[-1] == '{"notes": "...", "related": [{"report_id": "R-0000", "matching_words": "..."}]}'
    user = call["messages"][0]["content"].splitlines()
    assert user[:2] == ["Confirmed report narrative:", queries.get_report("R-0060", conn=conn)["narrative"]]
    listed = [line.split()[1] for line in user if line.startswith("- ")]
    assert listed == R0060_CANDIDATES
    assert out["related"] == {rid: words for rid, words in [(i["report_id"], i["matching_words"])
                                                            for i in GOOD3["related"]]}
    saved = queries.get_related("R-0060", conn=conn)
    assert set(saved["proposals"]) == PLANTED and saved["model"] == "claude-sonnet-5-5"
    assert saved["notes"] == "Checked each candidate against the confirmed symptom."
    assert queries.same_symptom_links(conn=conn) == []  # nothing is linked until a person confirms


def test_find_related_drops_and_logs_unknown_ids(conn):
    confirm_r0060(conn)
    reply = related_reply(("R-0042", "nav hold"), ("R-0032", "nav acting weird"), ("R-0060", "nav froze"),
                          ("R-0042", "second copy"), ("R-9999", "made up"))
    out = ai.find_related("R-0060", client=FakeClient(reply), conn=conn)
    assert out["dropped"] == ["R-0032", "R-0060", "R-9999"]
    assert out["related"] == {"R-0042": "nav hold"}  # duplicates keep the first
    assert set(queries.get_related("R-0060", conn=conn)["proposals"]) == {"R-0042"}
    assert [r["outcome"] for r in log_rows(conn)].count("dropped_report") == 3
    assert queries.related_dropped("R-0060", conn=conn) == ["R-0032", "R-0060", "R-9999"]


def test_find_related_invalid_reply_resends_once(conn):
    confirm_r0060(conn)
    client = FakeClient({"notes": "", "related": [{"report_id": "R-0042"}]}, GOOD3)
    ai.find_related("R-0060", client=client, conn=conn)
    assert len(client.calls) == 2 and client.calls[0] == client.calls[1]
    assert [r["outcome"] for r in log_rows(conn)][-2:] == ["invalid_fields", "ok"]


def test_find_related_empty_list_is_valid(conn):
    confirm_r0060(conn)
    out = ai.find_related("R-0060", client=FakeClient(related_reply()), conn=conn)
    assert out["related"] == {} and queries.get_related("R-0060", conn=conn)["proposals"] == {}


def test_find_related_requires_confirmed_software_report(conn):
    client = FakeClient()
    with pytest.raises(queries.QueryError):
        ai.find_related("R-0060", client=client, conn=conn)
    assert client.calls == []


def test_find_related_writes_no_object_table(conn):
    confirm_r0060(conn)
    tables = ["fault_report", "vessel", "sortie", "software_build", "hold_decision", "same_symptom_link"]
    before = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables}
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    assert {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t}")] for t in tables} == before


# ---------------------------------------------------------------- link actions

def test_confirm_and_reject_links(conn):
    confirm_r0060(conn)
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    out = actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    assert (out["outcome"], out["source"]) == ("Confirmed", "AI")
    link = queries.same_symptom_links("R-0060", conn=conn)[0]
    assert (link["matching_words"], link["decided_by"]) == ("brief nav hold during comms handoff", "OPSO (demo)")
    out = actions.reject_related_link("R-0060", "R-0055", "One-second pauses; not the same", decided_by="CO (demo)",
                                      conn=conn)
    assert (out["outcome"], out["source"]) == ("Rejected", "AI")
    # A person may link a report the AI did not propose, as long as it is in the computed list.
    assert actions.confirm_related_link("R-0060", "R-0048", conn=conn)["source"] == "Manual"
    assert [r["report_id"] for r in queries.confirmed_same_symptom("R-0060", conn=conn)] == ["R-0042", "R-0048"]


@pytest.mark.parametrize("related,reason,match", [
    ("R-0032", "x", "is not a report from a hull on build 4.3.0"),   # USV-04, build 4.1.0
    ("R-0060", "x", "is not a report from a hull on build 4.3.0"),   # itself
    ("R-9999", "x", "not found"),
    ("R-0042", "  ", "A reason is required"),
])
def test_link_rule_failures_write_nothing(conn, related, reason, match):
    confirm_r0060(conn)
    with pytest.raises(ActionError, match=match):
        actions.reject_related_link("R-0060", related, reason, conn=conn)
    assert queries.same_symptom_links(conn=conn) == []


def test_link_needs_a_confirmed_software_report_and_no_earlier_decision(conn):
    with pytest.raises(ActionError, match="not a Confirmed software-cause report"):
        actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    confirm_r0060(conn)
    actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    with pytest.raises(ActionError, match="already Confirmed"):
        actions.reject_related_link("R-0060", "R-0042", "changed my mind", conn=conn)
    with pytest.raises(ActionError, match="Decided by is required"):
        actions.confirm_related_link("R-0060", "R-0050", decided_by=" ", conn=conn)


def test_link_actions_offered_on_proposed_reports_only(conn):
    confirm_r0060(conn)
    assert actions.available_actions("Fault Report", "R-0042", conn=conn) == [
        {"action": "confirm_assessment", "label": "Confirm assessment", "report_id": "R-0042"}]
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    kinds = [a["action"] for a in actions.available_actions("Fault Report", "R-0042", conn=conn)]
    assert kinds == ["confirm_related_link", "reject_related_link", "confirm_assessment"]
    assert [a["action"] for a in actions.available_actions("Fault Report", "R-0047", conn=conn)] == ["confirm_assessment"]
    actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    assert [a["action"] for a in actions.available_actions("Fault Report", "R-0042", conn=conn)] == ["confirm_assessment"]


# ---------------------------------------------------------------- Function 2's new input

def test_exposure_message_carries_confirmed_same_symptom_reports_only(conn):
    confirm_r0060(conn)
    client = FakeClient(exposure_reply(ALL5), exposure_reply(ALL5))
    ai.explain_exposure("R-0060", client=client, conn=conn)
    assert "confirmed same symptom" not in client.calls[0]["messages"][0]["content"]

    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    for rid in sorted(PLANTED):
        actions.confirm_related_link("R-0060", rid, conn=conn)
    ai.explain_exposure("R-0060", client=client, conn=conn)
    user = client.calls[1]["messages"][0]["content"].splitlines()
    i = user.index("USV-07: no sortie tomorrow")
    assert user[i:i + 3] == [
        "USV-07: no sortie tomorrow",
        "  confirmed same symptom: R-0042 (2026-12-03): 07 brief nav hold during comms handoff on transit out, "
        "maybe 40 sec, recovered on its own. seas building. logging just ...",
        "  confirmed same symptom: R-0050 (2026-12-07): usv 07 lost link on handoff LOS to satcom ~0340, nav froze "
        "and went to loiter 6 min, came back after autonomy pkg ...",
    ]
    assert all(len(line.split(": ", 2)[2]) <= 124 for line in user if line.startswith("  confirmed same symptom"))
    # R-0055 is USV-11's (the reporting hull, not in the list); USV-07's unrelated R-0047 is not sent.
    text = "\n".join(user)
    hull_lines = "\n".join(user[user.index("Hulls on the same build, with tomorrow's sortie:"):])
    assert "R-0055" not in hull_lines and "R-0047" not in text
    assert "weigh two things" in client.calls[1]["system"]
    exposed = {h["hull_id"]: h for h in queries.compute_exposed_hulls("R-0060", conn=conn)}
    assert [r["report_id"] for r in exposed["USV-07"]["same_symptom"]] == ["R-0042", "R-0050"]
    assert exposed["USV-03"]["same_symptom"] == []


# ---------------------------------------------------------------- Function 3 eval

class RelatedEcho:
    """Fake client for Function 3: answers with the given ids on each call, in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.client = FakeClient(*[related_reply(*[(rid, "words") for rid in a]) for a in answers])
        self.messages = self.client.messages


def test_seed_tags_label_the_candidate_set(conn):
    build, cands = evals.related_labels("R-0060", conn=conn)
    assert build == "4.3.0"
    assert [c["report_id"] for c in cands] == R0060_CANDIDATES
    assert {c["report_id"] for c in cands if c["expected"]} == PLANTED
    assert {c["tag"] for c in cands} == {"PLANTED", "DECOY", "ROUTINE"}  # every candidate matches a seed story
    assert [c["report_id"] for c in cands if c["tag"] == "DECOY"] == ["R-0061"]  # USV-05, loose antenna mount


def test_related_eval_precision_and_recall(conn):
    before = [tuple(r) for r in conn.execute("SELECT * FROM fault_report")]
    client = RelatedEcho(sorted(PLANTED), ["R-0042", "R-0050", "R-0047"], ["R-0042"])
    lines = []
    out = evals.run_related_evals(client=client, conn=conn, out=lines.append)
    # TP 3+2+1 = 6, FP 0+1+0 = 1, FN 0+1+2 = 3
    assert (out["true_pos"], out["false_pos"], out["false_neg"]) == (6, 1, 3)
    assert out["precision"] == pytest.approx(6 / 7) and out["recall"] == pytest.approx(6 / 9)
    assert out["iterations_exact"] == 1 and out["candidates"] == 16 and out["positives"] == 3
    rows = conn.execute("SELECT * FROM related_eval_result WHERE run_id = ?", (out["run_id"],)).fetchall()
    assert len(rows) == 48
    assert queries.latest_related_eval_run(conn=conn)["run_id"] == out["run_id"]
    assert "precision 86% (6/7), recall 67% (6/9), exact set in 1/3 iterations" in "\n".join(lines)
    # R-0060 is Unreviewed: the eval needs no confirmed report and writes nothing to the reports.
    assert [tuple(r) for r in conn.execute("SELECT * FROM fault_report")] == before
    assert queries.get_related("R-0060", conn=conn) is None


def test_related_eval_error_counts_as_missed(conn):
    client = FakeClient("not json", "not json", *[related_reply(*[(r, "w") for r in sorted(PLANTED)])] * 2)
    out = evals.run_related_evals(client=client, conn=conn, out=lambda _: None)
    assert (out["true_pos"], out["false_neg"], out["iterations_exact"]) == (6, 3, 2)
    errors = conn.execute("SELECT DISTINCT iteration FROM related_eval_result WHERE run_id = ? AND error IS NOT NULL",
                          (out["run_id"],)).fetchall()
    assert [r[0] for r in errors] == [1]


def test_fault_pattern_from_confirmed_links(conn):
    confirm_r0060(conn)
    assert [r["report_id"] for r in queries.fault_pattern("R-0060", conn=conn)["reports"]] == ["R-0060"]
    ai.find_related("R-0060", client=FakeClient(GOOD3), conn=conn)
    for rid in sorted(PLANTED):
        actions.confirm_related_link("R-0060", rid, conn=conn)
    actions.reject_related_link("R-0060", "R-0047", "battery range", conn=conn)  # rejected: not in the pattern
    p = queries.fault_pattern("R-0060", conn=conn)
    got = [(r["report_id"], r["sortie_id"], r["operating_area"], r["sea_state"]) for r in p["reports"]]
    assert got == [("R-0060", "S-004", "Offshore Box A", 5), ("R-0042", "S-001", "Offshore Box A", 4),
                   ("R-0050", "S-002", "Offshore Box B", 5), ("R-0055", "S-003", "Inshore South", 3)]
    assert p["sea_states"] == [3, 4, 5] and p["areas"] == ["Inshore South", "Offshore Box A", "Offshore Box B"]
    assert p["reports"][1]["symptom"] == "brief nav hold during comms handoff"  # the confirmed quote
    lines = ai.pattern_lines(p)
    assert lines[-1] == ("Sea states in the pattern: 3, 4, 5. Operating areas in the pattern: Inshore South, "
                         "Offshore Box A, Offshore Box B.")


@pytest.mark.parametrize("reply", [
    {"related": []},                                  # notes missing
    {"notes": 3, "related": []},                      # notes not text
    {"notes": "", "related": [], "extra": 1},         # unexpected key
])
def test_validate_related_needs_notes_and_related_only(reply):
    assert ai.validate_related(reply)
    assert ai.validate_related({"notes": "", "related": []}) == []
