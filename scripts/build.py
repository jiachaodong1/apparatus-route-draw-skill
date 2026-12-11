#!/usr/bin/env python3
"""Build pipeline: plan -> layout -> editable SVG -> PDF/PNG -> verification ->
result.json (+ content map, source map, evidence ledger, change log).

The plan is the single editable source of truth. Re-running build after editing
plan.json regenerates every artifact deterministically.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from common import (SKILL_VERSION, SIR_VERSION, ensure_dir, now_iso, read_json,
                    sha256_file, write_json, write_text)
from export import export_all, verify_exports
from ingest import build_draft
from ir import check_plan, load_spans, normalize_plan, source_text
from layout import compute_layout
from render import render_svg


def _case(input_dir: Path) -> dict:
    c = read_json(input_dir / "case.json", {}) or {}
    if not isinstance(c, dict):
        c = {}
    return c


def _task(input_dir: Path) -> str:
    for n in ("task.md", "TASK.md", "task.txt"):
        p = input_dir / n
        if p.exists():
            try:
                return p.read_text(encoding="utf-8")
            except Exception:
                return ""
    return ""


def _contracts(case: dict):
    oc = case.get("output_contract")
    fields = {}
    if isinstance(oc, dict):
        # nested contract containers
        for nest_key in ("fields", "outputs", "required"):
            nest = oc.get(nest_key)
            if isinstance(nest, dict):
                for k, v in nest.items():
                    fields[k] = dict(v) if isinstance(v, dict) else ({"filename": str(v)} if isinstance(v, str) else {"required": True})
            elif isinstance(nest, list):
                for k in nest:
                    fields[str(k)] = {"required": True}
        for k, v in oc.items():
            if k in ("fields", "outputs", "properties", "required",
                     "type", "title", "description", "$schema", "$defs"):
                continue
            if isinstance(v, dict):
                fields[k] = dict(v)
            elif isinstance(v, str):
                fields[k] = {"filename": v}
            else:
                fields[k] = {"required": True}
    elif isinstance(oc, list):
        for i, k in enumerate(oc):
            if isinstance(k, dict):
                name = str(k.get("name") or k.get("field") or k.get("key") or f"field_{i+1}")
                spec = {kk: vv for kk, vv in k.items() if kk not in ("name", "field", "key")}
                spec.setdefault("required", True)
                fields[name] = spec
            else:
                fields[str(k)] = {"required": True}
    # also accept explicit output_files / files
    for key in ("output_files", "files", "required_outputs", "required_fields"):
        for src in (case, oc if isinstance(oc, dict) else {}):
            v = src.get(key)
            if isinstance(v, dict):
                for k, vv in v.items():
                    fields.setdefault(k, dict(vv) if isinstance(vv, dict) else {"filename": str(vv)})
            elif isinstance(v, list):
                for k in v:
                    fields.setdefault(str(k), {"required": True})
    # JSON-schema-style contract: {"properties": {...}, "required": [...]}
    if isinstance(oc, dict):
        props = oc.get("properties")
        if isinstance(props, dict):
            req = oc.get("required") if isinstance(oc.get("required"), list) else []
            for k, vv in props.items():
                spec = dict(vv) if isinstance(vv, dict) else {"required": True}
                if str(k) in req:
                    spec.setdefault("required", True)
                fields.setdefault(str(k), spec)
    return fields


def _field_target(name: str, spec: dict, out_dir: Path):
    """Map a contract field to a produced artifact path."""
    n = name.lower()
    fname = str(spec.get("filename") or spec.get("name") or spec.get("path") or "")
    if n in ("case_id", "caseid", "id"):
        return "case_id", None
    if n in ("status", "result_status"):
        return "status", None
    if any(k in n for k in ("editable", "source", "sir", "plan", "spec", "svg", "diagram")):
        if fname.lower().endswith(".json") or str(spec.get("format", "")).lower() == "json":
            return "figure_spec.json", (out_dir / fname if fname else None)
        return "figure.svg", (out_dir / fname if fname else None)
    if any(k in n for k in ("pdf", "export_artifact", "export", "print")):
        return "figure.pdf", (out_dir / fname if fname else None)
    if "png" in n or "raster" in n:
        return "figure.png", (out_dir / fname if fname else None)
    if "tiff" in n or "tif" in n:
        return "figure.tiff", (out_dir / fname if fname else None)
    if any(k in n for k in ("content_map", "source_map", "mapping", "trace", "evidence")):
        return "content_map.json", (out_dir / fname if fname else None)
    if any(k in n for k in ("compliance", "verification", "check", "audit")):
        return "verification_report.json", (out_dir / fname if fname else None)
    if any(k in n for k in ("exception", "uncertain", "limitation", "missing")):
        return "exceptions", None
    if "result" in n:
        return "result.json", (out_dir / fname if fname else None)
    if any(k in n for k in ("chart", "data", "table")):
        return "figure_spec.json", (out_dir / fname if fname else None)
    return None, None


def build(work_dir, out_dir, input_dir, plan_path=None, mode="generate",
          do_export=True, contract_override=None):
    work_dir = Path(work_dir); out_dir = Path(out_dir); input_dir = Path(input_dir)
    ensure_dir(work_dir); ensure_dir(out_dir)
    case = _case(input_dir)
    spans = load_spans(work_dir)
    src_text = source_text(spans)
    # plan selection
    if plan_path is None:
        plan_path = work_dir / "plan.json"
    plan_path = Path(plan_path)
    raw = read_json(plan_path, None)
    if raw is None:
        if mode == "edit":
            return _write_failure(out_dir, case, "no edit plan/ops supplied")
        # attempt a draft
        if spans:
            build_draft(input_dir, work_dir, spans, read_json(work_dir / "tables.json", {}).get("tables", []))
            raw = read_json(work_dir / "plan.json", None)
        if raw is None:
            return _write_failure(out_dir, case, "plan.json missing and no source spans to draft from")
    plan = normalize_plan(raw, case)
    plan["case"]["task"] = _task(input_dir) or plan["case"].get("task", "")
    v = check_plan(plan, spans, src_text)

    canvas_override = contract_override or {}
    d = plan["diagram"]
    # contract canvas / dpi
    for k_src, k_dst in (("canvas_mm", "canvas_mm"), ("canvas", "canvas_mm"),
                         ("size_mm", "canvas_mm"), ("dpi", "dpi")):
        if k_src in canvas_override and k_dst not in d:
            d[k_dst] = canvas_override[k_src]
    if canvas_override.get("dpi") and not d.get("dpi"):
        d["dpi"] = canvas_override["dpi"]

    geo = compute_layout(plan)
    svg_path = out_dir / "figure.svg"
    svg, canvas = render_svg(plan, geo, svg_path)
    write_json(work_dir / "figure_spec.resolved.json", {
        "plan": plan, "geometry": _serializable_geo(geo),
        "canvas": canvas, "generated_at": now_iso(),
        "note": "geometry is deterministic; edit plan.json, not this file"})
    # exports
    contracts = _contracts(case)
    want_pdf = True   # previews are always attempted; failures are reported
    want_png = True
    want_tiff = any(k.lower() in ("tif", "tiff", "figure_tiff", "export_tiff")
                    or str(v.get("format", "")).lower() in ("tif", "tiff")
                    for k, v in contracts.items())
    exp = export_all(svg_path, out_dir, plan, canvas,
                     want_pdf=want_pdf, want_png=want_png, want_tiff=want_tiff,
                     dpi=d.get("dpi"))
    ver = verify_exports(svg_path, exp.get("pdf"), exp.get("png"),
                         plan, canvas, exp["dpi"])
    # save intermediate schemas
    write_json(out_dir / "figure_spec.json", {
        "sir_version": SIR_VERSION, "plan": plan,
        "canvas": canvas, "layout": _serializable_geo(geo),
        "note": "Editable geometry source. Change plan.json and re-run build to regenerate."})
    # ledgers
    content_map, source_map, evidence = _ledgers(plan, spans)
    write_json(out_dir / "content_map.json", content_map)
    write_json(out_dir / "source_map.json", source_map)
    with open(out_dir / "evidence.jsonl", "w", encoding="utf-8") as fh:
        for e in evidence:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    # contract resolution
    contract_values, unresolved, copies = _resolve_contract(
        contracts, out_dir, plan, canvas, ver, exp, case)
    # status
    plan_errors = v["errors"]
    missing_anchor = v["stats"]["anchored"] < v["stats"]["total_items"]
    status = "success"
    reasons = []
    if not svg_path.exists():
        status = "failed"; reasons.append("no SVG produced")
    if plan_errors:
        status = "partial" if status != "failed" else status
        reasons.append(f"{len(plan_errors)} plan errors")
    if ver.get("critical_failures"):
        status = "partial" if status != "failed" else status
        reasons.append(f"{ver['critical_failures']} export/SVG check failures")
    if missing_anchor:
        status = "partial" if status != "failed" else status
        reasons.append(f"{v['stats']['total_items'] - v['stats']['anchored']} drawn items lack source references")
    if unresolved:
        status = "partial" if status != "failed" else status
        reasons.append(f"{len(unresolved)} contract field(s) unresolved")
    if plan["curation"].get("state") == "draft":
        status = "partial" if status != "failed" else status
        reasons.append("plan is still the auto draft (curation.state=draft); review against source spans")
    # exceptions / uncertainty
    exceptions = []
    exceptions += [{"kind": "plan_error", **e} for e in plan_errors]
    exceptions += [{"kind": "plan_warning", **w} for w in v["warnings"]]
    exceptions += [{"kind": "export_check", "code": c["code"], "detail": c["detail"]}
                   for c in ver["checks"] if c["status"] != "pass"]
    if not exp.get("pdf"):
        exceptions.append({"kind": "missing_export", "artifact": "pdf",
                           "reason": "no PDF backend succeeded; see export_report.json"})
    if not exp.get("png"):
        exceptions.append({"kind": "missing_export", "artifact": "png",
                           "reason": "no PNG backend succeeded; see export_report.json"})
    uncertainty = list(plan.get("uncertainties", []))
    uncertainty += [f"Auto-draft item(s) requiring review: {w['message']}"
                    for w in v["warnings"] if w["code"].startswith("SRC-")][:20]
    if plan["curation"].get("state") != "curated":
        uncertainty.append("Curator state is 'draft': the agent has not confirmed every item against the source.")
    # artifacts
    artifacts = {}
    for key, fname in (("editable_source", "figure.svg"),
                       ("pdf", "figure.pdf"), ("png", "figure.png"),
                       ("tiff", "figure.tiff"), ("figure_spec", "figure_spec.json"),
                       ("content_map", "content_map.json"),
                       ("source_map", "source_map.json"),
                       ("evidence", "evidence.jsonl"),
                       ("verification", "verification_report.json"),
                       ("export_report", "export_report.json"),
                       ("result", "result.json"), ("result_md", "result.md"),
                       ("change_log", "change_log.json")):
        p = out_dir / fname
        if p.exists():
            artifacts[key] = {"path": fname, "bytes": p.stat().st_size,
                              "sha256": sha256_file(p)}
    # verification report
    write_json(out_dir / "verification_report.json", {
        "case_id": plan["case_id"], "generated_at": now_iso(),
        "status": "pass" if not plan_errors and not ver.get("critical_failures") else "fail",
        "plan": {"errors": v["errors"], "warnings": v["warnings"],
                 "checks": v["checks"], "stats": v["stats"]},
        "rendering": {"canvas": canvas, "layout_checks": geo.get("layout_checks", []),
                      "route_fallbacks": geo.get("route_fallbacks", 0)},
        "exports": ver,
        "summary": {"plan_errors": len(plan_errors), "plan_warnings": len(v["warnings"]),
                    "export_fail": ver.get("fail", 0), "export_warn": ver.get("warn", 0)}})
    write_json(out_dir / "export_report.json", {
        "case_id": plan["case_id"], "generated_at": now_iso(),
        "canvas": canvas, "dpi": exp["dpi"], "attempts": exp["attempts"],
        "pdf": exp.get("pdf").name if exp.get("pdf") else None,
        "png": exp.get("png").name if exp.get("png") else None,
        "verification": ver, "font": canvas})
    # result
    result = _result(plan, case, status, reasons, artifacts, v, ver, exp,
                     canvas, contract_values, unresolved, copies)
    write_json(out_dir / "result.json", result)
    write_text(out_dir / "result.md", _result_md(result))
    change_log = _change_log(plan, out_dir, artifacts, plan_path, work_dir)
    write_json(out_dir / "change_log.json", change_log)
    # copy contract-named artifacts
    for src, dst in copies:
        try:
            if src and Path(src).exists() and dst and Path(dst) != Path(src):
                shutil.copyfile(src, dst)
        except Exception:
            pass
    return {"status": status, "reasons": reasons, "result": result,
            "svg": str(svg_path), "canvas": canvas, "verification": ver,
            "plan_validation": v}


def _serializable_geo(geo):
    def conv(o):
        if isinstance(o, dict):
            return {k: conv(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [conv(v) for v in o]
        if hasattr(o, "__dict__"):
            return {k: conv(v) for k, v in o.__dict__.items() if not k.startswith("_")}
        return o
    out = {k: conv(v) for k, v in geo.items() if k not in ("nodes", "edges", "groups")}
    out["nodes"] = [{"id": n.id, "label": n.label, "type": n.type, "x": n.x, "y": n.y,
                     "w": n.w, "h": n.h, "lines": n.lines, "detail": n.detail_lines,
                     "shape": n.shape, "panel": n.panel}
                    for n in geo.get("nodes", [])]
    out["edges"] = [{"id": e.id, "from": e.frm, "to": e.to, "kind": e.kind,
                     "colour": e.colour, "points": e.points, "label": e.label}
                    for e in geo.get("edges", [])]
    out["groups"] = [{"id": g.id, "label": g.label, "x": g.x, "y": g.y,
                      "w": g.w, "h": g.h} for g in geo.get("groups", [])]
    return out


def _ledgers(plan, spans):
    elements = []
    by_source = {}
    for e in plan["entities"]:
        elements.append({"id": e["id"], "kind": "entity", "label": e["label"],
                         "entity_type": e["type"], "svg_id": f"entity-{e['id']}",
                         "source_refs": e["source_refs"], "confidence": e.get("confidence", "")})
    for c in plan["connections"]:
        elements.append({"id": c["id"], "kind": "connection",
                         "label": c.get("label") or f"{c['from']}->{c['to']}",
                         "from": c["from"], "to": c["to"], "connection_kind": c["kind"],
                         "medium": c.get("medium", ""), "svg_id": f"conn-{c['id']}",
                         "source_refs": c["source_refs"], "confidence": c.get("confidence", "")})
    for s in plan["steps"]:
        elements.append({"id": s["id"], "kind": "step", "order": s["order"],
                         "label": s["label"], "actor": s["actor"],
                         "svg_id": f"entity-{s['id']}", "source_refs": s["source_refs"]})
    for p in plan["phases"]:
        elements.append({"id": p["id"], "kind": "phase", "order": p["order"],
                         "label": p["label"], "deliverables": p.get("deliverables", []),
                         "svg_id": f"phase-{p['id']}",
                         "source_refs": p["source_refs"]})
    for el in elements:
        for r in el.get("source_refs", []):
            key = f"{r.get('doc', '')}#{r.get('span', '')}"
            by_source.setdefault(key, []).append(el["id"])
    span_index = {s["span"]: s for s in spans}
    sources = []
    for key, ids in by_source.items():
        doc, _, sid = key.partition("#")
        sp = span_index.get(sid, {})
        sources.append({"doc": doc or sp.get("doc", ""), "span": sid,
                        "page": sp.get("page"), "kind": sp.get("kind"),
                        "text": (sp.get("text") or "")[:500], "elements": ids})
    content_map = {"case_id": plan["case_id"], "generated_at": now_iso(),
                   "counts": {"elements": len(elements),
                              "by_kind": {k: sum(1 for e in elements if e["kind"] == k)
                                          for k in ("entity", "connection", "step", "phase")}},
                   "elements": elements, "sources": sources,
                   "reverse_index": by_source,
                   "coverage": {"anchored": sum(1 for e in elements if e["source_refs"]),
                                "total": len(elements)}}
    source_map = {"case_id": plan["case_id"], "generated_at": now_iso(),
                  "sources": sources, "reverse_index": by_source,
                  "unused_spans": [s["span"] for s in spans
                                   if s["span"] not in {r.get("span") for e in elements
                                                        for r in e.get("source_refs", [])}][:200]}
    evidence = [{"element_id": e["id"], "kind": e["kind"], "label": e["label"],
                 "source_refs": e["source_refs"]} for e in elements]
    return content_map, source_map, evidence


def _resolve_contract(contracts, out_dir, plan, canvas, ver, exp, case):
    values = {}
    unresolved = []
    copies = []
    for name, spec in contracts.items():
        target, dst = _field_target(name, spec, out_dir)
        entry = {"required": bool(spec.get("required", True)),
                 "format": spec.get("format", ""), "filename": spec.get("filename", "")}
        if target == "case_id":
            entry.update(status="provided", value=plan["case_id"])
        elif target == "status":
            entry.update(status="provided", value=None)  # filled at result time
        elif target == "exceptions":
            entry.update(status="provided", value="see result.exceptions")
        elif target is None:
            entry.update(status="unresolved", reason="unknown contract field")
            if entry["required"]:
                unresolved.append(name)
        else:
            p = out_dir / target
            if p.exists():
                entry.update(status="provided", path=str(dst.relative_to(out_dir)) if dst else target,
                             sha256=sha256_file(p), bytes=p.stat().st_size)
                if dst is not None:
                    copies.append((p, dst))
            else:
                entry.update(status="unresolved", reason=f"{target} was not produced")
                if entry["required"]:
                    unresolved.append(name)
        values[name] = entry
    return values, unresolved, copies


def _result(plan, case, status, reasons, artifacts, v, ver, exp, canvas,
            contract_values, unresolved, copies):
    exceptions = [{"kind": "plan_error", **e} for e in v["errors"]]
    exceptions += [{"kind": "plan_warning", **w} for w in v["warnings"]]
    exceptions += [{"kind": "export_check", "code": c["code"], "detail": c["detail"]}
                   for c in ver["checks"] if c["status"] != "pass"]
    if not exp.get("pdf"):
        exceptions.append({"kind": "missing_export", "artifact": "pdf"})
    if not exp.get("png"):
        exceptions.append({"kind": "missing_export", "artifact": "png"})
    result = {
        "case_id": plan["case_id"],
        "status": status,
        "status_reasons": reasons,
        "summary": (f'{plan["diagram"].get("title") or plan["case"].get("title") or plan["case_id"]}: '
                    f'{len(plan["entities"])} entities, {len(plan["connections"])} connections, '
                    f'{len(plan["steps"])} steps, {len(plan["phases"])} phases; '
                    f'SVG + PDF/PNG exports, source-anchored.'),
        "editable_source": "figure.svg",
        "export_artifact": "figure.pdf" if exp.get("pdf") else "figure.svg",
        "content_map": "content_map.json",
        "artifacts": artifacts,
        "sources": sorted({(r.get("doc"), r.get("page"), r.get("span"))
                           for e in plan["entities"] + plan["connections"] +
                           plan["steps"] + plan["phases"]
                           for r in e.get("source_refs", []) if r.get("doc") or r.get("span")},
                          key=lambda x: (str(x[0]), str(x[1]), str(x[2]))),
        "evidence_summary": {"drawn_items": v["stats"]["total_items"],
                             "anchored": v["stats"]["anchored"],
                             "anchor_rate": v["stats"]["anchor_rate"]},
        "verification": {"status": "pass" if not v["errors"] and not ver.get("critical_failures") else "fail",
                         "plan_errors": len(v["errors"]), "plan_warnings": len(v["warnings"]),
                         "export_fail": ver.get("fail", 0), "export_warn": ver.get("warn", 0),
                         "checks": ver["checks"]},
        "export": {"canvas_mm": canvas["canvas_mm"], "dpi": canvas["dpi"],
                   "png_px": [canvas["width_px"], canvas["height_px"]],
                   "pdf": bool(exp.get("pdf")), "png": bool(exp.get("png")),
                   "font_cjk": canvas.get("font_cjk"), "font_cjk_ok": canvas.get("font_cjk_ok")},
        "uncertainty": list(plan.get("uncertainties", [])) + [
            "Auto-draft warnings are listed in exceptions; every item needs a human/agent check against the cited span."]
        if plan["curation"].get("state") != "curated" else list(plan.get("uncertainties", [])),
        "omissions": plan.get("omissions", []),
        "exceptions": exceptions,
        "output_contract": case.get("output_contract"),
        "output_contract_values": contract_values,
        "contract_unresolved": unresolved,
        "provenance": {"tool": "apparatus-route-draw", "skill_version": SKILL_VERSION,
                       "sir_version": SIR_VERSION, "generated_at": now_iso(),
                       "plan_curation": plan["curation"],
                       "render": {"scale": canvas.get("scale"), "overflow": canvas.get("overflow"),
                                  "natural": canvas.get("natural")}},
        "run": {"case_id": plan["case_id"], "input_mode": plan.get("mode"),
                "diagram_kind": plan["diagram"]["kind"],
                "model": "runtime", "harness": "runtime"},
    }
    # top-level contract values (the platform's original fields)
    for k, entry in contract_values.items():
        if k in result:
            continue
        if entry.get("status") == "provided":
            if entry.get("path"):
                result[k] = entry["path"]
            elif entry.get("value") not in (None, "see result.exceptions"):
                result[k] = entry["value"]
            elif k.lower() in ("exceptions", "exception", "uncertainty", "limitations"):
                result[k] = result["exceptions"]
            else:
                result[k] = {"status": "provided", "see": "output_contract_values"}
        else:
            result[k] = {"status": "unresolved", "reason": entry.get("reason", "")}
    if "status" in contract_values:
        result["status"] = status
    return result


def _result_md(result):
    lines = [f"# Result — {result['case_id']}", "",
             f"- **Status**: `{result['status']}`",
             f"- **Summary**: {result['summary']}",
             f"- **Editable source**: `{result['editable_source']}`",
             f"- **Export**: `{result['export_artifact']}`",
             f"- **Content map**: `{result['content_map']}`",
             "", "## Verification", ""]
    for c in result.get("verification", {}).get("checks", []):
        mark = "✓" if c["status"] == "pass" else ("!" if c["status"] == "warn" else "✗")
        lines.append(f"- {mark} `{c['code']}` — {c['detail']}")
    if result.get("status_reasons"):
        lines += ["", "## Status reasons", ""] + [f"- {r}" for r in result["status_reasons"]]
    if result.get("uncertainty"):
        lines += ["", "## Uncertainty", ""] + [f"- {u}" for u in result["uncertainty"]]
    if result.get("exceptions"):
        lines += ["", "## Exceptions (first 30)", ""] + \
                 [f"- `{e.get('code', e.get('kind', ''))}` {e.get('message', e.get('detail', ''))}"
                  for e in result["exceptions"][:30]]
    lines += ["", "## Artifacts", ""]
    for k, a in result.get("artifacts", {}).items():
        lines.append(f"- `{a['path']}` ({a['bytes']} bytes, sha256 `{a['sha256'][:16]}…`)")
    return "\n".join(lines) + "\n"


def _change_log(plan, out_dir, artifacts, plan_path, work_dir):
    entries = [{"at": now_iso(), "action": "build",
                "plan": str(plan_path), "curation": plan["curation"],
                "diagram_kind": plan["diagram"]["kind"],
                "counts": {k: len(plan[k]) for k in ("entities", "connections", "steps", "phases")}}]
    for k, a in artifacts.items():
        entries.append({"at": now_iso(), "action": "artifact", "key": k,
                        "path": a["path"], "sha256": a["sha256"]})
    return {"case_id": plan["case_id"], "entries": entries,
            "note": "Edit plan.json and rerun build; do not hand-edit exports for content changes."}


def _write_failure(out_dir, case, reason):
    out_dir = Path(out_dir); ensure_dir(out_dir)
    res = {"case_id": case.get("case_id", "unknown-case"), "status": "failed",
           "status_reasons": [reason], "exceptions": [{"kind": "fatal", "message": reason}],
           "artifacts": {}, "editable_source": None, "export_artifact": None,
           "verification": {"status": "fail"}, "output_contract": case.get("output_contract")}
    write_json(out_dir / "result.json", res)
    write_text(out_dir / "result.md", f"# Result — {res['case_id']}\n\n- **Status**: `failed`\n- {reason}\n")
    return {"status": "failed", "reasons": [reason], "result": res}
