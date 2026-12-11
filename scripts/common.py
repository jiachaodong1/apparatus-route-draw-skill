#!/usr/bin/env python3
"""Shared utilities: colours, fonts, text metrics, JSON/IO, subprocess helpers.

Zero mandatory third-party imports. Optional tools are detected at runtime and
every missing capability is reported, never simulated.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

SKILL_VERSION = "1.1.0"
SIR_VERSION = "1.0"
U = 10.0  # SVG user units per millimetre (1 unit = 0.1 mm)

# ---------------------------------------------------------------------------
# Colours — Okabe & Ito (2008) colour-blind safe palette.
# ---------------------------------------------------------------------------
PALETTE = {
    "blue": "#0072B2", "orange": "#E69F00", "green": "#009E73",
    "vermillion": "#D55E00", "purple": "#CC79A7", "sky": "#56B4E9",
    "yellow": "#F0E442", "grey": "#7F7F7F", "black": "#000000",
    "brown": "#8C564B", "navy": "#2B5D8A", "darkgrey": "#4D4D4D",
}
SERIES_COLOURS = ["#0072B2", "#E69F00", "#009E73", "#D55E00",
                  "#CC79A7", "#56B4E9", "#8C564B", "#666666"]

ENTITY_STYLE = {
    # type: (fill, stroke)
    "reactor": ("#DCEBF5", "#0072B2"),
    "vessel": ("#E4EFF7", "#2B5D8A"),
    "flask": ("#E4EFF7", "#2B5D8A"),
    "tank": ("#E4F1E8", "#009E73"),
    "reservoir": ("#E4F1E8", "#009E73"),
    "pump": ("#FFF1D6", "#E69F00"),
    "valve": ("#FBE6DF", "#D55E00"),
    "heat_exchanger": ("#F3E6F2", "#CC79A7"),
    "condenser": ("#F3E6F2", "#CC79A7"),
    "column": ("#E6E6F0", "#5B5B8A"),
    "filter": ("#E8E8E8", "#7F7F7F"),
    "sensor": ("#E3F2F7", "#56B4E9"),
    "instrument": ("#E3F2F7", "#56B4E9"),
    "detector": ("#E3F2F7", "#56B4E9"),
    "stirrer": ("#FFF1D6", "#E69F00"),
    "collector": ("#EAF5EA", "#3B8A3B"),
    "waste": ("#EDEDED", "#7F7F7F"),
    "step": ("#EAF1FB", "#2B5D8A"),
    "decision": ("#FFF6DA", "#B8860B"),
    "terminal": ("#E7F3E7", "#2E7D32"),
    "phase": ("#F7F7F2", "#555555"),
    "milestone": ("#FFF2CC", "#B8860B"),
    "data": ("#EFF3F8", "#4A6D8C"),
    "group": ("#F5F7FA", "#9AA5B1"),
    "generic": ("#EEF2F6", "#4A5568"),
}

CONN_KIND_STYLE = {
    # kind: (colour, dasharray, arrow?)
    "material": ("#0072B2", None, True),
    "liquid": ("#0072B2", None, True),
    "gas": ("#56B4E9", None, True),
    "solid": ("#8C564B", None, True),
    "energy": ("#E69F00", "10 6", True),
    "heat": ("#E69F00", "10 6", True),
    "signal": ("#56B4E9", "3 5", True),
    "data": ("#56B4E9", "3 5", True),
    "control": ("#CC79A7", "14 5 3 5", True),
    "waste": ("#7F7F7F", "8 5", True),
    "physical": ("#333333", None, False),
    "tube": ("#333333", None, False),
    "sequence": ("#2B5D8A", None, True),
    "dependency": ("#6A6A6A", "6 5", True),
    "feedback": ("#D55E00", "10 5", True),
    "information": ("#56B4E9", "3 5", True),
}

CONN_KIND_LABEL = {
    "material": "物料流 material", "liquid": "液体流 liquid",
    "gas": "气体流 gas", "solid": "固体流 solid",
    "energy": "能量流 energy", "heat": "热流 heat",
    "signal": "信号/数据 signal", "data": "数据 data",
    "control": "控制 control", "waste": "废料 waste",
    "physical": "物理连接 physical", "tube": "管路 tube",
    "sequence": "时序 sequence", "dependency": "依赖 dependency",
    "feedback": "反馈 feedback", "information": "信息 information",
}

MEDIUM_COLOUR = {
    "water": "#0072B2", "cooling_water": "#0072B2", "liquid": "#0072B2",
    "solution": "#0072B2", "gas": "#56B4E9", "air": "#56B4E9",
    "nitrogen": "#56B4E9", "steam": "#7F7F7F", "solid": "#8C564B",
    "powder": "#8C564B", "heat": "#E69F00", "electricity": "#E69F00",
    "waste": "#7F7F7F",
}

TYPE_ALIASES = {
    "反应器": "reactor", "反应釜": "reactor", "反应瓶": "reactor", "釜": "reactor",
    "reactor": "reactor", "reaction vessel": "reactor",
    "烧瓶": "flask", "烧杯": "vessel", "容器": "vessel", "储罐": "tank",
    "储液罐": "tank", "罐": "tank", "tank": "tank", "reservoir": "tank",
    "泵": "pump", "pump": "pump", "蠕动泵": "pump", "注射泵": "pump",
    "阀": "valve", "阀门": "valve", "valve": "valve", "三通阀": "valve",
    "换热器": "heat_exchanger", "冷凝器": "condenser", "冷凝管": "condenser",
    "heat exchanger": "heat_exchanger", "condenser": "condenser",
    "柱": "column", "色谱柱": "column", "层析柱": "column", "column": "column",
    "过滤器": "filter", "filter": "filter",
    "传感器": "sensor", "sensor": "sensor", "探头": "sensor",
    "检测器": "detector", "detector": "detector",
    "仪器": "instrument", "instrument": "instrument", "分析仪": "instrument",
    "搅拌器": "stirrer", "搅拌": "stirrer", "stirrer": "stirrer",
    "收集器": "collector", "收集瓶": "collector", "collector": "collector",
    "废液瓶": "waste", "废液": "waste", "waste": "waste",
    "废液瓶 ": "waste", "waste bottle": "waste", "水浴": "heat_exchanger",
    "油浴": "heat_exchanger", "恒温水浴": "heat_exchanger", "water bath": "heat_exchanger",
    "oil bath": "heat_exchanger", "thermostat": "instrument",
    "temperature controller": "instrument", "spectrometer": "instrument",
    "mass spectrometer": "instrument", "photometer": "instrument",
    "centrifuge": "instrument", "incubator": "instrument",
    "bioreactor": "reactor", "fermenter": "reactor", "tubing": "physical",
    "步骤": "step", "step": "step", "操作": "step",
    "判断": "decision", "decision": "decision", "条件": "decision",
    "阶段": "phase", "phase": "phase", "stage": "phase",
    "里程碑": "milestone", "milestone": "milestone",
    "数据": "data", "图表": "data", "data": "data",
}

KIND_ALIASES = {
    "物料": "material", "材料": "material", "液体": "liquid", "液流": "liquid",
    "料液": "material", "气流": "gas", "气体": "gas", "固体": "solid",
    "能量": "energy", "热": "energy", "加热": "heat", "冷却": "heat",
    "信号": "signal", "数据": "signal", "信息": "information",
    "控制": "control", "废液": "waste", "废气": "waste", "废料": "waste",
    "物理连接": "physical", "管路": "physical", "管线": "physical",
    "管道": "physical", "连接": "physical", "tube": "physical",
    "时序": "sequence", "流程": "sequence", "依赖": "dependency",
    "反馈": "feedback", "循环": "feedback", "回流": "feedback",
    "material": "material", "liquid": "liquid", "gas": "gas", "solid": "solid",
    "energy": "energy", "heat": "heat", "signal": "signal", "data": "signal",
    "control": "control", "waste": "waste", "physical": "physical",
    "sequence": "sequence", "dependency": "dependency", "feedback": "feedback",
}

# ---------------------------------------------------------------------------
# Font discovery
# ---------------------------------------------------------------------------
_FONT_CACHE = None


def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as exc:  # pragma: no cover - environment dependent
        return 127, "", str(exc)


def discover_fonts():
    """Return {cjk_family, cjk_file, latin_family, latin_file, cjk_ok}."""
    global _FONT_CACHE
    if _FONT_CACHE is not None:
        return _FONT_CACHE
    info = {"cjk_family": "", "cjk_file": "", "latin_family": "DejaVu Sans",
            "latin_file": "", "cjk_ok": False, "source": "fallback"}
    rc, out, _ = _run(["fc-list", ":lang=zh", "family", "file"])
    if rc == 0 and out.strip():
        best = None
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(":", 2)]
            if not parts:
                continue
            # fc-list prints "path: family" for the (family file) query and
            # "family: style: path" for the default query.
            if parts[0].lower().endswith((".ttf", ".otf", ".ttc")):
                path = parts[0]
                families = [f.strip() for f in (parts[1] if len(parts) > 1 else "").split(",") if f.strip()]
            elif len(parts) >= 3 and parts[2].lower().endswith((".ttf", ".otf", ".ttc")):
                path = parts[2]
                families = [f.strip() for f in parts[1].split(",") if f.strip()]
            else:
                continue
            score = 0
            low = " ".join(families).lower()
            for key, val in (("noto sans cjk", 6), ("source han", 6),
                             ("noto sans sc", 5), ("droid sans fallback", 4),
                             ("wenquanyi", 3), ("microhei", 2), ("simhei", 2), ("yahei", 2)):
                if key in low:
                    score = max(score, val)
            if score > (best[0] if best else -1):
                best = (score, families[0] if families else "", path)
        if best and best[0] > 0:
            info.update(cjk_family=best[1], cjk_file=best[2], cjk_ok=True,
                        source="fc-list")
    if not info["cjk_family"]:
        rc, out, _ = _run(["fc-match", "-f", "%{family}|%{file}", "sans-serif:lang=zh"])
        if rc == 0 and "|" in out:
            fam, path = out.split("|", 1)
            low = (fam + path).lower()
            latin_only = any(k in low for k in ("dejavu", "liberation", "nimbus", "ubuntu"))
            has_cjk_name = any(k in low for k in ("droid", "noto", "han", "hei", "song", "yahei", "wqy"))
            if path.lower().endswith((".ttf", ".otf", ".ttc")) and (has_cjk_name or not latin_only):
                info.update(cjk_family=fam.strip(), cjk_file=path.strip(),
                            cjk_ok=True, source="fc-match")
    rc, out, _ = _run(["fc-match", "-f", "%{family}|%{file}", "sans-serif"])
    if rc == 0 and "|" in out:
        fam, path = out.split("|", 1)
        info.update(latin_family=fam.strip() or info["latin_family"],
                    latin_file=path.strip())
    _FONT_CACHE = info
    return info


def font_stack(cjk: bool) -> str:
    """Fallback font-family list for a <text> element.

    Latin is listed first: ASCII digits, units and identifiers must never turn
    into boxes when the only CJK face on the machine is a CJK-only font (for
    example DroidSansFallbackFull, which has no Latin glyphs at all). Mixed
    strings are additionally split into per-script <tspan> runs by the renderer,
    so renderers without per-glyph fallback (cairosvg) still draw every glyph.
    """
    f = discover_fonts()
    latin = f["latin_family"] or "DejaVu Sans"
    if cjk and f["cjk_ok"]:
        cjk_fam = f["cjk_family"]
        return (f"'{latin}', '{cjk_fam}', 'Noto Sans CJK SC', "
                f"'Source Han Sans SC', sans-serif")
    return f"'{latin}', 'Liberation Sans', 'DejaVu Sans', sans-serif"


def font_families() -> dict:
    """The concrete families to use for a single-script run: {latin, cjk}."""
    f = discover_fonts()
    latin = f["latin_family"] or "DejaVu Sans"
    cjk = f["cjk_family"] if f.get("cjk_ok") else ""
    return {"latin": latin, "cjk": cjk}


_HAS_CJK = re.compile(r"[⺀-鿿＀-￯　-〿]")


def has_cjk(text: str) -> bool:
    return bool(_HAS_CJK.search(text or ""))


def split_script_runs(text: str):
    """Split *text* into [(chunk, is_cjk)] so each run can use a font that
    actually contains its glyphs.

    Whitespace is glued to the preceding run (a leading space starts a Latin
    run); this keeps the natural advance cursor intact when the chunks are
    emitted as <tspan>s without absolute x positions.
    """
    runs = []
    for ch in str(text if text is not None else ""):
        is_cjk = bool(_HAS_CJK.match(ch))
        if not runs:
            runs.append([ch, is_cjk])
        elif ch.isspace() or runs[-1][1] == is_cjk:
            runs[-1][0] += ch
        else:
            runs.append([ch, is_cjk])
    return [(t, c) for t, c in runs if t]


# ---------------------------------------------------------------------------
# Text metrics (deterministic; no PIL dependency)
# ---------------------------------------------------------------------------
_NARROW = set("iljI.,;:!|'`")
_WIDE = set("mwMW@%&")


def char_em(ch: str) -> float:
    o = ord(ch)
    if o >= 0x2E80 or 0x3000 <= o <= 0x303F:
        return 1.0
    if ch in _NARROW:
        return 0.28
    if ch in _WIDE:
        return 0.88
    if ch.isupper():
        return 0.66
    if ch.islower():
        return 0.54
    if ch.isdigit():
        return 0.56
    if ch == " ":
        return 0.30
    return 0.55


def text_width(text: str, font_units: float) -> float:
    return sum(char_em(c) for c in str(text)) * font_units


def wrap_text(text: str, max_width: float, font_units: float, max_lines=8):
    """Greedy wrap. CJK breaks per character, Latin per word."""
    text = str(text or "").strip()
    if not text:
        return [""]
    lines, cur, cur_w = [], "", 0.0
    tokens = []
    buf = ""
    for ch in text:
        if has_cjk(ch) or ch in "，。；：！？、（）【】《》 ":
            if buf:
                tokens.append(buf); buf = ""
            tokens.append(ch)
        elif ch == " ":
            if buf:
                tokens.append(buf); buf = ""
            tokens.append(" ")
        else:
            buf += ch
    if buf:
        tokens.append(buf)
    for tok in tokens:
        w = text_width(tok, font_units)
        if cur and cur_w + w > max_width and tok != " ":
            lines.append(cur.rstrip())
            cur, cur_w = "", 0.0
        if not cur and tok == " ":
            continue
        cur += tok
        cur_w += w
        if cur_w > max_width and not has_cjk(cur[-1:]):
            # long Latin word: hard break
            while text_width(cur, font_units) > max_width and len(cur) > 1:
                cut = max(1, int(len(cur) * max_width / max(text_width(cur, font_units), 1)))
                lines.append(cur[:cut])
                cur = cur[cut:]
    if cur.strip():
        lines.append(cur.rstrip())
    if not lines:
        lines = [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(1, len(lines[-1]) - 1)] + "…"
    return lines


def svg_text(x, y, s, font_units, *, cls="lbl", anchor="middle", fill="#1A1A1A",
             weight=None, extra=""):
    s = "" if s is None else str(s)
    w = f' font-weight="{weight}"' if weight else ""
    return (f'<text class="{cls}" x="{x:.2f}" y="{y:.2f}" '
            f'font-size="{font_units:.2f}" text-anchor="{anchor}" fill="{fill}"{w}{extra}>'
            f'{xml_escape(s)}</text>')


def xml_escape(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def esc_attr(s) -> str:
    return xml_escape(s).replace("\n", " ")


# ---------------------------------------------------------------------------
# Normalisation / matching
# ---------------------------------------------------------------------------
def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = re.sub(r"[\s　]+", "", s)
    s = re.sub(r"[，。；：！？、,.;:!?\"'“”‘’()（）\[\]【】{}<>《》\-—_/\\|]+", "", s)
    return s


def contains_quote(span_text: str, quote: str) -> bool:
    """Normalised containment; supports ellipsis-separated quote fragments."""
    span = norm_text(span_text)
    quote = norm_text(quote)
    if not quote:
        return False
    if quote in span:
        return True
    frags = [f for f in re.split(r"\.\.\.|…", str(quote)) if f]
    return bool(frags) and all(f in span for f in frags)


def label_in_text(label: str, text: str) -> bool:
    lab, txt = norm_text(label), norm_text(text)
    if not lab:
        return False
    if lab in txt:
        return True
    # token coverage for long labels
    toks = [t for t in re.split(r"[^0-9a-z一-鿿]+", lab) if len(t) >= 2]
    if not toks:
        return False
    hit = sum(1 for t in toks if t in txt)
    return hit >= max(1, int(0.6 * len(toks) + 0.999))


# ---------------------------------------------------------------------------
# IO helpers
# ---------------------------------------------------------------------------
def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def write_json(path, obj, indent=2):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent, default=str)
        fh.write("\n")
    os.replace(tmp, path)


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(text), encoding="utf-8")


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rel(path, base) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(base).resolve()))
    except Exception:
        return str(path)


def ensure_dir(path) -> Path:
    p = Path(path); p.mkdir(parents=True, exist_ok=True); return p


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def nice_ticks(lo, hi, n=5):
    """Return (ticks, lo_pad, hi_pad) with 1/2/5 × 10^k steps."""
    import math
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    raw = span / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw * 0.999:
            break
    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    ticks = []
    v = start
    while v <= end + step * 1e-6:
        ticks.append(round(v, 10))
        v += step
    return ticks, start, end


def human_bytes(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return str(n)
