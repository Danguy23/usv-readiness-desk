"""Fixed radial layout for the Object view's Search Around graph (pure; no Streamlit).

The graph is drawn with physics off, so nodes stay exactly where this puts them:
the selected object in the center, its directly linked objects evenly spaced on an inner ring,
and second-hop objects (a build's hulls' sorties) fanned out beyond their parent hull.
Spokes in different directions keep edge labels apart.
"""
import math

MIN_RING = 150      # inner ring radius (px, before the viewer fits the drawing to its frame)
PER_NODE = 30       # inner ring grows with the number of linked objects
OUTER_STEP = 150    # distance from a hull to its sorties
FAN_DEG = 30        # max angle between sibling sorties of one hull
RING_STEP = 20      # grow the ring by this much until no two edge labels overlap
MAX_RING = 2000
LABEL_FONT_PX = 15  # edge label font size in the viewer
CHAR_PX = 7.0 * LABEL_FONT_PX / 12  # edge label width per character (7 px at a 12 px font)
LABEL_HALF_H = 9 * LABEL_FONT_PX / 12  # half the label height


def label_box(label, x, y):
    """The box an edge label covers, drawn horizontally at (x, y)."""
    w = CHAR_PX * len(label)
    return (x - w / 2, y - LABEL_HALF_H, x + w / 2, y + LABEL_HALF_H)


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def labels_collide(nb, pos) -> bool:
    boxes = [label_box(*p) for p in edge_label_points(nb, pos)]
    return any(_overlap(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:])


def radial_layout(nb: dict) -> dict:
    """{node_id: (x, y)} for a queries.neighborhood() result. The inner ring starts at a size set by
    the number of linked objects and grows until no two edge labels overlap."""
    ring = [n for n in nb["nodes"] if n["hop"] == 1]
    r1 = max(MIN_RING, PER_NODE * len(ring))
    pos = _place(nb, r1)
    while ring and labels_collide(nb, pos) and r1 < MAX_RING:
        r1 += RING_STEP
        pos = _place(nb, r1)
    return pos


def _place(nb: dict, r1: float) -> dict:
    nodes = nb["nodes"]
    center = next(n["id"] for n in nodes if n["hop"] == 0)
    ring = [n["id"] for n in nodes if n["hop"] == 1]
    outer = [n["id"] for n in nodes if n["hop"] == 2]
    pos = {center: (0.0, 0.0)}
    if not ring:
        return pos

    step = 360 / len(ring)
    # Start so that two nodes sit left and right and the first of several sits top-right:
    # labels on near-horizontal spokes read best.
    start = 0.0 if len(ring) <= 2 else -90 + step / 2
    angle = {}
    for i, nid in enumerate(ring):
        a = start + i * step
        if len(ring) == 1:
            a = 0.0
        angle[nid] = a
        pos[nid] = _polar(r1, a)
    # Second hop: each outer node hangs off the ring node it is linked to.
    children = {}
    for e in nb["edges"]:
        for a, b in ((e["source"], e["target"]), (e["target"], e["source"])):
            if a in outer and b in angle:
                children.setdefault(b, [])
                if a not in children[b]:
                    children[b].append(a)
    r2 = r1 + OUTER_STEP
    for parent, kids in children.items():
        fan = min(FAN_DEG, step * 0.9 / max(1, len(kids)))
        for j, kid in enumerate(sorted(kids)):
            pos[kid] = _polar(r2, angle[parent] + (j - (len(kids) - 1) / 2) * fan)
    return pos


def edge_label_points(nb: dict, pos: dict) -> list[tuple[str, float, float]]:
    """(label, x, y) at each edge's midpoint, where the viewer draws edge labels."""
    out = []
    for e in nb["edges"]:
        (x1, y1), (x2, y2) = pos[e["source"]], pos[e["target"]]
        out.append((e["label"], (x1 + x2) / 2, (y1 + y2) / 2))
    return out


def _polar(r, deg):
    t = math.radians(deg)
    return (round(r * math.cos(t), 1), round(r * math.sin(t), 1))
