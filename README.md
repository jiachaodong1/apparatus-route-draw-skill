# apparatus-route-draw

An Agent-callable Skill for source-anchored **experimental apparatus**,
**procedure flowchart**, **material/energy stream** and **technical-route**
diagrams, plus **data charts** and **source-preserving SVG edits**.

The scientific idea is a structured intermediate representation (SIR):

```
materials → source spans (doc/page/block/quote)
          → plan.json  (entities, connections, groups, steps, phases, chart)
          → deterministic layout
          → figure.svg (layered, real text, stable ids, data-source-spans)
          → figure.pdf + figure.png (checked)
          → content_map.json + verification_report.json + result.json
```

Every drawn component, connection, step and phase must cite a span and an exact
quote; the verifier independently re-checks the quote against the extracted
source text. Layout is computed (layered placement, port anchors, A* orthogonal
routing) so text is editable and a label change regenerates all exports.
Mixed Chinese/Latin labels are emitted as per-script `<tspan>` runs so a
CJK-only font never turns digits/units into boxes, and the PDF embeds both
faces (`SVG-MIXED-TEXT-RUNS`, `PDF-MIXED-FONTS`).

## Install

The evaluator installs this directory at `/skills/weekly-skill`. For manual use:

```bash
cp -r . /path/to/skills/apparatus-route-draw
```

Python ≥3.10. SVG generation and result/plan handling need only the standard
library. Optional: `cairosvg` (PDF/PNG), `Pillow` (DPI/ink checks),
`PyMuPDF` (PDF parsing), `lxml` (edit mode). Install:
`pip install cairosvg pillow pymupdf lxml`.

## Use

```bash
python3 scripts/cli.py all --input /input --work /app/work --out /app/output
```

Then read `work/materials_digest.md`, curate `work/plan.json`, accept it with
`cli.py curate --input /input --work /app/work` (it re-validates every source
quote), and re-run `build`. See `SKILL.md` for the full workflow and
`reference/PLAN_SCHEMA.md` for every field.

## Examples

`examples/*_case/input/` contains four synthetic cases (apparatus text, route
text, chart CSV, SVG edit). `examples/example_outputs/` contains the generated
SVG/JSON examples, explicitly labelled synthetic and not official case answers.
PNG/PDF are generated at runtime and are not shipped (text-only package).

## Limits and honest notes

- The three official fixed cases are not visible to the skill author; no
  official-case output or benchmark score is included.
- PDF/scanned material without a text layer is reported as `no_text`; OCR is
  attempted only when `tesseract` exists.
- Font and converter availability differs per environment; every substitution
  or missing backend is written to `export_report.json` / `result.json`.
- The skill does not judge whether an experimental design is scientifically
  sound; it represents what the source states and lists what is uncertain.

## Files

`SKILL.md` (entry instructions), `scripts/` (pipeline), `reference/` (schema,
export specs, troubleshooting, checklist), `assets/` (palettes, style presets),
`examples/` (synthetic inputs and example outputs).
