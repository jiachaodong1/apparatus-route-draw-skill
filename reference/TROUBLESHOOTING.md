# Troubleshooting and failure modes

Every failure is reported with a code in `verification_report.json`,
`export_report.json` or `result.json.exceptions`. Nothing is silently skipped.

## Plan / provenance

| Code | Severity | Meaning and fix |
|---|---|---|
| `EMPTY` | error | no entities, steps, phases (or chart data). Re-read `materials_digest.md`; the material may be a scanned PDF (`no_text`). |
| `ID-DUP`, `ID-INVALID` | error | ids must be unique and alphanumeric (`E1`, `P2`). |
| `REF-UNKNOWN` | error | a connection/step/group references a missing id. |
| `PORT-UNKNOWN` | error | `from_port`/`to_port` is not declared on that entity. |
| `SRC-SPAN-UNKNOWN` | error | cited span does not exist; use an id from `spans.jsonl`. |
| `SRC-QUOTE-NOT-FOUND` | error | the quote is not in the cited span (even after normalisation). Copy an exact substring, or cite the right span. |
| `SRC-MISSING` | warning→partial | an element has no source reference. Every drawn scientific item needs one. |
| `SRC-NO-QUOTE` | warning | the span is valid but no quote was supplied; add one. |
| `SRC-LABEL` | warning | a label does not occur verbatim in the source (translation or rewording); confirm manually. |
| `SRC-QUOTE-SHORT` | warning | quote too short to verify (<2 normalised characters). |
| `STEP-ORDER-DUP/GAP/START` | warning | numbering does not match the source numbering. |
| `STEP-NEXT`, `STEP-LOOP` | error | successor/loop target is not a step. |
| `PHASE-DEP`, `PHASE-CYCLE` | error | dependency missing or circular. |
| `LEGEND-COLOUR` | error | a manual legend colour differs from the drawn colour (the auto legend is generated from the same mapping). |
| `KIND-EMPTY` | warning | a process plan has no steps / a route plan has no phases. |
| `CHART-CONFIG`, `CHART-DATA`, `CHART-SERIES` | mixed | chart type missing, no table bound, or no series. Check `chart` and `tables.json`. |

## Layout

| Observation | Handling |
|---|---|
| route/flow too wide | automatically switched to top-to-bottom, or scaled; `provenance.render.overflow` records the scale |
| apparatus routing failure | fallback orthogonal path; `route_fallbacks` counts it in `figure_spec.json` |
| dense graph overlaps | reduce node count, split into panels (`diagram.panels`) or increase `canvas_mm` |
| text overflow | labels are wrapped; a very long label is truncated with `…` — shorten it in the plan |

## Input

| Situation | Behaviour |
|---|---|
| no `case.json` | `case_id` = `unknown-case`; plan/result still produced |
| no `task.md` | task text is empty; safe |
| PDF without a text layer | `pymupdf`/`pdftotext` returns little/empty text; the page is rendered at 200 dpi and OCR'd when `pytesseract`/`tesseract` is available (`kind: ocr` spans). Otherwise inventory records `ocr_unavailable`. Do not invent content. |
| scanned image / photo | if OCR is available the text becomes `ocr` spans; otherwise inventoried as `image` and not used as evidence |
| DOCX/XLSX/PPTX without the optional library | standard-library zip/XML fallback; if it fails, inventory records the parser error |
| unknown binary | recorded as `unsupported file type`; not used as evidence |
| conflicting source statements | put the conflict in `uncertainties`; omit the disputed connection |

## Export

| Code | Fix |
|---|---|
| `PDF-PRESENT` / `PNG-PRESENT` fail | no backend succeeded; install `cairosvg` or `rsvg-convert`/Inkscape. See `export_report.json.attempts`. |
| `PDF-CJK-FONT` fail | no CJK font found and the PDF text does not extract; install Noto Sans CJK / Droid Sans Fallback. |
| `SVG-MIXED-TEXT-RUNS` fail | a mixed label has one font-family for both scripts; rebuild with the current renderer (never hand-edit the SVG). |
| `PDF-MIXED-FONTS` fail | a mixed label's Latin or CJK face was not embedded; check `export_report.json` and the discovered fonts. |
| `PDF-LABELS-EXTRACTABLE` fail | fonts not mapped; check the font fallback and the backend. |
| boxes/tofu in PNG or PDF | a CJK-only face is drawing Latin/digits (or the reverse); confirm `SVG-MIXED-TEXT-RUNS` and `PDF-MIXED-FONTS` pass and that a CJK font was found. Never "fix" this by converting text to paths. |
| `PNG-DPI` fail | Pillow missing (dpi metadata not written) or a post-processing failure. |
| `PNG-SIZE` fail | contract mm/dpi mismatch; check `canvas_mm` and `dpi`. |
| `SVG-NO-RASTER` fail | an `<image>` was introduced; the generator never emits raster, so check a manual edit. |

## Edit mode

| Code | Meaning |
|---|---|
| `EDIT-OPS-APPLIED` fail | one or more operations did not match a target; inspect `edit_report.json.errors` |
| `EDIT-UNTOUCHED` warn | no ids were preserved (source had no ids) — add ids or edit by text |
| `EDIT-NO-RASTER` fail | the source already contained `<image>` |

## Reproducibility

Deterministic except for timestamps and runtime-measured metadata. Rerunning
`build` on the same plan yields the same geometry, SVG structure and checks.
`figure_spec.json` contains the computed coordinates for inspection/redraw.
