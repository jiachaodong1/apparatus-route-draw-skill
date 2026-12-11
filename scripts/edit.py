#!/usr/bin/env python3
"""Source-preserving edit path for supplied SVG figures.

Applies text/attribute/annotation operations to the original SVG without
flattening it: untouched elements, ids, groups, defs and styles are preserved.
Every operation is audited with a before/after record; unmatched targets are
reported, never silently skipped. PDF/PPTX sources are converted to SVG first
and the conversion is declared in the provenance record.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

from common import (SKILL_VERSION, ensure_dir, now_iso, read_json, sha256_file,
                    write_json, write_text)
from export import export_all, verify_exports, _pdf_info, _png_info
from ir import _refs

SVG_NS = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"


def _parser():
    from lxml import etree
    return etree


def _svg_dims(text_or_path):
    """Return (width_mm, height_mm, width_px, height_px, dpi_assumed)."""
    if isinstance(text_or_path, Path):
        raw = text_or_path.read_text(encoding="utf-8", errors="ignore")
    else:
        raw = text_or_path
    m = re.search(r"<svg[^>]*>", raw, re.S)
    tag = m.group(0) if m else ""
    def dim(name):
        mm = re.search(rf'{name}\s*=\s*"([0-9.]+)\s*mm"', tag)
        if mm:
            return float(mm.group(1)), None
        px = re.search(rf'{name}\s*=\s*"([0-9.]+)(px)?"', tag)
        if px:
            v = float(px.group(1))
            return v / 96 * 25.4, v
        inr = re.search(rf'{name}\s*=\s*"([0-9.]+)in"', tag)
        if inr:
            return float(inr.group(1)) * 25.4, None
        return None, None
    wmm, wpx = dim("width")
    hmm, hpx = dim("height")
    vb = re.search(r'viewBox\s*=\s*"([-0-9.]+)[ ,]+([-0-9.]+)[ ,]+([0-9.]+)[ ,]+([0-9.]+)"', tag)
    if (wmm is None or hmm is None) and vb:
        vw, vh = float(vb.group(3)), float(vb.group(4))
        wmm = wmm or vw / 96 * 25.4
        hmm = hmm or vh / 96 * 25.4
    wmm = wmm or 180.0
    hmm = hmm or 120.0
    return round(wmm, 3), round(hmm, 3), wpx, hpx, 96


def _all_elements(root):
    return [el for el in root.iter() if isinstance(el.tag, str)]


def _element_text(el):
    return "".join(el.itertext())


def _snapshot(root):
    els = _all_elements(root)
    by_id = {}
    for el in els:
        eid = el.get("id")
        if eid:
            by_id[eid] = {"tag": str(el.tag).split("}")[-1],
                          "text": _element_text(el).strip()[:200],
                          "attrs": dict(el.attrib)}
    return by_id


def _find_by_id(root, eid):
    for el in root.iter():
        if isinstance(el.tag, str) and el.get("id") == eid:
            return el
    return None


def _find_text_elements(root, needle):
    out = []
    n = needle.strip()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        tag = str(el.tag).split("}")[-1]
        if tag in ("text", "tspan") and n and n == _element_text(el).strip():
            out.append(el)
    return out


def _set_element_text(el, new_text):
    """Replace text content while keeping the element (and children) editable."""
    tag = str(el.tag).split("}")[-1]
    if tag == "text":
        for child in list(el):
            el.remove(child)
        el.text = new_text
    elif tag == "tspan":
        el.text = new_text
    else:
        el.text = new_text


def _set_attr(el, name, value):
    el.set(name, str(value))


def _move(el, dx, dy):
    from lxml import etree
    tr = el.get("transform", "")
    el.set("transform", f"{tr} translate({dx},{dy})".strip())


def _add_note(root, text, target_id, x=None, y=None, colour="#B45309"):
    etree = _parser()
    target = _find_by_id(root, target_id) if target_id else None
    if target is not None and (x is None or y is None):
        try:
            x0 = float(target.get("x", 0)); y0 = float(target.get("y", 0))
            x = x0 if x is not None else x0 + 20
            y = y if y is not None else max(20.0, y0 - 24)
        except Exception:
            x, y = x or 20, y or 20
    note = etree.SubElement(root, f"{{{SVG_NS}}}g")
    note.set("id", f"edit-note-{abs(hash(text)) % 100000}")
    note.set("class", "edit-note")
    if target is not None:
        note.set("data-target", target_id)
    t = etree.SubElement(note, f"{{{SVG_NS}}}text")
    t.set("x", str(x)); t.set("y", str(y)); t.set("font-size", "14")
    t.set("fill", colour); t.set("font-family", "sans-serif")
    t.text = text
    return note


def _extract_ops_from_task(task: str):
    ops, seen = [], set()
    if not task:
        return ops
    # Work clause by clause so "change A to B and replace C with D" yields two
    # independent edits rather than one run-on replacement.
    clauses = re.split(r"\band\b|\bthen\b|[;；，,。.:：]\s*", task, flags=re.I)
    en = re.compile(
        r"(?:change|replace|rename|edit)\s+(?:the\s+)?(?:label\s+|text\s+|word\s+|name\s+|annotation\s+)?"
        r"[\"'“”]?(.+?)[\"'“”]?\s+(?:to|with|into)\s+[\"'“”]?(.+?)[\"'“”]?\s*$", re.I)
    prefix = re.compile(r"^(?:the\s+)?(?:label|text|word|name|annotation|title)\s+"
                        r"|^(?:标签|文本|文字|名称)\s*", re.I)
    zh = re.compile(r"(?:将|把)\s*[\"'“”]?([^\s\"'“”，。；：、]{1,40})[\"'“”]?\s*"
                    r"(?:改为|改成|换成|替换为|修改为|更改为)\s*[\"'“”]?([^\s\"'“”，。；：、]{1,40})[\"'“”]?")
    zh2 = re.compile(r"^[\"'“”]?([^\s\"'“”，。；：、]{1,40})[\"'“”]?\s*"
                     r"(?:改为|改成|换成|替换为|修改为|更改为)\s*[\"'“”]?([^\s\"'“”，。；：、]{1,40})[\"'“”]?")
    for clause in clauses:
        clause = clause.strip()
        if not clause:
            continue
        m = en.search(clause) or zh.search(clause) or zh2.search(clause)
        if not m:
            continue
        a, b = m.group(1).strip().strip("\"'“”"), m.group(2).strip().strip("\"'“”")
        a = prefix.sub("", a).strip()
        if not a or not b or (a, b) in seen or len(a) > 80 or len(b) > 80:
            continue
        seen.add((a, b))
        ops.append({"op": "replace_text_global", "old": a, "new": b,
                    "origin": "task_text"})
    return ops


def _ops_from_case(case: dict, input_dir: Path):
    """Collect ops from case.json (ops/edits/patch) and *.ops.json / patch.json."""
    ops = []
    for key in ("ops", "edits", "patch", "changes", "edit_ops"):
        v = case.get(key)
        if isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    ops.append(item)
        elif isinstance(v, dict):
            # {"set_text": {"old":...,"new":...}, "set_attr": {...}}
            for k, vv in v.items():
                if k == "ops" and isinstance(vv, list):
                    ops.extend(x for x in vv if isinstance(x, dict))
                elif k in ("set_text", "text", "replace") and isinstance(vv, dict):
                    ops.append({"op": "replace_text_global", **vv})
                elif k == "set_attr" and isinstance(vv, dict):
                    ops.append({"op": "set_attr", **vv})
    for name in ("ops.json", "patch.json", "edit_ops.json", "edits.json"):
        for p in input_dir.rglob(name):
            data = read_json(p, None)
            if isinstance(data, dict):
                for key in ("ops", "edits", "patch", "changes"):
                    if isinstance(data.get(key), list):
                        ops.extend(x for x in data[key] if isinstance(x, dict))
                if "set_text" in data and isinstance(data["set_text"], dict):
                    ops.append({"op": "replace_text_global", **data["set_text"]})
                if "ops" not in data and "edits" not in data and "set_text" not in data:
                    if any(k in data for k in ("old", "new", "id")):
                        ops.append(data)
            elif isinstance(data, list):
                ops.extend(x for x in data if isinstance(x, dict))
    return ops


def prepare_svg_source(input_dir: Path, work_dir: Path, case: dict):
    """Find an SVG source; convert PDF/PPTX page if needed. Returns (path, provenance)."""
    ensure_dir(work_dir)
    cand = []
    for name in ("source_svg", "original", "original_svg", "svg", "figure"):
        v = case.get(name)
        if isinstance(v, str):
            p = input_dir / v
            if p.exists():
                cand.append(p)
    for m in case.get("materials", []) or []:
        p = input_dir / (m if isinstance(m, str) else m.get("path", ""))
        if p.exists() and p.suffix.lower() == ".svg":
            cand.append(p)
    for p in input_dir.rglob("*.svg"):
        if not any(part.startswith(".") for part in p.parts):
            cand.append(p)
    if cand:
        src = cand[0]
        return src, {"source_kind": "svg", "source_path": str(src),
                     "source_sha256": sha256_file(src), "conversion": "none",
                     "note": "original SVG preserved as the edit base"}
    # PDF fallback: page -> SVG (declared conversion)
    pdfs = [p for p in input_dir.rglob("*.pdf")]
    if pdfs:
        try:
            import fitz
            doc = fitz.open(pdfs[0])
            page_no = int(case.get("source_page") or case.get("page") or 1)
            page = doc[min(max(page_no - 1, 0), doc.page_count - 1)]
            svg = page.get_svg_image(text_as_path=False)
            out = work_dir / "source_extracted.svg"
            out.write_text(svg, encoding="utf-8")
            return out, {"source_kind": "pdf", "source_path": str(pdfs[0]),
                         "source_sha256": sha256_file(pdfs[0]),
                         "conversion": "PyMuPDF page.get_svg_image (geometry/text preserved; original object semantics lost)",
                         "page": page_no, "note": "edit applied to converted SVG"}
        except Exception as exc:
            pass
    # PPTX via LibreOffice -> PDF -> SVG
    pptx = [p for p in input_dir.rglob("*.pptx")]
    if pptx:
        import subprocess
        exe = shutil.which("soffice") or shutil.which("libreoffice")
        if exe:
            try:
                subprocess.run([exe, "--headless", "--convert-to", "pdf",
                                "--outdir", str(work_dir), str(pptx[0])],
                               capture_output=True, timeout=180)
                pdf = work_dir / (pptx[0].stem + ".pdf")
                if pdf.exists():
                    import fitz
                    doc = fitz.open(pdf)
                    svg = doc[0].get_svg_image(text_as_path=False)
                    out = work_dir / "source_extracted.svg"
                    out.write_text(svg, encoding="utf-8")
                    return out, {"source_kind": "pptx", "source_path": str(pptx[0]),
                                 "conversion": "LibreOffice->PDF->PyMuPDF SVG",
                                 "note": "edit applied to converted SVG"}
            except Exception:
                pass
    return None, {"error": "no SVG/PDF/PPTX source found"}


def apply_ops(svg_path: Path, ops: list, out_path: Path):
    etree = _parser()
    parser = etree.XMLParser(remove_blank_text=False, huge_tree=True)
    tree = etree.parse(str(svg_path), parser)
    root = tree.getroot()
    before = _snapshot(root)
    records = []
    errors = []
    for i, op in enumerate(ops, 1):
        if not isinstance(op, dict):
            continue
        kind = str(op.get("op") or op.get("action") or "").lower().strip()
        if not kind:
            if "old" in op and "new" in op:
                kind = "replace_text_global"
            elif "id" in op and "text" in op:
                kind = "set_text"
            else:
                errors.append({"op": i, "error": "unknown operation", "raw": op})
                continue
        rec = {"op": i, "kind": kind, "raw": op}
        try:
            if kind in ("replace_text_global", "replace_text"):
                old = str(op.get("old", "")); new = str(op.get("new", ""))
                targets = _find_text_elements(root, old)
                if not targets and old:
                    # substring replacement inside text nodes
                    for el in root.iter():
                        if isinstance(el.tag, str) and str(el.tag).split("}")[-1] in ("text", "tspan"):
                            if old in _element_text(el):
                                targets.append(el)
                if not targets:
                    errors.append({"op": i, "error": f"text not found: {old!r}"})
                    continue
                rec["targets"] = []
                for el in targets:
                    old_text = _element_text(el)
                    new_text = old_text.replace(old, new)
                    _set_element_text(el, new_text)
                    rec["targets"].append({"id": el.get("id", ""), "before": old_text[:200],
                                           "after": new_text[:200]})
            elif kind in ("set_text", "set_node_label", "set_label"):
                eid = str(op.get("id", ""))
                new = str(op.get("new", op.get("text", op.get("label", ""))))
                el = _find_by_id(root, eid)
                if el is None:
                    errors.append({"op": i, "error": f"id not found: {eid!r}"})
                    continue
                old_text = _element_text(el)
                _set_element_text(el, new)
                rec.update(target=eid, before=old_text[:200], after=new[:200])
            elif kind in ("set_attr", "set_attribute", "style"):
                eid = str(op.get("id", ""))
                el = _find_by_id(root, eid)
                if el is None:
                    errors.append({"op": i, "error": f"id not found: {eid!r}"})
                    continue
                attrs = {k: v for k, v in op.items() if k not in ("op", "action", "id", "kind")}
                if isinstance(op.get("attrs"), dict):
                    attrs.update(op["attrs"])
                rec["changes"] = []
                for k, v in attrs.items():
                    if k in ("origin",):
                        continue
                    oldv = el.get(k)
                    el.set(k, str(v))
                    rec["changes"].append({"attr": k, "before": oldv, "after": str(v)})
                rec["target"] = eid
            elif kind in ("move", "translate"):
                eid = str(op.get("id", ""))
                el = _find_by_id(root, eid)
                if el is None:
                    errors.append({"op": i, "error": f"id not found: {eid!r}"})
                    continue
                dx = float(op.get("dx", 0)); dy = float(op.get("dy", 0))
                _move(el, dx, dy)
                rec.update(target=eid, dx=dx, dy=dy)
            elif kind in ("add_note", "annotate", "add_annotation"):
                text = str(op.get("text", ""))
                if not text:
                    errors.append({"op": i, "error": "add_note without text"})
                    continue
                note = _add_note(root, text, op.get("target"),
                                 op.get("x"), op.get("y"), op.get("color", "#B45309"))
                rec.update(target=op.get("target"), text=text, new_id=note.get("id"))
            elif kind in ("highlight", "outline"):
                eid = str(op.get("id", ""))
                el = _find_by_id(root, eid)
                if el is None:
                    errors.append({"op": i, "error": f"id not found: {eid!r}"})
                    continue
                rec["target"] = eid
                rec["changes"] = []
                for k, v in (("stroke", op.get("color", "#D55E00")), ("stroke-width", "3")):
                    oldv = el.get(k); el.set(k, v)
                    rec["changes"].append({"attr": k, "before": oldv, "after": v})
            else:
                errors.append({"op": i, "error": f"unsupported op {kind!r}"})
                continue
            rec["status"] = "applied"
        except Exception as exc:
            errors.append({"op": i, "error": str(exc)})
            continue
        records.append(rec)
    after = _snapshot(root)
    before_ids, after_ids = set(before), set(after)
    untouched = sorted(before_ids & after_ids)
    changed = sorted(i for i in before_ids & after_ids
                     if before[i]["text"] != after[i]["text"] or before[i]["attrs"] != after[i]["attrs"])
    # audit metadata
    meta = etree.SubElement(root, f"{{{SVG_NS}}}metadata")
    meta.set("id", "edit-record")
    meta.text = json.dumps({"edited_by": "apparatus-route-draw edit.py",
                            "edited_at": now_iso(), "ops": records,
                            "source_sha256": sha256_file(svg_path)},
                           ensure_ascii=False)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(out_path), encoding="UTF-8", xml_declaration=True, pretty_print=False)
    return {"records": records, "errors": errors,
            "before_ids": len(before_ids), "after_ids": len(after_ids),
            "untouched_ids": len(untouched), "changed_ids": changed,
            "removed_ids": sorted(before_ids - after_ids),
            "added_ids": sorted(after_ids - before_ids)}


def run_edit(input_dir, work_dir, out_dir, dpi=None):
    input_dir = Path(input_dir); work_dir = Path(work_dir); out_dir = Path(out_dir)
    ensure_dir(work_dir); ensure_dir(out_dir)
    case = read_json(input_dir / "case.json", {}) or {}
    task = ""
    for n in ("task.md", "TASK.md"):
        p = input_dir / n
        if p.exists():
            task = p.read_text(encoding="utf-8"); break
    src, prov = prepare_svg_source(input_dir, work_dir, case)
    if src is None:
        res = {"case_id": case.get("case_id", "unknown"), "status": "failed",
               "status_reasons": [prov.get("error", "no editable source")],
               "exceptions": [prov], "artifacts": {}}
        write_json(out_dir / "result.json", res)
        return {"status": "failed", "result": res, "edit": prov}
    ops = _ops_from_case(case, input_dir)
    if not ops:
        ops = _extract_ops_from_task(task)
    if not ops and isinstance(case.get("task"), str):
        ops = _extract_ops_from_task(case["task"])
    out_svg = out_dir / "figure.svg"
    audit = apply_ops(src, ops, out_svg)
    wmm, hmm, wpx, hpx, assumed = _svg_dims(out_svg)
    dpi = int(dpi or case.get("dpi") or 300)
    canvas = {"canvas_mm": [wmm, hmm], "dpi": dpi,
              "width_px": int(round(wmm / 25.4 * dpi)),
              "height_px": int(round(hmm / 25.4 * dpi)),
              "scale": 1.0, "natural": [wmm * 10, hmm * 10],
              "overflow": False, "font_cjk": "", "font_cjk_ok": True}
    fake_plan = {"case_id": case.get("case_id", "unknown"), "entities": [],
                 "connections": [], "steps": [], "phases": [],
                 "annotations": [], "diagram": {}, "case": case}
    exp = export_all(out_svg, out_dir, fake_plan, canvas, want_pdf=True, want_png=True, dpi=dpi)
    ver = verify_exports(out_svg, exp.get("pdf"), exp.get("png"), fake_plan, canvas, dpi)
    # The supplied figure's own layer structure is preserved as-is; do not
    # require the generator's layer convention in edit mode.
    for c in ver["checks"]:
        if c["code"] in ("SVG-LAYERS", "SVG-METADATA") and c["status"] == "fail":
            c["status"] = "warn"
            c["detail"] += " (source figure preserved as supplied; edit record added)"
    # add edit-specific checks
    ver["checks"].append({"code": "EDIT-OPS-APPLIED",
                          "status": "pass" if not audit["errors"] and audit["records"] else "fail",
                          "detail": f"{len(audit['records'])} ops applied, {len(audit['errors'])} errors"})
    ver["checks"].append({"code": "EDIT-UNTOUCHED",
                          "status": "pass" if audit["untouched_ids"] > 0 else "warn",
                          "detail": f"{audit['untouched_ids']}/{audit['before_ids']} ids untouched"})
    ver["checks"].append({"code": "EDIT-NO-RASTER",
                          "status": "pass" if ver["svg"]["image_count"] == 0 else "fail",
                          "detail": f"{ver['svg']['image_count']} <image> elements"})
    ver["fail"] = sum(1 for c in ver["checks"] if c["status"] == "fail")
    ver["warn"] = sum(1 for c in ver["checks"] if c["status"] == "warn")
    ver["critical_failures"] = ver["fail"]
    status = "success" if not audit["errors"] and ver["fail"] == 0 and exp.get("pdf") and exp.get("png") \
        else ("partial" if out_svg.exists() else "failed")
    report = {"case_id": case.get("case_id"), "generated_at": now_iso(),
              "source": prov, "ops_requested": len(ops),
              "ops_applied": len(audit["records"]), "ops_failed": len(audit["errors"]),
              "records": audit["records"], "errors": audit["errors"],
              "preservation": {"before_ids": audit["before_ids"],
                               "after_ids": audit["after_ids"],
                               "untouched_ids": audit["untouched_ids"],
                               "changed_ids": audit["changed_ids"],
                               "removed_ids": audit["removed_ids"],
                               "added_ids": audit["added_ids"]},
              "exports": {"pdf": bool(exp.get("pdf")), "png": bool(exp.get("png")),
                          "dpi": dpi, "canvas_mm": [wmm, hmm]},
              "verification": ver}
    write_json(out_dir / "edit_report.json", report)
    write_json(out_dir / "content_map.json", {
        "case_id": case.get("case_id"), "mode": "edit",
        "ops": audit["records"], "preservation": report["preservation"]})
    write_json(out_dir / "verification_report.json", {"case_id": case.get("case_id"),
                                                      "mode": "edit", **report})
    artifacts = {}
    for key, name in (("editable_source", "figure.svg"), ("pdf", "figure.pdf"),
                      ("png", "figure.png"), ("edit_report", "edit_report.json"),
                      ("content_map", "content_map.json"),
                      ("verification", "verification_report.json"),
                      ("result", "result.json")):
        p = out_dir / name
        if p.exists():
            artifacts[key] = {"path": name, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
    result = {"case_id": case.get("case_id"), "status": status,
              "status_reasons": ([f"{len(audit['errors'])} edit op(s) failed"] if audit["errors"] else []) +
                                ([] if exp.get("pdf") else ["PDF export missing"]) +
                                ([] if exp.get("png") else ["PNG export missing"]),
              "summary": f"Source-preserving edit: {len(audit['records'])}/{len(ops)} operations applied; "
                         f"{audit['untouched_ids']}/{audit['before_ids']} element ids untouched.",
              "editable_source": "figure.svg",
              "export_artifact": "figure.pdf" if exp.get("pdf") else "figure.svg",
              "content_map": "content_map.json",
              "artifacts": artifacts,
              "sources": [prov],
              "verification": {"status": "pass" if ver["fail"] == 0 else "fail",
                               "checks": ver["checks"]},
              "exceptions": [{"kind": "edit_error", **e} for e in audit["errors"]] +
                            [{"kind": "export_check", "code": c["code"], "detail": c["detail"]}
                             for c in ver["checks"] if c["status"] != "pass"],
              "uncertainty": ([prov.get("note", "")] if prov.get("conversion") not in ("none", None) else []),
              "output_contract": case.get("output_contract"),
              "provenance": {"tool": "apparatus-route-draw edit.py",
                             "skill_version": SKILL_VERSION, "generated_at": now_iso(),
                             "source": prov}}
    contract = case.get("output_contract")
    if isinstance(contract, dict):
        for k in contract:
            if k not in result:
                result[k] = {"status": "provided" if k in ("editable_source", "content_map") else "unresolved"}
    elif isinstance(contract, list):
        for k in contract:
            if k not in result:
                result[k] = "see result.json"
    write_json(out_dir / "result.json", result)
    write_text(out_dir / "result.md", f"# Result — {result['case_id']}\n\n"
               f"- Status: `{status}`\n- {result['summary']}\n"
               f"- Source: {prov.get('source_path')} ({prov.get('conversion')})\n")
    return {"status": status, "result": result, "edit": report,
            "audit": audit, "verification": ver, "exports": exp}
