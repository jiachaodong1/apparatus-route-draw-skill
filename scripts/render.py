#!/usr/bin/env python3
"""Layered SVG renderer. Text stays real <text>; every scientific element gets a
stable id plus data-* provenance attributes; no raster images are embedded."""
from __future__ import annotations

import hashlib
import math

from common import (CONN_KIND_STYLE, ENTITY_STYLE, PALETTE, SIR_VERSION,
                    SKILL_VERSION, U, clamp, discover_fonts, esc_attr,
                    font_families, font_stack, has_cjk, split_script_runs,
                    text_width, wrap_text, xml_escape)
from ir import kind_label

C = 3.5278  # pt -> units (1 pt = 0.3528 mm = 3.528 units)


def _f(plan, key, default):
    d = plan["diagram"]
    return d.get(key) if d.get(key) not in (None, "") else default


def _arrow_color_key(colour):
    return "a" + hashlib.sha1(colour.encode()).hexdigest()[:8]


def _rounded_d(points, r=9.0):
    if not points:
        return ""
    if len(points) == 2:
        return f"M {points[0][0]:.2f},{points[0][1]:.2f} L {points[1][0]:.2f},{points[1][1]:.2f}"
    d = [f"M {points[0][0]:.2f},{points[0][1]:.2f}"]
    for i in range(1, len(points) - 1):
        p0, p1, p2 = points[i - 1], points[i], points[i + 1]
        v1 = (p0[0] - p1[0], p0[1] - p1[1]); v2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*v1); l2 = math.hypot(*v2)
        rr = min(r, l1 / 2, l2 / 2)
        a = (p1[0] + v1[0] / l1 * rr, p1[1] + v1[1] / l1 * rr) if l1 else p1
        b = (p1[0] + v2[0] / l2 * rr, p1[1] + v2[1] / l2 * rr) if l2 else p1
        d.append(f"L {a[0]:.2f},{a[1]:.2f} Q {p1[0]:.2f},{p1[1]:.2f} {b[0]:.2f},{b[1]:.2f}")
    d.append(f"L {points[-1][0]:.2f},{points[-1][1]:.2f}")
    return " ".join(d)


def _text_el(x, y, s, size, *, anchor="middle", fill="#1A1A1A", weight=None,
             cls="lbl", extra="", halo=False, italic=False):
    """One editable text element, split into per-script <tspan> runs.

    The runs carry no absolute x: they advance naturally, so a mixed label such
    as "反应釜 R1 37 °C" stays on one baseline and extracts as one string from
    the PDF. A CJK-only font (DroidSansFallbackFull) has no Latin glyphs; a
    Latin font has no CJK glyphs, so a single font-family for the whole string
    would render one script as boxes under renderers without per-glyph fallback.
    """
    s = "" if s is None else str(s)
    fams = font_families()
    fam = esc_attr(font_stack(has_cjk(s)))
    total = text_width(s, size)
    if anchor == "middle":
        x0 = x - total / 2.0
    elif anchor == "end":
        x0 = x - total
    else:
        x0 = x
    attrs = [f'class="{cls}"', f'x="{x0:.2f}"', f'y="{y:.2f}"',
             f'font-size="{size:.2f}"', 'text-anchor="start"',
             f'fill="{fill}"', f'font-family="{fam}"']
    if weight:
        attrs.append(f'font-weight="{weight}"')
    if halo:
        attrs.append('paint-order="stroke" stroke="#FFFFFF" stroke-width="5" stroke-linejoin="round"')
    if italic:
        attrs.append('font-style="italic"')
    if extra:
        attrs.append(extra)
    tspans = []
    for chunk, is_cjk in split_script_runs(s):
        cfam = (fams["cjk"] or fams["latin"]) if is_cjk else fams["latin"]
        tspans.append(f'<tspan font-family="{esc_attr(cfam)}">{xml_escape(chunk)}</tspan>')
    inner = "".join(tspans) if tspans else xml_escape(s)
    return f'<text {" ".join(attrs)}>{inner}</text>'


def _tspans(lines, x, y0, line_h, size, **kw):
    out = []
    for i, line in enumerate(lines):
        out.append(_text_el(x, y0 + i * line_h, line, size, **kw))
    return "".join(out)


def _entity_style(t):
    return ENTITY_STYLE.get(t, ENTITY_STYLE["generic"])


def _draw_entity(n, plan):
    fill, stroke = _entity_style(n.type)
    srefs = (n.step or {}).get("source_refs") if n.step else []
    data = (f'data-sir-id="{esc_attr(n.id)}" data-entity-type="{esc_attr(n.type)}"')
    if srefs:
        data += f' data-source-spans="{esc_attr(",".join(r.get("span","") for r in srefs))}"'
    tip = xml_escape(f'{n.label} [{n.type}]' + (f' — {n.detail_lines[0]}' if n.detail_lines else ""))
    body = []
    x, y, w, h = n.x, n.y, n.w, n.h
    if n.shape == "circle":
        r = min(w, h) / 2
        body.append(f'<circle cx="{n.cx:.2f}" cy="{n.cy:.2f}" r="{r:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="2.4"/>')
        _glyph(body, n, r)
    elif n.shape == "diamond":
        body.append(f'<polygon points="{n.cx:.2f},{y:.2f} {x+w:.2f},{n.cy:.2f} {n.cx:.2f},{y+h:.2f} {x:.2f},{n.cy:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="2.2"/>')
    elif n.shape == "flag":
        body.append(f'<line x1="{x+10:.2f}" y1="{y:.2f}" x2="{x+10:.2f}" y2="{y+h:.2f}" stroke="{stroke}" stroke-width="4"/>')
        body.append(f'<polygon points="{x+10:.2f},{y:.2f} {x+w:.2f},{y+h*0.22:.2f} {x+10:.2f},{y+h*0.44:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="2.2"/>')
    elif n.shape == "double":
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2.4"/>')
        body.append(f'<rect x="{x+6:.2f}" y="{y+6:.2f}" width="{w-12:.2f}" height="{h-12:.2f}" rx="7" fill="none" stroke="{stroke}" stroke-width="1.4"/>')
    else:
        body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2.4"/>')
        if n.type in ("tank", "reservoir", "column", "vessel", "reactor", "flask"):
            body.append(f'<ellipse cx="{n.cx:.2f}" cy="{y+13:.2f}" rx="{w/2-2:.2f}" ry="9" fill="none" stroke="{stroke}" stroke-width="1.3" opacity="0.7"/>')
    line_h = 27 * 1.32
    total = len(n.lines) * line_h + (len(n.detail_lines) * 21 * 1.32 if n.detail_lines else 0)
    ty = n.cy - total / 2 + 26
    if n.shape == "flag":
        tx = x + 22
        body.append(_tspans(n.lines, tx, ty, line_h, 27, anchor="start"))
        if n.detail_lines:
            body.append(_tspans(n.detail_lines, tx, ty + len(n.lines) * line_h + 4,
                                21 * 1.32, 21, anchor="start", fill="#5A5A5A"))
    else:
        body.append(_tspans(n.lines, n.cx, ty, line_h, 27))
        if n.detail_lines:
            body.append(_tspans(n.detail_lines, n.cx, ty + len(n.lines) * line_h + 4,
                                21 * 1.32, 21, fill="#5A5A5A"))
    if n.step:
        order = n.step.get("order", "")
        bx, by = x + 2, y + 2
        body.insert(0, f'<circle cx="{bx:.2f}" cy="{by:.2f}" r="16" fill="{stroke}"/>')
        body.insert(1, _text_el(bx, by + 7, str(order), 19, fill="#FFFFFF", weight="700"))
        if n.step.get("order") is not None:
            data += f' data-step-order="{n.step["order"]}"'
    inner = ''.join(body)
    return (f'<g id="entity-{esc_attr(n.id)}" class="entity" {data} '
            f'role="graphics-symbol"><title>{tip}</title>{inner}</g>')


def _glyph(body, n, r):
    t = n.type
    if t == "pump":
        body.append(f'<polygon points="{n.cx-r*0.35:.2f},{n.cy-r*0.32:.2f} {n.cx+r*0.42:.2f},{n.cy:.2f} {n.cx-r*0.35:.2f},{n.cy+r*0.32:.2f}" fill="{_entity_style(t)[1]}" opacity="0.85"/>')
    elif t == "valve":
        body.append(f'<polygon points="{n.cx-r*0.5:.2f},{n.cy-r*0.32:.2f} {n.cx:.2f},{n.cy:.2f} {n.cx-r*0.5:.2f},{n.cy+r*0.32:.2f}" fill="{_entity_style(t)[1]}" opacity="0.8"/>')
        body.append(f'<polygon points="{n.cx+r*0.5:.2f},{n.cy-r*0.32:.2f} {n.cx:.2f},{n.cy:.2f} {n.cx+r*0.5:.2f},{n.cy+r*0.32:.2f}" fill="{_entity_style(t)[1]}" opacity="0.8"/>')
    elif t == "stirrer":
        body.append(f'<line x1="{n.cx:.2f}" y1="{n.cy-r*0.35:.2f}" x2="{n.cx:.2f}" y2="{n.cy+r*0.4:.2f}" stroke="{_entity_style(t)[1]}" stroke-width="3"/>')
        body.append(f'<line x1="{n.cx-r*0.28:.2f}" y1="{n.cy+r*0.4:.2f}" x2="{n.cx+r*0.28:.2f}" y2="{n.cy+r*0.4:.2f}" stroke="{_entity_style(t)[1]}" stroke-width="3"/>')


def _draw_connection(e, nodes_by_id):
    # Node endpoints are optional: phase/route edges connect cards, not nodes.
    a, b = nodes_by_id.get(e.frm), nodes_by_id.get(e.to)
    if not e.points:
        return ""
    d = _rounded_d(e.points)
    attrs = [f'id="conn-{esc_attr(e.id)}"', 'class="conn"',
             f'data-sir-id="{esc_attr(e.id)}"', f'data-from="{esc_attr(e.frm)}"',
             f'data-to="{esc_attr(e.to)}"', f'data-kind="{esc_attr(e.kind)}"',
             f'fill="none"', f'stroke="{e.colour}"', 'stroke-width="2.6"',
             'stroke-linejoin="round"', 'stroke-linecap="round"']
    if e.dash:
        attrs.append(f'stroke-dasharray="{e.dash}"')
    if e.arrow:
        attrs.append(f'marker-end="url(#{_arrow_color_key(e.colour)})"')
    if e.source_refs:
        attrs.append(f'data-source-spans="{esc_attr(",".join(r.get("span","") for r in e.source_refs))}"')
    if e.medium:
        attrs.append(f'data-medium="{esc_attr(e.medium)}"')
    tip = xml_escape(f'{e.frm} → {e.to} · {kind_label(e.kind)}' + (f' · {e.label}' if e.label else ""))
    out = [f'<g class="edge"><title>{tip}</title><path {" ".join(attrs)} d="{d}"/></g>']
    if e.label and e.label_pos:
        lx, ly = e.label_pos
        out.append(_text_el(lx, ly - 7, e.label, 20, fill=e.colour, halo=True, cls="edge-label"))
    return "".join(out)


def _draw_group(g, plan):
    label = _text_el(g.x + 12, g.y + 22, g.label, 22, anchor="start",
                     fill="#4A5568", weight="600", cls="group-label")
    return (f'<g id="group-{esc_attr(g.id)}" class="group" data-sir-id="{esc_attr(g.id)}">'
            f'<rect x="{g.x:.2f}" y="{g.y:.2f}" width="{g.w:.2f}" height="{g.h:.2f}" rx="14" '
            f'fill="#F7F9FB" stroke="#9AA5B1" stroke-width="1.6" stroke-dasharray="9 6"/>'
            f'{label}</g>')


def _legend_svg(items, x, y, max_w, font=21):
    if not items:
        return "", 0
    row_h = 34
    col_w = max(220.0, min(430.0, max(text_width(i["label"], font) for i in items) + 110))
    ncol = max(1, min(2, int(max_w // col_w) or 1))
    rows = math.ceil(len(items) / ncol)
    h = rows * row_h + 18
    out = [f'<g id="legend" class="legend">',
           _text_el(x, y + 14, "图例 Legend", 22, anchor="start", weight="700", fill="#2D3748")]
    for i, it in enumerate(items):
        c, r = divmod(i, rows)
        bx = x + c * col_w
        by = y + 30 + r * row_h
        col = it.get("color", "#333")
        dash = f' stroke-dasharray="{it["dash"]}"' if it.get("dash") else ""
        arrow = f' marker-end="url(#{_arrow_color_key(col)})"' if it.get("arrow") else ""
        out.append(f'<line x1="{bx:.2f}" y1="{by:.2f}" x2="{bx+52:.2f}" y2="{by:.2f}" '
                   f'stroke="{col}" stroke-width="2.6"{dash}{arrow}/>')
        out.append(_text_el(bx + 64, by + 7, it.get("label", ""), font, anchor="start"))
    out.append("</g>")
    return "".join(out), h


def _chart_svg(geo, plan):
    ch = geo.get("chart") or {}
    out = ['<g id="layer-chart" class="chart">']
    x0, y0, w, h = ch.get("x0", 100), ch.get("y0", 100), ch.get("w", 800), ch.get("h", 500)
    lo, hi, ticks = ch.get("lo", 0), ch.get("hi", 1), ch.get("ticks", [])
    out.append(f'<rect x="{x0:.2f}" y="{y0:.2f}" width="{w:.2f}" height="{h:.2f}" fill="#FFFFFF" stroke="#9AA5B1" stroke-width="1.2"/>')
    # y grid + ticks
    for t in ticks:
        yy = y0 + h - (t - lo) / (hi - lo) * h if hi > lo else y0 + h
        out.append(f'<line x1="{x0:.2f}" y1="{yy:.2f}" x2="{x0+w:.2f}" y2="{yy:.2f}" stroke="#E2E8F0" stroke-width="1"/>')
        lbl = _fmt_num(t)
        out.append(_text_el(x0 - 10, yy + 6, lbl, 20, anchor="end", fill="#4A5568"))
    # bars
    for m in ch.get("marks", []):
        if m["type"] == "bar":
            out.append(f'<g class="chart-mark" data-series="{esc_attr(m["series"])}" '
                       f'data-category="{esc_attr(m["category"])}" data-value="{m["value"]}" '
                       f'data-row="{m["row"]}"><rect x="{m["x"]:.2f}" y="{m["y"]:.2f}" '
                       f'width="{m["w"]:.2f}" height="{m["h"]:.2f}" fill="{m["color"]}" '
                       f'stroke="#FFFFFF" stroke-width="0.8"/></g>')
            if m.get("error_y") is not None and m.get("error_y2") is not None:
                cx = m["x"] + m["w"] / 2
                out.append(f'<line x1="{cx:.2f}" y1="{m["error_y"]:.2f}" x2="{cx:.2f}" y2="{m["error_y2"]:.2f}" stroke="#222" stroke-width="1.6"/>')
                out.append(f'<line x1="{cx-7:.2f}" y1="{m["error_y"]:.2f}" x2="{cx+7:.2f}" y2="{m["error_y"]:.2f}" stroke="#222" stroke-width="1.6"/>')
                out.append(f'<line x1="{cx-7:.2f}" y1="{m["error_y2"]:.2f}" x2="{cx+7:.2f}" y2="{m["error_y2"]:.2f}" stroke="#222" stroke-width="1.6"/>')
            if ch.get("show_n") and m.get("n") not in (None, ""):
                out.append(_text_el(m["x"] + m["w"] / 2, y0 + h + 26, f'n={m["n"]}', 17, fill="#4A5568"))
        elif m["type"] in ("line", "scatter"):
            pts = m.get("points", [])
            if m["type"] == "line" and len(pts) > 1:
                d = " ".join(("M" if i == 0 else "L") + f" {p['x']:.2f},{p['y']:.2f}"
                             for i, p in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{m["color"]}" stroke-width="2.8"/>')
            for p in pts:
                shape = (f'<circle cx="{p["x"]:.2f}" cy="{p["y"]:.2f}" r="6" fill="{m["color"]}" stroke="#FFFFFF" stroke-width="1.2"/>'
                         if m["type"] == "scatter" else
                         f'<circle cx="{p["x"]:.2f}" cy="{p["y"]:.2f}" r="4.5" fill="{m["color"]}"/>')
                out.append(f'<g class="chart-mark" data-series="{esc_attr(m["series"])}" '
                           f'data-category="{esc_attr(p["category"])}" data-value="{p["value"]}" '
                           f'data-row="{p["row"]}">{shape}</g>')
                if p.get("error_y") is not None and p.get("error_y2") is not None:
                    out.append(f'<line x1="{p["x"]:.2f}" y1="{p["error_y"]:.2f}" x2="{p["x"]:.2f}" y2="{p["error_y2"]:.2f}" stroke="#222" stroke-width="1.6"/>')
    # significance brackets
    for sg in ch.get("significance", []):
        y = sg["y"]
        out.append(f'<path d="M {sg["x1"]:.2f},{y+10:.2f} L {sg["x1"]:.2f},{y:.2f} L {sg["x2"]:.2f},{y:.2f} L {sg["x2"]:.2f},{y+10:.2f}" fill="none" stroke="#333" stroke-width="1.6"/>')
        out.append(_text_el((sg["x1"] + sg["x2"]) / 2, y - 8, sg.get("label", "*"), 20))
    # axes
    out.append(f'<line x1="{x0:.2f}" y1="{y0+h:.2f}" x2="{x0+w:.2f}" y2="{y0+h:.2f}" stroke="#2D3748" stroke-width="1.8"/>')
    out.append(f'<line x1="{x0:.2f}" y1="{y0:.2f}" x2="{x0:.2f}" y2="{y0+h:.2f}" stroke="#2D3748" stroke-width="1.8"/>')
    # category labels
    for cat, xx in zip(ch.get("categories", []), ch.get("cat_x", [])):
        lines = wrap_text(cat, 90, 19)[:2]
        out.append(_tspans(lines, xx, y0 + h + 30, 23, 19, fill="#2D3748"))
    # axis labels
    if ch.get("x_label"):
        out.append(_text_el(x0 + w / 2, y0 + h + 82, ch["x_label"], 23, fill="#1A202C"))
    if ch.get("y_label"):
        ylab = ch["y_label"] + (f" ({ch['y_unit']})" if ch.get("y_unit") else "")
        out.append(_text_el(x0 - 90, y0 + h / 2, ylab, 23, fill="#1A202C",
                            extra=f'transform="rotate(-90 {x0-90:.2f} {y0+h/2:.2f})"'))
    # chart legend
    lx = x0 + w + 40
    ly = y0 + 10
    for i, it in enumerate(ch.get("legend", [])):
        yy = ly + i * 36
        out.append(f'<rect x="{lx:.2f}" y="{yy:.2f}" width="22" height="16" fill="{it["color"]}"/>')
        out.append(_text_el(lx + 32, yy + 14, it["label"], 20, anchor="start"))
    out.append("</g>")
    return "".join(out)


def _fmt_num(v):
    try:
        v = float(v)
    except Exception:
        return str(v)
    if abs(v) >= 1000:
        return f"{v:.0f}"
    if abs(v) >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    if abs(v) >= 1:
        return f"{v:.2f}".rstrip("0").rstrip(".")
    return f"{v:.3g}"


def render_svg(plan, geo, out_path=None):
    d = plan["diagram"]
    canvas = d.get("canvas_mm")
    if isinstance(canvas, (int, float)):
        canvas = [float(canvas), float(canvas) * 0.7]
    if not (isinstance(canvas, (list, tuple)) and len(canvas) >= 2):
        nat_w, nat_h = geo.get("natural", [1200, 800])
        width_mm = 180.0
        height_mm = clamp(width_mm * nat_h / max(nat_w, 1) + 34, 90.0, 330.0)
        canvas = [width_mm, height_mm]
    width_mm, height_mm = float(canvas[0]), float(canvas[1])
    dpi = int(d.get("dpi") or plan.get("case", {}).get("dpi") or 300)
    if dpi < 72:
        dpi = 300
    W, H = width_mm * U, height_mm * U
    margin = 7.0 * U
    title = d.get("title", "")
    subtitle = d.get("caption", "")
    title_h = (0 if not title else 16 * U) + (0 if not subtitle else 6.5 * U)
    legend_items = geo.get("legend_items") or []
    legend_h = 0 if not legend_items else (34 * math.ceil(len(legend_items) / 2) + 22)
    footer_h = 5.5 * U
    content_x0 = margin
    content_y0 = margin + title_h
    content_w = W - 2 * margin
    content_h = H - content_y0 - legend_h - footer_h - margin * 0.4
    nat_w, nat_h = geo.get("natural", [1200, 800])
    if geo.get("kind") == "mixed" or "panels" in geo and geo["panels"]:
        nat_w = max([p["x"] + p["w"] for p in geo.get("panels", [])] + [nat_w])
        nat_h = max([p["y"] + p["h"] for p in geo.get("panels", [])] + [nat_h])
    scale = min(1.0, content_w / max(nat_w, 1), content_h / max(nat_h, 1))
    scale = max(scale, 0.12)
    tx = content_x0 + (content_w - nat_w * scale) / 2
    ty = content_y0 + (content_h - nat_h * scale) / 2
    if ty < content_y0:
        ty = content_y0
    # defs: arrow markers
    colours = sorted({e.colour for e in geo.get("edges", [])})
    defs = ['<defs>']
    for col in colours:
        mid = _arrow_color_key(col)
        defs.append(
            f'<marker id="{mid}" viewBox="0 0 24 24" refX="22" refY="12" '
            f'markerWidth="24" markerHeight="24" markerUnits="userSpaceOnUse" orient="auto">'
            f'<path d="M 2,2 L 22,12 L 2,22 z" fill="{col}"/></marker>')
    defs.append('</defs>')
    css = """
    .entity text, .edge-label text, .lbl { dominant-baseline: middle; }
    .edge { pointer-events: visibleStroke; }
    .entity { cursor: default; }
    """
    parts = []
    parts.append(f'<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'version="1.1" width="{width_mm:g}mm" height="{height_mm:g}mm" '
        f'viewBox="0 0 {W:.2f} {H:.2f}" '
        f'data-case-id="{esc_attr(plan.get("case_id",""))}" data-sir-version="1.0" '
        f'data-generator="apparatus-route-draw" role="img" '
        f'aria-label="{esc_attr(title or "Scientific diagram")}">')
    parts.append(f'<title>{xml_escape(title or "Scientific diagram")}</title>')
    parts.append(f'<desc>{xml_escape(subtitle or "Layered, editable, source-traceable scientific diagram.")}</desc>')
    import json as _json
    meta = {"case_id": plan.get("case_id"), "plan_version": plan.get("plan_version"),
            "diagram": plan.get("diagram"), "counts": {
                "entities": len(plan["entities"]), "connections": len(plan["connections"]),
                "steps": len(plan["steps"]), "phases": len(plan["phases"])},
            "sources": sorted({r.get("doc", "") for it in plan["entities"] + plan["connections"]
                               for r in it.get("source_refs", []) if r.get("doc")})}
    parts.append(f'<metadata id="sir-metadata">{xml_escape(_json.dumps(meta, ensure_ascii=False))}</metadata>')
    parts.append(f'<style type="text/css"><![CDATA[{css}]]></style>')
    parts += defs
    parts.append(f'<g id="layer-background"><rect x="0" y="0" width="{W:.2f}" height="{H:.2f}" fill="#FFFFFF"/></g>')
    # title
    if title:
        parts.append(f'<g id="layer-title">')
        parts.append(_text_el(margin, margin + 11 * U, title, 11 * C, anchor="start", weight="700", fill="#1A202C"))
        if subtitle:
            parts.append(_text_el(margin, margin + 17.5 * U, subtitle, 8 * C, anchor="start", fill="#4A5568"))
        parts.append('</g>')
    # content transform
    parts.append(f'<g id="layer-content" transform="translate({tx:.2f} {ty:.2f}) scale({scale:.5f})">')
    # panels
    if geo.get("panels"):
        parts.append('<g id="layer-panels">')
        for p in geo["panels"]:
            parts.append(f'<g id="panel-{esc_attr(p["id"])}" data-panel="{esc_attr(p["id"])}">')
            parts.append(f'<rect x="{p["x"]:.2f}" y="{p["y"]:.2f}" width="{p["w"]:.2f}" height="{p["h"]:.2f}" rx="12" fill="none" stroke="#4A5568" stroke-width="1.8" stroke-dasharray="4 4"/>')
            if p.get("title"):
                parts.append(_text_el(p["x"] + 10, p["y"] - 10, f'{p["id"]}. {p["title"]}', 23, anchor="start", weight="700"))
            parts.append('</g>')
        parts.append('</g>')
    # groups
    if geo.get("groups"):
        parts.append('<g id="layer-groups">')
        parts += [_draw_group(g, plan) for g in geo["groups"]]
        parts.append('</g>')
    # connections
    if geo.get("edges"):
        parts.append('<g id="layer-connections">')
        nodes_by_id = {n.id: n for n in geo.get("nodes", [])}
        parts += [_draw_connection(e, nodes_by_id) for e in geo["edges"]]
        parts.append('</g>')
    # chart marks (single chart, also when embedded in a mixed panel layout)
    if geo.get("chart"):
        parts.append(_chart_svg(geo, plan))
    # entities
    if geo.get("nodes"):
        parts.append('<g id="layer-entities">')
        parts += [_draw_entity(n, plan) for n in geo["nodes"]]
        parts.append('</g>')
    # route cards
    if geo.get("cards"):
        parts.append('<g id="layer-phases">')
        for c in geo["cards"]:
            parts.append(_draw_phase_card(c))
        parts.append('</g>')
    # annotations
    if plan.get("annotations"):
        parts.append('<g id="layer-annotations">')
        nodes_by_id = {n.id: n for n in geo.get("nodes", [])}
        for i, a in enumerate(plan["annotations"]):
            target = nodes_by_id.get(a.get("target"))
            ax = (target.x + target.w + 40) if target else (nat_w * 0.6)
            ay = (target.y) if target else (nat_h * 0.5 + i * 60)
            txt = wrap_text(a.get("text", ""), 260, 20)
            parts.append(_tspans(txt, ax, ay, 26, 20, anchor="start", fill="#7A2E00", halo=True))
            if target:
                parts.append(f'<line x1="{ax-8:.2f}" y1="{ay-6:.2f}" x2="{target.x+target.w:.2f}" y2="{target.cy:.2f}" stroke="#B45309" stroke-width="1.2" stroke-dasharray="3 3"/>')
        parts.append('</g>')
    parts.append('</g>')  # layer-content
    # legend outside transform
    if legend_items:
        lg, lh = _legend_svg(legend_items, margin, H - footer_h - legend_h + 6, W - 2 * margin)
        parts.append(lg)
    # footer
    srcs = sorted({r.get("doc", "") for it in plan["entities"] + plan["connections"] +
                   plan["steps"] + plan["phases"] for r in it.get("source_refs", [])
                   if r.get("doc")})
    footer = (f"Sources: {', '.join(s[:60] for s in srcs) or 'n/a'} · "
              f"{len(plan['entities'])} components · {len(plan['connections'])} connections · "
              f"{len(plan['steps'])} steps · {len(plan['phases'])} phases · "
              f"apparatus-route-draw v{SKILL_VERSION} · SIR {SIR_VERSION}")
    parts.append(f'<g id="layer-footer">{_text_el(margin, H - 3.2 * U, footer, 16, anchor="start", fill="#718096")}</g>')
    parts.append('</svg>')
    svg = "\n".join(parts)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(svg)
    meta_out = {"canvas_mm": [width_mm, height_mm], "dpi": dpi,
                "natural": [nat_w, nat_h], "scale": round(scale, 4),
                "overflow": scale < 0.999, "overflow_pct": round((1 - scale) * 100, 1),
                "width_px": int(round(width_mm / 25.4 * dpi)),
                "height_px": int(round(height_mm / 25.4 * dpi)),
                "font_cjk": discover_fonts().get("cjk_family", ""),
                "font_cjk_ok": discover_fonts().get("cjk_ok", False)}
    return svg, meta_out


def _draw_phase_card(c):
    p = c["phase"]
    x, y, w, h = c["x"], c["y"], c["w"], c["h"]
    out = [f'<g id="phase-{esc_attr(p["id"])}" class="phase" data-sir-id="{esc_attr(p["id"])}" '
           f'data-phase-order="{p.get("order", "")}">']
    out.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="12" fill="#F7F7F2" stroke="#555555" stroke-width="2"/>')
    out.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="54" rx="12" fill="#2B5D8A"/>')
    out.append(f'<rect x="{x:.2f}" y="{y+42:.2f}" width="{w:.2f}" height="12" fill="#2B5D8A"/>')
    out.append(_text_el(x + 14, y + 30, f'{p.get("order", "")}. {p.get("label", "")}', 25,
                        anchor="start", fill="#FFFFFF", weight="700"))
    cy = y + 80
    if c["goal_lines"]:
        out.append(_text_el(x + 14, cy, "目标", 21, anchor="start", fill="#2B5D8A", weight="600"))
        cy += 26
        out.append(_tspans(c["goal_lines"], x + 14, cy + 12, 26, 22, anchor="start"))
        cy += len(c["goal_lines"]) * 26 + 10
    if c["method_lines"]:
        out.append(_text_el(x + 14, cy, "方法 / Methods", 21, anchor="start", fill="#2B5D8A", weight="600"))
        cy += 26
        out.append(_tspans(c["method_lines"], x + 16, cy + 10, 25, 21, anchor="start"))
        cy += len(c["method_lines"]) * 25 + 8
    for line in c["in_lines"]:
        out.append(_text_el(x + 14, cy + 12, line, 21, anchor="start", fill="#1F4E79"))
        cy += 26
    for line in c["out_lines"]:
        out.append(_text_el(x + 14, cy + 12, line, 21, anchor="start", fill="#1E6B45"))
        cy += 26
    if c.get("deliv_lines"):
        cy += 6
        out.append(_text_el(x + 14, cy, "交付物 / Deliverables", 20, anchor="start",
                            fill="#6A1B9A", weight="600"))
        cy += 24
        for line in c["deliv_lines"]:
            out.append(_text_el(x + 18, cy + 6, line, 20, anchor="start", fill="#4A148C"))
            cy += 24
    if p.get("milestones"):
        cy += 6
        out.append(_text_el(x + 14, cy, "里程碑 / Milestones", 20, anchor="start", fill="#8A5A00", weight="600"))
        cy += 24
        for m in p["milestones"]:
            out.append(f'<polygon points="{x+20:.2f},{cy-5:.2f} {x+28:.2f},{cy+4:.2f} {x+20:.2f},{cy+13:.2f} {x+12:.2f},{cy+4:.2f}" fill="#E69F00"/>')
            out.append(_text_el(x + 36, cy + 6, m, 20, anchor="start", fill="#5A4200"))
            cy += 26
    out.append("</g>")
    return "".join(out)
