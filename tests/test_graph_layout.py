"""The Object view graph's fixed layout: every node placed, nodes apart, edge labels never collide."""
import itertools

import actions
import graph_layout
import queries
from test_queries import confirm_r0060


def label_box(label, x, y):
    w = 7.0 * len(label)  # 12 px font, drawn horizontally at the edge midpoint
    return (x - w / 2, y - 9, x + w / 2, y + 9)


def boxes_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def all_neighborhoods(conn):
    for object_type in queries.OBJECT_TYPES:
        for obj in queries.list_objects(object_type, conn=conn):
            yield object_type, obj["id"], queries.neighborhood(object_type, obj["id"], conn=conn)


def demo_state(conn):
    confirm_r0060(conn)
    actions.apply_hold("USV-03", "R-0060", "x", "Manual", conn=conn)
    actions.apply_hold("USV-09", "R-0060", "x", "Manual", conn=conn)
    actions.reject_hold("USV-05", "R-0060", "x", conn=conn)


def test_every_node_placed_and_center_at_origin(conn):
    demo_state(conn)
    for object_type, object_id, nb in all_neighborhoods(conn):
        pos = graph_layout.radial_layout(nb)
        assert set(pos) == {n["id"] for n in nb["nodes"]}, (object_type, object_id)
        assert pos[queries.node_id(object_type, object_id)] == (0.0, 0.0)


def test_nodes_are_spread_apart(conn):
    demo_state(conn)
    for object_type, object_id, nb in all_neighborhoods(conn):
        pos = graph_layout.radial_layout(nb)
        for a, b in itertools.combinations(pos.values(), 2):
            assert ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 >= 100, (object_type, object_id)


def test_edge_labels_never_overlap(conn):
    demo_state(conn)
    checked = 0
    for object_type, object_id, nb in all_neighborhoods(conn):
        boxes = [label_box(*p) for p in graph_layout.edge_label_points(nb, graph_layout.radial_layout(nb))]
        for a, b in itertools.combinations(boxes, 2):
            assert not boxes_overlap(a, b), (object_type, object_id)
        checked += 1
    assert checked > 80


def test_usv01_labels_sit_apart(conn):
    # The reported overlap: "runs build" and "assigned hull" around USV-01.
    nb = queries.neighborhood("Vessel", "USV-01", conn=conn)
    points = {label: (x, y) for label, x, y in graph_layout.edge_label_points(nb, graph_layout.radial_layout(nb))}
    assert {"assigned hull", "runs build"} <= set(points)
    assert not boxes_overlap(label_box("runs build", *points["runs build"]),
                             label_box("assigned hull", *points["assigned hull"]))


def test_ring_grows_only_when_labels_would_collide(conn):
    demo_state(conn)
    nb = queries.neighborhood("Fault Report", "R-0060", conn=conn)  # 5 links: hull, build, 3 decisions
    pos = graph_layout.radial_layout(nb)
    r = max((x * x + y * y) ** 0.5 for x, y in pos.values())
    assert r > graph_layout.MIN_RING and not graph_layout.labels_collide(nb, pos)
    small = queries.neighborhood("Mission", "S-005", conn=conn)
    assert max((x * x + y * y) ** 0.5 for x, y in graph_layout.radial_layout(small).values()) == graph_layout.MIN_RING


def test_build_layout_fans_sorties_beyond_their_hull(conn):
    nb = queries.neighborhood("Software Build", "4.3.0", conn=conn)
    pos = graph_layout.radial_layout(nb)
    radius = {nid: (x * x + y * y) ** 0.5 for nid, (x, y) in pos.items()}
    hulls = [n["id"] for n in nb["nodes"] if n["hop"] == 1]
    sorties = [n["id"] for n in nb["nodes"] if n["hop"] == 2]
    assert min(radius[s] for s in sorties) > max(radius[h] for h in hulls)
    # Same input, same picture: the layout is deterministic.
    assert graph_layout.radial_layout(nb) == pos
