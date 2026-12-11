#!/usr/bin/env python3
"""SVG -> PDF/PNG/TIFF export with capability detection and independent checks.

Backends are tried in order: cairosvg (bundled with most scientific Python
stacks), rsvg-convert, Inkscape, LibreOffice, Chromium headless. PNG can also be
derived from the PDF with pdftoppm or PyMuPDF. Every check records an explicit
pass/warn/fail; missing tools are reported, never simulated.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from common import (U, discover_fonts, has_cjk, human_bytes, now_iso,
                    read_json, sha256_file, write_json)


def _which(name):
    return shutil.which(name)


def _cell_num(v):
    """Leading number of a table cell ("1.02 ± 0.08" → 1.02)."""
    m = re.match(r"^\s*([-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)",
                 str(v).replace("−", "-"))
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _run(cmd, timeout=150):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:
        return 127, "", str(exc)


def _svg_info(svg_path: Path):
    info = {"parsed": False, "text_count": 0, "image_count": 0, "path_count": 0,
            "layers": [], "entity_ids": [], "conn_ids": [], "marker_end": 0,
            "marker_start": 0, "cjk_text_count": 0, "has_metadata": False,
            "mixed_text_count": 0, "mixed_text_bad": 0, "mixed_text_examples": [],
            "chart_marks": 0, "chart_values": [], "phase_edges": 0, "error": ""}
    try:
        raw = svg_path.read_text(encoding="utf-8")
        root = ET.fromstring(raw)
        ns = {"s": "http://www.w3.org/2000/svg"}
        info["parsed"] = True
        info["text_count"] = len(root.findall(".//s:text", ns))
        info["image_count"] = len(root.findall(".//s:image", ns))
        info["path_count"] = len(root.findall(".//s:path", ns))
        info["has_metadata"] = root.find("s:metadata", ns) is not None
        for g in root.iter():
            gid = g.attrib.get("id", "")
            if gid.startswith("layer-"):
                info["layers"].append(gid)
        for el in root.iter():
            eid = el.attrib.get("id", "")
            if eid.startswith("entity-"):
                info["entity_ids"].append(eid[7:])
            if eid.startswith("conn-"):
                info["conn_ids"].append(eid[5:])
        info["marker_end"] = raw.count("marker-end=")
        info["marker_start"] = raw.count("marker-start=")
        info["chart_marks"] = raw.count("chart-mark")
        info["phase_edges"] = raw.count('data-kind="sequence"') + raw.count('data-kind="dependency"')
        for m in re.finditer(r'data-value="([-+0-9.eE]+)"', raw):
            try:
                info["chart_values"].append(float(m.group(1)))
            except ValueError:
                pass
        for t in root.findall(".//s:text", ns):
            txt = "".join(t.itertext())
            if has_cjk(txt):
                info["cjk_text_count"] += 1
            # A mixed CJK+Latin string must be split into at least two tspan
            # runs with different font families; otherwise a CJK-only font
            # renders the Latin part as boxes (and vice versa).
            has_latin = any(c.isascii() and c.isalnum() for c in txt)
            if has_cjk(txt) and has_latin:
                info["mixed_text_count"] += 1
                fams = {ts.attrib.get("font-family", "") for ts in t.findall(".//s:tspan", ns)}
                if len(fams) < 2:
                    info["mixed_text_bad"] += 1
                    if len(info["mixed_text_examples"]) < 5:
                        info["mixed_text_examples"].append(txt[:60])
    except Exception as exc:
        info["error"] = str(exc)
    return info


def _pdf_info(pdf_path: Path):
    info = {"ok": False, "pages": 0, "page_mm": None, "text_chars": 0,
            "fonts": [], "fonts_embedded": None, "text_extract_ok": False,
            "engine": "", "error": ""}
    try:
        import fitz
        doc = fitz.open(pdf_path)
        info["ok"] = True
        info["pages"] = doc.page_count
        if doc.page_count:
            r = doc[0].rect
            info["page_mm"] = [round(r.width / 72 * 25.4, 2), round(r.height / 72 * 25.4, 2)]
            text = doc[0].get_text("text")
            info["text_chars"] = len(text)
            info["text_extract_ok"] = len(text.strip()) > 0
            info["sample_text"] = text[:500]
            for f in doc[0].get_fonts(full=True):
                info["fonts"].append({"xref": f[0], "ext": f[1], "type": f[2],
                                      "basefont": f[3], "encoding": f[5] if len(f) > 5 else ""})
        doc.close()
        info["engine"] = "pymupdf"
    except Exception as exc:
        info["error"] = str(exc)
    # pdffonts gives the authoritative embedded flag
    if _which("pdffonts"):
        rc, out, _ = _run(["pdffonts", str(pdf_path)])
        if rc == 0:
            emb = []
            for line in out.splitlines()[2:]:
                cols = line.split()
                if len(cols) >= 4:
                    emb.append({"name": cols[0], "type": cols[1], "emb": cols[-3] if len(cols) >= 4 else "?",
                                "line": line})
            info["pdffonts"] = emb
            info["fonts_embedded"] = all(str(e.get("emb", "")).startswith("yes") or e.get("emb") == "yes"
                                         for e in emb) if emb else None
    if info["fonts_embedded"] is None:
        try:
            raw = pdf_path.read_bytes()
            info["fonts_embedded"] = raw.count(b"/FontFile2") + raw.count(b"/FontFile3") > 0
            info["embedded_scan"] = "byte-scan"
        except Exception:
            pass
    return info


def _png_info(png_path: Path, expect_px=None, expect_dpi=None):
    info = {"ok": False, "width": None, "height": None, "dpi": None,
            "mode": None, "ink_ratio": None, "error": ""}
    try:
        from PIL import Image
        im = Image.open(png_path)
        info.update(ok=True, width=im.width, height=im.height, mode=im.mode)
        dpi = im.info.get("dpi")
        if dpi:
            info["dpi"] = [round(float(dpi[0]), 2), round(float(dpi[1]), 2)]
        # ink coverage
        try:
            small = im.convert("L")
            small.thumbnail((400, 400))
            px = list(small.getdata())
            info["ink_ratio"] = round(sum(1 for v in px if v < 250) / max(1, len(px)), 4)
        except Exception:
            pass
        if expect_px:
            info["expected_px"] = expect_px
            info["size_ok"] = abs(im.width - expect_px[0]) <= 2 and abs(im.height - expect_px[1]) <= 2
        if expect_dpi:
            info["dpi_ok"] = bool(dpi) and abs(float(dpi[0]) - expect_dpi) <= 1.5
    except Exception as exc:
        info["error"] = str(exc)
    return info


def _set_png_dpi(path: Path, dpi: int):
    try:
        from PIL import Image
        im = Image.open(path)
        im.save(path, dpi=(dpi, dpi))
        return True
    except Exception:
        return False


def _try_cairosvg(svg: Path, pdf: Path | None, png: Path | None, dpi: int):
    try:
        import cairosvg
    except Exception as exc:
        return {"backend": "cairosvg", "ok": False, "error": f"not installed: {exc}"}
    res = {"backend": "cairosvg", "ok": True, "pdf": False, "png": False}
    if pdf is not None:
        try:
            cairosvg.svg2pdf(url=str(svg), write_to=str(pdf))
            res["pdf"] = True
        except Exception as exc:
            res["ok"] = False; res["pdf_error"] = str(exc)
    if png is not None:
        try:
            cairosvg.svg2png(url=str(svg), write_to=str(png), dpi=dpi)
            res["png"] = True
        except Exception as exc:
            res["ok"] = False; res["png_error"] = str(exc)
    return res


def _try_rsvg(svg: Path, pdf: Path | None, png: Path | None, dpi: int):
    exe = _which("rsvg-convert")
    if not exe:
        return {"backend": "rsvg-convert", "ok": False, "error": "not installed"}
    res = {"backend": "rsvg-convert", "ok": True, "pdf": False, "png": False}
    if pdf is not None:
        rc, out, err = _run([exe, "-f", "pdf", "-o", str(pdf), str(svg)])
        res["pdf"] = rc == 0 and pdf.exists()
        if not res["pdf"]:
            res["pdf_error"] = err[-400:]
    if png is not None:
        rc, out, err = _run([exe, "-f", "png", "-d", str(dpi), "-p", str(dpi),
                             "-o", str(png), str(svg)])
        res["png"] = rc == 0 and png.exists()
        if not res["png"]:
            res["png_error"] = err[-400:]
    res["ok"] = (pdf is None or res["pdf"]) and (png is None or res["png"])
    return res


def _try_inkscape(svg: Path, pdf: Path | None, png: Path | None, dpi: int):
    exe = _which("inkscape")
    if not exe:
        return {"backend": "inkscape", "ok": False, "error": "not installed"}
    res = {"backend": "inkscape", "ok": True, "pdf": False, "png": False}
    if pdf is not None:
        rc, _, err = _run([exe, str(svg), "--export-type=pdf", f"--export-filename={pdf}"])
        res["pdf"] = rc == 0 and pdf.exists()
        if not res["pdf"]:
            res["pdf_error"] = err[-300:]
    if png is not None:
        rc, _, err = _run([exe, str(svg), "--export-type=png",
                           f"--export-filename={png}", f"--export-dpi={dpi}"])
        res["png"] = rc == 0 and png.exists()
        if not res["png"]:
            res["png_error"] = err[-300:]
    res["ok"] = (pdf is None or res["pdf"]) and (png is None or res["png"])
    return res


def _try_soffice(svg: Path, pdf: Path | None, outdir: Path):
    exe = _which("soffice") or _which("libreoffice")
    if not exe or pdf is None:
        return {"backend": "libreoffice", "ok": False, "error": "not installed"}
    rc, _, err = _run([exe, "--headless", "--convert-to", "pdf",
                       "--outdir", str(outdir), str(svg)], timeout=180)
    produced = outdir / (svg.stem + ".pdf")
    if produced.exists() and produced != pdf:
        shutil.move(str(produced), str(pdf))
    ok = rc == 0 and pdf.exists()
    return {"backend": "libreoffice", "ok": ok, "pdf": ok,
            "error": "" if ok else err[-300:]}


def _try_chromium(svg: Path, pdf: Path | None):
    exe = None
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        exe = _which(name)
        if exe:
            break
    if not exe or pdf is None:
        return {"backend": "chromium", "ok": False, "error": "not installed"}
    rc, _, err = _run([exe, "--headless", "--disable-gpu", "--no-sandbox",
                       f"--print-to-pdf={pdf}", "--no-pdf-header-footer",
                       f"file://{svg.resolve()}"], timeout=120)
    ok = rc == 0 and pdf.exists()
    return {"backend": "chromium", "ok": ok, "pdf": ok,
            "error": "" if ok else err[-300:]}


def _pdf_to_png(pdf: Path, png: Path, dpi: int):
    if _which("pdftoppm"):
        rc, _, err = _run(["pdftoppm", "-png", "-r", str(dpi), "-singlefile",
                           str(pdf), str(png.with_suffix(""))])
        if rc == 0 and png.exists():
            return {"backend": "pdftoppm", "ok": True}
    try:
        import fitz
        doc = fitz.open(pdf)
        pix = doc[0].get_pixmap(dpi=dpi)
        pix.save(str(png))
        doc.close()
        return {"backend": "pymupdf-raster", "ok": True}
    except Exception as exc:
        return {"backend": "pdftoppm/pymupdf", "ok": False, "error": str(exc)}


def export_all(svg_path: Path, out_dir: Path, plan: dict, canvas: dict,
               want_pdf=True, want_png=True, want_tiff=False, dpi=None):
    # Both preview formats are always attempted: a missing backend is reported,
    # never silently skipped.
    out_dir.mkdir(parents=True, exist_ok=True)
    dpi = int(dpi or canvas.get("dpi") or 300)
    pdf_path = out_dir / "figure.pdf"
    png_path = out_dir / "figure.png"
    tif_path = out_dir / "figure.tiff"
    attempts = []
    pdf_ok = pdf_path.exists() and pdf_path.stat().st_size > 1000
    png_ok = png_path.exists() and png_path.stat().st_size > 1000
    if want_pdf and not pdf_ok:
        for fn in (_try_cairosvg, _try_rsvg, _try_inkscape):
            r = fn(svg_path, pdf_path, None, dpi)
            attempts.append(r)
            if r.get("pdf"):
                pdf_ok = True
                break
        if not pdf_ok:
            r = _try_soffice(svg_path, pdf_path, out_dir)
            attempts.append(r); pdf_ok = r.get("pdf", False)
        if not pdf_ok:
            r = _try_chromium(svg_path, pdf_path)
            attempts.append(r); pdf_ok = r.get("pdf", False)
    if want_png and not png_ok:
        for fn in (_try_cairosvg, _try_rsvg, _try_inkscape):
            r = fn(svg_path, None, png_path, dpi)
            attempts.append(r)
            if r.get("png"):
                png_ok = True
                break
        if not png_ok and pdf_ok:
            r = _pdf_to_png(pdf_path, png_path, dpi)
            attempts.append(r); png_ok = r.get("ok", False)
    if png_ok:
        _set_png_dpi(png_path, dpi)
    if want_tiff and png_ok:
        try:
            from PIL import Image
            Image.open(png_path).convert("RGB").save(tif_path, dpi=(dpi, dpi))
        except Exception:
            pass
    return {"attempts": attempts, "pdf": pdf_path if pdf_ok else None,
            "png": png_path if png_ok else None, "tiff": tif_path if tif_path.exists() else None,
            "dpi": dpi}


def verify_exports(svg_path, pdf_path, png_path, plan, canvas, dpi):
    sv = _svg_info(Path(svg_path))
    checks = []
    def chk(code, ok, detail="", severity="fail"):
        checks.append({"code": code, "status": "pass" if ok else severity, "detail": detail})
    chk("SVG-PARSE", sv["parsed"], sv.get("error", ""))
    chk("SVG-TEXT", sv["text_count"] > 0, f"{sv['text_count']} text elements")
    chk("SVG-NO-RASTER", sv["image_count"] == 0, f"{sv['image_count']} <image> elements")
    chk("SVG-LAYERS", len(sv["layers"]) >= 3, ", ".join(sv["layers"]))
    chk("SVG-METADATA", sv["has_metadata"], "SIR metadata block present")
    generated = bool(plan.get("entities") or plan.get("chart"))
    if sv["mixed_text_count"] and generated:
        chk("SVG-MIXED-TEXT-RUNS", sv["mixed_text_bad"] == 0,
            f"{sv['mixed_text_count']} mixed CJK+Latin strings, "
            f"{sv['mixed_text_bad']} without per-script tspans"
            + (f": {sv['mixed_text_examples']}" if sv["mixed_text_bad"] else ""))
    ent_ids = [e["id"] for e in plan["entities"]]
    missing_ids = [i for i in ent_ids if i not in sv["entity_ids"]]
    chk("SVG-ENTITY-IDS", not missing_ids, f"missing: {missing_ids[:8]}")
    conn_ids = [c["id"] for c in plan["connections"]]
    missing_c = [i for i in conn_ids if i not in sv["conn_ids"]]
    chk("SVG-CONNECTION-IDS", not missing_c, f"missing: {missing_c[:8]}")
    flow_n = sum(1 for c in plan["connections"]
                 if c["kind"] not in ("physical", "tube"))
    chk("SVG-ARROWHEADS", sv["marker_end"] >= flow_n,
        f"{sv['marker_end']} marker-end for {flow_n} directed connections")
    chk("SVG-NO-START-ARROWS", sv["marker_start"] == 0,
        f"{sv['marker_start']} marker-start (direction ambiguity)")
    # route phase arrows (sequence + dependencies)
    if plan.get("phases"):
        expected_phase = max(0, len(plan["phases"]) - 1) + \
            sum(len(p.get("depends_on") or []) for p in plan["phases"])
        chk("SVG-PHASE-ARROWS", sv["phase_edges"] >= expected_phase,
            f"{sv['phase_edges']} phase arrows for {expected_phase} expected")
    # chart data mapping
    chart = plan.get("chart") or {}
    if chart.get("type"):
        rows = (plan.get("data") or {}).get("rows") or []
        cols = (plan.get("data") or {}).get("columns") or []
        expected = []
        for s in chart.get("series") or []:
            col = s.get("column")
            if col not in cols:
                continue
            j = cols.index(col)
            for r in rows:
                if j < len(r):
                    val = _cell_num(r[j])
                    if val is not None:
                        expected.append(val)
        chk("SVG-CHART-MARKS", sv["chart_marks"] >= len(expected),
            f"{sv['chart_marks']} chart marks for {len(expected)} source values")
        vals = sorted(sv["chart_values"])
        exp = sorted(expected)
        ok_vals = len(vals) == len(exp) and all(abs(a - b) < 1e-6 for a, b in zip(vals, exp))
        chk("SVG-CHART-VALUES", ok_vals,
            f"scanned {vals}; expected {exp}" if not ok_vals else f"{len(vals)} values match the table")
    out = {"svg": sv, "checks": checks,
           "pdf": None, "png": None}
    if pdf_path and Path(pdf_path).exists():
        pi = _pdf_info(Path(pdf_path))
        out["pdf"] = pi
        page_ok = bool(pi.get("page_mm")) and abs(pi["page_mm"][0] - canvas["canvas_mm"][0]) <= 1.0 \
            and abs(pi["page_mm"][1] - canvas["canvas_mm"][1]) <= 1.0
        chk("PDF-PAGE-SIZE", page_ok, f"page {pi.get('page_mm')} mm vs canvas {canvas['canvas_mm']}")
        chk("PDF-TEXT", pi.get("text_extract_ok"), f"{pi.get('text_chars', 0)} chars extractable")
        chk("PDF-EMBEDDED", bool(pi.get("fonts_embedded")),
            f"fonts={[f.get('basefont') for f in pi.get('fonts', [])][:5]}")
        if sv.get("cjk_text_count"):
            has_cjk_font = any(any(k in str(f.get("basefont", "")).lower()
                                   for k in ("cjk", "droid", "han", "hei", "song", "yahei", "noto"))
                               for f in pi.get("fonts", []))
            sample_raw = pi.get("sample_text") or ""
            extracted_cjk = any(ord(c) > 0x2E80 for c in sample_raw)
            # A ToUnicode-mapped extraction of the CJK text is the strongest
            # proof that the glyphs were embedded and mapped, even when cairo
            # names its subset "CairoFont".
            chk("PDF-CJK-FONT", has_cjk_font or (extracted_cjk and pi.get("text_extract_ok")),
                f"CJK text present ({sv['cjk_text_count']} runs); fonts={[f.get('basefont') for f in pi.get('fonts', [])]}"
                + ("; CJK extracted" if extracted_cjk else ""))
            if sv.get("mixed_text_count") and generated:
                base = " ".join(str(f.get("basefont", "")).lower() for f in pi.get("fonts", []))
                has_latin_font = any(k in base for k in
                                     ("dejavu", "liberation", "arial", "helvet",
                                      "noto sans", "nimbus", "cairofont"))
                cjk_font_ok = has_cjk_font or extracted_cjk
                chk("PDF-MIXED-FONTS", cjk_font_ok and has_latin_font,
                    f"mixed CJK+Latin text needs both faces embedded; fonts={[f.get('basefont') for f in pi.get('fonts', [])]}")
            # text extraction is the strongest proof that glyphs are mapped
            from common import norm_text
            labels = [e["label"] for e in plan["entities"]][:12]
            sample = norm_text(sample_raw)
            found = sum(1 for l in labels if l and norm_text(l)[:8] in sample)
            chk("PDF-LABELS-EXTRACTABLE", found >= max(1, int(0.5 * len(labels))) or not labels,
                f"{found}/{len(labels)} entity labels found in normalized extracted text")
    else:
        chk("PDF-PRESENT", False, "no PDF produced")
    if png_path and Path(png_path).exists():
        expect = [canvas["width_px"], canvas["height_px"]]
        pi = _png_info(Path(png_path), expect, dpi)
        out["png"] = pi
        chk("PNG-SIZE", pi.get("size_ok"), f"{pi.get('width')}x{pi.get('height')} vs expected {expect}")
        chk("PNG-DPI", pi.get("dpi_ok"), f"dpi={pi.get('dpi')} expected {dpi}")
        chk("PNG-INK", (pi.get("ink_ratio") or 0) > 0.002, f"ink ratio {pi.get('ink_ratio')}")
    else:
        chk("PNG-PRESENT", False, "no PNG produced")
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    return {**out, "checks": checks, "pass": len(checks) - len(fails) - len(warns),
            "warn": len(warns), "fail": len(fails),
            "status": "pass" if not fails else "fail",
            "critical_failures": len(fails),
            "fonts": discover_fonts()}
