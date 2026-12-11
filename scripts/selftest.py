#!/usr/bin/env python3
"""Four synthetic end-to-end self-tests (NOT official case answers, NOT a score).

1. apparatus: parts list + tubing text -> components/connections -> SVG/PDF/PNG
2. route: three research phases with milestones -> technical-route figure
3. edit: supplied SVG text replacement -> source-preserving edited SVG
4. chart: CSV with SD + n -> grouped bar chart with error bars
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from common import ensure_dir, now_iso, read_json, write_json, write_text  # noqa: E402


def _write_case(root: Path, case: dict, task: str, files: dict):
    ensure_dir(root)
    write_json(root / "case.json", case)
    write_text(root / "task.md", task)
    for relp, content in files.items():
        p = root / relp
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


def _span_with(spans, needle):
    for sp in spans:
        if needle in sp.get("text", ""):
            for line in sp["text"].splitlines():
                if needle in line:
                    return sp["span"], line.strip()
            return sp["span"], sp["text"][:200]
    raise AssertionError(f"selftest source span not found: {needle}")


APPARATUS_TEXT = """实验装置由反应釜 R1、进料泵 P1、色谱柱 C1、紫外检测器 D1 和废液瓶 W1 组成。

进料泵 P1 通过管路连接到反应釜 R1。

反应釜 R1 的出口连接到色谱柱 C1。

色谱柱 C1 连接到紫外检测器 D1。

紫外检测器 D1 排出的废液流入废液瓶 W1。

反应釜 R1 的温度由恒温水浴 H1 控制，温度设定为 37 °C。
"""

ROUTE_TEXT = """阶段一：文献调研与方案设计。目标是明确研究问题与技术路线，方法包括文献综述、可行性分析和方案论证，输出为技术方案报告，交付物为技术方案报告 v1，里程碑为方案评审通过。

阶段二：实验平台搭建与验证。目标是完成装置搭建与参数标定，方法包括部件装配、气密性检查和预实验，输出为可运行的实验平台，交付物为验收合格的实验平台，里程碑为平台验收通过。

阶段三：系统实验与结果分析。目标是获得可靠的实验数据并形成结论，方法包括正交实验、重复实验和统计分析，输出为数据集与研究结论，交付物为实验数据集与研究结论报告，里程碑为结论复核通过。
"""


def make_apparatus_case(root: Path):
    _write_case(root, {
        "case_id": "SYN-APP-01",
        "title": "合成示例：进料-反应-分离-检测装置（非正式案例）",
        "task_type": "apparatus",
        "materials": [{"path": "materials/apparatus.txt", "role": "装置与连接说明"}],
        "output_contract": {"editable_source": {"format": "svg", "required": True},
                            "export_artifact": {"format": "pdf", "required": True},
                            "figure_png": {"format": "png", "required": True},
                            "content_map": {"format": "json", "required": True}},
    }, "把材料中的实验装置画成装置连接图：部件名称、连接关系与物料流向必须与原文一致。",
        {"materials/apparatus.txt": APPARATUS_TEXT})
    return root / "case.json"


def make_route_case(root: Path):
    _write_case(root, {
        "case_id": "SYN-ROUTE-01",
        "title": "合成示例：三阶段技术路线（非正式案例）",
        "task_type": "technical_route",
        "materials": [{"path": "materials/route.txt", "role": "技术路线文本"}],
        "output_contract": {"editable_source": {"format": "svg", "required": True},
                            "export_artifact": {"format": "pdf", "required": True}},
    }, "把三个阶段画成技术路线图，保留阶段目标、方法、输入输出、里程碑与推进顺序。",
        {"materials/route.txt": ROUTE_TEXT})
    return root / "case.json"


def make_edit_case(root: Path):
    svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="120mm" height="70mm" viewBox="0 0 1200 700">
  <g id="layer-nodes">
    <rect id="n1" x="80" y="200" width="300" height="160" rx="14" fill="#E4EFF7" stroke="#2B5D8A" stroke-width="3"/>
    <text id="t1" x="230" y="295" font-size="44" text-anchor="middle" font-family="sans-serif">SMAD3</text>
    <rect id="n2" x="800" y="200" width="300" height="160" rx="14" fill="#E4F1E8" stroke="#009E73" stroke-width="3"/>
    <text id="t2" x="950" y="295" font-size="44" text-anchor="middle" font-family="sans-serif">COL1A1</text>
    <path id="e1" d="M 380 280 L 800 280" fill="none" stroke="#333" stroke-width="4"/>
    <text id="t3" x="590" y="250" font-size="30" text-anchor="middle" font-family="sans-serif">activates</text>
  </g>
</svg>"""
    _write_case(root, {
        "case_id": "SYN-EDIT-01",
        "title": "合成示例：保源编辑（非正式案例）",
        "mode": "edit",
        "task": "Edit the supplied SVG: change the label SMAD3 to SMAD2 and replace COL1A1 with COL3A1. Keep all other elements and ids intact.",
        "materials": ["original.svg"],
        "output_contract": ["case_id", "status", "editable_source", "export_artifact",
                            "content_map", "compliance_checks", "exceptions"],
    }, "Edit the supplied SVG: change the label SMAD3 to SMAD2 and replace COL1A1 with COL3A1. Keep all other elements and ids intact.",
        {"original.svg": svg})
    return root / "case.json"


CHART_CSV = """group,control,treated,control SD,treated SD,n
A,1.0,1.8,0.10,0.20,6
B,1.2,2.1,0.15,0.18,6
C,0.9,1.6,0.12,0.20,6
"""

def make_chart_case(root: Path):
    _write_case(root, {
        "case_id": "SYN-CHART-01",
        "title": "合成示例：分组柱状图（非正式案例）",
        "task_type": "chart",
        "materials": [{"path": "materials/data.csv", "role": "源数据表"}],
        "chart": {"type": "grouped_bar", "x": "group",
                  "series": [{"column": "control", "label": "Control", "error_column": "control SD"},
                             {"column": "treated", "label": "Treated", "error_column": "treated SD"}],
                  "x_label": "Group", "y_label": "Activity", "y_unit": "a.u.",
                  "show_n": True},
        "output_contract": {"editable_source": {"format": "svg", "required": True},
                            "export_artifact": {"format": "pdf", "required": True},
                            "figure_png": {"format": "png", "required": True}},
    }, "Plot the supplied source data as a grouped bar chart with SD error bars and n; do not aggregate replicates.",
        {"materials/data.csv": CHART_CSV})
    return root / "case.json"


def _curated_apparatus_plan(input_dir: Path, work: Path):
    from ingest import extract_all
    from ir import normalize_plan
    import json as _json
    data = extract_all(input_dir, work)
    spans = data["spans"]

    def ref(needle):
        sid, quote = _span_with(spans, needle)
        return [{"span": sid, "quote": quote}]

    plan = {
        "plan_version": "1.0", "case_id": "SYN-APP-01", "mode": "generate",
        "diagram": {"kind": "apparatus", "title": "进料-反应-分离-检测装置",
                    "direction": "LR", "canvas_mm": [180, 120], "dpi": 300},
        "entities": [
            {"id": "P1", "label": "进料泵 P1", "type": "pump", "detail": "进料",
             "ports": [{"id": "out", "side": "right"}],
             "source_refs": ref("进料泵 P1 通过管路连接到反应釜 R1")},
            {"id": "R1", "label": "反应釜 R1", "type": "reactor", "detail": "37 °C",
             "ports": [{"id": "in", "side": "left"}, {"id": "out", "side": "right"}],
             "source_refs": ref("反应釜 R1 的温度由恒温水浴 H1 控制")},
            {"id": "C1", "label": "色谱柱 C1", "type": "column", "detail": "",
             "ports": [{"id": "in", "side": "left"}, {"id": "out", "side": "right"}],
             "source_refs": ref("反应釜 R1 的出口连接到色谱柱 C1")},
            {"id": "D1", "label": "紫外检测器 D1", "type": "detector", "detail": "",
             "ports": [{"id": "in", "side": "left"}, {"id": "out", "side": "right"}],
             "source_refs": ref("色谱柱 C1 连接到紫外检测器 D1")},
            {"id": "W1", "label": "废液瓶 W1", "type": "waste", "detail": "",
             "ports": [{"id": "in", "side": "left"}],
             "source_refs": ref("紫外检测器 D1 排出的废液流入废液瓶 W1")},
            {"id": "H1", "label": "恒温水浴 H1", "type": "heat_exchanger", "detail": "37 °C",
             "source_refs": ref("反应釜 R1 的温度由恒温水浴 H1 控制")},
        ],
        "connections": [
            {"id": "C1", "from": "P1", "to": "R1", "from_port": "out", "to_port": "in",
             "kind": "material", "medium": "liquid", "label": "进料",
             "source_refs": ref("进料泵 P1 通过管路连接到反应釜 R1")},
            {"id": "C2", "from": "R1", "to": "C1", "from_port": "out", "to_port": "in",
             "kind": "material", "medium": "liquid", "label": "反应液",
             "source_refs": ref("反应釜 R1 的出口连接到色谱柱 C1")},
            {"id": "C3", "from": "C1", "to": "D1", "from_port": "out", "to_port": "in",
             "kind": "material", "medium": "liquid", "label": "洗脱液",
             "source_refs": ref("色谱柱 C1 连接到紫外检测器 D1")},
            {"id": "C4", "from": "D1", "to": "W1", "from_port": "out", "to_port": "in",
             "kind": "waste", "medium": "waste", "label": "废液",
             "source_refs": ref("紫外检测器 D1 排出的废液流入废液瓶 W1")},
            {"id": "C5", "from": "H1", "to": "R1", "kind": "heat", "medium": "heat",
             "label": "恒温 37 °C",
             "source_refs": ref("反应釜 R1 的温度由恒温水浴 H1 控制")},
        ],
        "uncertainties": ["示例仅用于自测；进料泵到反应釜的介质按“进料”标注。"],
        "curation": {"state": "curated"},
    }
    write_json(work / "plan.json", normalize_plan(plan, read_json(input_dir / "case.json", {})))


def _curated_route_plan(input_dir: Path, work: Path):
    from ingest import extract_all
    from ir import normalize_plan
    data = extract_all(input_dir, work)
    spans = data["spans"]

    def ref(needle):
        sid, quote = _span_with(spans, needle)
        return [{"span": sid, "quote": quote}]

    plan = {
        "plan_version": "1.0", "case_id": "SYN-ROUTE-01", "mode": "generate",
        "diagram": {"kind": "route", "title": "三阶段研究技术路线",
                    "direction": "LR", "canvas_mm": [200, 120], "dpi": 300},
        "phases": [
            {"id": "P1", "order": 1, "label": "文献调研与方案设计",
             "goal": "明确研究问题与技术路线",
             "methods": ["文献综述", "可行性分析", "方案论证"],
             "inputs": ["研究问题", "文献资料"], "outputs": ["技术方案报告"],
             "deliverables": ["技术方案报告 v1"],
             "milestones": ["方案评审通过"], "depends_on": [],
             "source_refs": ref("阶段一：文献调研与方案设计")},
            {"id": "P2", "order": 2, "label": "实验平台搭建与验证",
             "goal": "完成装置搭建与参数标定",
             "methods": ["部件装配", "气密性检查", "预实验"],
             "inputs": ["技术方案", "部件清单"], "outputs": ["可运行的实验平台"],
             "deliverables": ["验收合格的实验平台"],
             "milestones": ["平台验收通过"], "depends_on": ["P1"],
             "source_refs": ref("阶段二：实验平台搭建与验证")},
            {"id": "P3", "order": 3, "label": "系统实验与结果分析",
             "goal": "获得可靠的实验数据并形成结论",
             "methods": ["正交实验", "重复实验", "统计分析"],
             "inputs": ["实验平台"], "outputs": ["数据集", "研究结论"],
             "deliverables": ["实验数据集", "研究结论报告"],
             "milestones": ["结论复核通过"], "depends_on": ["P2"],
             "source_refs": ref("阶段三：系统实验与结果分析")},
        ],
        "curation": {"state": "curated"},
    }
    write_json(work / "plan.json", normalize_plan(plan, read_json(input_dir / "case.json", {})))


def _curated_chart_plan(input_dir: Path, work: Path):
    from ingest import build_draft, extract_all
    from ir import normalize_plan
    data = extract_all(input_dir, work)
    plan, _ = build_draft(input_dir, work, data["spans"], data["tables"])
    plan["curation"] = {"state": "curated"}
    write_json(work / "plan.json", normalize_plan(plan, read_json(input_dir / "case.json", {})))


def _check_svg(path: Path, expect=None, forbid_images=True):
    import re
    raw = path.read_text(encoding="utf-8")
    # Mixed CJK+Latin strings must be split into >=2 tspan font families.
    mixed_ok = 0
    for m in re.finditer(r"<text\b[^>]*>(.*?)</text>", raw, re.S):
        inner = m.group(1)
        txt = re.sub(r"<[^>]+>", "", inner)
        latin = any(c.isascii() and c.isalnum() for c in txt)
        cjk = any("㐀" <= c <= "鿿" or "　" <= c <= "〿" for c in txt)
        fams = set(re.findall(r'font-family="([^"]*)"', inner))
        if latin and cjk and len(fams) >= 2:
            mixed_ok += 1
    checks = {"exists": path.exists() and path.stat().st_size > 500,
              "text": raw.count("<text") > 0,
              "no_image": ("<image" not in raw) if forbid_images else True,
              "layers": raw.count('id="layer-') >= 3,
              "mixed_tspans": mixed_ok}
    for token in expect or []:
        checks[f"contains:{token}"] = token in raw
    return checks


def run_all(out_root: Path):
    out_root = ensure_dir(Path(out_root))
    results = {}
    cases = [
        ("apparatus", make_apparatus_case, _curated_apparatus_plan),
        ("route", make_route_case, _curated_route_plan),
        ("chart", make_chart_case, _curated_chart_plan),
    ]
    for name, maker, curate in cases:
        root = out_root / name
        if root.exists():
            shutil.rmtree(root)
        inp = ensure_dir(root / "input")
        work = ensure_dir(root / "work")
        out = ensure_dir(root / "output")
        maker(inp)
        curate(inp, work)
        from build import build
        res = build(work, out, inp)
        results[name] = {
            "status": res["status"], "reasons": res["reasons"],
            "svg_checks": _check_svg(out / "figure.svg"),
            "exports": {"pdf": (out / "figure.pdf").exists(),
                        "png": (out / "figure.png").exists()},
            "verification": {"fail": res["verification"].get("fail"),
                             "warn": res["verification"].get("warn")},
            "result_status": res["result"].get("status"),
        }
    # auto-draft extraction: no curated plan — the extractor must still find the
    # six components and five connections, with the correct direction and kind.
    root = out_root / "apparatus_auto"
    if root.exists():
        shutil.rmtree(root)
    inp = ensure_dir(root / "input"); work = ensure_dir(root / "work"); out = ensure_dir(root / "output")
    make_apparatus_case(inp)
    from ingest import build_draft, extract_all
    data = extract_all(inp, work)
    plan, _cands = build_draft(inp, work, data["spans"], data["tables"])
    write_json(work / "plan.json", plan)
    from build import build
    auto_res = build(work, out, inp)
    id2label = {e["id"]: e["label"] for e in plan["entities"]}
    got_entities = set(id2label.values())
    got_conns = {(id2label.get(c["from"]), id2label.get(c["to"]), c["kind"])
                 for c in plan["connections"]}
    want_entities = {"反应釜 R1", "进料泵 P1", "色谱柱 C1", "紫外检测器 D1",
                     "废液瓶 W1", "恒温水浴 H1"}
    want_conns = {("进料泵 P1", "反应釜 R1", "material"),
                  ("反应釜 R1", "色谱柱 C1", "material"),
                  ("色谱柱 C1", "紫外检测器 D1", "material"),
                  ("紫外检测器 D1", "废液瓶 W1", "waste"),
                  ("恒温水浴 H1", "反应釜 R1", "control")}
    results["apparatus_auto"] = {
        "status": auto_res["status"], "reasons": auto_res["reasons"],
        "entities_ok": want_entities <= got_entities,
        "connections_ok": want_conns <= got_conns,
        "missing_entities": sorted(want_entities - got_entities),
        "missing_connections": sorted(str(x) for x in (want_conns - got_conns)),
        "svg_checks": _check_svg(out / "figure.svg"),
        "exports": {"pdf": (out / "figure.pdf").exists(),
                    "png": (out / "figure.png").exists()},
        "verification": {"fail": auto_res["verification"].get("fail"),
                         "warn": auto_res["verification"].get("warn")},
    }

    # edit case
    root = out_root / "edit"
    if root.exists():
        shutil.rmtree(root)
    inp = ensure_dir(root / "input"); work = ensure_dir(root / "work"); out = ensure_dir(root / "output")
    make_edit_case(inp)
    from edit import run_edit
    er = run_edit(inp, work, out)
    raw = (out / "figure.svg").read_text(encoding="utf-8")
    results["edit"] = {
        "status": er["status"],
        "ops_applied": len(er.get("audit", {}).get("records", [])),
        "ops_failed": len(er.get("audit", {}).get("errors", [])),
        "svg_checks": {"contains:SMAD2": "SMAD2" in raw,
                       "contains:COL3A1": "COL3A1" in raw,
                       "removed:SMAD3": ">SMAD3<" not in raw,
                       "removed:COL1A1": ">COL1A1<" not in raw,
                       "ids_preserved": all(f'id="{i}"' in raw for i in ("n1", "n2", "e1", "t3")),
                       "no_image": "<image" not in raw},
        "exports": {"pdf": (out / "figure.pdf").exists(),
                    "png": (out / "figure.png").exists()},
    }
    # aggregate
    ok = True
    for name, r in results.items():
        if r["status"] not in ("success", "partial"):
            ok = False
        if r.get("exports", {}).get("pdf") is False and name != "chart":
            ok = False
        if r.get("svg_checks") and not all(v for k, v in r["svg_checks"].items() if isinstance(v, bool)):
            ok = False
    if results.get("edit", {}).get("ops_failed"):
        ok = False
    auto = results.get("apparatus_auto", {})
    if not auto.get("entities_ok") or not auto.get("connections_ok"):
        ok = False
    if results.get("apparatus", {}).get("svg_checks", {}).get("mixed_tspans", 0) < 1:
        ok = False
    report = {"status": "pass" if ok else "fail", "generated_at": now_iso(),
              "note": "synthetic self-tests only; not official case answers and not a score",
              "cases": results}
    write_json(out_root / "selftest_report.json", report)
    return report


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/ar-selftest")
    a = ap.parse_args()
    print(json.dumps(run_all(Path(a.out)), ensure_ascii=False, indent=2))
