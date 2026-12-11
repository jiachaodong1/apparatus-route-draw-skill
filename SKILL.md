---
name: apparatus-route-draw
description: Build source-anchored, layered editable scientific diagrams from case materials (PDF, DOCX, PPTX, XLSX, CSV/TSV/JSON, TXT, SVG) — experimental apparatus and assembly drawings, numbered procedure flowcharts, material/energy stream diagrams, research technical-route/phase diagrams with per-phase deliverables, and data charts from supplied tables — and export checked PDF and 300-DPI PNG with mixed CJK/Latin labels rendered through per-script embedded fonts. Use when a task asks for 实验装置图、装置连接图、工艺流程图、技术路线图、阶段交付物、材料流向图、科研示意图 or a figure that must be delivered as an editable source plus compliant exports, with every component, connection, step, phase and value traceable to a quoted source span. Also use to edit a supplied SVG without flattening it.
---

# apparatus-route-draw

A deterministic pipeline plus a scientific curation loop:

```
materials → source spans → plan.json (entities/connections/steps/phases)
          → layout → figure.svg (layered, editable, data-* provenance)
          → PDF + PNG → verification_report.json → result.json
```

`plan.json` is the editable source of truth. Geometry is computed (layered
placement, port anchors, obstacle-avoiding orthogonal routing, phase cards,
chart axes), so changing a label and re-running `build` regenerates every
export. Nothing is invented: every drawn item carries `source_refs` with a
span id and an exact quote copied from that span.

## Hard requirements (audit these before finishing)

1. Every entity/component, connection, step and phase has at least one
   `source_refs` entry whose `quote` occurs verbatim in the cited span.
   `SRC-MISSING`/`SRC-QUOTE-NOT-FOUND` means the figure is not yet acceptable.
2. A connection `from → to` is the physical/material/signal flow direction
   (not reading order). Passive voice is reversed (`B 由 A 加入` = A → B).
   `physical/tube` is a plain connector with no arrowhead; do not imply flow.
3. A technical-route phase keeps its source `goal`, `methods`, `inputs`,
   `outputs`, **`deliverables`**, `milestones` and `depends_on`; phases are
   ordered by the source, not alphabetically or by layout convenience.
4. The SVG is the editable source: live `<text>` (never paths/raster for
   labels), named layers and stable ids. PNG defaults to 300 dpi with pHYs;
   PDF page size equals the mm canvas and embeds both CJK and Latin fonts.
5. `result.json.status` is `success` only after curation (`curate`) and a
   clean export check; an auto-draft stays `partial` and says why.

## Runtime quickstart (run this first)

`SKILL_DIR` is the directory containing this file, e.g. `/skills/weekly-skill`.
Input is `/input/case.json` + `/input/task.md` + material files. Work in
`/app/work`, deliver to `/app/output`.

```bash
export SKILL_DIR=/skills/weekly-skill
python3 "$SKILL_DIR/scripts/cli.py" all --input /input --work /app/work --out /app/output
```

`all` = intake → draft plan → build → export → verify → `result.json`. It is
edit-aware: a `mode: "edit"` case or a supplied SVG plus an edit request takes
the source-preserving edit path automatically. It is safe to re-run.

After the first run:

```bash
cat /app/work/materials_digest.md        # read the source spans
python3 "$SKILL_DIR/scripts/cli.py" check --input /input --work /app/work
```

If the draft is correct and every item is anchored to a source quote, accept it
(the tool re-validates before recording the acceptance) and rebuild:

```bash
python3 "$SKILL_DIR/scripts/cli.py" curate --input /input --work /app/work \
  --by agent --note "checked each component/connection against the quoted spans"
python3 "$SKILL_DIR/scripts/cli.py" build --input /input --work /app/work --out /app/output
```

Do not accept a draft you have not compared against the digest: `curate` only
records that the plan's own source quotes check out, not that the science is
right. If a relation is ambiguous, leave the figure `partial` and list it in
`uncertainties`.

If `/app` is not writable use `--work "$PWD/work" --out "$PWD/output"` and say
so in `result.json`.

## Recommended workflow (curation matters)

### 1. Intake

```bash
python3 "$SKILL_DIR/scripts/cli.py" prepare --input /input --work /app/work
```

Writes `materials_digest.md` (every source span with a stable id `S0001…`,
tables, page numbers), `spans.jsonl`, `inventory.json`, `tables/`, and a
conservative draft `plan.json` + `plan.template.json`. Read the digest yourself;
**do not assume content from file names or labels**. Scanned PDFs without a text
layer are OCR'd at 200 dpi when `pytesseract`/`tesseract` is available and are
otherwise reported as `ocr_unavailable`.

For a long paper, do not read the whole digest: find the relevant section first,
then open the span ids it points to. `spans.jsonl` keeps each span's full text,
page and bbox.

```bash
grep -n "装置\|泵\|反应釜\|管路\|技术路线\|Figure 3\|apparatus\|pump\|reactor" \
  /app/work/materials_digest.md | head -40
```

### 2. Curate `plan.json`

Edit `/app/work/plan.json` (JSON). Keep only content you verified against a
span. Every entity/connection/step/phase must have:

```json
"source_refs": [{"span": "S0007", "quote": "exact text copied from span S0007"}]
```

Rules the verifier enforces or reports:

1. **No invented content.** Use the source's own component names and numbers.
   Translated labels are allowed but are flagged for review (`SRC-LABEL`).
2. **Connection direction.** `from` → `to` is the direction of flow. Never write
   a reverse arrow for a forward stream; passive voice must be reversed
   ("B 由 A 加入" = A → B). `kind` controls the glyph:
   `material/liquid/gas/solid` solid arrow, `energy/heat` dashed, `signal`
   dotted, `control` dash-dot, `waste` grey dashed, `feedback` orange long-dash,
   `physical/tube` plain line **without** an arrowhead (a physical tube is not
   a flow direction). `sequence` is a procedure arrow, `dependency` a dashed
   phase dependency.
3. **Apparatus ports.** Optional `ports: [{"id":"in","side":"left"}, …]`; side is
   `left|right|top|bottom`. If omitted, sides are chosen from relative positions.
   Distinguish same-type units by keeping their identifiers in the label
   (`反应釜 R1`, not just `反应釜`).
4. **Steps.** `order` must follow the source numbering. `next` lists successors;
   branches get a `branch` lane name (`main`, `wash`, …); a repeat is
   `loop_to`; a terminal step is `terminal: true`. Conditions go in `condition`.
5. **Phases.** Each phase: `order`, `label`, `goal`, `methods[]`, `inputs[]`,
   `outputs[]`, `deliverables[]`, `milestones[]`, `depends_on[]`. Copy
   `deliverables` from the source's 交付物/deliverables wording instead of
   merging it into `outputs`; the card prints a separate
   "交付物 / Deliverables" block. `PHASE-DELIVERABLES` warns when only some
   phases carry them. The timeline arrow uses order; `depends_on` draws the
   dashed dependency arrows.
6. **Containment is a group, not an arrow.** `groups: [{"id":"G1","label":
   "恒温单元","members":["E1","E2"]}]` draws an enclosure.
7. **Charts.** Use only supplied table columns. `chart.type` is
   `bar|grouped_bar|line|scatter`; `x` and `series[].column` must match the
   table; error columns (`<series> SD/SEM/SE/CI/ERR`) are drawn as error bars,
   never as extra series; `show_n` annotates n from a numeric column; never
   invent a star or a value. Set `chart.table` to the `T0001` id when several
   tables exist.
8. **Omissions.** Put expected-but-absent items in `omissions` with a reason and
   uncertain relations in `uncertainties`. Do not draw a guessed connection.
9. Set `"curation": {"state": "curated"}` when you have checked every item.
   Uncurated drafts build, but the result stays `partial`.

Validate:

```bash
python3 "$SKILL_DIR/scripts/cli.py" check --input /input --work /app/work
```

It prints errors (must fix: `REF-UNKNOWN`, `ID-DUP`, `SRC-SPAN-UNKNOWN`,
`SRC-QUOTE-NOT-FOUND`, `PORT-UNKNOWN`, `STEP-NEXT`, `PHASE-CYCLE`, `EMPTY`) and
warnings (degradations: `SRC-MISSING`, `SRC-NO-QUOTE`, `SRC-LABEL`,
`STEP-ORDER-GAP`, `LEGEND-AUTOGEN`).

### 3. Build, export, verify

```bash
python3 "$SKILL_DIR/scripts/cli.py" build --input /input --work /app/work --out /app/output
```

| Artifact | Meaning |
|---|---|
| `figure.svg` | layered editable SVG: real `<text>`, stable ids (`entity-E1`, `conn-C1`, `phase-P1`), `data-source-spans` on elements, `<metadata>` with the plan summary |
| `figure.pdf` | vector PDF, page size = figure mm, fonts embedded, text extractable |
| `figure.png` | RGB raster at the contract/plan dpi (default 300) with dpi metadata |
| `figure_spec.json` | plan + computed geometry (regenerable source) |
| `content_map.json` | element → span/quote ledger + reverse index |
| `source_map.json` | source span → elements, plus unused spans |
| `evidence.jsonl` | one line per drawn element and its citations |
| `verification_report.json` | plan checks, layout checks, export checks |
| `export_report.json` | backend attempts, canvas, dpi, fonts |
| `result.json` / `result.md` | contract fields + status + uncertainty + change record |

Contract-named copies (e.g. `Figure3.svg`) are produced when `case.json`
specifies filenames.

### Fonts, mixed scripts and editable text

- Every label is a real `<text>` element split into one `<tspan>` per script
  run: CJK glyphs use the CJK face found by `fc-list`/`fc-match`, while ASCII
  letters, digits, units and symbols use the Latin face. A CJK-only font such
  as DroidSansFallbackFull has no Latin glyphs and DejaVu has no CJK, so a
  single `font-family` for a mixed label (e.g. `反应釜 R1, 37 °C`) would render
  one script as boxes in renderers without per-glyph fallback (cairosvg).
- `SVG-MIXED-TEXT-RUNS` checks every mixed string has at least two tspan font
  families; `PDF-MIXED-FONTS` checks both faces are embedded in the PDF.
- Never convert text to paths or rasterise labels: the SVG must stay editable
  and the PDF text must stay extractable.
- If the machine has no CJK font, `font_cjk_ok=false` is reported in
  `verification_report.json` and `result.json.export`; the limitation is
  explicit instead of silently producing boxes.

### 4. Fix loop

Read `verification_report.json`. Critical checks and usual fixes:

| Code | Fix |
|---|---|
| `SRC-QUOTE-NOT-FOUND` | the quote is not in the cited span; copy an exact quote or cite the correct span |
| `SRC-SPAN-UNKNOWN` | span id does not exist; use an id from `spans.jsonl` |
| `REF-UNKNOWN` / `PORT-UNKNOWN` | connection endpoints/ports must exist |
| `STEP-NEXT` / `STEP-ORDER-GAP` | keep source numbering and valid successors |
| `PHASE-CYCLE` | remove the circular dependency |
| `SVG-ENTITY-IDS` / `SVG-CONNECTION-IDS` | a plan item was not rendered; check its id and type |
| `SVG-ARROWHEADS` / `SVG-NO-START-ARROWS` | arrows must point `from → to`; no start markers |
| `SVG-MIXED-TEXT-RUNS` / `PDF-MIXED-FONTS` | a mixed CJK+Latin label lost its per-script tspans; rebuild with this renderer, never hand-edit the SVG |
| `PDF-LABELS-EXTRACTABLE` | text vanished from the PDF; check the export backend and the font discovery lines in `export_report.json` |
| `PDF-*` / `PNG-*` | export backend failure; see `export_report.json` (`attempts`) |
| `EMPTY` | no scientific content extracted; read the digest and curate the plan |

Rerun `build` after edits. Do not hand-edit exports for content changes — edit
`plan.json` and rebuild so the source file and exports stay consistent.

## Editing a supplied figure (source-preserving)

If the case supplies an SVG (or `mode: "edit"`), `all` detects it and applies
text/attribute edits by element id, preserving every untouched element and id.
It also derives simple edits from the task text (`change A to B`,
`replace A with B`, `将A改为B`). To control the operations explicitly, write
`/app/work/ops.json`:

```json
{"ops": [
  {"op": "replace_text_global", "old": "SMAD3", "new": "SMAD2"},
  {"op": "set_text", "id": "t9", "new": "新的标注"},
  {"op": "set_attr", "id": "n1", "fill": "#DCEBF5"},
  {"op": "add_note", "target": "n1", "text": "来源：方法第2段"}
]}
```

`edit_report.json` records before/after values, applied/failed ops, preserved
id counts and removed/added ids. If the source is a PDF/PPTX it is converted to
SVG first and the conversion is declared in the provenance (not silently called
original source).

## Output contract

`case.json → output_contract` may be a mapping (`{field: {format, required,
filename}}`) or a list of field names. `result.json`:

- contains every declared field at top level plus `output_contract_values`
  (status/path/format/required/sha256);
- copies artifacts to prescribed filenames;
- lists unsatisfied required fields in `contract_unresolved` and downgrades
  `status` to `partial` instead of pretending they exist;
- always includes `case_id`, `status`, artifacts, sources, evidence summary,
  verification, exceptions, uncertainty, omissions and change records.

`status` is `success` only when plan checks and export checks pass, every drawn
item is anchored, required contract fields are satisfied, and the plan is
`curated`. Otherwise `partial` with reasons. `failed` means no usable SVG.

## Failure handling

| Situation | Behaviour |
|---|---|
| missing `case.json`/`task.md` | intake records it; empty plan → `partial`/`failed` with reason |
| PDF without text layer | `no_text`; OCR only if `tesseract` is present |
| raster/scanned material | inventoried, not silently treated as text |
| missing table for a chart | chart reports no data; `CHART-DATA` warning |
| missing/unknown fonts | font discovery (`fc-list`/`fc-match`) picks a CJK font; mixed labels are split into per-script tspans; `PDF-CJK-FONT` and `PDF-MIXED-FONTS` report substitution/missing faces |
| PDF/PNG backends unavailable | tries cairosvg → rsvg-convert → Inkscape → LibreOffice → Chromium; missing capability is explicit in `export_report.json` |
| canvas overflow | content is scaled to fit; `provenance.render.overflow` records it |
| unknown contract field | `contract_unresolved` with a reason; never claims satisfaction |
| ambiguous source | put it in `uncertainties`/`omissions`; do not guess |

## Dependencies

Python ≥3.10 (tested 3.14). Mandatory: standard library only for SVG/plan/result
generation. Optional, detected at runtime: `cairosvg` (PDF/PNG), `Pillow`
(PNG dpi/ink checks), `PyMuPDF` (PDF parsing/checks), `lxml` (edit mode). DOCX,
PPTX and XLSX have standard-library XML fallbacks. `fc-list`/`fc-match` are used
for fonts. No network access is needed. Install helpers if absent:
`pip install cairosvg pillow pymupdf lxml` (never required for SVG output).

## Self-check

```bash
python3 "$SKILL_DIR/scripts/cli.py" selftest --out /tmp/ar-selftest
```

Runs synthetic end-to-end cases (apparatus, technical route, chart, SVG edit,
and an auto-draft apparatus extraction check) and asserts plan/export checks
pass, edits preserve ids, the auto-draft finds all six components and five
connections with correct direction/kind, and mixed labels carry per-script
tspans. Expected: `status: pass`, every case `success` (the auto-draft build is
`partial` until curated). These are synthetic examples, **not** official case
answers and not a benchmark score.

## Files

- `scripts/cli.py` — entry point (`prepare`, `build`, `all`, `check`, `curate`,
  `edit`, `selftest`, `demo`).
- `scripts/ingest.py` — inventory, PDF/DOCX/PPTX/XLSX/CSV/JSON/TXT extraction,
  stable spans, tables, digest, conservative draft plan.
- `scripts/ir.py` — plan schema normalisation and scientific/provenance checks.
- `scripts/layout.py` — layered/grid/phase/chart layout, port anchors, A*
  obstacle-avoiding orthogonal router.
- `scripts/render.py` — layered SVG renderer (text stays text, data-* traceability).
- `scripts/export.py` — PDF/PNG/TIFF export chain and independent checks
  (page size, dpi, embedded fonts, extractable text, arrow markers).
- `scripts/build.py` — orchestration, contract resolution, result/content map.
- `scripts/edit.py` — source-preserving SVG/PDF edit with audit.
- `scripts/selftest.py`, `scripts/demo.py` — synthetic tests and example outputs.
- `assets/palettes.json`, `assets/style_presets.json` — reusable colour/style presets.
- `reference/` — plan schema, export specs, troubleshooting, review checklist.
- `examples/` — synthetic inputs and clearly-labelled example outputs.
