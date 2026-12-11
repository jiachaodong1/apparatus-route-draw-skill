#!/usr/bin/env python3
"""apparatus-route-draw command line.

Commands
--------
prepare  --input DIR --work DIR          inventory + source spans + draft plan
build    --input DIR --work DIR --out DIR [--plan FILE]
all      --input DIR --work DIR --out DIR   one-command pipeline (edit-aware)
check    --work DIR                      plan validation only
edit     --input DIR --work DIR --out DIR   source-preserving SVG edit
selftest --out DIR                       four synthetic end-to-end tests
demo     --out DIR                       write the shipped example figures
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import ensure_dir, now_iso, read_json, write_json  # noqa: E402


def cmd_prepare(args):
    from ingest import build_draft, extract_all
    input_dir = Path(args.input); work = Path(args.work)
    ensure_dir(work)
    data = extract_all(input_dir, work)
    case = read_json(input_dir / "case.json", {}) or {}
    tables = data["tables"]
    plan, cands = build_draft(input_dir, work, data["spans"], tables)
    summary = {
        "status": "ok",
        "case_id": plan.get("case_id"),
        "diagram_kind": plan["diagram"]["kind"],
        "files": len(data["inventory"]),
        "spans": len(data["spans"]),
        "tables": [{"table_id": t["table_id"], "doc": t["doc"], "rows": t["n_rows"],
                    "columns": t["n_cols"]} for t in tables],
        "draft_counts": {k: len(plan[k]) for k in ("entities", "connections", "steps", "phases")},
        "entity_candidates": len(cands),
        "work": str(work),
        "next": ("Read work/materials_digest.md, curate work/plan.json "
                 "(source_refs span+quote), then run: build"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_check(args):
    from ingest import extract_all
    from ir import check_plan, load_spans, normalize_plan, source_text
    work = Path(args.work)
    plan_raw = read_json(Path(args.plan) if args.plan else work / "plan.json", None)
    if plan_raw is None:
        print(json.dumps({"status": "error", "error": "plan.json not found"}, ensure_ascii=False))
        return 1
    spans = load_spans(work)
    plan = normalize_plan(plan_raw, read_json(Path(args.input) / "case.json", {}) if args.input else {})
    v = check_plan(plan, spans, source_text(spans))
    print(json.dumps({"status": v["status"], "stats": v["stats"],
                      "errors": v["errors"], "warnings": v["warnings"]},
                     ensure_ascii=False, indent=2))
    return 0 if not v["errors"] else 2


def cmd_curate(args):
    """Record that the agent has checked the plan against the source spans.

    Refuses (exit 2) while the plan has errors. The curation record is honest:
    it names the actor and the checks that passed; it does not claim a human
    review.
    """
    from ir import check_plan, load_spans, normalize_plan, source_text
    work = Path(args.work)
    plan_raw = read_json(work / "plan.json", None)
    if plan_raw is None:
        print(json.dumps({"status": "error", "error": "plan.json not found"}, ensure_ascii=False))
        return 1
    case = read_json(Path(args.input) / "case.json", {}) if args.input else {}
    plan = normalize_plan(plan_raw, case)
    spans = load_spans(work)
    v = check_plan(plan, spans, source_text(spans))
    if v["errors"]:
        print(json.dumps({"status": "error", "error": "plan has errors; fix them first",
                          "errors": v["errors"], "warnings": v["warnings"]},
                         ensure_ascii=False, indent=2))
        return 2
    raw = dict(plan_raw)
    cur = dict(raw.get("curation") or {})
    cur.update({"state": "curated", "accepted_by": args.by or "agent",
                "accepted_at": now_iso(),
                "note": args.note or "reviewed against the cited source spans"})
    raw["curation"] = cur
    write_json(work / "plan.json", raw)
    print(json.dumps({"status": "ok", "curation": cur, "stats": v["stats"],
                      "warnings": v["warnings"]}, ensure_ascii=False, indent=2))
    return 0


def cmd_build(args):
    from build import build
    out = Path(args.out); work = Path(args.work)
    res = build(work, out, Path(args.input),
                plan_path=Path(args.plan) if args.plan else None)
    print(json.dumps({"status": res["status"], "reasons": res["reasons"],
                      "canvas": res.get("canvas", {}).get("canvas_mm"),
                      "verification": {"fail": res["verification"].get("fail"),
                                       "warn": res["verification"].get("warn")},
                      "out": str(out)}, ensure_ascii=False, indent=2))
    return 0 if res["status"] in ("success", "partial") else 1


def _is_edit_case(input_dir: Path, case: dict) -> bool:
    if str(case.get("mode", "")).lower() == "edit":
        return True
    task = ""
    for n in ("task.md", "TASK.md"):
        p = input_dir / n
        if p.exists():
            try:
                task = p.read_text(encoding="utf-8")
            except Exception:
                pass
    t = (task + " " + str(case.get("task", ""))).lower()
    # Strong edit intents only. "preserve/keep" alone refers to constraints on a
    # generated figure and must not hijack the generate path.
    edit_words = ("edit the", "edit supplied", "edit the supplied", "modify the",
                  "change the", "replace ", "rename ", "patch", "修改", "编辑",
                  "替换", "改为", "改成", "换成")
    has_edit = any(w in t for w in edit_words)
    has_svg = any(p.suffix.lower() == ".svg" for p in input_dir.rglob("*") if p.is_file())
    has_derived_source = any(p.suffix.lower() in (".pdf", ".pptx")
                             for p in input_dir.rglob("*") if p.is_file())
    has_ops = any(p.name.lower() in ("ops.json", "patch.json", "edit_ops.json", "edits.json")
                  for p in input_dir.rglob("*") if p.is_file())
    generate_words = ("draw ", "draw the", "redraw", "redraw the", "create", "generate",
                      "绘制", "画出", "生成", "重绘")
    wants_generate = any(w in t for w in generate_words)
    if has_ops and (has_svg or has_derived_source):
        return True
    # A PDF/PPTX is only an edit source when the task explicitly asks to edit
    # a supplied figure; otherwise it is the material for a new drawing.
    return bool(has_edit and (has_svg or has_derived_source) and not wants_generate)


def cmd_all(args):
    from build import build
    from ingest import build_draft, extract_all
    from edit import run_edit
    input_dir = Path(args.input); work = Path(args.work); out = Path(args.out)
    ensure_dir(work); ensure_dir(out)
    case = read_json(input_dir / "case.json", {}) or {}
    if _is_edit_case(input_dir, case):
        res = run_edit(input_dir, work, out)
        print(json.dumps({"mode": "edit", "status": res["status"],
                          "ops_applied": len(res.get("audit", {}).get("records", [])),
                          "out": str(out)}, ensure_ascii=False, indent=2))
        return 0 if res["status"] in ("success", "partial") else 1
    data = extract_all(input_dir, work)
    if not (work / "plan.json").exists() or args.force:
        build_draft(input_dir, work, data["spans"], data["tables"])
    res = build(work, out, input_dir,
                plan_path=Path(args.plan) if args.plan else None)
    next_step = ("review plan.json against materials_digest.md; if every item is "
                 "correct, run: cli.py curate --input /input --work /app/work && "
                 "cli.py build --input /input --work /app/work --out /app/output")
    print(json.dumps({"mode": "generate", "status": res["status"],
                      "reasons": res["reasons"], "out": str(out),
                      "curation": res["result"].get("provenance", {}).get("plan_curation"),
                      "next": next_step},
                     ensure_ascii=False, indent=2))
    return 0 if res["status"] in ("success", "partial") else 1


def cmd_edit(args):
    from edit import run_edit
    res = run_edit(Path(args.input), Path(args.work), Path(args.out))
    print(json.dumps({"status": res["status"],
                      "ops": len(res.get("audit", {}).get("records", [])),
                      "errors": len(res.get("audit", {}).get("errors", [])),
                      "out": str(args.out)}, ensure_ascii=False, indent=2))
    return 0 if res["status"] in ("success", "partial") else 1


def cmd_selftest(args):
    import selftest
    res = selftest.run_all(Path(args.out))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("status") == "pass" else 1


def cmd_demo(args):
    import demo
    res = demo.run(Path(args.out))
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("status") == "ok" else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="apparatus-route-draw",
                                 description="Source-anchored apparatus / technical-route diagrams")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, needs_in in (
            ("prepare", cmd_prepare, True), ("build", cmd_build, True),
            ("all", cmd_all, True), ("edit", cmd_edit, True),
            ("check", cmd_check, False), ("curate", cmd_curate, True),
            ("selftest", cmd_selftest, False), ("demo", cmd_demo, False)):
        p = sub.add_parser(name)
        p.add_argument("--input", default="/input", help="case input directory")
        p.add_argument("--work", default="/app/work", help="intermediate directory")
        p.add_argument("--out", default="/app/output", help="deliverable directory")
        p.add_argument("--plan", default=None, help="explicit plan.json path")
        p.add_argument("--force", action="store_true")
        if name == "curate":
            p.add_argument("--by", default="agent", help="who accepted the plan")
            p.add_argument("--note", default="", help="what was checked")
        p.set_defaults(func=fn)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
