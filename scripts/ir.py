#!/usr/bin/env python3
"""Plan (structured intermediate representation) loading, normalisation and
scientific/structural validation.

Schema (v1.0), all fields except ids/labels optional:

{
  "plan_version": "1.0", "case_id": "...", "mode": "generate|edit",
  "diagram": {"kind": "apparatus|process|route|stream|chart|mixed",
              "title": "...", "direction": "LR|TD", "canvas_mm": [180,120],
              "dpi": 300, "style": "journal", "caption": "..."},
  "entities": [{"id","label","type","detail","group","panel",
                "ports":[{"id","side"}], "source_refs":[{"span","quote",...}]}],
  "connections": [{"id","from","to","from_port","to_port","kind","medium",
                   "label","source_refs":[...]}],
  "groups": [{"id","label","kind","members":[...]}],
  "steps": [{"id","order","label","actor","next":[...],"branch","condition",
             "loop_to","terminal","source_refs":[...]}],
  "phases": [{"id","order","label","goal","methods","inputs","outputs",
              "deliverables","milestones","depends_on","source_refs":[...]}],
  "streams": [{"id","label","kind","medium","color"}],
  "legend": {"mode","items"},
  "annotations": [{"id","text","target","source_refs"}],
  "chart": {"type","x","series":[...],"x_label","y_label","y_unit","table"},
  "data": {"table_id"| "rows"},
  "omissions": [{"item","reason"}],
  "uncertainties": ["..."],
  "curation": {"state":"draft|curated"}
}
"""
from __future__ import annotations

import copy
import re
from pathlib import Path

from common import (contains_quote, label_in_text, norm_text, read_json,
                    write_json)

ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]*$")
SIDES = {"left", "right", "top", "bottom"}


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, tuple):
        return list(v)
    return [v]


def _str(v, default=""):
    return default if v is None else str(v).strip()


def _get(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _refs(item):
    """Normalise source references to [{span,quote,doc,page,section}]."""
    raw = _get(item, "source_refs", "sources", "source", "evidence",
               "source_ref", "provenance", default=[])
    refs = []
    for r in _as_list(raw):
        if isinstance(r, str):
            refs.append({"span": r, "quote": "", "doc": "", "page": None})
        elif isinstance(r, dict):
            refs.append({
                "span": _str(_get(r, "span", "id", "span_id", "ref", default="")),
                "quote": _str(_get(r, "quote", "text", "snippet", "evidence",
                                   "excerpt", default="")),
                "doc": _str(_get(r, "doc", "file", "document", "source", default="")),
                "page": _get(r, "page", "page_no"),
                "section": _str(_get(r, "section", "block", "location", default="")),
            })
    return refs


def _norm_kind(k):
    from common import KIND_ALIASES
    k = _str(k, "material").lower()
    return KIND_ALIASES.get(k, KIND_ALIASES.get(_str(k), k if k else "material"))


def _norm_type(t):
    from common import TYPE_ALIASES
    t = _str(t, "generic").lower()
    return TYPE_ALIASES.get(t, TYPE_ALIASES.get(_str(t), t if t else "generic"))


def normalize_plan(raw: dict, case: dict | None = None) -> dict:
    """Fill defaults, assign stable ids, unify aliases. Never invents content."""
    case = case or {}
    plan = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    plan["plan_version"] = _str(plan.get("plan_version"), "1.0")
    plan["case_id"] = _str(_get(plan, "case_id", default=case.get("case_id")),
                           "unknown-case")
    plan["mode"] = _str(_get(plan, "mode", default=case.get("mode")), "generate").lower()

    d = plan.get("diagram") or plan.get("figure") or plan.get("drawing") or {}
    if not isinstance(d, dict):
        d = {}
    kind = _str(_get(d, "kind", "type", "task_type",
                     default=_get(case, "task_type", "diagram")), "diagram").lower()
    if kind in ("flowchart", "flow", "procedure", "protocol", "process_flow"):
        kind = "process"
    if kind in ("technical_route", "route", "roadmap", "technical-route"):
        kind = "route"
    if kind in ("apparatus", "setup", "experimental_setup", "assembly", "device"):
        kind = "apparatus"
    if kind in ("flow", "material_flow", "stream", "streams", "sankey"):
        kind = "stream"
    if kind in ("chart", "bar", "line", "scatter", "plot", "bar_chart"):
        kind = "chart"
    if kind not in ("apparatus", "process", "route", "stream", "chart", "mixed"):
        # infer from content below
        kind = "diagram"
    plan["diagram"] = {
        "kind": kind,
        "title": _str(_get(d, "title", "caption", default=_get(case, "title", ""))),
        "direction": _str(_get(d, "direction", default="LR")).upper(),
        "canvas_mm": _get(d, "canvas_mm", "canvas", "size_mm", default=None),
        "dpi": _get(d, "dpi", "resolution_dpi", default=None),
        "style": _str(_get(d, "style", "preset", default="journal")),
        "caption": _str(_get(d, "caption", "subtitle", default="")),
        "font_pt": _get(d, "font_pt", "base_font_pt"),
        "panels": _as_list(_get(d, "panels", default=[])),
    }

    ents = _as_list(_get(plan, "entities", "components", "units", "nodes", "items", default=[]))
    out_ents = []
    seen = set()
    for i, e in enumerate(ents, 1):
        if isinstance(e, str):
            e = {"label": e}
        if not isinstance(e, dict):
            continue
        eid = _str(_get(e, "id", "key", default=f"E{i}")) or f"E{i}"
        if eid in seen:
            eid = f"E{i}"
        seen.add(eid)
        ports = []
        for j, p in enumerate(_as_list(_get(e, "ports", "interfaces", default=[])), 1):
            if isinstance(p, str):
                ports.append({"id": p, "side": "auto"})
            elif isinstance(p, dict):
                ports.append({"id": _str(_get(p, "id", "name", default=f"p{j}")),
                              "side": _str(_get(p, "side", default="auto")).lower()})
        out_ents.append({
            "id": eid,
            "label": _str(_get(e, "label", "name", "title", default=f"E{i}")),
            "label_en": _str(_get(e, "label_en", "name_en", default="")),
            "type": _norm_type(_get(e, "type", "kind", "role", default="generic")),
            "detail": _str(_get(e, "detail", "details", "spec", "parameter",
                                "description", default="")),
            "group": _str(_get(e, "group", "module", "unit", default="")),
            "panel": _str(_get(e, "panel", default="")),
            "ports": ports,
            "source_refs": _refs(e),
            "confidence": _str(_get(e, "confidence", default="")),
        })

    conns = _as_list(_get(plan, "connections", "relations", "links", "edges",
                          "tubes", "flows", "pipes", default=[]))
    out_conns = []
    for i, c in enumerate(conns, 1):
        if not isinstance(c, dict):
            continue
        cid = _str(_get(c, "id", "key", default=f"C{i}")) or f"C{i}"
        frm = _str(_get(c, "from", "source", "start", "src", "a", default=""))
        to = _str(_get(c, "to", "target", "end", "dst", "b", default=""))
        if not frm or not to:
            continue
        out_conns.append({
            "id": cid,
            "from": frm,
            "to": to,
            "from_port": _str(_get(c, "from_port", "source_port", default="")),
            "to_port": _str(_get(c, "to_port", "target_port", default="")),
            "kind": _norm_kind(_get(c, "kind", "type", "role", "class", default="material")),
            "medium": _str(_get(c, "medium", "media", "substance", default="")),
            "label": _str(_get(c, "label", "name", "text", default="")),
            "bidirectional": bool(_get(c, "bidirectional", "two_way", default=False)),
            "source_refs": _refs(c),
            "confidence": _str(_get(c, "confidence", default="")),
        })

    groups = _as_list(_get(plan, "groups", "modules", "units", default=[]))
    out_groups = []
    for i, g in enumerate(groups, 1):
        if not isinstance(g, dict):
            continue
        out_groups.append({
            "id": _str(_get(g, "id", "key", default=f"G{i}")) or f"G{i}",
            "label": _str(_get(g, "label", "name", default="")),
            "kind": _str(_get(g, "kind", "type", default="module")),
            "members": [str(m) for m in _as_list(_get(g, "members", "entities", default=[]))],
            "source_refs": _refs(g),
        })

    steps = _as_list(_get(plan, "steps", "procedure", "protocol", "operations", default=[]))
    out_steps = []
    for i, s in enumerate(steps, 1):
        if isinstance(s, str):
            s = {"label": s}
        if not isinstance(s, dict):
            continue
        order = _get(s, "order", "number", "step", "index", default=i)
        try:
            order = int(order)
        except Exception:
            order = i
        out_steps.append({
            "id": _str(_get(s, "id", "key", default=f"S{i}")) or f"S{i}",
            "order": order,
            "label": _str(_get(s, "label", "action", "text", "title", "description",
                               default=f"步骤 {i}")),
            "actor": _str(_get(s, "actor", "entity", "device", "unit", default="")),
            "next": [str(x) for x in _as_list(_get(s, "next", "next_ids", default=[]))],
            "branch": _str(_get(s, "branch", "lane", "path", default="")),
            "condition": _str(_get(s, "condition", "when", "guard", default="")),
            "loop_to": _str(_get(s, "loop_to", "repeat_to", "goto", default="")),
            "terminal": bool(_get(s, "terminal", "end", "final", default=False)),
            "parallel": bool(_get(s, "parallel", default=False)),
            "panel": _str(_get(s, "panel", default="")),
            "source_refs": _refs(s),
        })
    out_steps.sort(key=lambda x: x["order"])

    phases = _as_list(_get(plan, "phases", "stages", "route", "technical_route", default=[]))
    out_phases = []
    for i, p in enumerate(phases, 1):
        if isinstance(p, str):
            p = {"label": p}
        if not isinstance(p, dict):
            continue
        order = _get(p, "order", "number", "phase", "index", default=i)
        try:
            order = int(order)
        except Exception:
            order = i
        out_phases.append({
            "id": _str(_get(p, "id", "key", default=f"P{i}")) or f"P{i}",
            "order": order,
            "label": _str(_get(p, "label", "name", "title", default=f"阶段 {i}")),
            "goal": _str(_get(p, "goal", "objective", "aim", "description", default="")),
            "methods": [str(x) for x in _as_list(_get(p, "methods", "approaches", "techniques", default=[]))],
            "inputs": [str(x) for x in _as_list(_get(p, "inputs", "input", default=[]))],
            "outputs": [str(x) for x in _as_list(_get(p, "outputs", "output", default=[]))],
            "deliverables": [str(x) for x in _as_list(_get(p, "deliverables", "deliverable", "handover", "交付物", default=[]))],
            "milestones": [str(x) for x in _as_list(_get(p, "milestones", "milestone", "checkpoints", default=[]))],
            "depends_on": [str(x) for x in _as_list(_get(p, "depends_on", "deps", "prerequisites", default=[]))],
            "panel": _str(_get(p, "panel", default="")),
            "source_refs": _refs(p),
        })
    out_phases.sort(key=lambda x: x["order"])

    streams = _as_list(_get(plan, "streams", "materials", "media", default=[]))
    out_streams = []
    for i, s in enumerate(streams, 1):
        if isinstance(s, str):
            s = {"label": s}
        if not isinstance(s, dict):
            continue
        out_streams.append({
            "id": _str(_get(s, "id", default=f"M{i}")) or f"M{i}",
            "label": _str(_get(s, "label", "name", default=f"流 {i}")),
            "kind": _norm_kind(_get(s, "kind", "type", default="material")),
            "medium": _str(_get(s, "medium", default="")),
            "color": _str(_get(s, "color", default="")),
            "source_refs": _refs(s),
        })

    anns = _as_list(_get(plan, "annotations", "notes", default=[]))
    out_anns = []
    for i, a in enumerate(anns, 1):
        if isinstance(a, str):
            a = {"text": a}
        if not isinstance(a, dict):
            continue
        out_anns.append({"id": _str(_get(a, "id", default=f"A{i}")),
                         "text": _str(_get(a, "text", "label", default="")),
                         "target": _str(_get(a, "target", "entity", "connection", default="")),
                         "source_refs": _refs(a)})

    plan["entities"] = out_ents
    plan["connections"] = out_conns
    plan["groups"] = out_groups
    plan["steps"] = out_steps
    plan["phases"] = out_phases
    plan["streams"] = out_streams
    plan["annotations"] = out_anns
    plan["legend"] = plan.get("legend") if isinstance(plan.get("legend"), dict) else {"mode": "auto"}
    plan["omissions"] = [x for x in _as_list(_get(plan, "omissions", "missing", default=[]))]
    plan["uncertainties"] = [str(x) for x in _as_list(_get(plan, "uncertainties", "uncertainty", default=[]))]
    plan["curation"] = plan.get("curation") if isinstance(plan.get("curation"), dict) else {"state": "draft"}
    plan["chart"] = plan.get("chart") if isinstance(plan.get("chart"), dict) else {}
    plan["data"] = plan.get("data") if isinstance(plan.get("data"), dict) else {}
    plan["case"] = {"case_id": _get(case, "case_id", default=plan["case_id"]),
                    "title": _str(case.get("title", "")),
                    "task": _str(_get(case, "task", "instruction", default="")),
                    "output_contract": case.get("output_contract")}

    # Infer diagram kind when unspecified.
    if plan["diagram"]["kind"] in ("diagram", ""):
        if out_phases:
            plan["diagram"]["kind"] = "route"
        elif out_steps and (len(out_steps) >= 3 or not out_ents):
            plan["diagram"]["kind"] = "process"
        elif plan["chart"].get("type") or _get(case, "chart", default=None):
            plan["diagram"]["kind"] = "chart"
        elif out_ents:
            plan["diagram"]["kind"] = "apparatus"
        else:
            plan["diagram"]["kind"] = "apparatus"
    return plan


def check_plan(plan: dict, spans: list[dict] | None = None,
               source_text: str | None = None) -> dict:
    """Return {errors, warnings, checks, stats}. Errors are structural or
    provenance failures; warnings are degradations that force `partial`."""
    spans = spans or []
    span_by_id = {s.get("span"): s for s in spans if isinstance(s, dict)}
    all_text = source_text or ""
    errors, warnings, checks = [], [], []

    def err(code, msg, where=""):
        errors.append({"code": code, "severity": "error", "message": msg, "where": where})

    def warn(code, msg, where=""):
        warnings.append({"code": code, "severity": "warning", "message": msg, "where": where})

    def chk(code, ok, detail=""):
        checks.append({"code": code, "status": "pass" if ok else "warn", "detail": detail})

    ent_ids = [e["id"] for e in plan["entities"]]
    seen = set()
    for eid in ent_ids:
        if not ID_RE.match(eid):
            err("ID-INVALID", f"entity id {eid!r} is not a valid identifier", eid)
        if eid in seen:
            err("ID-DUP", f"duplicate entity id {eid}", eid)
        seen.add(eid)
    for kind in ("steps", "phases", "connections", "groups", "streams"):
        ids = [x["id"] for x in plan[kind]]
        if len(ids) != len(set(ids)):
            err("ID-DUP", f"duplicate ids in {kind}: {sorted(ids)}", kind)

    # Referential integrity
    ent_set = set(ent_ids)
    step_ids = {s["id"] for s in plan["steps"]}
    phase_ids = {p["id"] for p in plan["phases"]}
    for c in plan["connections"]:
        if c["from"] not in ent_set:
            err("REF-UNKNOWN", f"connection {c['id']} from={c['from']!r} is not an entity", c["id"])
        if c["to"] not in ent_set:
            err("REF-UNKNOWN", f"connection {c['id']} to={c['to']!r} is not an entity", c["id"])
        if c["from"] == c["to"]:
            warn("SELF-LOOP", f"connection {c['id']} is a self loop", c["id"])
        if c.get("from_port"):
            ports = {p["id"] for e in plan["entities"] if e["id"] == c["from"] for p in e["ports"]}
            if ports and c["from_port"] not in ports:
                err("PORT-UNKNOWN", f"connection {c['id']} from_port {c['from_port']!r} not on {c['from']}", c["id"])
        if c.get("to_port"):
            ports = {p["id"] for e in plan["entities"] if e["id"] == c["to"] for p in e["ports"]}
            if ports and c["to_port"] not in ports:
                err("PORT-UNKNOWN", f"connection {c['id']} to_port {c['to_port']!r} not on {c['to']}", c["id"])
    for g in plan["groups"]:
        for m in g["members"]:
            if m not in ent_set:
                err("GROUP-REF", f"group {g['id']} member {m!r} is not an entity", g["id"])
    for s in plan["steps"]:
        if s["actor"] and s["actor"] not in ent_set and s["actor"] not in step_ids:
            warn("STEP-ACTOR", f"step {s['id']} actor {s['actor']!r} is not an entity", s["id"])
        for nxt in s["next"]:
            if nxt not in step_ids:
                err("STEP-NEXT", f"step {s['id']} next={nxt!r} is not a step", s["id"])
        if s["loop_to"] and s["loop_to"] not in step_ids:
            err("STEP-LOOP", f"step {s['id']} loop_to={s['loop_to']!r} is not a step", s["id"])
    for p in plan["phases"]:
        for d in p["depends_on"]:
            if d not in phase_ids:
                err("PHASE-DEP", f"phase {p['id']} depends_on={d!r} is not a phase", p["id"])

    # Step order + reachability
    if plan["steps"]:
        orders = [s["order"] for s in plan["steps"]]
        if len(orders) != len(set(orders)):
            warn("STEP-ORDER-DUP", f"duplicate step orders: {orders}")
        if orders and min(orders) != 1:
            warn("STEP-ORDER-START", f"first step order is {min(orders)}, expected 1")
        gaps = [n for n in range(min(orders), max(orders) + 1) if n not in orders] if orders else []
        if gaps:
            warn("STEP-ORDER-GAP", f"missing step numbers: {gaps}")
        chk("STEP-NUMBERING", not gaps, f"steps {min(orders) if orders else 0}..{max(orders) if orders else 0}, gaps={gaps}")

    # Phase dependency acyclicity
    if plan["phases"]:
        graph = {p["id"]: [d for d in p["depends_on"] if d in phase_ids] for p in plan["phases"]}
        state, cycle = {}, []
        def dfs(u, stack):
            state[u] = 1
            for v in graph.get(u, []):
                if state.get(v) == 1:
                    cycle.extend(stack[stack.index(v):] + [v]) if v in stack else cycle.append(u)
                    return True
                if state.get(v, 0) == 0 and dfs(v, stack + [v]):
                    return True
            state[u] = 2
            return False
        for u in graph:
            if state.get(u, 0) == 0 and dfs(u, [u]):
                break
        if cycle:
            err("PHASE-CYCLE", f"phase dependency cycle: {cycle}")
        with_d = [p["id"] for p in plan["phases"] if p.get("deliverables")]
        if with_d:
            missing = [p["id"] for p in plan["phases"] if not p.get("deliverables")]
            chk("PHASE-DELIVERABLES", not missing,
                f"{len(with_d)}/{len(plan['phases'])} phases carry deliverables" +
                (f"; missing: {missing}" if missing else ""))

    # Provenance: every drawn item needs a source reference
    def check_refs(item, where):
        refs = item.get("source_refs") or []
        if not refs:
            warn("SRC-MISSING", f"{where} has no source reference", item.get("id", ""))
            return
        for r in refs:
            if not r.get("span") and not r.get("quote"):
                warn("SRC-EMPTY", f"{where} has an empty source reference", item.get("id", ""))
                continue
            if r.get("span"):
                if spans and r["span"] not in span_by_id:
                    # case-provided references sometimes use their own labels;
                    # if a quote is present it is still independently verified
                    if r.get("quote") and all_text:
                        if contains_quote(all_text, r["quote"]):
                            warn("SRC-SPAN-ALIAS",
                                 f"{where} cites {r['span']!r} (not a digest span) but its quote verifies in the source",
                                 item.get("id", ""))
                            continue
                        err("SRC-QUOTE-NOT-FOUND",
                            f"{where} cites {r['span']!r} and its quote was not found in the source: "
                            f"{r['quote'][:60]!r}", item.get("id", ""))
                    else:
                        err("SRC-SPAN-UNKNOWN", f"{where} cites unknown span {r['span']!r}", item.get("id", ""))
                    continue
                span = span_by_id.get(r["span"], {})
                stext = span.get("text", "")
                if r.get("quote"):
                    if not contains_quote(stext, r["quote"]):
                        # allow quote drawn from a different span of same doc
                        alt = any(contains_quote(s.get("text", ""), r["quote"]) for s in spans)
                        if not alt:
                            err("SRC-QUOTE-NOT-FOUND",
                                f"{where} quote not found in {r['span']}: {r['quote'][:60]!r}",
                                item.get("id", ""))
                elif where.startswith(("entity", "connection", "step", "phase")):
                    warn("SRC-NO-QUOTE", f"{where} cites {r['span']} without a quote", item.get("id", ""))
            elif r.get("quote") and all_text:
                if not contains_quote(all_text, r["quote"]):
                    err("SRC-QUOTE-NOT-FOUND", f"{where} quote not in any source text: {r['quote'][:60]!r}",
                        item.get("id", ""))
            if r.get("quote") and len(norm_text(r["quote"])) < 2:
                warn("SRC-QUOTE-SHORT", f"{where} quote is too short to verify", item.get("id", ""))

    for e in plan["entities"]:
        check_refs(e, f"entity {e['id']} ({e['label']})")
    for c in plan["connections"]:
        check_refs(c, f"connection {c['id']} {c['from']}->{c['to']}")
    for s in plan["steps"]:
        check_refs(s, f"step {s['id']}")
    for p in plan["phases"]:
        check_refs(p, f"phase {p['id']}")
    for a in plan["annotations"]:
        check_refs(a, f"annotation {a['id']}")

    # Labels must occur somewhere in the source (not necessarily the quote):
    # translation is allowed, so absence is a warning with evidence, not an error.
    if all_text:
        missing = []
        for e in plan["entities"]:
            if not label_in_text(e["label"], all_text) and not e.get("label_en"):
                missing.append(e["id"])
        if missing:
            warn("SRC-LABEL", f"entity labels not found verbatim in source text: {missing} "
                              f"(verify translation / wording manually)")
        chk("SRC-LABEL-COVERAGE", not missing,
            f"{len(plan['entities']) - len(missing)}/{len(plan['entities'])} labels occur in source")

    # Legend consistency with used connection kinds/streams
    used = {}
    from common import CONN_KIND_STYLE
    for c in plan["connections"]:
        key = c["kind"]
        col, dash, arrow = CONN_KIND_STYLE.get(key, CONN_KIND_STYLE["material"])
        colour = c.get("color") or stream_colour(plan, c) or col
        used.setdefault(key, {"label": kind_label(key), "color": colour,
                              "dash": dash, "arrow": arrow})
    items = (plan.get("legend") or {}).get("items") or []
    if plan.get("legend", {}).get("mode", "auto") == "auto" and used and not items:
        warn("LEGEND-AUTOGEN", f"legend will be generated for {len(used)} connection kinds")
    if isinstance(items, list):
        for it in items:
            if isinstance(it, dict) and it.get("color") and it.get("key") in used:
                if it["color"].lower() != str(used[it["key"]]["color"]).lower():
                    err("LEGEND-COLOUR", f"legend colour {it['color']} != drawn colour "
                                         f"{used[it['key']]['color']} for {it['key']}")
    chk("LEGEND-CONSISTENT", True, f"{len(used)} kinds used")

    stats = {"entities": len(plan["entities"]), "connections": len(plan["connections"]),
             "steps": len(plan["steps"]), "phases": len(plan["phases"]),
             "groups": len(plan["groups"]), "streams": len(plan["streams"]),
             "annotations": len(plan["annotations"])}
    anchored = sum(1 for it in (plan["entities"] + plan["connections"] + plan["steps"] + plan["phases"])
                   if it.get("source_refs") and any(r.get("span") or r.get("quote")
                                                    for r in it["source_refs"]))
    total = (len(plan["entities"]) + len(plan["connections"]) +
             len(plan["steps"]) + len(plan["phases"]))
    stats["anchored"] = anchored
    stats["total_items"] = total
    stats["anchor_rate"] = round(anchored / total, 3) if total else 1.0
    chk("SRC-ANCHORED", anchored == total, f"{anchored}/{total} drawn items carry a source reference")

    # Empty plan (a chart is legitimately entity-free)
    if stats["entities"] + stats["steps"] + stats["phases"] == 0 and \
            not (plan["diagram"]["kind"] == "chart" and plan.get("chart", {}).get("type")):
        err("EMPTY", "plan contains no entities, steps or phases")
    if plan["diagram"]["kind"] in ("process",) and not plan["steps"]:
        warn("KIND-EMPTY", "process diagram has no steps")
    if plan["diagram"]["kind"] in ("route",) and not plan["phases"]:
        warn("KIND-EMPTY", "route diagram has no phases")
    if plan["diagram"]["kind"] == "chart":
        chart = plan.get("chart") or {}
        rows = plan.get("data", {}).get("rows") or []
        if not chart.get("type"):
            err("CHART-CONFIG", "chart.type is missing")
        if not rows:
            warn("CHART-DATA", "chart has no inline data rows (prepare copies table data into data.rows)")
        series = chart.get("series") or []
        if not series:
            warn("CHART-SERIES", "chart has no series")

    return {"errors": errors, "warnings": warnings, "checks": checks, "stats": stats,
            "status": "pass" if not errors else "fail",
            "critical_failures": len(errors), "warning_count": len(warnings)}


def kind_label(kind):
    from common import CONN_KIND_LABEL
    return CONN_KIND_LABEL.get(kind, kind)


def stream_colour(plan, conn):
    if conn.get("medium"):
        from common import MEDIUM_COLOUR
        if conn["medium"].lower() in MEDIUM_COLOUR:
            return MEDIUM_COLOUR[conn["medium"].lower()]
    for s in plan.get("streams", []):
        if s.get("color") and (s["kind"] == conn["kind"] or s.get("medium") == conn.get("medium")):
            return s["color"]
    return ""


def load_spans(work_dir) -> list[dict]:
    p = Path(work_dir) / "spans.jsonl"
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(__import__("json").loads(line))
                except Exception:
                    pass
    return out


def source_text(spans: list[dict]) -> str:
    return "\n".join(s.get("text", "") for s in spans)


def plan_summary(plan: dict) -> dict:
    return {
        "case_id": plan.get("case_id"),
        "kind": plan["diagram"]["kind"],
        "title": plan["diagram"]["title"],
        "entities": [{"id": e["id"], "label": e["label"], "type": e["type"]} for e in plan["entities"]],
        "connections": [{"id": c["id"], "from": c["from"], "to": c["to"], "kind": c["kind"]}
                        for c in plan["connections"]],
        "steps": [{"id": s["id"], "order": s["order"], "label": s["label"]} for s in plan["steps"]],
        "phases": [{"id": p["id"], "order": p["order"], "label": p["label"]} for p in plan["phases"]],
    }
