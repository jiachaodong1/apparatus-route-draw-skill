# Export specification

## Canvas and resolution

| Parameter | Default | Source of truth |
|---|---|---|
| Canvas width × height | natural size, width 180 mm | `plan.diagram.canvas_mm`, `case.constraints`, contract |
| Raster DPI | 300 (600 optional) | `plan.diagram.dpi`, `case.dpi`, contract |
| PDF page size | exactly the mm canvas | derived from SVG `width`/`height` |
| PNG pixels | `mm / 25.4 × dpi` (±2 px accepted) | derived |
| Colour | RGB | the palette is colour-blind safe (Okabe–Ito) |
| Background | white | fixed |

The SVG uses `width="180mm" height="120mm" viewBox="0 0 1800 1200"` (1 user
unit = 0.1 mm). Font sizes are in user units; 1 pt = 3.528 units.

## Fonts and mixed scripts

Font discovery order: `fc-list :lang=zh` → `fc-match sans-serif:lang=zh` →
`sans-serif`. The Latin face (DejaVu Sans / Liberation Sans by default) and the
CJK face (Noto Sans CJK / Source Han / Droid Sans Fallback / WenQuanYi) are
resolved separately.

A label that mixes CJK and Latin is emitted as one `<text>` with **one
`<tspan>` per script run**, each carrying its own single `font-family`. This is
required because common CJK-only faces (e.g. `DroidSansFallbackFull`) contain no
Latin glyphs at all, while DejaVu contains no CJK; a single font-family for a
mixed label renders one half as boxes under renderers without per-glyph
fallback (cairosvg's toy font API). The runs advance naturally (no absolute x),
so the label stays on one baseline and extracts as one string from the PDF.

If no CJK font is installed, the SVG still contains the Unicode text (a viewer
with fonts renders it) and `PDF-CJK-FONT` reports the substitution. Text is
never converted to paths, so labels remain editable.

## Export backends (tried in order, failures reported)

1. `cairosvg` (Python) — PDF and PNG.
2. `rsvg-convert` — PDF/PNG.
3. `inkscape` — PDF/PNG.
4. `soffice`/`libreoffice` — PDF, then `pdftoppm`/PyMuPDF for PNG.
5. Chromium headless — PDF.
6. `pdftoppm` or PyMuPDF — PNG from the produced PDF.

`export_report.json.attempts` lists every backend with its error. A missing
backend is never reported as success.

## Checks (verification_report.json → exports)

| Code | Pass condition |
|---|---|
| `SVG-PARSE` | well-formed XML |
| `SVG-TEXT` | at least one real `<text>` element |
| `SVG-NO-RASTER` | zero `<image>` elements |
| `SVG-LAYERS` | named layers (`layer-background`, `layer-connections`, `layer-entities`, …) |
| `SVG-METADATA` | `<metadata>` with the SIR summary |
| `SVG-MIXED-TEXT-RUNS` | every mixed CJK+Latin text has ≥2 tspan font families |
| `SVG-ENTITY-IDS` | every plan entity id has an `entity-<id>` group |
| `SVG-CONNECTION-IDS` | every plan connection id has a `conn-<id>` path |
| `SVG-ARROWHEADS` | one `marker-end` per directed connection (physical excluded) |
| `SVG-NO-START-ARROWS` | zero `marker-start` (no ambiguous directions) |
| `PDF-PAGE-SIZE` | PDF page = canvas mm ±1 mm |
| `PDF-TEXT` | text layer extractable |
| `PDF-EMBEDDED` | fonts embedded (pdffonts, or `/FontFile2|3` byte scan) |
| `PDF-CJK-FONT` | a CJK face is embedded **or** the CJK text extracts with a ToUnicode map |
| `PDF-MIXED-FONTS` | when mixed labels exist, both a CJK face and a Latin face are embedded |
| `PDF-LABELS-EXTRACTABLE` | ≥50% of entity labels occur in normalised extracted text |
| `PNG-SIZE` | pixel size = mm × dpi (±2 px) |
| `PNG-DPI` | pHYs dpi metadata = target ±1.5 |
| `PNG-INK` | drawing is not blank (ink ratio > 0.002) |

## PDF embedding note

cairosvg subsets fonts as `DroidSansFallback` / `DejaVuSans`; for some CJK runs
cairo names the subset `CairoFont-0-1`. That is still an embedded Type0 CID font
with a ToUnicode map — the check therefore accepts extractable CJK text as proof
of a mapped, embedded glyph set. `pdffonts` remains the authoritative inspector
where installed.

## Text-only submission rule

Skill packages must contain UTF-8 text files only (no PNG/PDF/PPTX binaries).
Exports are produced at evaluation runtime under `/app/output`; example outputs
shipped with the skill contain only SVG/JSON/MD.
