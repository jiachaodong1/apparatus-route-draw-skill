#!/usr/bin/env python3
"""Deterministic layout for apparatus, process, route, stream, chart and mixed
diagrams. Works in abstract user units (1 unit = 0.1 mm); the renderer fits the
resulting geometry onto the requested canvas.

The layout is layered/grid based (no random placement), keeps text inside boxes,
routes orthogonal connectors with an A* grid router (apparatus) or three-segment
orthogonal paths (flow/route), and reports overflow so the renderer can scale.
"""
from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field

from common import (CONN_KIND_STYLE, ENTITY_STYLE, MEDIUM_COLOUR, PALETTE,
                    SERIES_COLOURS, U, clamp, has_cjk, nice_ticks, text_width,
                    wrap_text)
from ir import kind_label, stream_colour

BASE = 26.0        # body font units ≈ 7.4 pt
LABEL_F = 27.0     # node label font units
SMALL = 21.0
TINY = 18.0
LINE_H = 1.32


@dataclass
class Port:
    id: str
    side: str
    x: float = 0.0
    y: float = 0.0


@dataclass
class Node:
    id: str
    label: str
    type: str
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    lines: list = field(default_factory=list)
    detail_lines: list = field(default_factory=list)
    shape: str = "rect"
    ports: dict = field(default_factory=dict)
    panel: str = ""
    step: dict | None = None
    phase: dict | None = None
    extra: dict = field(default_factory=dict)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    def anchor(self, side):
        if side == "left":
            return (self.x, self.cy)
        if side == "right":
            return (self.x + self.w, self.cy)
        if side == "top":
            return (self.cx, self.y)
        return (self.cx, self.y + self.h)


@dataclass
class Edge:
    id: str
    frm: str
    to: str
    kind: str
    colour: str
    dash: str | None
    arrow: bool
    points: list = field(default_factory=list)
    label: str = ""
    label_pos: tuple | None = None
    source_refs: list = field(default_factory=list)
    medium: str = ""


@dataclass
class GroupBox:
    id: str
    label: str
    x: float
    y: float
    w: float
    h: float


def _shape_for(t):
    t = (t or "").lower()
    if t in ("pump", "valve", "stirrer"):
        return "circle"
    if t in ("decision",):
        return "diamond"
    if t in ("tank", "reservoir", "column", "vessel", "reactor", "flask"):
        return "rounded"
    if t in ("milestone",):
        return "flag"
    if t in ("waste",):
        return "rounded"
    return "rounded"


def _min_size(t):
    t = (t or "").lower()
    return {
        "pump": (120, 120), "valve": (110, 110), "stirrer": (120, 120),
        "reactor": (220, 150), "tank": (180, 170), "reservoir": (180, 170),
        "column": (150, 240), "vessel": (170, 140), "flask": (170, 150),
        "heat_exchanger": (210, 140), "condenser": (180, 160),
        "sensor": (180, 110), "instrument": (190, 120), "detector": (190, 120),
        "filter": (170, 140), "collector": (170, 140), "waste": (150, 120),
        "step": (240, 110), "decision": (230, 140), "terminal": (240, 100),
        "milestone": (200, 100), "data": (180, 120),
    }.get(t, (170, 120))


def make_node(item, font=LABEL_F, target_w=300.0):
    label = item.get("label", "")
    detail = item.get("detail", "")
    typ = item.get("type", "generic")
    n = Node(id=item["id"], label=label, type=typ,
             step=item if item.get("order") is not None else None,
             phase=None, panel=item.get("panel", ""))
    min_w, min_h = _min_size(typ)
    pad = 16.0
    max_text_w = max(70.0, target_w - 2 * pad)
    n.lines = wrap_text(label, max_text_w, font)
    widest = max([text_width(l, font) for l in n.lines] or [0])
    if detail:
        n.detail_lines = wrap_text(detail, max_text_w, SMALL)
        widest = max(widest, max(text_width(l, SMALL) for l in n.detail_lines))
    n.w = max(min_w, widest + 2 * pad)
    n.h = max(min_h, pad * 2 + len(n.lines) * font * LINE_H
              + (len(n.detail_lines) * SMALL * LINE_H if n.detail_lines else 0)
              + (18 if n.detail_lines else 0))
    n.shape = _shape_for(typ)
    # default ports
    n.ports = {"in": Port("in", "left"), "out": Port("out", "right"),
               "top": Port("top", "top"), "bottom": Port("bottom", "bottom")}
    for p in item.get("ports", []) or []:
        side = p.get("side", "auto")
        if side not in ("left", "right", "top", "bottom"):
            side = "auto"
        n.ports[p.get("id", f"p{len(n.ports)}")] = Port(p.get("id", ""), side)
    return n


def _distribute_ports(node):
    """Place named ports along their sides, avoiding overlap."""
    by_side = {}
    for pid, p in list(node.ports.items()):
        side = p.side if p.side in ("left", "right", "top", "bottom") else "auto"
        if side == "auto":
            side = "right" if pid.lower() in ("out", "outlet", "出口") else "left"
        if side in ("left", "right"):
            p.x, p.y = (node.x if side == "left" else node.x + node.w), node.cy
        else:
            p.x, p.y = node.cx, (node.y if side == "top" else node.y + node.h)
        by_side.setdefault(side, []).append(p)
    for side, ps in by_side.items():
        if len(ps) <= 1:
            continue
        if side in ("left", "right"):
            step = node.h / (len(ps) + 1)
            for i, p in enumerate(ps, 1):
                p.y = node.y + step * i
        else:
            step = node.w / (len(ps) + 1)
            for i, p in enumerate(ps, 1):
                p.x = node.x + step * i


# ---------------------------------------------------------------------------
# Graph helpers
# ---------------------------------------------------------------------------
def _layers(node_ids, edges):
    """Longest-path layering; back edges are ignored for layering."""
    ids = list(node_ids)
    idx = {n: i for i, n in enumerate(ids)}
    adj = {n: [] for n in ids}
    indeg = {n: 0 for n in ids}
    edge_keys = []
    for e in edges:
        if e.frm in idx and e.to in idx and e.frm != e.to:
            edge_keys.append((e.frm, e.to))
    # DFS to drop back edges
    colour = {n: 0 for n in ids}
    keep = set()

    def dfs(u):
        colour[u] = 1
        for v in [v for (a, v) in edge_keys if a == u]:
            if colour.get(v, 0) == 1:
                continue  # back edge
            keep.add((u, v))
            if colour.get(v, 0) == 0:
                dfs(v)
        colour[u] = 2

    for n in ids:
        if colour[n] == 0:
            dfs(n)
    for a, b in keep:
        adj[a].append(b)
        indeg[b] += 1
    layer = {n: 0 for n in ids}
    q = [n for n in ids if indeg[n] == 0]
    if not q:
        q = ids[:1]
    order = []
    while q:
        n = q.pop(0)
        order.append(n)
        for v in adj[n]:
            layer[v] = max(layer[v], layer[n] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    for n in ids:  # cycles
        layer.setdefault(n, 0)
    layers = {}
    for n in ids:
        layers.setdefault(layer.get(n, 0), []).append(n)
    return [layers[k] for k in sorted(layers)]


def _barycenter_order(layers, edges, node_map):
    idx = {nid: i for i, nid in enumerate(sum(layers, []))}
    pos = {}
    for li, layer in enumerate(layers):
        for j, nid in enumerate(layer):
            pos[nid] = (li, j)
    for _ in range(3):
        for li in range(1, len(layers)):
            prev = layers[li - 1]
            prev_pos = {nid: j for j, nid in enumerate(prev)}
            def bary(nid):
                ns = [e.frm for e in edges if e.to == nid and e.frm in pos] + \
                     [e.to for e in edges if e.frm == nid and e.to in pos]
                vals = [prev_pos[n] for n in ns if n in prev_pos]
                return sum(vals) / len(vals) if vals else pos[nid][1]
            layers[li].sort(key=bary)
            for j, nid in enumerate(layers[li]):
                pos[nid] = (li, j)
    return layers


# ---------------------------------------------------------------------------
# Router (A* on a coarse grid)
# ---------------------------------------------------------------------------
class Router:
    def __init__(self, obstacles, bbox, cell=22.0):
        self.cell = cell
        self.x0, self.y0, self.x1, self.y1 = bbox
        self.nx = max(2, int(math.ceil((self.x1 - self.x0) / cell)) + 1)
        self.ny = max(2, int(math.ceil((self.y1 - self.y0) / cell)) + 1)
        self.obstacles = []
        for (x, y, w, h) in obstacles:
            self.obstacles.append((x - cell * 0.8, y - cell * 0.8,
                                   x + w + cell * 0.8, y + h + cell * 0.8))
        self.occ = [[False] * self.nx for _ in range(self.ny)]
        for gy in range(self.ny):
            yy = self.y0 + gy * cell
            for gx in range(self.nx):
                xx = self.x0 + gx * cell
                for (a, b, c, d) in self.obstacles:
                    if a <= xx <= c and b <= yy <= d:
                        self.occ[gy][gx] = True
                        break
        self.used = [[0] * self.nx for _ in range(self.ny)]

    def _cell(self, p):
        gx = int(round((p[0] - self.x0) / self.cell))
        gy = int(round((p[1] - self.y0) / self.cell))
        return clamp(gx, 0, self.nx - 1), clamp(gy, 0, self.ny - 1)

    def route(self, a, b, ignore_a=None, ignore_b=None):
        c = self.cell
        sx, sy = self._cell(a)
        tx, ty = self._cell(b)
        dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
        # cost: (dist, turns)
        best = {}
        start = (sx, sy, 4)
        pq = [(0.0, 0.0, start, [])]
        seen = set()
        found = None
        while pq:
            cost, turns, (gx, gy, d), path = heapq.heappop(pq)
            if (gx, gy, d) in seen:
                continue
            seen.add((gx, gy, d))
            if (gx, gy) == (tx, ty):
                found = path + [(gx, gy)]
                break
            for nd, (dx, dy) in enumerate(dirs):
                nx2, ny2 = gx + dx, gy + dy
                if not (0 <= nx2 < self.nx and 0 <= ny2 < self.ny):
                    continue
                if self.occ[ny2][nx2]:
                    # allow the first/last cells of the edge endpoints
                    pnt = (self.x0 + nx2 * c, self.y0 + ny2 * c)
                    in_a = ignore_a and self._inside(pnt, ignore_a)
                    in_b = ignore_b and self._inside(pnt, ignore_b)
                    if not (in_a or in_b):
                        continue
                turn = 0.0 if d == 4 or d == nd else 1.0
                ncost = cost + 1.0 + 3.0 * turn + 0.15 * self.used[ny2][nx2]
                key = (nx2, ny2, nd)
                if key in seen:
                    continue
                heapq.heappush(pq, (ncost, turns + turn, key,
                                    path + [(gx, gy)]))
        if not found:
            return None
        pts = [(self.x0 + gx * self.cell, self.y0 + gy * self.cell)
               for gx, gy in found]
        for gx, gy in found:
            self.used[gy][gx] += 1
        return pts

    @staticmethod
    def _inside(p, rect):
        x, y, w, h = rect
        return x <= p[0] <= x + w and y <= p[1] <= y + h


def _simplify(points):
    out = []
    for p in points:
        if not out or (abs(p[0] - out[-1][0]) + abs(p[1] - out[-1][1])) > 0.5:
            out.append(p)
    # remove collinear midpoints
    changed = True
    while changed and len(out) > 2:
        changed = False
        for i in range(1, len(out) - 1):
            a, b, c = out[i - 1], out[i], out[i + 1]
            if (abs(a[0] - b[0]) < 1e-6 and abs(b[0] - c[0]) < 1e-6) or \
               (abs(a[1] - b[1]) < 1e-6 and abs(b[1] - c[1]) < 1e-6):
                out.pop(i); changed = True; break
    return out


def _orth_path(a, b, direction="LR", lane=0.0):
    """Three-segment orthogonal fallback."""
    ax, ay = a; bx, by = b
    if direction == "TD":
        midy = (ay + by) / 2 + lane
        return [(ax, ay), (ax, midy), (bx, midy), (bx, by)]
    if abs(ay - by) < 1.0:
        return [(ax, ay), (bx, by)]
    midx = (ax + bx) / 2 + lane
    return [(ax, ay), (midx, ay), (midx, by), (bx, by)]


# ---------------------------------------------------------------------------
# Main layout
# ---------------------------------------------------------------------------
def _in_panel(item, panel, plan):
    if not panel:
        return True
    assigned = any(x.get("panel") for x in (plan["entities"] + plan["steps"] + plan["phases"]))
    return (not assigned) or (item.get("panel", "") == panel)


def _auto_panels(plan):
    ids = sorted({str(x.get("panel")) for x in (plan["entities"] + plan["steps"] + plan["phases"])
                  if x.get("panel")})
    if len(ids) <= 1:
        return []
    out = []
    for pid in ids:
        if any(p.get("panel") == pid for p in plan["phases"]):
            kind = "route"
        elif any(s.get("panel") == pid for s in plan["steps"]):
            kind = "process"
        elif plan["diagram"]["kind"] == "chart":
            kind = "chart"
        else:
            kind = "apparatus"
        out.append({"id": pid, "title": "", "kind": kind})
    return out


def compute_layout(plan, style=None):
    kind = plan["diagram"]["kind"]
    if not plan["diagram"].get("panels"):
        auto = _auto_panels(plan)
        if auto:
            plan["diagram"]["panels"] = auto
    if plan["diagram"].get("panels"):
        return _layout_panels(plan, style)
    if kind == "chart":
        return _layout_chart(plan)
    return _single(plan, kind, style)


def _single(plan, kind, style=None, panel=""):
    if kind == "apparatus":
        geo = _layout_apparatus(plan, panel)
    elif kind == "stream":
        geo = _layout_layered(plan, panel, direction="LR", stream=True)
    elif kind == "process":
        geo = _layout_process(plan, panel)
    elif kind == "route":
        geo = _layout_route(plan, panel)
    else:
        geo = _layout_layered(plan, panel, direction=plan["diagram"].get("direction", "LR"))
    geo["kind"] = kind
    geo["panel"] = panel
    return geo


def _base_geo():
    return {"nodes": [], "edges": [], "groups": [], "panels": [],
            "legend_items": [], "annotations": [], "natural": [0, 0]}


def _legend(plan):
    items, seen = [], set()
    from common import CONN_KIND_STYLE
    for c in plan["connections"]:
        col = stream_colour(plan, c) or CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[0]
        dash, arrow = CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[1:]
        label = c.get("label") or kind_label(c["kind"])
        if c.get("medium") and c.get("label"):
            label = f"{c['label']} ({c['medium']})"
        key = (c["kind"], c.get("medium", ""), col)
        if key in seen:
            continue
        seen.add(key)
        items.append({"key": f"{c['kind']}:{c.get('medium','') or '-'}",
                      "label": label, "kind": c["kind"], "color": col,
                      "dash": dash, "arrow": arrow})
    # vertical legend for entity types is optional; keep connection legend only
    return items


def _add_groups(plan, nodes, geo, pad=22.0):
    node_map = {n.id: n for n in nodes}
    for g in plan.get("groups", []):
        members = [node_map[m] for m in g.get("members", []) if m in node_map]
        if not members:
            continue
        x0 = min(n.x for n in members) - pad
        y0 = min(n.y for n in members) - pad - 22
        x1 = max(n.x + n.w for n in members) + pad
        y1 = max(n.y + n.h for n in members) + pad
        geo["groups"].append(GroupBox(g["id"], g.get("label", ""), x0, y0,
                                      x1 - x0, y1 - y0))


def _layout_layered(plan, panel="", direction="LR", stream=False):
    geo = _base_geo()
    ents = [e for e in plan["entities"] if _in_panel(e, panel, plan)]
    if not ents and plan["steps"]:
        return _layout_process(plan, panel)
    nodes = []
    for e in ents:
        n = make_node(e, target_w=290 if stream else 300)
        n.panel = e.get("panel", "")
        nodes.append(n)
    node_map = {n.id: n for n in nodes}
    conns = [c for c in plan["connections"] if c["from"] in node_map and c["to"] in node_map]
    edges = []
    for c in conns:
        col = stream_colour(plan, c) or CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[0]
        dash, arrow = CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[1:]
        edges.append(Edge(c["id"], c["from"], c["to"], c["kind"], col, dash, arrow,
                          label=c.get("label", ""), source_refs=c.get("source_refs", []),
                          medium=c.get("medium", "")))
    if not nodes:
        geo["natural"] = [600, 300]
        return geo
    layers = _layers([n.id for n in nodes], edges)
    layers = _barycenter_order(layers, edges, node_map)
    pad = 60.0
    vgap = 55.0
    gap = 90.0
    if direction == "LR":
        x = pad
        for layer in layers:
            lw = max(node_map[n].w for n in layer)
            tot_h = sum(node_map[n].h for n in layer) + vgap * max(0, len(layer) - 1)
            y = pad
            for nid in layer:
                n = node_map[nid]
                n.x = x + (lw - n.w) / 2
                n.y = y
                y += n.h + vgap
            x += lw + gap
        width = x - gap + pad
        height = max(sum(node_map[n].h for n in layer) + vgap * max(0, len(layer) - 1)
                     for layer in layers) + 2 * pad
    else:
        y = pad
        for layer in layers:
            lh = max(node_map[n].h for n in layer)
            tot_w = sum(node_map[n].w for n in layer) + vgap * max(0, len(layer) - 1)
            x = pad
            for nid in layer:
                n = node_map[nid]
                n.y = y + (lh - n.h) / 2
                n.x = x
                x += n.w + vgap
            y += lh + gap
        height = y - gap + pad
        width = max(sum(node_map[n].w for n in layer) + vgap * max(0, len(layer) - 1)
                    for layer in layers) + 2 * pad
    # within-layer centering for cross axis
    for layer in layers:
        if direction == "LR":
            tot = sum(node_map[n].h for n in layer) + vgap * max(0, len(layer) - 1)
            y = pad + (height - 2 * pad - tot) / 2
            for nid in layer:
                node_map[nid].y = y
                y += node_map[nid].h + vgap
        else:
            tot = sum(node_map[n].w for n in layer) + vgap * max(0, len(layer) - 1)
            x = pad + (width - 2 * pad - tot) / 2
            for nid in layer:
                node_map[nid].x = x
                x += node_map[nid].w + vgap
    for n in nodes:
        _distribute_ports(n)
    # route
    lane = 0
    for e in edges:
        a_node, b_node = node_map[e.frm], node_map[e.to]
        if direction == "LR":
            side_a, side_b = "right", "left"
            if b_node.cx < a_node.cx:
                side_a, side_b = "left", "right"
        else:
            side_a, side_b = "bottom", "top"
            if b_node.cy < a_node.cy:
                side_a, side_b = "top", "bottom"
        a = a_node.anchor(side_a); b = b_node.anchor(side_b)
        if direction == "LR" and abs(a[1] - b[1]) < 1 and side_a == "right":
            e.points = [a, b]
        else:
            lane = (lane + 1) % 3 - 1
            e.points = _orth_path(a, b, direction, lane * 14)
        e.label_pos = _mid(e.points)
    geo.update(nodes=nodes, edges=edges, natural=[width, height],
               legend_items=_legend(plan))
    _add_groups(plan, nodes, geo)
    return geo


def _mid(points):
    if not points:
        return (0, 0)
    total = sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))
    if total == 0:
        return points[0]
    acc = 0
    for i in range(len(points) - 1):
        d = math.dist(points[i], points[i + 1])
        if acc + d >= total / 2:
            t = (total / 2 - acc) / d if d else 0
            return (points[i][0] + (points[i + 1][0] - points[i][0]) * t,
                    points[i][1] + (points[i + 1][1] - points[i][1]) * t)
        acc += d
    return points[-1]


def _layout_apparatus(plan, panel=""):
    geo = _base_geo()
    ents = [e for e in plan["entities"] if _in_panel(e, panel, plan)]
    if not ents:
        geo["natural"] = [700, 320]
        return geo
    node_map = {e["id"]: make_node(e, target_w=280) for e in ents}
    nodes = list(node_map.values())
    conns = [c for c in plan["connections"] if c["from"] in node_map and c["to"] in node_map]
    edges = []
    for c in conns:
        col = stream_colour(plan, c) or CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[0]
        dash, arrow = CONN_KIND_STYLE.get(c["kind"], CONN_KIND_STYLE["material"])[1:]
        edges.append(Edge(c["id"], c["from"], c["to"], c["kind"], col, dash, arrow,
                          label=c.get("label", ""), source_refs=c.get("source_refs", []),
                          medium=c.get("medium", "")))
    pad = 50.0
    groups = [g for g in plan.get("groups", []) if any(m in node_map for m in g.get("members", []))]
    if groups:
        x = pad
        max_h = 0
        placed = set()
        for g in groups:
            members = [node_map[m] for m in g.get("members", []) if m in node_map and m not in placed]
            if not members:
                continue
            for m in members:
                placed.add(m.id)
            gx, gy = x, pad + 34
            cols = 2 if len(members) > 2 else len(members)
            col_w = max(m.w for m in members) + 40
            row_h = max(m.h for m in members) + 55
            for i, n in enumerate(members):
                r, c = divmod(i, cols)
                n.x = gx + c * col_w
                n.y = gy + r * row_h
            gw = cols * col_w + 20
            gh = max(0, math.ceil(len(members) / cols)) * row_h + 10
            geo["groups"].append(GroupBox(g["id"], g.get("label", ""), gx - 18,
                                          gy - 36, gw + 10, gh + 26))
            x += gw + 110
            max_h = max(max_h, gh)
        rest = [n for n in nodes if n.id not in placed]
        if rest:
            gx, gy = pad, pad + 34 + max_h + 80
            cols = min(4, max(1, len(rest)))
            col_w = max(n.w for n in rest) + 60
            row_h = max(n.h for n in rest) + 80
            for i, n in enumerate(rest):
                r, c = divmod(i, cols)
                n.x = gx + c * col_w
                n.y = gy + r * row_h
            width = max(x - 110 + pad, cols * col_w + pad)
            height = gy + math.ceil(len(rest) / cols) * row_h + pad
        else:
            width = x - 110 + pad
            height = pad + 34 + max_h + pad
    else:
        # connectivity-aware flow: use layered LR if it is a clear DAG chain
        n_conn = len(edges)
        use_layered = n_conn >= 1
        if use_layered:
            layers = _layers([n.id for n in nodes], edges)
            layers = _barycenter_order(layers, edges, node_map)
            x = pad
            vgap = 55.0; gap = 95.0
            max_h = 0
            for layer in layers:
                lw = max(node_map[n].w for n in layer)
                tot_h = sum(node_map[n].h for n in layer) + vgap * max(0, len(layer) - 1)
                y = pad
                for nid in layer:
                    n = node_map[nid]
                    n.x = x + (lw - n.w) / 2
                    n.y = y
                    y += n.h + vgap
                x += lw + gap
                max_h = max(max_h, tot_h)
            width = x - gap + pad
            height = max_h + 2 * pad
        else:
            cols = min(4, max(1, math.ceil(math.sqrt(len(nodes)))))
            col_w = max(n.w for n in nodes) + 70
            row_h = max(n.h for n in nodes) + 80
            for i, n in enumerate(nodes):
                r, c = divmod(i, cols)
                n.x = pad + c * col_w
                n.y = pad + r * row_h
            width = cols * col_w + pad
            height = math.ceil(len(nodes) / cols) * row_h + pad
    for n in nodes:
        _distribute_ports(n)
    # route with A*
    bbox = (-40, -40, width + 40, height + 40)
    router = Router([(n.x, n.y, n.w, n.h) for n in nodes], bbox)
    fallbacks = 0
    for e in edges:
        a_node, b_node = node_map[e.frm], node_map[e.to]
        # choose port side by relative position
        def pick(node, other, want_out):
            dx = other.cx - node.cx; dy = other.cy - node.cy
            if abs(dx) >= abs(dy):
                s = "right" if dx > 0 else "left"
            else:
                s = "bottom" if dy > 0 else "top"
            # prefer declared ports facing that side
            for pid in (("out", "right", "bottom") if want_out else ("in", "left", "top")):
                pass
            return s
        sa = pick(a_node, b_node, True)
        sb = pick(b_node, a_node, False)
        a = a_node.anchor(sa); b = b_node.anchor(sb)
        pts = router.route(a, b, (a_node.x, a_node.y, a_node.w, a_node.h),
                           (b_node.x, b_node.y, b_node.w, b_node.h))
        if pts:
            pts = _simplify([a] + pts + [b])
        else:
            pts = _orth_path(a, b, "LR")
            fallbacks += 1
        e.points = pts
        e.label_pos = _mid(pts)
    geo.update(nodes=nodes, edges=edges, natural=[width, height],
               legend_items=_legend(plan), route_fallbacks=fallbacks)
    _add_groups(plan, nodes, geo)
    return geo


def _layout_process(plan, panel=""):
    geo = _base_geo()
    steps = [s for s in plan["steps"] if _in_panel(s, panel, plan)]
    if not steps:
        return _layout_layered(plan, panel, direction=plan["diagram"].get("direction", "TD"))
    ids = [s["id"] for s in steps]
    by_id = {s["id"]: s for s in steps}
    edges = []
    explicit = any(s.get("next") for s in steps)
    for i, s in enumerate(steps):
        outs = s.get("next") or ([steps[i + 1]["id"]] if i + 1 < len(steps) and not explicit else [])
        for j, nxt in enumerate(outs):
            if nxt not in by_id:
                continue
            tgt = by_id[nxt]
            loop = (s.get("loop_to") == nxt) or (tgt["order"] <= s["order"])
            kind = "feedback" if loop else "sequence"
            col, dash, arrow = CONN_KIND_STYLE[kind]
            e = Edge(f"E_{s['id']}_{nxt}", s["id"], nxt, kind, col, dash, arrow,
                     label=(s.get("condition") if j == 0 else ""))
            edges.append(e)
        if s.get("loop_to") and s["loop_to"] in by_id and s["loop_to"] not in outs:
            col, dash, arrow = CONN_KIND_STYLE["feedback"]
            edges.append(Edge(f"L_{s['id']}", s["id"], s["loop_to"], "feedback",
                              col, dash, arrow, label=s.get("condition", "") or "重复"))
    # nodes
    node_map = {}
    branches = []
    for s in steps:
        b = s.get("branch") or "main"
        if b not in branches:
            branches.append(b)
    main_i = branches.index("main") if "main" in branches else 0
    for s in steps:
        typ = "terminal" if s.get("terminal") or (not s.get("next") and s is steps[-1]) else "step"
        label = s["label"]
        n = make_node({"id": s["id"], "label": label,
                       "type": "decision" if (s.get("condition") and not s.get("next")) else typ,
                       "detail": ""}, font=LABEL_F, target_w=320)
        n.step = s
        if typ == "terminal":
            n.shape = "double"
        if s.get("condition") and (len(s.get("next") or []) > 1):
            n.shape = "diamond"
        node_map[s["id"]] = n
    # layered by order index, branch lanes
    orders = sorted({s["order"] for s in steps})
    layer_of = {s["id"]: orders.index(s["order"]) for s in steps}
    layers = {}
    for sid, li in layer_of.items():
        layers.setdefault(li, []).append(sid)
    lane_w = 150.0
    vgap = 62.0
    pad = 60.0
    y = pad
    max_w = 0
    for li in sorted(layers):
        layer = layers[li]
        lh = max(node_map[n].h for n in layer)
        for nid in layer:
            n = node_map[nid]
            b = n.step.get("branch") or "main"
            bi = branches.index(b)
            n.y = y + (lh - n.h) / 2
            n.x = pad + 260 + (bi - main_i) * lane_w
            max_w = max(max_w, n.x + n.w)
        y += lh + vgap
    height = y - vgap + pad
    width = max_w + 120
    # center main column
    main_nodes = [node_map[s["id"]] for s in steps if (s.get("branch") or "main") == "main"]
    if main_nodes:
        shift = (width / 2) - (sum(n.cx for n in main_nodes) / len(main_nodes))
        for n in node_map.values():
            n.x += shift
    for n in node_map.values():
        _distribute_ports(n)
    for e in edges:
        a, b = node_map[e.frm], node_map[e.to]
        if e.kind == "feedback":
            # route around the right side
            xr = max(a.x + a.w, b.x + b.w) + 55
            e.points = [(a.x + a.w, a.cy), (xr, a.cy), (xr, b.cy), (b.x + b.w, b.cy)]
        else:
            e.points = [(a.cx, a.y + a.h), (a.cx, a.y + a.h + 26),
                        (b.cx, b.y - 26), (b.cx, b.y)]
            if abs(a.cx - b.cx) > 1:
                midy = (a.y + a.h + b.y) / 2
                e.points = [(a.cx, a.y + a.h), (a.cx, midy), (b.cx, midy), (b.cx, b.y)]
        e.label_pos = _mid(e.points)
    # legend: sequence / feedback
    legend = []
    for k in ("sequence", "feedback"):
        col, dash, arrow = CONN_KIND_STYLE[k]
        if any(e.kind == k for e in edges):
            legend.append({"key": k, "label": kind_label(k), "kind": k,
                           "color": col, "dash": dash, "arrow": arrow})
    geo.update(nodes=list(node_map.values()), edges=edges, natural=[width, height],
               legend_items=legend)
    return geo


def _layout_route(plan, panel=""):
    geo = _base_geo()
    phases = [p for p in plan["phases"] if _in_panel(p, panel, plan)]
    if not phases:
        return _layout_layered(plan, panel, direction="LR")
    cards = []
    for p in phases:
        goal_lines = wrap_text(p.get("goal", ""), 320.0, BASE) if p.get("goal") else []
        method_lines = []
        for m in p.get("methods", []):
            method_lines += ["• " + l for l in wrap_text(m, 310.0, BASE)]
        in_lines = ["输入: " + ", ".join(p.get("inputs", []))] if p.get("inputs") else []
        out_lines = ["输出: " + ", ".join(p.get("outputs", []))] if p.get("outputs") else []
        deliv_lines = ["• " + d for d in p.get("deliverables", [])]
        ms = p.get("milestones", [])
        height = 70 + len(goal_lines) * BASE * LINE_H + len(method_lines) * BASE * LINE_H + \
            (len(in_lines) + len(out_lines)) * SMALL * LINE_H + \
            (30 + len(deliv_lines) * SMALL * LINE_H if deliv_lines else 0) + \
            (30 + len(ms) * SMALL * LINE_H if ms else 0) + 26
        cards.append({"phase": p, "goal_lines": goal_lines, "method_lines": method_lines,
                      "in_lines": in_lines, "out_lines": out_lines,
                      "deliv_lines": deliv_lines,
                      "w": 380.0, "h": max(260.0, height)})
    horizontal = len(cards) <= 4 and sum(c["w"] for c in cards) + 60 * (len(cards) - 1) <= 2400
    pad = 50.0
    if horizontal:
        x = pad; y = pad
        for c in cards:
            c["x"], c["y"] = x, y
            x += c["w"] + 75
        width = x - 75 + pad
        height = max(c["h"] for c in cards) + 2 * pad
    else:
        width = max(c["w"] for c in cards) + 2 * pad
        y = pad
        for c in cards:
            c["x"], c["y"] = pad, y
            y += c["h"] + 60
        height = y - 60 + pad
    # sequential arrows
    edges = []
    for i in range(len(cards) - 1):
        a, b = cards[i], cards[i + 1]
        if horizontal:
            pa = (a["x"] + a["w"], a["y"] + 35)
            pb = (b["x"], b["y"] + 35)
        else:
            pa = (a["x"] + a["w"] / 2, a["y"] + a["h"])
            pb = (b["x"] + b["w"] / 2, b["y"])
        col, dash, arrow = CONN_KIND_STYLE["sequence"]
        e = Edge(f"SEQ{i+1}", cards[i]["phase"]["id"], cards[i + 1]["phase"]["id"],
                 "sequence", col, dash, arrow)
        e.points = [pa, pb] if horizontal else [(pa[0], pa[1] + 30), (pb[0], pb[1] - 30)]
        edges.append(e)
    # dependency arrows
    by_id = {c["phase"]["id"]: c for c in cards}
    for i, c in enumerate(cards):
        for dep in c["phase"].get("depends_on", []):
            if dep not in by_id:
                continue
            a = by_id[dep]; b = c
            col, dash, arrow = CONN_KIND_STYLE["dependency"]
            e = Edge(f"DEP_{dep}_{c['phase']['id']}", dep, c["phase"]["id"],
                     "dependency", col, dash, arrow)
            if horizontal:
                e.points = [(a["x"] + a["w"] / 2, a["y"] + a["h"]),
                            (a["x"] + a["w"] / 2, a["y"] + a["h"] + 28),
                            (b["x"] + b["w"] / 2, b["y"] + b["h"] + 28),
                            (b["x"] + b["w"] / 2, b["y"] + b["h"])]
            else:
                e.points = [(a["x"] + a["w"], a["y"] + a["h"] / 2),
                            (a["x"] + a["w"] + 30, a["y"] + a["h"] / 2),
                            (b["x"] + b["w"] + 30, b["y"] + b["h"] / 2),
                            (b["x"] + b["w"], b["y"] + b["h"] / 2)]
            edges.append(e)
    geo.update(cards=cards, edges=edges, natural=[width, height],
               legend_items=[{"key": k, "label": kind_label(k), "kind": k,
                              "color": CONN_KIND_STYLE[k][0],
                              "dash": CONN_KIND_STYLE[k][1],
                              "arrow": CONN_KIND_STYLE[k][2]}
                             for k in ("sequence", "dependency")
                             if any(e.kind == k for e in edges)])
    return geo


def _layout_panels(plan, style=None):
    panels = plan["diagram"].get("panels") or []
    if not panels:
        return _single(plan, plan["diagram"]["kind"], style)
    out = _base_geo()
    x = 0.0; y = 0.0
    max_w = 0.0
    for p in panels:
        pid = str(p.get("id", f"P{len(out['panels'])+1}"))
        kind = p.get("kind") or plan["diagram"]["kind"]
        sub = _single(plan, kind, style, panel=pid)
        w, h = sub["natural"]
        out["panels"].append({"id": pid, "title": p.get("title", ""),
                              "kind": kind, "x": x, "y": y + 34,
                              "w": w, "h": h})
        for n in sub["nodes"]:
            n.x += x; n.y += y + 34
        for e in sub["edges"]:
            e.points = [(a + x, b + y + 34) for (a, b) in e.points]
            if e.label_pos:
                e.label_pos = (e.label_pos[0] + x, e.label_pos[1] + y + 34)
        for g in sub["groups"]:
            g.x += x; g.y += y + 34
        for c in sub.get("cards", []):
            c2 = dict(c)
            c2["x"] = c["x"] + x
            c2["y"] = c["y"] + y + 34
            out.setdefault("cards", []).append(c2)
        if sub.get("chart"):
            ch = dict(sub["chart"])
            ch["x0"] = ch.get("x0", 0) + x
            ch["y0"] = ch.get("y0", 0) + y + 34
            out["chart"] = ch
        out["nodes"] += sub["nodes"]; out["edges"] += sub["edges"]
        out["groups"] += sub["groups"]
        for it in sub.get("legend_items", []):
            if it not in out["legend_items"]:
                out["legend_items"].append(it)
        max_w = max(max_w, w)
        y += h + 34 + 60
    out["natural"] = [max_w, y - 60]
    out["kind"] = "mixed"
    return out


# ---------------------------------------------------------------------------
# Chart layout
# ---------------------------------------------------------------------------
def _num(v):
    try:
        s = str(v).replace(",", "").replace("−", "-").strip()
        return float(s)
    except Exception:
        return None


_PM_RE = re.compile(r"^\s*([-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)\s*"
                    r"(?:±|\+/-|\+-)\s*([-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)")
_AUX_COL_RE = re.compile(
    r"^(n|sample ?size|样本数|样本量|index|no\.?|序号|编号|id|note|notes|备注|comment|"
    r"sd|sem|se|ci|err|error|std|stdev|组别|group)$", re.I)


def _aux_col(name):
    n = str(name).strip().lower()
    return bool(_AUX_COL_RE.match(n)) or any(
        n.endswith(s) for s in (" sd", " sem", " se", " ci", " err", " std"))


def _numeric_col(rows, j):
    vals = [r[j] for r in rows if j < len(r) and str(r[j]).strip()]
    if not vals:
        return False
    ok = sum(1 for v in vals if _val_err(v)[0] is not None)
    return ok >= max(1, int(0.5 * len(vals)))


def _val_err(v):
    """Parse "mean ± error" cells; returns (value, error) with error or None."""
    s = str(v).replace("−", "-").strip()
    m = _PM_RE.match(s)
    if m:
        return (float(m.group(1).replace(",", "")),
                abs(float(m.group(2).replace(",", ""))))
    return _num(v), None


def _layout_chart(plan):
    geo = _base_geo()
    chart = plan.get("chart") or {}
    data = plan.get("data") or {}
    rows = data.get("rows") or []
    cols = data.get("columns") or (rows[0] if rows else [])
    col_idx = {str(c): i for i, c in enumerate(cols)}
    xcol = chart.get("x") or (cols[0] if cols else "")
    xi = col_idx.get(str(xcol), 0)
    cats = [str(r[xi]) if xi < len(r) else "" for r in rows]
    series_specs = chart.get("series") or []
    if not series_specs and len(cols) > 1:
        series_specs = [{"column": c, "label": c}
                        for j, c in enumerate(cols[1:], 1)
                        if not _aux_col(c) and _numeric_col(rows, j)]
    series = []
    for si, s in enumerate(series_specs):
        col = s.get("column") or s.get("name") or s.get("label")
        if str(col) not in col_idx:
            continue
        j = col_idx[str(col)]
        parsed = [_val_err(r[j]) if j < len(r) else (None, None) for r in rows]
        vals = [v for v, _e in parsed]
        cell_errs = [e for _v, e in parsed]
        err_col = s.get("error_column") or s.get("error")
        if not err_col:
            for cand in (f"{col} SD", f"{col}_SD", f"{col} SEM", f"{col}_SEM",
                         f"{col} SE", f"{col}_SE", f"{col} CI", f"{col}_CI",
                         f"{col} ERR", f"{col}_ERR", f"{col} sd"):
                if cand in col_idx:
                    err_col = cand; break
        errs = None
        if err_col and str(err_col) in col_idx:
            ej = col_idx[str(err_col)]
            errs = [_num(r[ej]) if ej < len(r) else None for r in rows]
        elif any(e is not None for e in cell_errs):
            # "12.3 ± 0.4" cells: the ± value is the error bar, not a series.
            errs = cell_errs
            err_col = "± (in cell)"
        series.append({"column": str(col), "label": s.get("label", str(col)),
                       "color": s.get("color") or SERIES_COLOURS[si % len(SERIES_COLOURS)],
                       "values": vals, "errors": errs, "error_column": err_col})
    ncol = None
    for cand in (chart.get("n_column"), "n", "N", "样本数"):
        if cand and str(cand) in col_idx:
            ncol = str(cand); break
    if not series:
        # no data: draw an empty framed chart with a note
        geo["natural"] = [900, 520]
        geo["chart"] = {"empty": True, "message": "No chart data available",
                        "x_label": chart.get("x_label", ""), "y_label": chart.get("y_label", "")}
        geo["kind"] = "chart"
        return geo
    n = max(len(cats), 1)
    plot_w = max(760.0, min(1500.0, n * 95.0))
    plot_h = 560.0
    margin_l, margin_r, margin_t, margin_b = 150.0, 300.0, 80.0, 140.0
    x0, y0 = margin_l, margin_t
    # value range
    all_vals = [v for s in series for v in s["values"] if v is not None]
    all_err = [e for s in series for e in (s["errors"] or []) if e is not None]
    lo = min([0.0] + [v - (e or 0) for v, e in zip(all_vals, all_err or [0] * len(all_vals))]) \
        if chart.get("type", "bar") in ("bar", "grouped_bar", "stacked_bar") else min(all_vals or [0])
    hi = max([v + (e or 0) for v, e in zip(all_vals, all_err or [0] * len(all_vals))] or [1])
    if hi == lo:
        hi = lo + 1
    ticks, lo_t, hi_t = nice_ticks(min(lo, 0) if chart.get("type") in ("bar", "grouped_bar") else lo,
                                   hi, 6)
    # draw geometry dict; renderer draws chart marks from this
    bars = []
    step = (hi_t - lo_t) / (len(ticks) - 1) if len(ticks) > 1 else 1
    def yv(v):
        return y0 + plot_h - (v - lo_t) / (hi_t - lo_t) * plot_h
    def xv(i):
        slot = plot_w / n
        return x0 + slot * (i + 0.5)
    ctype = str(chart.get("type", "bar")).lower()
    if ctype in ("bar", "grouped_bar", "groupedbar"):
        bw = min(70.0, (plot_w / n - 18) / max(1, len(series)))
        for i in range(n):
            for si, s in enumerate(series):
                v = s["values"][i] if i < len(s["values"]) else None
                if v is None:
                    continue
                cx = xv(i) - (len(series) - 1) * bw / 2 + si * bw
                top = yv(max(v, 0)); base = yv(min(v, 0))
                bars.append({"type": "bar", "series": s["label"], "color": s["color"],
                             "x": cx - bw / 2 + 3, "y": min(top, base),
                             "w": bw - 6, "h": max(1.0, abs(base - top)),
                             "value": v, "category": cats[i] if i < len(cats) else "",
                             "row": i + 2,
                             "error": (s["errors"][i] if s["errors"] and i < len(s["errors"]) else None),
                             "error_y": (yv(v + s["errors"][i]) if s["errors"] and i < len(s["errors"]) and s["errors"][i] is not None else None),
                             "error_y2": (yv(v - s["errors"][i]) if s["errors"] and i < len(s["errors"]) and s["errors"][i] is not None else None),
                             "n": (data.get("rows")[i][col_idx[ncol]] if ncol and i < len(data.get("rows", [])) and col_idx[ncol] < len(data["rows"][i]) else None)})
    elif ctype in ("line", "scatter"):
        for s in series:
            pts = []
            for i, v in enumerate(s["values"]):
                if v is None:
                    continue
                pts.append({"x": xv(i), "y": yv(v), "value": v,
                            "category": cats[i] if i < len(cats) else "",
                            "row": i + 2,
                            "error": (s["errors"][i] if s["errors"] and i < len(s["errors"]) else None),
                            "error_y": (yv(v + s["errors"][i]) if s["errors"] and i < len(s["errors"]) and s["errors"][i] is not None else None),
                            "error_y2": (yv(v - s["errors"][i]) if s["errors"] and i < len(s["errors"]) and s["errors"][i] is not None else None)})
            bars.append({"type": "line" if ctype == "line" else "scatter", "series": s["label"],
                         "color": s["color"], "points": pts})
    # significance brackets
    sigs = []
    for sg in chart.get("significance", []) or []:
        try:
            i1 = cats.index(str(sg.get("group1")))
            i2 = cats.index(str(sg.get("group2")))
        except Exception:
            continue
        vals = [v for s in series for v in s["values"] if v is not None]
        top = yv(max(vals) if vals else hi_t) - 24
        sigs.append({"x1": xv(min(i1, i2)), "x2": xv(max(i1, i2)), "y": top,
                     "label": sg.get("label", "*"), "group1": sg.get("group1"),
                     "group2": sg.get("group2")})
    geo["chart"] = {
        "type": ctype, "x0": x0, "y0": y0, "w": plot_w, "h": plot_h,
        "x_label": chart.get("x_label", ""), "y_label": chart.get("y_label", ""),
        "y_unit": chart.get("y_unit", ""), "title": plan["diagram"].get("title", ""),
        "ticks": ticks, "lo": lo_t, "hi": hi_t, "y_of": "calc",
        "categories": cats, "cat_x": [xv(i) for i in range(n)],
        "series": [{"label": s["label"], "color": s["color"], "column": s["column"]}
                   for s in series],
        "marks": bars, "significance": sigs,
        "data_source": data.get("source", ""), "table_id": data.get("table_id", ""),
        "show_n": bool(chart.get("show_n") or ncol),
        "n_values": [data.get("rows")[i][col_idx[ncol]] if ncol and i < len(data.get("rows", [])) and col_idx[ncol] < len(data["rows"][i]) else None
                     for i in range(len(data.get("rows", [])))],
        "legend": [{"label": s["label"], "color": s["color"]} for s in series],
    }
    geo["natural"] = [x0 + plot_w + margin_r, y0 + plot_h + margin_b + 50]
    geo["kind"] = "chart"
    return geo


def _style(plan):
    from common import read_json
    return {}
