#!/usr/bin/env python3
"""Case intake: inventory, source extraction with stable spans, table capture,
materials digest, and a conservative draft plan for the agent to curate.

The extractor never invents content. Every candidate carries the span id and
an exact quote copied from the source. Candidates that cannot be anchored are
listed separately and are NOT placed in the draft.
"""
from __future__ import annotations

import csv
import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from common import (ensure_dir, has_cjk, norm_text, read_json, rel, sha256_file,
                    write_json, write_text)
from ir import normalize_plan

TEXT_EXT = {".txt", ".md", ".markdown", ".rst", ".log", ".tex", ".yaml", ".yml"}
TABLE_EXT = {".csv", ".tsv"}
OFFICE_EXT = {".docx", ".xlsx", ".pptx"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
PDF_EXT = {".pdf"}
SVG_EXT = {".svg"}


def _safe_read_text(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except Exception:
            continue
    return ""


def _split_paragraphs(text: str):
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n+", text)
    out = []
    for b in blocks:
        b = b.strip("\n")
        if b.strip():
            out.append(b.strip())
    return out


def _blocks_from_text(text: str, max_chars=1800):
    """Split into digestible spans: paragraphs, then long paragraphs by line."""
    out = []
    for para in _split_paragraphs(text):
        if len(para) <= max_chars:
            out.append(para)
            continue
        cur = []
        size = 0
        for line in para.splitlines():
            if size + len(line) > max_chars and cur:
                out.append("\n".join(cur)); cur, size = [], 0
            cur.append(line); size += len(line) + 1
        if cur:
            out.append("\n".join(cur))
    return out


def _ocr_image(png_path: Path) -> str:
    """OCR a raster with pytesseract, else the tesseract CLI. "" when unavailable."""
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
        text = pytesseract.image_to_string(Image.open(png_path), lang="eng+chi_sim")
        if text and text.strip():
            return text.strip()
    except Exception:
        pass
    exe = shutil.which("tesseract")
    if not exe:
        return ""
    for langs in ("eng+chi_sim", "eng", "chi_sim"):
        try:
            p = subprocess.run([exe, str(png_path), "stdout", "-l", langs],
                               capture_output=True, text=True, timeout=180)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip()
        except Exception:
            continue
    return ""


def _merge_blocks(blocks):
    """Merge adjacent line/paragraph blocks into readable paragraph spans."""
    out = []
    for b in blocks:
        if out:
            p = out[-1]
            gap = b["bbox"][1] - p["bbox"][3]
            x_overlap = min(p["bbox"][2], b["bbox"][2]) - max(p["bbox"][0], b["bbox"][0])
            min_w = min(p["bbox"][2] - p["bbox"][0], b["bbox"][2] - b["bbox"][0])
            if (-2.0 <= gap <= 9.0 and x_overlap > 0.55 * max(min_w, 1)
                    and len(p["text"]) + len(b["text"]) <= 1400):
                a, c = p["text"].rstrip(), b["text"].lstrip()
                sep = "" if (has_cjk(a[-1:]) or has_cjk(c[:1])) else " "
                p["text"] = a + sep + c
                p["bbox"] = [min(p["bbox"][0], b["bbox"][0]),
                             min(p["bbox"][1], b["bbox"][1]),
                             max(p["bbox"][2], b["bbox"][2]),
                             max(p["bbox"][3], b["bbox"][3])]
                continue
        out.append(dict(b))
    return out


def _page_blocks(page, width):
    """Text blocks in reading order: two columns left-then-right when detected."""
    try:
        raw = page.get_text("blocks") or []
    except Exception:
        raw = []
    blocks = []
    for b in raw:
        if len(b) < 5:
            continue
        txt = str(b[4] or "").strip()
        if not txt:
            continue
        blocks.append({"bbox": [round(float(b[0]), 1), round(float(b[1]), 1),
                                round(float(b[2]), 1), round(float(b[3]), 1)],
                       "text": txt})
    if not blocks:
        return [], "one"
    left = [b for b in blocks if b["bbox"][2] <= width * 0.55]
    right = [b for b in blocks if b["bbox"][0] >= width * 0.45]
    wide = [b for b in blocks if b["bbox"][0] < width * 0.45 and b["bbox"][2] > width * 0.55]
    two_col = len(left) >= 2 and len(right) >= 2 and len(wide) <= max(2, len(blocks) // 4)
    if two_col:
        # Full-width blocks (title, figure caption) are kept, in vertical order,
        # before the column streams; columns are read left column then right.
        wide_sorted = _merge_blocks(sorted(wide, key=lambda b: (b["bbox"][1], b["bbox"][0])))
        ordered = (wide_sorted
                   + _merge_blocks(sorted(left, key=lambda b: (b["bbox"][1], b["bbox"][0])))
                   + _merge_blocks(sorted(right, key=lambda b: (b["bbox"][1], b["bbox"][0]))))
        return ordered, "two"
    return _merge_blocks(sorted(blocks, key=lambda b: (b["bbox"][1], b["bbox"][0]))), "one"


def _pdf_extract(path: Path, doc_rel: str, spans, tables, assets_dir, inventory):
    info = {"path": doc_rel, "kind": "pdf", "pages": 0, "chars": 0,
            "tables": 0, "images": 0, "parser": "", "error": "",
            "ocr_pages": 0}
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(path)
        info["pages"] = doc.page_count
        info["parser"] = f"pymupdf {fitz.VersionBind if hasattr(fitz,'VersionBind') else ''}".strip()
        for pno in range(doc.page_count):
            page = doc[pno]
            width = float(page.rect.width) or 612.0
            page_blocks, columns = _page_blocks(page, width)
            text = "\n\n".join(b["text"] for b in page_blocks)
            info["chars"] += len(text)
            for bi, b in enumerate(page_blocks, 1):
                spans.append({"span": "", "doc": doc_rel, "page": pno + 1,
                              "block": f"p{pno+1}b{bi}", "kind": "paragraph",
                              "text": b["text"], "bbox": b["bbox"],
                              "columns": columns})
            # No text layer (or almost none): render the page and OCR it.
            if len(text.strip()) < 20:
                ocr_text = ""
                info["ocr_attempted"] = True
                try:
                    pix = page.get_pixmap(dpi=200)
                    png = assets_dir / f"{Path(doc_rel).stem}-p{pno+1}.png"
                    pix.save(str(png))
                    ocr_text = _ocr_image(png)
                except Exception as exc:
                    info["error"] = (info["error"] + f"; ocr render: {exc}").strip("; ")
                if ocr_text:
                    info["ocr_pages"] += 1
                    spans.append({"span": "", "doc": doc_rel, "page": pno + 1,
                                  "block": f"p{pno+1}ocr", "kind": "ocr",
                                  "text": ocr_text, "ocr": True})
                elif "ocr_unavailable" not in info["error"]:
                    info["error"] = (info["error"] + "; ocr_unavailable").strip("; ")
            # tables
            try:
                found = page.find_tables()
                for t in getattr(found, "tables", []) or []:
                    try:
                        rows = t.extract()
                    except Exception:
                        continue
                    rows = [[("" if c is None else str(c).strip()) for c in r] for r in rows]
                    rows = [r for r in rows if any(c for c in r)]
                    if len(rows) >= 2 and len(rows[0]) >= 2:
                        tables.append({"table_id": f"T{len(tables)+1:04d}", "doc": doc_rel,
                                       "page": pno + 1, "rows": rows,
                                       "columns": rows[0], "n_rows": len(rows) - 1,
                                       "n_cols": len(rows[0])})
                        info["tables"] += 1
            except Exception:
                pass
            # images (reference only; not part of the text evidence)
            try:
                imgs = page.get_images(full=True)
                info["images"] += len(imgs)
            except Exception:
                pass
        doc.close()
    except Exception as exc:
        info["error"] = f"pymupdf: {exc}"
        # fallback: pdftotext
        try:
            import subprocess
            p = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                               capture_output=True, text=True, timeout=60)
            if p.returncode == 0 and p.stdout.strip():
                info["parser"] = "pdftotext"
                info["chars"] = len(p.stdout)
                for bi, b in enumerate(_blocks_from_text(p.stdout), 1):
                    spans.append({"span": "", "doc": doc_rel, "page": None,
                                  "block": f"p?b{bi}", "kind": "paragraph", "text": b})
        except Exception as exc2:
            info["error"] += f"; pdftotext: {exc2}"
    return info


def _docx_extract(path, doc_rel, spans, inventory):
    info = {"path": doc_rel, "kind": "docx", "chars": 0, "parser": "", "error": ""}
    text = ""
    try:
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        text = "\n\n".join(parts)
        info["parser"] = "python-docx"
    except Exception:
        try:
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>", "\n\n", xml)
            xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
            text = re.sub(r"<[^>]+>", "", xml)
            text = re.sub(r"\n{3,}", "\n\n", text)
            info["parser"] = "zip-xml"
        except Exception as exc:
            info["error"] = str(exc)
    info["chars"] = len(text)
    for bi, b in enumerate(_blocks_from_text(text), 1):
        spans.append({"span": "", "doc": doc_rel, "page": None,
                      "block": f"b{bi}", "kind": "paragraph", "text": b})
    return info


def _pptx_extract(path, doc_rel, spans, inventory):
    info = {"path": doc_rel, "kind": "pptx", "chars": 0, "parser": "", "error": ""}
    text = ""
    try:
        from pptx import Presentation
        prs = Presentation(path)
        parts = []
        for si, slide in enumerate(prs.slides, 1):
            for sh in slide.shapes:
                if getattr(sh, "has_text_frame", False) and sh.text.strip():
                    parts.append(f"[slide {si}] {sh.text.strip()}")
        text = "\n\n".join(parts)
        info["parser"] = "python-pptx"
    except Exception:
        try:
            with zipfile.ZipFile(path) as z:
                xmls = sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
                parts = []
                for n in xmls:
                    x = z.read(n).decode("utf-8", "ignore")
                    x = re.sub(r"</a:p>", "\n", x)
                    t = re.sub(r"<[^>]+>", "", x)
                    parts.append(t)
                text = "\n\n".join(parts)
                info["parser"] = "zip-xml"
        except Exception as exc:
            info["error"] = str(exc)
    info["chars"] = len(text)
    for bi, b in enumerate(_blocks_from_text(text), 1):
        spans.append({"span": "", "doc": doc_rel, "page": None,
                      "block": f"b{bi}", "kind": "paragraph", "text": b})
    return info


def _xlsx_to_tables(path, doc_rel, tables, inventory):
    info = {"path": doc_rel, "kind": "xlsx", "chars": 0, "tables": 0,
            "parser": "", "error": ""}
    sheets = []
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        for ws in wb.worksheets:
            rows = [[("" if c is None else str(c).strip()) for c in r]
                    for r in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(c for c in r)]
            if rows:
                sheets.append((ws.title, rows))
        info["parser"] = "openpyxl"
    except Exception:
        try:
            with zipfile.ZipFile(path) as z:
                shared = []
                if "xl/sharedStrings.xml" in z.namelist():
                    sx = z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
                    shared = [re.sub(r"<[^>]+>", "", m) for m in
                              re.findall(r"<si>(.*?)</si>", sx, re.S)]
                wb = z.read("xl/workbook.xml").decode("utf-8", "ignore")
                names = re.findall(r'<sheet[^>]*name="([^"]+)"', wb)
                sheet_files = sorted(n for n in z.namelist()
                                     if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
                for si, n in enumerate(sheet_files):
                    x = z.read(n).decode("utf-8", "ignore")
                    rows = []
                    for rm in re.findall(r"<row[^>]*>(.*?)</row>", x, re.S):
                        cells = []
                        for cm in re.findall(r"<c[^>]*?(?:t=\"(\w+)\")?[^>]*>(.*?)</c>", rm, re.S):
                            typ, body = cm
                            v = re.search(r"<v>(.*?)</v>", body, re.S)
                            val = v.group(1) if v else re.sub(r"<[^>]+>", "", body)
                            if typ == "s" and val.isdigit() and int(val) < len(shared):
                                val = shared[int(val)]
                            cells.append(str(val).strip())
                        if any(cells):
                            rows.append(cells)
                    if rows:
                        sheets.append((names[si] if si < len(names) else f"Sheet{si+1}", rows))
                info["parser"] = "zip-xml"
        except Exception as exc:
            info["error"] = str(exc)
    for title, rows in sheets:
        if len(rows) >= 2 and len(rows[0]) >= 2:
            tables.append({"table_id": f"T{len(tables)+1:04d}", "doc": doc_rel,
                           "page": None, "sheet": title,
                           "rows": rows, "columns": rows[0],
                           "n_rows": len(rows) - 1, "n_cols": len(rows[0])})
            info["tables"] += 1
            info["chars"] += sum(len(str(c)) for r in rows for c in r)
    return info


def _table_file(path, doc_rel, tables):
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        text = _safe_read_text(path)
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        rows = [[str(c).strip() for c in r] for r in rows if any(str(c).strip() for c in r)]
        if len(rows) >= 2:
            tables.append({"table_id": f"T{len(tables)+1:04d}", "doc": doc_rel,
                           "page": None, "rows": rows, "columns": rows[0],
                           "n_rows": len(rows) - 1, "n_cols": len(rows[0])})
            return {"path": doc_rel, "kind": "table", "chars": len(text),
                    "tables": 1, "parser": "csv", "error": ""}
    except Exception as exc:
        return {"path": doc_rel, "kind": "table", "chars": 0, "tables": 0,
                "parser": "csv", "error": str(exc)}
    return {"path": doc_rel, "kind": "table", "chars": 0, "tables": 0,
            "parser": "csv", "error": "no table rows"}


def _json_extract(path, doc_rel, spans, tables):
    info = {"path": doc_rel, "kind": "json", "chars": 0, "tables": 0,
            "parser": "json", "error": ""}
    try:
        data = read_json(path)
        info["chars"] = len(json.dumps(data, ensure_ascii=False))
        # tabular JSON: list of dicts or dict of lists
        rows = None
        if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
            cols = list(data[0].keys())
            rows = [cols] + [[str(r.get(c, "")) for c in cols] for r in data]
        elif isinstance(data, dict):
            dicts = [v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
            if dicts:
                d0 = dicts[0]
                cols = list(d0[0].keys())
                rows = [cols] + [[str(r.get(c, "")) for c in cols] for r in d0]
            elif all(isinstance(v, list) for v in data.values()):
                cols = list(data.keys())
                n = max(len(v) for v in data.values())
                rows = [cols] + [[str(data[c][i]) if i < len(data[c]) else "" for c in cols]
                                 for i in range(n)]
        if rows and len(rows) >= 2:
            tables.append({"table_id": f"T{len(tables)+1:04d}", "doc": doc_rel,
                           "page": None, "rows": rows, "columns": rows[0],
                           "n_rows": len(rows) - 1, "n_cols": len(rows[0])})
            info["tables"] = 1
        info["text"] = json.dumps(data, ensure_ascii=False)[:4000]
    except Exception as exc:
        info["error"] = str(exc)
    return info


_DESCRIPTOR_NAMES = {"case.json", "task.md", "TASK.md", "task.txt"}


def inventory_files(input_dir: Path):
    items, docs = [], []
    for p in sorted(input_dir.rglob("*")):
        if not p.is_file():
            continue
        if any(part.startswith(".") for part in p.parts):
            continue
        # case.json / task.md describe the work; they are not source material.
        if p.parent == input_dir and p.name in _DESCRIPTOR_NAMES:
            continue
        suffix = p.suffix.lower()
        kind = ("pdf" if suffix in PDF_EXT else "table" if suffix in TABLE_EXT
                else "office" if suffix in OFFICE_EXT else "svg" if suffix in SVG_EXT
                else "text" if suffix in TEXT_EXT else "image" if suffix in IMAGE_EXT
                else "other")
        rec = {"path": rel(p, input_dir), "abs": str(p), "kind": kind,
               "suffix": suffix, "bytes": p.stat().st_size}
        items.append(rec)
        if kind != "image" or suffix in SVG_EXT:
            docs.append(rec)
    return items, docs


def extract_all(input_dir: Path, work_dir: Path):
    ensure_dir(work_dir)
    assets_dir = ensure_dir(work_dir / "assets")
    items, docs = inventory_files(input_dir)
    spans, tables, inventory = [], [], []
    for rec in items:
        p = Path(rec["abs"]); relp = rec["path"]; suffix = rec["suffix"]
        if rec["kind"] == "pdf":
            info = _pdf_extract(p, relp, spans, tables, assets_dir, inventory)
        elif suffix == ".docx":
            info = _docx_extract(p, relp, spans, inventory)
        elif suffix == ".pptx":
            info = _pptx_extract(p, relp, spans, inventory)
        elif suffix == ".xlsx":
            info = _xlsx_to_tables(p, relp, tables, inventory)
        elif rec["kind"] == "table":
            info = _table_file(p, relp, tables)
        elif rec["kind"] == "json":
            info = _json_extract(p, relp, spans, tables)
        elif suffix in TEXT_EXT:
            text = _safe_read_text(p)
            info = {"path": relp, "kind": "text", "chars": len(text),
                    "parser": "plain", "error": ""}
            for bi, b in enumerate(_blocks_from_text(text), 1):
                spans.append({"span": "", "doc": relp, "page": None,
                              "block": f"b{bi}", "kind": "paragraph", "text": b})
        elif suffix in SVG_EXT:
            info = {"path": relp, "kind": "svg", "chars": p.stat().st_size,
                    "parser": "raw", "error": "", "edit_source": True}
            try:
                raw = _safe_read_text(p)
                texts = re.findall(r">([^<>]{2,200})<", raw)
                if texts:
                    spans.append({"span": "", "doc": relp, "page": None,
                                  "block": "svg-text", "kind": "figure_text",
                                  "text": " | ".join(t.strip() for t in texts if t.strip())})
            except Exception:
                pass
        elif rec["kind"] == "image":
            text = _ocr_image(p)
            info = {"path": relp, "kind": "image", "chars": len(text),
                    "parser": "ocr" if text else "none",
                    "error": "" if text else "raster image: no text layer; OCR unavailable"}
            if text:
                spans.append({"span": "", "doc": relp, "page": None,
                              "block": "img-ocr", "kind": "ocr", "text": text,
                              "ocr": True})
        else:
            info = {"path": relp, "kind": "other", "chars": 0, "parser": "none",
                    "error": "unsupported file type"}
        info["sha256"] = rec.get("sha256") or sha256_file(p)
        inventory.append(info)

    # assign stable span ids in document order
    for i, s in enumerate(spans, 1):
        s["span"] = f"S{i:04d}"
    # table spans are also evidence: one span per row
    for t in tables:
        t["row_spans"] = []
        for ri, row in enumerate(t["rows"][1:], 1):
            txt = " | ".join(str(c) for c in row if str(c).strip())
            if not txt.strip():
                continue
            sp = {"span": "", "doc": t["doc"], "page": t.get("page"),
                  "block": f"{t['table_id']}r{ri}", "kind": "table_row",
                  "text": txt, "table_id": t["table_id"], "row": ri,
                  "columns": t["columns"], "values": row}
            t["row_spans"].append(len(spans) + 1)
            spans.append(sp)
    for i, s in enumerate(spans, 1):
        s["span"] = f"S{i:04d}"
    # fix table row span references after renumbering
    for t in tables:
        t["row_spans"] = [f"S{i:04d}" for i in t["row_spans"]]

    write_json(work_dir / "inventory.json", inventory)
    write_json(work_dir / "tables.json", {"tables": tables})
    with open(work_dir / "spans.jsonl", "w", encoding="utf-8") as fh:
        for s in spans:
            fh.write(json.dumps(s, ensure_ascii=False) + "\n")
    # per-table CSV for the agent / chart engine
    tdir = ensure_dir(work_dir / "tables")
    for t in tables:
        out = tdir / f"{t['table_id']}.csv"
        with open(out, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            for r in t["rows"]:
                w.writerow(r)

    digest = build_digest(input_dir, work_dir, items, inventory, spans, tables)
    write_text(work_dir / "materials_digest.md", digest)
    return {"inventory": inventory, "spans": spans, "tables": tables,
            "digest_path": str(work_dir / "materials_digest.md")}


def build_digest(input_dir, work_dir, items, inventory, spans, tables):
    lines = ["# Materials digest", ""]
    case = read_json(input_dir / "case.json", {}) or {}
    lines += [f"- Case: `{case.get('case_id', 'unknown')}` — {case.get('title', '')}",
              f"- Input root: `{input_dir}`",
              f"- Files: {len(items)}; source spans: {len(spans)}; tables: {len(tables)}",
              ""]
    task = ""
    for name in ("task.md", "TASK.md", "task.txt"):
        p = input_dir / name
        if p.exists():
            task = _safe_read_text(p)
            break
    if task:
        lines += ["## Task", "", task.strip()[:4000], ""]
    lines += ["## Inventory", ""]
    for info in inventory:
        extra = []
        if info.get("pages"):
            extra.append(f"{info['pages']} pages")
        if info.get("tables"):
            extra.append(f"{info['tables']} tables")
        if info.get("images"):
            extra.append(f"{info['images']} images")
        if info.get("error"):
            extra.append(f"NOTE: {info['error']}")
        lines.append(f"- `{info['path']}` ({info['kind']}; {', '.join(extra) or info.get('chars', 0)})")
    lines += ["", "## Tables", ""]
    if not tables:
        lines += ["_No machine-readable tables found._", ""]
    for t in tables:
        lines += [f"### {t['table_id']} — `{t['doc']}`"
                  + (f" p.{t['page']}" if t.get("page") else "")
                  + (f" sheet `{t['sheet']}`" if t.get("sheet") else ""),
                  "", "| # | " + " | ".join(str(c) for c in t["columns"]) + " |",
                  "|---|" + "---|" * len(t["columns"])]
        for ri, row in enumerate(t["rows"][1:], 1):
            lines.append(f"| {ri} | " + " | ".join(str(c) for c in row) + " |")
        lines.append("")
    lines += ["## Source spans (cite these ids and copy an exact quote)", ""]
    for s in spans:
        loc = f"`{s['doc']}`"
        if s.get("page"):
            loc += f" p.{s['page']}"
        lines.append(f"### {s['span']} · {loc} · {s.get('block', '')} · {s.get('kind', '')}")
        lines.append("")
        txt = s["text"]
        if len(txt) > 1200:
            txt = txt[:1200] + " …[truncated in digest; full text in spans.jsonl]"
        lines += ["> " + line for line in txt.splitlines()] if txt.strip() else ["> _(empty)_"]
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Conservative draft extraction
# ---------------------------------------------------------------------------
APPARATUS_WORDS = [
    "反应器", "反应釜", "烧瓶", "烧杯", "容器", "储罐", "储液罐", "罐", "泵",
    "阀门", "阀", "换热器", "冷凝器", "冷凝管", "色谱柱", "层析柱", "柱",
    "过滤器", "传感器", "探头", "检测器", "仪器", "分析仪", "搅拌器", "搅拌",
    "收集器", "收集瓶", "废液瓶", "进样", "取样", "注射泵", "蠕动泵", "管路",
    "管线", "管道", "三通", "温控", "水浴", "油浴", "加热", "冷却",
    "单元", "模块", "组件", "unit", "module",
    "reactor", "flask", "beaker", "vessel", "tank", "reservoir", "pump",
    "valve", "heat exchanger", "condenser", "column", "filter", "sensor",
    "detector", "instrument", "stirrer", "collector", "waste", "tubing",
    "manifold", "syringe", "chamber", "cell", "electrode", "water bath",
    "oil bath", "thermostat", "temperature controller", "waste bottle",
    "sample loop", "injection port", "mass spectrometer", "spectrometer",
    "photometer", "centrifuge", "incubator", "fermenter", "bioreactor",
]

STEP_RE = re.compile(r"^\s*(?:step\s*|步骤\s*)?(\d{1,2})\s*[.、)．:：\-]\s*(.{2,300})$",
                     re.IGNORECASE)
STEP_RE2 = re.compile(r"^\s*(?:step|步骤)\s*(\d{1,2})\s*[:：.\-]?\s*(.{2,300})$", re.IGNORECASE)
PHASE_RE = re.compile(r"(?:阶段|phase|stage|step)\s*([一二三四五六七八九十\d]{1,3})", re.IGNORECASE)
ARROW_RE = re.compile(r"(.{2,30}?)\s*(?:→|->|-->|⇒|—>|=>)\s*(.{2,30})")
# An apparatus name in running prose may contain spaces and an identifier
# ("反应釜 R1", "紫外检测器 D1"), so the capture classes allow internal
# whitespace. _match_entity() then resolves the fragment to a known entity.
_LBL = r"[\w一-鿿（）()\-\s]"
CONN_PATTERNS = [
    # (from, to)
    re.compile(r"(" + _LBL + r"{2,40}?)\s*(?:通过|经|由|经过)\s*"
               r"(?:管路|管线|管道|导管|软管)?\s*(?:连接|连|接|通)\s*(?:到|至|入|进)?\s*"
               r"(" + _LBL + r"{2,40})"),
    re.compile(r"(" + _LBL + r"{2,40}?)\s*"
               r"(?:连接到|连通到|接入|进入|流入到|流入|通入|导入|泵入|送入|输送|"
               r"添加|加入|排入|排出|流出|返回到|返回|回流到|回流|连接|连通)\s*"
               r"(?:到|至|入|进)?\s*(" + _LBL + r"{2,40})"),
    re.compile(r"([A-Za-z][\w\-]*(?: [A-Za-z][\w\-]*){0,4})\s+"
               r"(?:flows? into|enters|feeds|connects? to|is connected to|is attached to|"
               r"attaches to|is coupled to|leads to|drains? into|returns? to|"
               r"is fed into|is pumped into|was added to|is added to|"
               r"is transferred to|is injected into|is loaded into|is collected in|"
               r"empties into|discharges? into)\s+"
               r"([A-Za-z][\w\-]*(?: [A-Za-z][\w\-]*){0,4})", re.IGNORECASE),
    re.compile(r"from\s+([A-Za-z][\w\- ]{1,30}?)\s+to\s+([A-Za-z][\w\- ]{1,30})", re.IGNORECASE),
]
# These read "into the first vessel add the second": the second is the source.
CONN_PATTERNS_REV = [
    # "向 A 中通入 N2" / "向 A 中加入 B" — the added material flows into A.
    re.compile(r"(?:向|往|在)\s*(" + _LBL + r"{2,40}?)\s*(?:中|内)?\s*"
               r"(?:通入|加入|滴加|泵入|导入|注入|送入)\s*(" + _LBL + r"{2,40})"),
]
PASSIVE_PATTERNS = [
    # "反应釜 R1 的温度由恒温水浴 H1 控制" → H1 → R1 (control)
    re.compile(r"(" + _LBL + r"{2,40}?)\s*(?:由|被)\s*(" + _LBL + r"{2,40}?)\s*"
               r"(?:控制|调节|加热|冷却|恒温|加入|添加|提供|驱动|泵入|输送|照射)"),
    # English passive: "R1 was heated by the water bath H1" → H1 → R1
    re.compile(r"([A-Za-z][\w\- ]{1,40}?)\s+(?:is|was|were|are)\s+"
               r"(?:heated|cooled|controlled|driven|supplied|maintained|thermostatted)\s+by\s+"
               r"([A-Za-z][\w\- ]{1,40})", re.IGNORECASE),
]
PART_RE = re.compile(r"^\s*(?:[-•*·]|\d+[.)、])?\s*(?:名称|部件|器件|设备)?\s*[:]?\s*([^:：，,]{2,30}?)\s*[:：]\s*(.{0,120})$")
PAREN_PART_RE = re.compile(r"^\s*(?:[-•*·]|\d+[.)、])?\s*([\w一-鿿\- ]{2,30})\s*[（(]([^）)]{1,80})[）)]\s*$")

# Words/particles that commonly precede a component keyword in running prose but
# are not part of its name ("实验装置由反应釜 R1" → "反应釜 R1").
_PREFIX_CUTS = (
    "通过管路连接到", "通过管路连接", "通过管线连接到", "通过管线连接",
    "通过管道连接到", "通过管道连接", "用管路连接到", "连接到", "连接于",
    "连接", "接入", "流入到", "流入", "通入", "导入", "泵入", "送入",
    "输送", "排入", "排出", "流出", "返回", "回流", "添加", "加入",
    "经过", "经由", "通过", "由", "被", "经", "的",
    "以及", "包括", "含有", "组成", "装置由", "装置", "系统由", "系统",
    "实验中", "实验", "和", "与", "及", "、",
)
_ARTICLES = re.compile(r"^(?:the|a|an|this|that|these|those)\s+", re.I)


def _clean_entity_prefix(prefix: str) -> str:
    """Strip prose lead-ins from the text just before a component keyword."""
    p = (prefix or "").strip()
    changed = True
    while changed and p:
        changed = False
        for tok in _PREFIX_CUTS:  # longest first
            idx = p.rfind(tok)
            if idx >= 0:
                p2 = p[idx + len(tok):].strip()
                if p2 != p:
                    p = p2
                    changed = True
                    break
    p = _ARTICLES.sub("", p).strip()
    p = p.lstrip("用将把向从在对为以被给")
    return p.strip(" ，,。.;；:：-—的由和与及、")


def _sentences(text):
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    return [p.strip() for p in parts if p and p.strip()]


def _find_entities(spans):
    """Return candidates {label, type, span, quote}."""
    cands, seen = [], set()
    for s in spans:
        if s.get("kind") == "table_row":
            continue
        for sent in _sentences(s["text"]):
            low = sent.lower()
            for word in APPARATUS_WORDS:
                if word.lower() in low:
                    # capture a short label around the keyword
                    idx = low.find(word.lower())
                    left = sent[max(0, idx - 18):idx]
                    right = sent[idx + len(word): idx + len(word) + 12]
                    m = re.search(r"([\w一-鿿（）()\-]{1,24})$", left)
                    prefix = _clean_entity_prefix(m.group(1) if m else "")
                    if prefix and has_cjk(prefix):
                        label = prefix + sent[idx:idx + len(word)]
                    elif prefix:
                        label = prefix + " " + sent[idx:idx + len(word)]
                    else:
                        label = sent[idx:idx + len(word)]
                    # keep an adjacent identifier (R1, P1) and a short modifier
                    idm = re.match(r"\s*([A-Z][A-Za-z0-9\-]{0,12})", right)
                    if idm:
                        label += " " + idm.group(1)
                    elif right[:1] and right[:1].isalnum() and not has_cjk(right[:1]):
                        m2 = re.match(r"([\w\-]{1,12})", right)
                        if m2 and m2.group(1):
                            label += " " + m2.group(1)
                    label = label.strip(" ，,。.;；:：-—")
                    if len(label) < 2:
                        label = word
                    key = norm_text(label)
                    generic = {"tubing", "tube", "pipe", "piping", "管路", "管线", "管道"}
                    if key and key not in seen and len(label) <= 30 and \
                            norm_text(label) not in generic:
                        seen.add(key)
                        cands.append({"label": label, "type": _type_for(word),
                                      "span": s["span"], "quote": sent[:300]})
            # parts list: "Name: detail"
            m = PART_RE.match(sent)
            if m and len(m.group(1).strip()) >= 2 and any(
                    w.lower() in m.group(1).lower() for w in APPARATUS_WORDS):
                label = m.group(1).strip()
                key = norm_text(label)
                if key and key not in seen and len(label) <= 30:
                    seen.add(key)
                    cands.append({"label": label, "type": _type_for(label),
                                  "detail": m.group(2).strip()[:100],
                                  "span": s["span"], "quote": sent[:300]})
                continue
            m = PAREN_PART_RE.match(sent)
            if m and len(m.group(1).strip()) >= 2 and any(
                    w.lower() in m.group(1).lower() for w in APPARATUS_WORDS):
                label = m.group(1).strip()
                key = norm_text(label)
                if key and key not in seen and len(label) <= 30:
                    seen.add(key)
                    cands.append({"label": label, "type": _type_for(label),
                                  "detail": m.group(2).strip()[:100],
                                  "span": s["span"], "quote": sent[:300]})
    # Drop a generic label dominated by a longer label of the same type
    # (e.g. "Waste" vs "waste bottle W1", "reactor" vs "reactor R1").
    kept = []
    for c in cands:
        c_norm = norm_text(c["label"])
        # Never drop an identifier-bearing label as "dominated": U1 is not a
        # shortened U10, and P1 is not a shortened P10.
        dominated = False if re.search(r"\d\s*$", c["label"]) else any(
            other is not c and other["type"] == c["type"]
            and c_norm != norm_text(other["label"])
            and c_norm in norm_text(other["label"])
            and len(c["label"]) < len(other["label"])
            for other in cands)
        if not dominated:
            kept.append(c)
    return kept


def _type_for(word):
    from common import TYPE_ALIASES
    w = str(word).strip().lower()
    if w in TYPE_ALIASES:
        return TYPE_ALIASES[w]
    for k, v in TYPE_ALIASES.items():
        if k and k in w:
            return v
    return "generic"


def _match_entity(text, entities):
    """Return the entity whose label best matches *text*.

    Both directions count: the sentence may contain the full label
    ("…恒温水浴 H1…") or only a fragment of it ("…连接到反应釜 R1",
    "…P1 通过…"). A fragment must be at least two characters; the longest
    overlap wins so "反应釜" does not win over "反应釜 R1".
    """
    nt = norm_text(text).strip()
    if not nt:
        return None
    best, best_len = None, 0
    for e in entities:
        nl = norm_text(e.get("label", ""))
        if not nl:
            continue
        if nl in nt:
            score = len(nl)
        elif len(nt) >= 2 and nt in nl:
            score = len(nt)
        else:
            continue
        if score > best_len:
            best, best_len = e, score
    return best


def _find_connections(spans, entities):
    out, seen = [], set()
    if len(entities) < 2:
        return out
    for s in spans:
        if s.get("kind") == "table_row":
            continue
        for sent in _sentences(s["text"]):
            pairs = []  # (from_text, to_text, reverse)
            for m in ARROW_RE.finditer(sent):
                pairs.append((m.group(1), m.group(2), False))
            for pat in CONN_PATTERNS:
                for m in pat.finditer(sent):
                    pairs.append((m.group(1), m.group(2), False))
            for pat in CONN_PATTERNS_REV:
                for m in pat.finditer(sent):
                    pairs.append((m.group(1), m.group(2), True))
            for pat in PASSIVE_PATTERNS:
                for m in pat.finditer(sent):
                    # "B 由 A 控制" — the agent is the subject, the path order is reversed
                    pairs.append((m.group(1), m.group(2), True))
            for a, b, reverse in pairs:
                ea, eb = _match_entity(a, entities), _match_entity(b, entities)
                if not ea or not eb:
                    continue
                if reverse:
                    ea, eb = eb, ea
                if ea["id"] == eb["id"]:
                    continue
                key = (ea["id"], eb["id"])
                if key in seen:
                    continue
                seen.add(key)
                kind = _classify_connection(sent)
                out.append({"from": ea["id"], "to": eb["id"], "kind": kind,
                            "label": _clean_conn_label(sent, kind), "span": s["span"],
                            "quote": sent[:300]})
    return out


_KIND_WORDS = {
    "waste": ["废液", "废气", "废料", "waste", "effluent"],
    "feedback": ["回流", "反馈", "循环", "return", "recycle", "feedback"],
    "control": ["控制", "调节", "control"],
    "signal": ["信号", "数据", "signal", "data", "monitor", "telemetry"],
    "energy": ["能量", "供电", "电源", "energy", "power"],
    "heat": ["加热", "冷却", "恒温", "热", "heat", "cool", "temperature"],
    "gas": ["气体", "氮气", "空气", "gas", "air", "nitrogen"],
    "solid": ["固体", "粉末", "solid", "powder"],
    "liquid": ["液体", "溶液", "液", "liquid", "solution"],
    "physical": ["管路", "管线", "管道", "tubing", "pipe", "piping"],
    "material": ["物料", "进料", "material", "feed"],
}


def _classify_connection(sentence):
    s = sentence.lower()
    # Waste wins over everything: an effluent line is not a feed stream.
    if any(w in s for w in _KIND_WORDS["waste"]):
        return "waste"
    # A pump implies a pumped stream even when only "管路" names the line.
    if "泵" in s or "pump" in s:
        return "material"
    order = ["feedback", "control", "signal", "energy", "heat",
             "gas", "solid", "liquid", "physical", "material"]
    for k in order:
        if any(w in s for w in _KIND_WORDS[k]):
            return k
    return "material"


def _clean_conn_label(sent, kind="material"):
    """A short, source-worded stream label; the full sentence stays in the quote."""
    s = sent.strip()
    lo = s.lower()
    for w in _KIND_WORDS.get(kind, []):
        if w in lo or w in s:
            return w
    return ""


def _find_steps(spans):
    out = []
    for s in spans:
        if s.get("kind") == "table_row":
            continue
        for line in s["text"].splitlines():
            m = STEP_RE.match(line) or STEP_RE2.match(line)
            if m and 2 <= len(m.group(2).strip()) <= 300:
                out.append({"order": int(m.group(1)), "label": m.group(2).strip(),
                            "span": s["span"], "quote": line.strip()[:300]})
    # de-duplicate by order keeping first
    seen, uniq = set(), []
    for st in out:
        if st["order"] in seen:
            continue
        seen.add(st["order"]); uniq.append(st)
    return uniq


def _grab(line, keys):
    for k in keys:
        m = re.search(k + r"\s*[：:]?\s*(.+?)(?=[，。;；]|$)", line, re.I)
        if m:
            return m.group(1).strip(" ，,。;；:：")
    return ""


def _split_items(s):
    if not s:
        return []
    parts = re.split(r"[、,，;；]| and |/|(?<=[一-鿿])和(?=[一-鿿])", s)
    return [p.strip(" ，,。;；") for p in parts if p.strip(" ，,。;；")]


def _parse_phase_line(line):
    first = re.split(r"[。.]", line.strip())[0]
    label = first if 2 <= len(first) <= 90 else line.strip()[:80]
    goal = _grab(line, [r"目标是", r"目标", r"goal", r"objective"])
    methods = _split_items(_grab(line, [r"方法包括", r"方法", r"methods?", r"approaches?"]))
    inputs = _split_items(_grab(line, [r"输入为", r"输入", r"inputs?"]))
    outputs = _split_items(_grab(line, [r"输出为", r"输出", r"outputs?"]))
    deliverables = _split_items(_grab(line, [r"交付物为", r"交付物", r"交付成果", r"deliverables?"]))
    milestones = _split_items(_grab(line, [r"里程碑为", r"里程碑", r"milestones?"]))
    return {"label": label, "goal": goal, "methods": methods, "inputs": inputs,
            "outputs": outputs, "deliverables": deliverables, "milestones": milestones}


def _find_phases(spans):
    out, seen = [], set()
    for s in spans:
        for line in s["text"].splitlines():
            if len(line) > 300:
                continue
            if PHASE_RE.search(line) and any(
                    k in line.lower() for k in ("阶段", "phase", "stage", "目标", "任务", "技术路线", "研究内容")):
                parsed = _parse_phase_line(line.strip(" -—:："))
                label = parsed["label"]
                if 2 <= len(label) <= 100 and norm_text(label) not in seen:
                    seen.add(norm_text(label))
                    out.append({"label": label, "span": s["span"],
                                "quote": line.strip()[:300], **{k: parsed[k] for k in
                                ("goal", "methods", "inputs", "outputs", "deliverables", "milestones")}})
    return out


_AUX_COL_RE = re.compile(
    r"^(n|sample ?size|样本数|样本量|index|no\.?|序号|编号|id|note|notes|备注|comment|"
    r"sd|sem|se|ci|err|error|std|stdev|组别|group)$", re.I)
_NUMCELL_RE = re.compile(r"^\s*[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")


def _is_aux_column(name: str) -> bool:
    n = str(name).strip().lower()
    if _AUX_COL_RE.match(n):
        return True
    return any(n.endswith(s) for s in (" sd", " sem", " se", " ci", " err", " std"))


def _numeric_column(rows, j: int) -> bool:
    vals = [r[j] for r in rows[1:] if j < len(r) and str(r[j]).strip()]
    if not vals:
        return False
    ok = sum(1 for v in vals if _NUMCELL_RE.match(str(v).replace("−", "-")))
    return ok >= max(1, int(0.5 * len(vals)))


def build_draft(input_dir: Path, work_dir: Path, spans, tables):
    case = read_json(input_dir / "case.json", {}) or {}
    draft = {"plan_version": "1.0", "case_id": case.get("case_id", "unknown-case"),
             "mode": case.get("mode", "generate"), "diagram": {}, "entities": [],
             "connections": [], "steps": [], "phases": [], "groups": [],
             "streams": [], "omissions": [], "uncertainties": [],
             "curation": {"state": "draft"}, "chart": {}, "data": {}}
    # 1) explicit directives in case.json are authoritative
    for key in ("diagram", "figure", "drawing"):
        if isinstance(case.get(key), dict):
            draft["diagram"].update(case[key])
    if case.get("title") and not draft["diagram"].get("title"):
        draft["diagram"]["title"] = case["title"]
    def _items(v):
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            out = []
            for k, vv in v.items():
                if isinstance(vv, dict):
                    item = {"id": str(k)}
                    item.update(vv)
                    out.append(item)
                else:
                    out.append({"id": str(k), "label": str(vv)})
            return out
        return []

    for key, dst in (("entities", "entities"), ("components", "entities"),
                     ("units", "entities"), ("apparatus", "entities"),
                     ("connections", "connections"), ("relations", "connections"),
                     ("links", "connections"),
                     ("steps", "steps"), ("procedure", "steps"),
                     ("phases", "phases"), ("stages", "phases"),
                     ("groups", "groups"), ("streams", "streams")):
        items = _items(case.get(key))
        if items:
            draft[dst] = items
    for key in ("chart", "charts"):
        if isinstance(case.get(key), dict):
            draft["chart"] = case[key]
        elif isinstance(case.get(key), list) and case[key]:
            draft["chart"] = case[key][0]
    # constraints → diagram
    cons = case.get("constraints") or {}
    if isinstance(cons, dict):
        for k_src, k_dst in (("canvas_mm", "canvas_mm"), ("size_mm", "canvas_mm"),
                             ("canvas", "canvas_mm"), ("dpi", "dpi"), ("direction", "direction")):
            if k_src in cons and k_dst not in draft["diagram"]:
                draft["diagram"][k_dst] = cons[k_src]
    if case.get("canvas") and "canvas_mm" not in draft["diagram"]:
        draft["diagram"]["canvas_mm"] = case["canvas"]
    if case.get("dpi") and "dpi" not in draft["diagram"]:
        draft["diagram"]["dpi"] = case["dpi"]
    if case.get("direction") and "direction" not in draft["diagram"]:
        draft["diagram"]["direction"] = case["direction"]
    if case.get("task_type") and "kind" not in draft["diagram"]:
        draft["diagram"]["kind"] = case["task_type"]

    explicit = bool(draft["entities"] or draft["steps"] or draft["phases"])

    # 2) candidate extraction (only if no explicit entities)
    ent_cands = _find_entities(spans) if not draft["entities"] else []
    # assign ids to explicit entities for connection matching
    for i, e in enumerate(draft["entities"], 1):
        if isinstance(e, dict) and not e.get("id"):
            e["id"] = f"E{i}"
    entities_for_match = [{"id": e.get("id", f"E{i}"), "label": e.get("label", e.get("name", ""))}
                          for i, e in enumerate(draft["entities"], 1) if isinstance(e, dict)]
    if not entities_for_match:
        for i, c in enumerate(ent_cands, 1):
            c["id"] = f"E{i}"
        entities_for_match = [{"id": c["id"], "label": c["label"]} for c in ent_cands]
    if not draft["entities"]:
        for c in ent_cands:
            draft["entities"].append({
                "id": c["id"], "label": c["label"], "type": c["type"],
                "detail": c.get("detail", ""),
                "source_refs": [{"span": c["span"], "quote": c["quote"]}]})
    if not draft["connections"]:
        for i, c in enumerate(_find_connections(spans, entities_for_match), 1):
            draft["connections"].append({
                "id": f"C{i}", "from": c["from"], "to": c["to"], "kind": c["kind"],
                "label": c["label"],
                "source_refs": [{"span": c["span"], "quote": c["quote"]}]})
    if not draft["steps"]:
        found = _find_steps(spans)
        by_order = {s["order"]: f"S{i}" for i, s in enumerate(found, 1)}
        for i, s in enumerate(found, 1):
            label = s["label"]
            loop = ""
            m = re.search(r"(?:重复|返回|回到|转至|repeat|return to|go to)\s*(?:第\s*|step\s*)?(\d{1,2})",
                          label, re.I)
            if m:
                loop = by_order.get(int(m.group(1)), "")
            condition = ""
            m2 = re.match(r"^(?:若|如果|当|if|when)\s*(.+?)[，,]\s*(?:则|then)\s*(.+)$", label, re.I)
            if m2:
                condition = m2.group(1).strip()
            draft["steps"].append({
                "id": f"S{i}", "order": s["order"], "label": label,
                "loop_to": loop, "condition": condition,
                "source_refs": [{"span": s["span"], "quote": s["quote"]}]})
        # a loop step is not followed by a normal successor
        for st in draft["steps"]:
            if st.get("loop_to"):
                st["next"] = []
    if not draft["phases"]:
        for i, p in enumerate(_find_phases(spans), 1):
            draft["phases"].append({
                "id": f"P{i}", "order": i, "label": p["label"],
                "goal": p.get("goal", ""), "methods": p.get("methods", []),
                "inputs": p.get("inputs", []), "outputs": p.get("outputs", []),
                "deliverables": p.get("deliverables", []),
                "milestones": p.get("milestones", []),
                "source_refs": [{"span": p["span"], "quote": p["quote"]}]})

    # 3) chart: bind a table when the plan asks for a chart
    chart = draft.get("chart") or {}
    if chart and tables:
        if not chart.get("table"):
            chart["table"] = tables[0]["table_id"]
        t = next((t for t in tables if t["table_id"] == chart.get("table")), tables[0])
        draft["chart"] = chart
        draft["data"] = {"table_id": t["table_id"], "columns": t["columns"],
                         "rows": t["rows"][1:], "source": t["doc"],
                         "page": t.get("page"), "row_spans": t.get("row_spans", [])}
        if not chart.get("x") and t["columns"]:
            chart["x"] = t["columns"][0]
        if not chart.get("series") and len(t["columns"]) > 1:
            auto_cols = [c for j, c in enumerate(t["columns"][1:], 1)
                         if not _is_aux_column(c) and _numeric_column(t["rows"], j)]
            chart["series"] = [{"column": c, "label": c} for c in auto_cols]
    elif not chart and tables:
        # No explicit chart spec: bind a table only when the case asks for a
        # data chart. "figure" alone is not enough; a data table must exist.
        task_text = ""
        for n in ("task.md", "TASK.md", "task.txt"):
            p = input_dir / n
            if p.exists():
                try:
                    task_text = p.read_text(encoding="utf-8")
                except Exception:
                    task_text = ""
                break
        hint = " ".join([task_text, str(case.get("task", "")), str(case.get("title", "")),
                         str(case.get("task_type", ""))]).lower()
        wants_chart = any(k in hint for k in
                          ("chart", "plot", "graph", "柱状", "条形", "折线", "散点",
                           "曲线", "图表", "作图", "绘图", "数据图"))
        if wants_chart:
            t = tables[0]
            ctype = "bar"
            if "分组" in hint or "grouped" in hint:
                ctype = "grouped_bar"
            elif "堆叠" in hint or "stacked" in hint:
                ctype = "stacked_bar"
            elif "折线" in hint or "line" in hint or "趋势" in hint:
                ctype = "line"
            elif "散点" in hint or "scatter" in hint:
                ctype = "scatter"
            auto_cols = [c for j, c in enumerate(t["columns"][1:], 1)
                         if not _is_aux_column(c) and _numeric_column(t["rows"], j)]
            draft["chart"] = {"type": ctype, "table": t["table_id"], "x": t["columns"][0],
                              "series": [{"column": c, "label": c} for c in auto_cols]}
            draft["data"] = {"table_id": t["table_id"], "columns": t["columns"],
                             "rows": t["rows"][1:], "source": t["doc"],
                             "row_spans": t.get("row_spans", [])}

    # 4) expected coverage from case
    expected = case.get("expected_entities") or case.get("expected") or []
    if expected:
        names = [e.get("label", e) if isinstance(e, dict) else str(e) for e in expected]
        missing = [n for n in names if not _match_entity(n, [{"label": e["label"]} for e in draft["entities"]])]
        if missing:
            draft["uncertainties"].append(
                "Expected entities not found in draft: " + ", ".join(str(m) for m in missing))

    # If the workorder itself supplies authoritative entities and links that
    # are all anchored, mark the plan curated by case directives. If any item
    # lacks a citation, keep the draft state so the result stays partial.
    case_ent = any(_items(case.get(k))
                   for k in ("entities", "components", "units", "apparatus"))
    case_links = any(_items(case.get(k))
                     for k in ("connections", "relations", "links"))
    if case_ent and (case_links or not draft["connections"]):
        items = draft["entities"] + draft["connections"] + draft["steps"] + draft["phases"]
        if items and all(i.get("source_refs") or i.get("source") for i in items):
            draft["curation"] = {"state": "curated", "basis": "case.json directives (authoritative workorder)"}

    normalized = normalize_plan(draft, case)
    write_json(work_dir / "plan.draft.json", draft)
    write_json(work_dir / "plan.json", normalized)
    # template for manual curation
    template = {
        "plan_version": "1.0", "case_id": case.get("case_id", "unknown-case"),
        "diagram": {"kind": "apparatus|process|route|stream|chart",
                    "title": "...", "direction": "LR|TD",
                    "canvas_mm": [180, 120], "dpi": 300},
        "entities": [{"id": "E1", "label": "部件名称（原文用词）", "type": "reactor",
                      "detail": "参数/规格", "ports": [{"id": "in", "side": "left"}],
                      "source_refs": [{"span": "S0001", "quote": "原文精确引句"}]}],
        "connections": [{"id": "C1", "from": "E1", "to": "E2", "from_port": "out",
                         "to_port": "in", "kind": "material", "medium": "liquid",
                         "label": "物料名",
                         "source_refs": [{"span": "S0001", "quote": "原文精确引句"}]}],
        "steps": [{"id": "S1", "order": 1, "label": "操作描述", "actor": "E1",
                   "next": ["S2"], "source_refs": [{"span": "S0001", "quote": "…"}]}],
        "phases": [{"id": "P1", "order": 1, "label": "阶段名称", "goal": "目标",
                    "methods": ["方法"], "inputs": ["输入"], "outputs": ["输出"],
                    "deliverables": ["交付物"], "milestones": ["里程碑"],
                    "depends_on": [],
                    "source_refs": [{"span": "S0001", "quote": "…"}]}],
        "omissions": [{"item": "出现但未画出的内容", "reason": "原因"}],
        "uncertainties": ["无法从材料确定的关系"], "curation": {"state": "curated"},
    }
    write_json(work_dir / "plan.template.json", template)
    cand_path = work_dir / "candidates.json"
    write_json(cand_path, {"entities": ent_cands,
                           "note": "candidates are unverified; keep only items whose quote you checked"})
    return normalized, ent_cands
