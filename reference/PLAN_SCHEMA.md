# plan.json schema (SIR v1.0)

`plan.json` is the editable source of truth for every artifact. It is a JSON
object; all arrays are optional but at least one of `entities`, `steps`,
`phases` or a `chart` is required.

## Top level

| Field | Type | Notes |
|---|---|---|
| `plan_version` | string | `"1.0"` |
| `case_id` | string | copied to `result.json` |
| `mode` | string | `generate` (default) or `edit` |
| `diagram` | object | see below |
| `entities` | array | physical components / nodes |
| `connections` | array | directed or physical links |
| `groups` | array | enclosures (containment is a group, not an arrow) |
| `steps` | array | numbered procedure |
| `phases` | array | technical-route stages |
| `streams` | array | optional stream definitions (label/kind/colour) |
| `annotations` | array | callouts |
| `chart` + `data` | object | chart config + bound table rows |
| `omissions` | array | `{item, reason}` — expected but not drawn |
| `uncertainties` | array | strings; unresolved scientific questions |
| `curation` | object | `{"state": "draft"|"curated"}` |

## diagram

```json
{"kind": "apparatus|process|route|stream|chart|mixed",
 "title": "…", "caption": "…", "direction": "LR|TD",
 "canvas_mm": [180, 120], "dpi": 300, "style": "journal",
 "panels": [{"id": "A", "title": "…", "kind": "apparatus"}]}
```

`kind` is inferred from content when omitted (`phases` → route, `steps` → process,
`chart.type` → chart, otherwise apparatus). `canvas_mm` is the physical canvas;
when absent it is chosen from the natural drawing size (width 180 mm). `dpi`
defaults to 300 and is used for PNG.

## entities

```json
{"id": "E1", "label": "反应釜 R1", "label_en": "Reactor R1",
 "type": "reactor", "detail": "500 mL, 37 °C", "group": "G1", "panel": "A",
 "ports": [{"id": "in", "side": "left"}, {"id": "out", "side": "right"}],
 "source_refs": [{"span": "S0003", "quote": "反应釜 R1 …"}],
 "confidence": "high"}
```

Types with dedicated glyphs: `reactor, vessel, flask, tank, reservoir, pump,
valve, heat_exchanger, condenser, column, filter, sensor, instrument, detector,
stirrer, collector, waste, step, decision, terminal, phase, milestone, data,
generic`. Ports are optional; `side` is `left|right|top|bottom`.

## connections

```json
{"id": "C1", "from": "E1", "to": "E2", "from_port": "out", "to_port": "in",
 "kind": "material", "medium": "liquid", "label": "料液",
 "source_refs": [{"span": "S0004", "quote": "…"}]}
```

`from → to` defines the direction; there is no reverse flag. Kinds:
`material, liquid, gas, solid, energy, heat, signal, data, control, waste,
physical, tube, sequence, dependency, feedback, information`.
`physical`/`tube` are drawn **without arrowheads** (a physical connection has no
flow direction); all other kinds get an arrowhead at `to`. Flow kinds can carry
a `medium`, used for colour and legend text.

## groups

```json
{"id": "G1", "label": "恒温单元", "kind": "module|compartment",
 "members": ["E1", "E2"], "source_refs": [...]}
```

## steps

```json
{"id": "S1", "order": 1, "label": "将样品加入反应釜", "actor": "E1",
 "next": ["S2"], "branch": "main", "condition": "温度达到 37 °C",
 "loop_to": null, "terminal": false,
 "source_refs": [{"span": "S0009", "quote": "1. 将样品加入反应釜"}]}
```

`order` follows the source numbering and must not have gaps when the source has
none. `next` may list several successors for a branch; `loop_to` draws a dashed
feedback route around the figure. `terminal` draws a double frame.

## phases

```json
{"id": "P1", "order": 1, "label": "阶段一：文献调研与方案设计",
 "goal": "明确研究问题与技术路线",
 "methods": ["文献综述", "可行性分析"], "inputs": ["文献资料"],
 "outputs": ["技术方案"], "deliverables": ["技术方案报告 v1"],
 "milestones": ["方案评审通过"],
 "depends_on": [], "source_refs": [{"span": "S0020", "quote": "…"}]}
```

`deliverables` is the per-phase handover (交付物) and is rendered as its own
block on the phase card; do not fold it into `outputs`. Phases are laid out
left-to-right (or top-to-bottom when too wide). The solid sequence arrow
follows `order`; `depends_on` draws dashed dependency arrows.

## chart + data

```json
{"chart": {"type": "grouped_bar", "table": "T0001", "x": "group",
           "series": [{"column": "control", "label": "Control",
                        "error_column": "control SD"}],
           "x_label": "Group", "y_label": "Activity", "y_unit": "a.u.",
           "show_n": true,
           "significance": [{"group1": "A", "group2": "B", "label": "*"}]},
 "data": {"table_id": "T0001", "columns": ["group", "control", "..."],
          "rows": [["A", "1.0", "..."]]}}
```

Values are plotted exactly as supplied (1e-6 comparison in checks). Error
columns are named `<series> SD|SEM|SE|CI|ERR`; `show_n` uses a column named
`n`/`N` unless `n_column` is set. No aggregation, no invented significance.

## source_refs

`{"span": "S0007", "quote": "exact sentence copied from span S0007"}`.
`span` must exist in `spans.jsonl`; `quote` must occur in that span (normalised
whitespace/punctuation, ellipsis fragments supported). A missing quote is
reported as `SRC-QUOTE-NOT-FOUND`; a missing reference is `SRC-MISSING` and
forces `partial`.
