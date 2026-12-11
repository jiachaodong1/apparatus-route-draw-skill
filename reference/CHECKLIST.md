# Review checklist — source-bound scientific diagrams

Use this before declaring a figure final. It is the same list the verifier
automates, plus the scientific judgement a script cannot make.

## 1. Source fidelity

- [ ] Every component/step/phase in the figure appears in the cited source span (`content_map.json`).
- [ ] Every drawn item has `source_refs` with a real span id and exact quote (`evidence.jsonl`).
- [ ] No component, unit, concentration, time, temperature or value was invented.
- [ ] Labels use the source's own wording; translations are flagged.
- [ ] Expected-but-absent items are listed in `omissions` with a reason.

## 2. Connections and direction

- [ ] Each connection's `from → to` matches the material's flow/assembly direction.
- [ ] Passive voice has been reversed correctly (e.g. "B is fed by A" = A → B).
- [ ] Physical tubing (`physical`/`tube`) has no arrowhead; flows have exactly one arrowhead at the destination.
- [ ] No dangling arrows; no `marker-start`.
- [ ] Split/merge/recycle/waste paths are all represented; recycle arrows are `feedback`.
- [ ] Containment is an enclosure group, not an arrow.

## 3. Steps and routes

- [ ] Step numbering matches the source numbering (no gaps introduced).
- [ ] Main sequence, parallel branches, loops and termination conditions are explicit.
- [ ] Each phase has goal, methods, inputs, outputs, **deliverables** and milestones as given.
- [ ] A phase's 交付物/deliverables block is present on the card when the source names one (`PHASE-DELIVERABLES`).
- [ ] Phase order and dependencies are consistent (no circular dependency).
- [ ] Milestones are traceable to the material, not invented.

## 4. Chart (if any)

- [ ] `x` and every series column exist in the bound table.
- [ ] Values in the SVG (`data-value`) equal the source cells.
- [ ] Error bars use the correct column and statistic name (SD/SEM/SE/CI).
- [ ] `n` comes from a data column; significance brackets only where specified.
- [ ] Axis labels/units match the source; no aggregation of replicates.

## 5. Legend and colour

- [ ] Legend is generated from the connection kinds/streams actually drawn.
- [ ] Every legend colour equals the drawn colour (hex-identical).
- [ ] Colour is colour-blind safe and not the only encoding (labels + line style too).

## 6. Editability and exports

- [ ] `figure.svg` contains real `<text>` (not paths), named layers and stable ids.
- [ ] Element ids follow `entity-*`, `conn-*`, `phase-*`.
- [ ] Every mixed CJK+Latin label is split into per-script `<tspan>`s (`SVG-MIXED-TEXT-RUNS`), so neither script renders as boxes.
- [ ] PDF is vector, page size equals the mm canvas, both Latin and CJK faces embedded, text extractable (`PDF-MIXED-FONTS`).
- [ ] PNG is at the contracted DPI (default 300 dpi) and has dpi metadata (pHYs); raster preview shows no tofu boxes.
- [ ] No `<image>` raster is embedded in the SVG.
- [ ] Contract-named copies exist when `case.json` requires them.

## 7. Honesty

- [ ] `result.json.status` is `success` only if all checks pass and `curation.state = curated`.
- [ ] `status_reasons`, `exceptions` and `uncertainty` explain every degradation.
- [ ] No claim of a benchmark score or official-case answer is made.
- [ ] Regenerating from `figure_spec.json`/`plan.json` reproduces the figure.

## Quick commands

```bash
python3 scripts/cli.py all --input /input --work /app/work --out /app/output
python3 scripts/cli.py check --input /input --work /app/work
python3 scripts/cli.py curate --input /input --work /app/work --by agent
python3 scripts/cli.py build --input /input --work /app/work --out /app/output
python3 -c "import json;r=json.load(open('/app/output/result.json'));print(r['status'],r['status_reasons'])"
python3 -c "import json;v=json.load(open('/app/output/verification_report.json'));print(v['summary'])"
```
