"""Object view: links (both sides), Search Around neighborhood, action availability, and navigation in the app."""
import os
import shutil

import pytest
from streamlit.testing.v1 import AppTest

import actions
import config
import queries
from actions import ActionError
from conftest import ROOT
from test_queries import confirm_r0060


def links(conn, object_type, object_id):
    return [(l["relation"], l["type"], l["id"]) for l in queries.object_links(object_type, object_id, conn=conn)]


# ---------------------------------------------------------------- links and neighborhood

def test_links_for_each_object_type(conn):
    assert links(conn, "Fault Report", "R-0060") == [("about hull", "Vessel", "USV-11")]
    confirm_r0060(conn)
    assert links(conn, "Fault Report", "R-0060") == [
        ("about hull", "Vessel", "USV-11"), ("implicates build", "Software Build", "4.3.0")]
    assert links(conn, "Vessel", "USV-11") == [
        ("runs build", "Software Build", "4.3.0"),
        ("assigned to mission", "Mission", "S-003"), ("assigned to mission", "Mission", "S-004")] + [
        ("has fault report", "Fault Report", r) for r in ["R-0060", "R-0055", "R-0054", "R-0037", "R-0036",
                                                          "R-0021", "R-0002"]]
    assert links(conn, "Software Build", "4.3.0") == [
        ("run by hull", "Vessel", h) for h in ["USV-03", "USV-05", "USV-07", "USV-09", "USV-11", "USV-12"]] + [
        ("implicated by report", "Fault Report", "R-0060")]
    assert links(conn, "Vessel", "USV-03")[:2] == [
        ("runs build", "Software Build", "4.3.0"), ("assigned to mission", "Mission", "S-005")]
    assert links(conn, "Mission", "S-005") == [("assigned hull", "Vessel", "USV-03")]
    d = actions.apply_hold("USV-03", "R-0060", "test", "Manual", conn=conn)
    did = str(d["decision_id"])
    assert links(conn, "Hold Decision", did) == [
        ("about hull", "Vessel", "USV-03"), ("triggered by report", "Fault Report", "R-0060")]


def test_reverse_links_close_every_link_type(conn):
    """Each link type can be walked from both sides (e.g. a Held vessel links to the decision and report behind it)."""
    confirm_r0060(conn)
    d = actions.apply_hold("USV-09", "R-0060", "SS5", "Manual", conn=conn)
    did = str(d["decision_id"])
    actions.confirm_related_link("R-0060", "R-0050", conn=conn)
    assert ("has hold decision", "Hold Decision", did) in links(conn, "Vessel", "USV-09")
    assert ("has fault report", "Fault Report", "R-0050") in links(conn, "Vessel", "USV-07")
    assert ("has hold decision", "Hold Decision", did) in links(conn, "Fault Report", "R-0060")
    assert ("same symptom as", "Fault Report", "R-0050") in links(conn, "Fault Report", "R-0060")
    assert ("same symptom as", "Fault Report", "R-0060") in links(conn, "Fault Report", "R-0050")
    # Every forward link appears as a reverse link on the other side.
    for object_type in queries.OBJECT_TYPES:
        for obj in queries.list_objects(object_type, conn=conn):
            for l in queries.object_links(object_type, obj["id"], conn=conn):
                back = [(x["type"], x["id"]) for x in queries.object_links(l["type"], l["id"], conn=conn)]
                assert (object_type, obj["id"]) in back, (object_type, obj["id"], l)
    # A rejected link is not a link.
    actions.reject_related_link("R-0060", "R-0047", "Battery range, not the fault", conn=conn)
    assert ("same symptom as", "Fault Report", "R-0047") not in links(conn, "Fault Report", "R-0060")


def test_links_unknown_object_raises(conn):
    with pytest.raises(queries.QueryError):
        queries.object_links("Vessel", "USV-99", conn=conn)


def test_neighborhood_one_hop_for_a_vessel(conn):
    nb = queries.neighborhood("Vessel", "USV-07", conn=conn)
    assert {(n["type"], n["object_id"], n["hop"]) for n in nb["nodes"]} == {
        ("Vessel", "USV-07", 0), ("Software Build", "4.3.0", 1), ("Mission", "S-001", 1), ("Mission", "S-002", 1),
        ("Fault Report", "R-0042", 1), ("Fault Report", "R-0047", 1), ("Fault Report", "R-0050", 1)}
    # Edges follow the schema: Vessel -> Build, Mission -> Vessel, Fault Report -> Vessel.
    assert {(e["source"], e["target"], e["label"]) for e in nb["edges"]} == {
        ("Vessel|USV-07", "Software Build|4.3.0", "runs build"),
        ("Mission|S-001", "Vessel|USV-07", "assigned hull"), ("Mission|S-002", "Vessel|USV-07", "assigned hull"),
        ("Fault Report|R-0042", "Vessel|USV-07", "about hull"), ("Fault Report|R-0047", "Vessel|USV-07", "about hull"),
        ("Fault Report|R-0050", "Vessel|USV-07", "about hull")}


def test_neighborhood_build_adds_second_hop_to_sorties(conn):
    nb = queries.neighborhood("Software Build", "4.3.0", conn=conn)
    hops = {}
    for n in nb["nodes"]:
        hops.setdefault(n["hop"], set()).add(n["object_id"])
    assert hops[0] == {"4.3.0"}
    assert hops[1] == {"USV-03", "USV-05", "USV-07", "USV-09", "USV-11", "USV-12"}
    assert hops[2] == {"S-001", "S-002", "S-003", "S-004", "S-005", "S-006", "S-007"}
    assert len(nb["edges"]) == 13
    assert ("Mission|S-005", "Vessel|USV-03") in {(e["source"], e["target"]) for e in nb["edges"]}


def test_neighborhood_report_is_one_hop_only(conn):
    confirm_r0060(conn)
    actions.confirm_related_link("R-0060", "R-0042", conn=conn)
    nb = queries.neighborhood("Fault Report", "R-0060", conn=conn)
    assert {n["object_id"] for n in nb["nodes"]} == {"R-0060", "USV-11", "4.3.0", "R-0042"}
    assert ("Fault Report|R-0060", "Fault Report|R-0042", "same symptom") in {
        (e["source"], e["target"], e["label"]) for e in nb["edges"]}


def test_parse_node_id():
    assert queries.parse_node_id("Software Build|4.3.0") == ("Software Build", "4.3.0")
    assert queries.parse_node_id("Nope|x") is None
    assert queries.parse_node_id(None) is None


# ---------------------------------------------------------------- action availability

def names(conn, object_type, object_id):
    return [(a["action"], a.get("hull_id"), a.get("report_id"), a.get("sortie_id"))
            for a in actions.available_actions(object_type, object_id, conn=conn)]


def test_report_actions_follow_review_state(conn):
    assert names(conn, "Fault Report", "R-0060") == [("confirm_assessment", None, "R-0060", None)]
    confirm_r0060(conn)
    assert names(conn, "Fault Report", "R-0060") == [("apply_hold", "USV-11", "R-0060", None)]  # hold reporting hull
    actions.apply_hold("USV-11", "R-0060", "reporting hull", "Manual", conn=conn)
    assert names(conn, "Fault Report", "R-0060") == []
    actions.confirm_assessment("R-0058", {"subsystem": "Propulsion", "severity": 2, "software_cause": False,
                                          "rationale": "Overtemp."}, conn=conn)
    assert names(conn, "Fault Report", "R-0058") == []  # confirmed, not software


def test_vessel_actions(conn):
    assert names(conn, "Vessel", "USV-03") == []  # nothing confirmed yet
    confirm_r0060(conn)
    assert names(conn, "Vessel", "USV-03") == [("apply_hold", "USV-03", "R-0060", None),
                                               ("reject_hold", "USV-03", "R-0060", None)]
    assert names(conn, "Vessel", "USV-02") == []  # not on the implicated build
    actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    assert names(conn, "Vessel", "USV-03") == [("lift_hold", "USV-03", None, None)]  # decided, now Held
    actions.reject_hold("USV-05", "R-0060", "harbor", conn=conn)
    assert names(conn, "Vessel", "USV-05") == []
    actions.lift_hold("USV-03", "Inspected; handoff logs clean", "CO (demo)", conn=conn)
    assert names(conn, "Vessel", "USV-03") == []  # Ready again, and its one decision is taken


def test_build_actions_and_decision_has_none(conn):
    assert actions.available_actions("Software Build", "4.3.0", conn=conn) == []  # not implicated
    confirm_r0060(conn)
    d = actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    assert actions.available_actions("Software Build", "4.3.0", conn=conn) == [
        {"action": "clear_build", "label": "Clear build", "version": "4.3.0"}]
    assert actions.available_actions("Software Build", "4.2.0", conn=conn) == []
    assert names(conn, "Hold Decision", d["decision_id"]) == []
    actions.clear_build("4.3.0", "Vendor patch verified", "CO (demo)", conn=conn)
    assert actions.available_actions("Software Build", "4.3.0", conn=conn) == []
    assert names(conn, "Vessel", "USV-05") == []  # no hold decisions against a cleared build


def test_sortie_actions(conn):
    assert names(conn, "Mission", "S-005") == []  # covered
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "x", "Manual", conn=conn)
    reassign = actions.available_actions("Mission", "S-005", conn=conn)
    assert [(a["action"], a["options"]) for a in reassign] == [("reassign_sortie", ["USV-02"])]
    assert names(conn, "Mission", "S-006") == []  # uncovered, but no eligible hull
    assert names(conn, "Mission", "S-001") == []  # past mission


def test_availability_matches_what_the_actions_allow(db_path, tmp_path):
    """For every hull, a hold is offered exactly when apply_hold / reject_hold would succeed."""
    base = config.connect(db_path)
    confirm_r0060(base)
    actions.apply_hold("USV-09", "R-0060", "x", "Manual", conn=base)
    builds = {v["hull_id"]: v["build_version"] for v in queries.fleet(conn=base)}
    base.close()
    for hull in [f"USV-{n:02d}" for n in range(1, 13)]:
        for kind, fn, args in [("apply_hold", actions.apply_hold, ("reason", "Manual")),
                               ("reject_hold", actions.reject_hold, ("reason",))]:
            copy = str(tmp_path / f"{hull}-{kind}.db")
            shutil.copy(db_path, copy)
            c = config.connect(copy)
            offered = any(a["action"] == kind and a["hull_id"] == hull
                          for a in actions.available_actions("Vessel", hull, conn=c))
            try:
                fn(hull, "R-0060", *args, conn=c)
                allowed = True
            except ActionError:
                allowed = False
            c.close()
            if kind == "reject_hold" and allowed and not offered:
                # reject_hold itself does not check the build; the Object view only offers it
                # for hulls on the implicated build.
                assert builds[hull] != "4.3.0"
                continue
            assert offered == allowed, (hull, kind)


# ---------------------------------------------------------------- the rendered Object view

@pytest.fixture
def app(conn, db_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", db_path)
    confirm_r0060(conn)
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=30).run()
    assert not at.exception
    return at


def open_in_explorer(at, object_type, object_id):
    at.sidebar.button(key="nav:Object view").click().run()
    at.selectbox(key="ex_type").set_value(object_type).run()
    at.selectbox(key="ex_id").set_value(object_id).run()
    assert not at.exception


def heading(at):
    return at.subheader[0].value


def test_link_navigation_walk(app):
    open_in_explorer(app, "Fault Report", "R-0060")
    assert heading(app) == "Fault Report · R-0060"
    for target, expected in [("Vessel|USV-11", "Vessel · USV-11"),
                             ("Software Build|4.3.0", "Software Build · 4.3.0"),
                             ("Vessel|USV-03", "Vessel · USV-03"),
                             ("Mission|S-005", "Mission · S-005")]:
        app.button(key=f"open:link:{target}").click().run()
        assert not app.exception
        assert heading(app) == expected
        assert app.selectbox(key="ex_type").value == expected.split(" · ")[0]
        assert app.selectbox(key="ex_id").value == expected.split(" · ")[1]
    trail = [b.label for b in app.button if b.key and b.key.startswith("open:trail:")]
    assert trail[-4:] == ["R-0060", "USV-11", "4.3.0", "USV-03"]


def test_deep_links_from_other_pages(app):
    app.sidebar.button(key="nav:Exposure view").click().run()
    app.button(key="open:exp_USV-07:Vessel|USV-07").click().run()
    assert app.session_state["page"] == "Object view"
    assert heading(app) == "Vessel · USV-07"

    app.sidebar.button(key="nav:Exposure view").click().run()
    app.button(key="open:own_USV-07:Fault Report|R-0050").click().run()
    assert heading(app) == "Fault Report · R-0050"

    app.sidebar.button(key="nav:Review queue").click().run()
    app.button(key="open:queue:Vessel|USV-04").click().run()  # R-0058 (USV-04) tops the queue now
    assert heading(app) == "Vessel · USV-04"


def test_actions_render_and_run_from_the_explorer(app):
    open_in_explorer(app, "Software Build", "4.2.0")
    assert not [b for b in app.button if b.key and b.key.startswith(("ex_", "clear:", "lift:"))]
    assert any("No actions are valid" in c.value for c in app.caption)
    open_in_explorer(app, "Software Build", "4.3.0")
    assert [b.key for b in app.button if b.key and b.key.startswith("clear:")] == ["clear:ex:4.3.0"]

    open_in_explorer(app, "Vessel", "USV-03")
    keys = {b.key for b in app.button if b.key and b.key.startswith("ex_")}
    assert keys == {"ex_hold:USV-03:R-0060", "ex_release:USV-03:R-0060"}  # no AI recommendation yet
    app.text_area(key="ex_reason:R-0060:USV-03:none").input("Offshore SS5 tomorrow").run()
    app.button(key="ex_hold:USV-03:R-0060").click().run()
    assert [s.value for s in app.success] == ["USV-03 Held (Manual). Missions uncovered: S-005."]
    assert not [b for b in app.button if b.key and b.key.startswith("ex_")]  # decided: no hold buttons left
    assert [b.key for b in app.button if b.key and b.key.startswith("lift:")] == ["lift:ex:USV-03"]
    assert queries.get_vessel("USV-03")["status"] == "Held"
    assert queries.hold_decisions("R-0060")[0]["decided_by"] == "OPSO (demo)"

    app.button(key="open:link:Mission|S-005").click().run()
    assert app.selectbox(key="ex_pick:S-005").options == ["USV-02"]
    app.button(key="ex_reassign:S-005").click().run()
    s = queries.get_sortie("S-005")
    assert (s["assigned_hull_id"], s["coverage_status"]) == ("USV-02", "Covered")
    assert not [b for b in app.button if b.key and b.key.startswith("ex_")]


def test_blank_reason_shows_the_action_error(app):
    open_in_explorer(app, "Vessel", "USV-05")
    app.button(key="ex_release:USV-05:R-0060").click().run()
    assert [e.value for e in app.error] == ["A reason is required"]
    assert queries.hold_decisions("R-0060") == []
