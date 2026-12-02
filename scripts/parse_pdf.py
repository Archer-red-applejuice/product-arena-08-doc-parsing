#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
parse_pdf.py — deterministic post-processing for literature PDF parsing.

Purpose (题目「阅读01 文献文档解析」核心): extract text blocks from a PDF (local
adapter, no hand-built intermediate JSON), normalize the blocks, correct
multi-column reading order, classify block types with a confidence score
(heading/body/table/formula/caption/footnote/header-footer), rebuild the section
hierarchy, and export a structured, fully-traceable result that fills the case's
real output_contract — never inventing contract fields.

Four invariants (提得全 / 排得对 / 拆得清 / 核得回):
  * every output block keeps page + bbox + raw text (核得回);
  * multi-column text is reordered column-major (排得对);
  * headings/tables/formulas are split into structure with per-block confidence (拆得清);
  * nothing is dropped — dropped/image/header-footer/low-confidence blocks are recorded (提得全).

Subcommands (resolve the skill dir via $SKILL_DIR; script dir is the fallback):
  python3 parse_pdf.py extract   --pdf FILE [--work DIR] [--backend auto]
  python3 parse_pdf.py normalize --work DIR
  python3 parse_pdf.py structure --work DIR
  python3 parse_pdf.py export    --work DIR --output DIR [--input DIR]
  python3 parse_pdf.py selftest  --work DIR --output DIR [--input DIR]

Input contract (flexible): DIR/pdf_blocks.json is a JSON of one of
  * {"source":..., "pages":[{"page":1,"width":612,"height":792,
      "blocks":[{"text":"...","x0":..,"y0":..,"x1":..,"y1":..,"font":..,"size":..}, ...]}, ...]}
  * {"pages":[{"page":1,"blocks":[{"text":"...","x0":..,"top":..,"x1":..,"bottom":..}, ...]}]}
  * {"text":"raw full text"}  (no coordinates -> text-only heuristics)
The `extract` subcommand emits the first shape directly from a real PDF via the
best locally-available backend (pymupdf/fitz -> pdfplumber -> pdfminer -> pypdf).
"""
import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter

MATH_RE = re.compile(
    r"[∑∫∏√∞≈≠≤≥±×÷]|\\frac|\\sum|\\int|\\sqrt|\\alpha|\\beta|\\gamma|\\delta|\\theta|\\lambda|\\mu|\\sigma|\\omega|\\Phi|\\pi|[₀₁₂₃₄₅₆₇₈₉]|[⁰¹²³⁴⁵⁶⁷⁸⁹]|_[0-9A-Za-z]|\^[0-9A-Za-z]"
)
HEADING_RE = re.compile(
    r"^\s*(\d+(\.\d+)*[\.\)、]\s*|\b(abstract|introduction|related work|background|method|methods|methodology|experiment|experiments|results?|discussion|conclusion|conclusions|future work|references|appendix|acknowledg?ments?|摘要|引言|相关工作|背景|方法|实验|结果|讨论|结论|未来工作|参考文献|附录|致谢)\b)",
    re.IGNORECASE,
)
CAPTION_RE = re.compile(r"^\s*(fig(ure)?\.?|table|tab\.?|图|表)\s*\d*", re.IGNORECASE)
FOOTNOTE_RE = re.compile(r"^\s*(\d+|\*|†|‡|§)[\.\)]?\s+")
NUM_RE = re.compile(r"\d")
REF_SECTION_RE = re.compile(r"references?|bibliography|参考文献|引用|参考", re.IGNORECASE)
SUBHEAD_RE = re.compile(r"^\s*\d+\.\d+(?:\.\d+)*\s+[A-Za-z\u4e00-\u9fff]")
ARXIV_LICENSE_RE = re.compile(
    r"Provided (proper )?attribution|Published as a conference paper|All rights reserved",
    re.IGNORECASE,
)
ARXIV_ID_RE = re.compile(r"^arXiv:\d+\.\d+", re.IGNORECASE)

# classification labels whose low confidence triggers a per-block recheck
RECHECK_LABELS = ("heading", "formula", "table", "caption")
LOW_CONFIDENCE = 0.60
VALID_STATUS = ("ok", "partial", "degraded", "blocked", "insufficient_evidence", "source_conflict")


def _read_json(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except Exception:
            continue
    raise ValueError("cannot decode JSON: " + path)


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _num(v, default=0.0):
    try:
        if v is None:
            return default
        return float(v)
    except Exception:
        return default


def _dominant(vals):
    if not vals:
        return None
    return Counter(vals).most_common(1)[0][0]


def _stable_hash(obj):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(s).hexdigest()


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# extraction adapters
# --------------------------------------------------------------------------- #

def _import_backend(name):
    try:
        if name == "pymupdf":
            import pymupdf  # noqa: F401
        elif name == "fitz":
            import fitz  # noqa: F401
        elif name == "pdfplumber":
            import pdfplumber  # noqa: F401
        elif name == "pdfminer":
            import pdfminer  # noqa: F401
        elif name == "pypdf":
            import pypdf  # noqa: F401
        else:
            return False
        return True
    except Exception:
        return False


def _detect_backend(forced):
    if forced and forced != "auto":
        return forced if _import_backend(forced) else None
    for name in ("pymupdf", "pdfplumber", "pdfminer", "pypdf"):
        if _import_backend(name):
            return name
    if _import_backend("fitz"):
        return "fitz"
    return None


def _extract_pymupdf(pdf):
    try:
        import pymupdf as mupdf
    except Exception:
        import fitz as mupdf
    doc = mupdf.open(pdf)
    pages_out, total = [], 0
    try:
        for pno in range(doc.page_count):
            page = doc[pno]
            d = page.get_text("dict")
            blocks = []
            for blk in d.get("blocks", []):
                bb = blk.get("bbox", (0, 0, 0, 0))
                if blk.get("type") == 1:
                    blocks.append({"text": "", "kind": "image",
                                   "x0": round(float(bb[0]), 2), "y0": round(float(bb[1]), 2),
                                   "x1": round(float(bb[2]), 2), "y1": round(float(bb[3]), 2),
                                   "font": None, "size": None})
                    continue
                line_texts, sizes, fonts, line_boxes = [], [], [], []
                for ln in blk.get("lines", []):
                    spans = ln.get("spans", [])
                    if not spans:
                        continue
                    txt = "".join(s.get("text", "") for s in spans).rstrip()
                    if txt:
                        line_texts.append(txt)
                        lb = ln.get("bbox", (0, 0, 0, 0))
                        line_boxes.append({"t": txt, "x0": round(float(lb[0]), 2),
                                           "y0": round(float(lb[1]), 2),
                                           "x1": round(float(lb[2]), 2),
                                           "y1": round(float(lb[3]), 2)})
                    for s in spans:
                        if s.get("size"):
                            sizes.append(round(float(s["size"]), 2))
                        if s.get("font"):
                            fonts.append(s["font"])
                if not line_texts:
                    continue
                blocks.append({"text": "\n".join(line_texts), "kind": "text",
                               "x0": round(float(bb[0]), 2), "y0": round(float(bb[1]), 2),
                               "x1": round(float(bb[2]), 2), "y1": round(float(bb[3]), 2),
                               "font": _dominant(fonts), "size": _dominant(sizes), "lines": line_boxes})
                total += sum(len(x) for x in line_texts)
            pages_out.append({"page": pno + 1, "width": round(float(page.rect.width), 2),
                              "height": round(float(page.rect.height), 2), "blocks": blocks})
    finally:
        doc.close()
    return pages_out, total


def _group_lines(lines, gap_ratio=1.6):
    if not lines:
        return []
    groups, cur = [], [lines[0]]
    for ln in lines[1:]:
        prev = cur[-1]
        height = max(ln["y1"] - ln["y0"], 1.0)
        if (ln["y0"] - prev["y1"]) < gap_ratio * height:
            cur.append(ln)
        else:
            groups.append(cur)
            cur = [ln]
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        out.append({"text": "\n".join(x["text"] for x in g), "kind": "text",
                    "x0": round(min(x["x0"] for x in g), 2),
                    "x1": round(max(x["x1"] for x in g), 2),
                    "y0": round(min(x["y0"] for x in g), 2),
                    "y1": round(max(x["y1"] for x in g), 2),
                    "font": None, "size": g[0].get("size")})
    return out


def _extract_pdfplumber(pdf):
    import pdfplumber
    pages_out, total = [], 0
    with pdfplumber.open(pdf) as pdfdoc:
        for pno, page in enumerate(pdfdoc.pages, 1):
            words = page.extract_words(keep_blank_chars=True, use_text_flow=False)
            lines = {}
            for w in words:
                top = round(float(w.get("top", 0)), 1)
                lines.setdefault(top, []).append(w)
            line_objs = []
            for top in sorted(lines):
                ws = sorted(lines[top], key=lambda w: w.get("x0", 0))
                text = " ".join(w.get("text", "") for w in ws).strip()
                if not text:
                    continue
                line_objs.append({"text": text,
                                  "x0": min(float(w.get("x0", 0)) for w in ws),
                                  "x1": max(float(w.get("x1", 0)) for w in ws),
                                  "y0": min(float(w.get("top", 0)) for w in ws),
                                  "y1": max(float(w.get("bottom", 0)) for w in ws),
                                  "top": top,
                                  "bottom": max(float(w.get("bottom", 0)) for w in ws),
                                  "size": ws[0].get("size")})
            blocks = _group_lines(line_objs)
            total += sum(len(b["text"]) for b in blocks)
            pages_out.append({"page": pno, "width": round(float(page.width), 2),
                              "height": round(float(page.height), 2), "blocks": blocks})
    return pages_out, total


def _extract_pdfminer(pdf):
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextContainer, LTTextLine, LAParams
    pages_out, total = [], 0
    for pno, layout in enumerate(extract_pages(pdf, laparams=LAParams()), 1):
        line_objs = []

        def add_line(ln):
            txt = ln.get_text().strip()
            if txt:
                line_objs.append({"text": txt, "x0": float(ln.x0), "x1": float(ln.x1),
                                  "y0": float(ln.y0), "y1": float(ln.y1),
                                  "top": float(ln.y0), "bottom": float(ln.y1), "size": None})

        for obj in layout:
            if isinstance(obj, LTTextLine):
                add_line(obj)
            elif isinstance(obj, LTTextContainer):
                for child in obj:
                    if isinstance(child, LTTextLine):
                        add_line(child)
        blocks = _group_lines(line_objs)
        total += sum(len(b["text"]) for b in blocks)
        pages_out.append({"page": pno, "width": round(float(layout.width), 2),
                          "height": round(float(layout.height), 2), "blocks": blocks})
    return pages_out, total


def _extract_pypdf(pdf):
    from pypdf import PdfReader
    r = PdfReader(pdf)
    pages_out, total = [], 0
    for pno, page in enumerate(r.pages, 1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        total += len(txt)
        blocks = []
        if txt.strip():
            blocks = [{"text": txt, "kind": "text", "x0": 0, "y0": 0, "x1": 0, "y1": 0,
                       "font": None, "size": None}]
        pages_out.append({"page": pno,
                          "width": float(getattr(page.mediabox, "width", 612) or 612),
                          "height": float(getattr(page.mediabox, "height", 792) or 792),
                          "blocks": blocks})
    return pages_out, total


def _extract(pdf, name):
    if name in ("pymupdf", "fitz"):
        return _extract_pymupdf(pdf)
    if name == "pdfplumber":
        return _extract_pdfplumber(pdf)
    if name == "pdfminer":
        return _extract_pdfminer(pdf)
    if name == "pypdf":
        return _extract_pypdf(pdf)
    raise ValueError("unknown backend: " + name)


# --------------------------------------------------------------------------- #
# normalize / classify / structure
# --------------------------------------------------------------------------- #

def _font_size(b):
    for key in ("font", "size", "font_size"):
        v = b.get(key)
        if v is None:
            continue
        try:
            return float(v)
        except (TypeError, ValueError):
            continue
    return None


def _norm_block(b, page, idx):
    t = b.get("text", b.get("txt", b.get("content", "")))
    if not isinstance(t, str):
        t = str(t)
    x0 = b.get("x0", b.get("left", b.get("x")))
    x1 = b.get("x1", b.get("right"))
    y0 = b.get("y0", b.get("top", b.get("y")))
    y1 = b.get("y1", b.get("bottom"))
    font_name = b.get("font") if isinstance(b.get("font"), str) else None
    return {
        "id": "p%d-b%d" % (page, idx),
        "page": int(page),
        "text": t,
        "x0": _num(x0), "y0": _num(y0), "x1": _num(x1), "y1": _num(y1),
        "font": _font_size(b),
        "font_name": font_name,
        "kind": b.get("kind"),
        "char_count": len(t),
        "lines": b.get("lines") if isinstance(b.get("lines"), list) else None,
    }


def _normalize(doc):
    """Return list of normalized blocks + page geometry."""
    pages = []
    blocks = []
    if isinstance(doc, dict) and "pages" in doc:
        raw_pages = doc["pages"]
        for pi, p in enumerate(raw_pages, start=1):
            page_no = int(p.get("page", pi))
            geom = {
                "page": page_no,
                "width": _num(p.get("width"), 612),
                "height": _num(p.get("height"), 792),
            }
            pages.append(geom)
            for bi, b in enumerate(p.get("blocks", [])):
                blocks.append(_norm_block(b, page_no, bi))
    elif isinstance(doc, dict) and "text" in doc:
        txt = doc.get("text", "")
        paras = re.split(r"\n\s*\n", txt)
        for pi, para in enumerate(paras, start=1):
            if not para.strip():
                continue
            pages.append({"page": 1, "width": 612, "height": 792})
            blocks.append({"id": "p1-b%d" % pi, "page": 1, "text": para,
                           "x0": 0, "y0": 0, "x1": 0, "y1": 0, "font": None,
                           "font_name": None, "kind": None, "char_count": len(para)})
    return pages, blocks


def _has_coords(blocks):
    return any(b["x0"] != 0 or b["x1"] != 0 for b in blocks)


def _col_anchor(vals, bin_w=2.0):
    """Median x0 of the densest bin (mode); a single anchor, not a fitted gap."""
    if not vals:
        return 0.0
    bins = {}
    for x in vals:
        k = int(round(x / bin_w))
        bins.setdefault(k, []).append(x)
    best_k = max(bins, key=lambda k: (len(bins[k]), -k))
    items = sorted(bins[best_k])
    return round(items[len(items) // 2], 1)


def _dominant_width(blocks, page_width):
    """Mode width of paragraph-like blocks (pt), or None if none qualify.

    Single-column body text spans most of the page; a two-column page has
    body blocks only ~half as wide. Used to stop centered equations (which sit
    on the right half but belong to a single full-width column) from being
    mistaken for a second column.
    """
    widths = []
    for b in blocks:
        t = (b.get("text") or "").strip()
        x0, x1 = b.get("x0"), b.get("x1")
        if x0 is None or x1 is None or x1 <= x0:
            continue
        w = x1 - x0
        if len(t) >= 20 and w > 40:
            widths.append(w)
    if not widths:
        return None
    bins = {}
    for w in widths:
        k = int(round(w / 10.0))
        bins.setdefault(k, []).append(w)
    best_k = max(bins, key=lambda k: (len(bins[k]), -k))
    items = sorted(bins[best_k])
    return items[len(items) // 2]


def _detect_columns(blocks, page_width=None):
    """Detect column x-anchors without fabricating columns from indentation.

    Two-stage: (1) judge single vs two-column by the share of blocks whose left
    edge falls in the right half of the page, then confirm with the dominant
    body-block width — a real two-column page has narrow (~half-width) body
    blocks, while a single column with centered equations has full-width body
    blocks and only equation fragments on the right; (2) anchor each column at
    the most common x0 (mode). A single body column stays one column.
    """
    if not blocks:
        return []
    if page_width is None:
        page_width = max((b.get("x1") or 0 for b in blocks), default=0.0) or 612.0
    half = page_width * 0.5
    left_vals, right_vals = [], []
    left_n = right_n = 0
    for b in blocks:
        x = b.get("x0")
        if not x or x <= 0:
            continue
        if x >= half:
            right_vals.append(x)
            right_n += 1
        else:
            left_vals.append(x)
            left_n += 1
    total = left_n + right_n
    if left_n and right_n >= 2 and total and right_n >= 0.15 * total:
        body_w = _dominant_width(blocks, page_width)
        # None means too few body-sized blocks to tell -> trust the right-half
        # share only when the body blocks are genuinely narrow (half-width)
        if body_w is None or body_w < page_width * 0.55:
            return sorted({_col_anchor(left_vals), _col_anchor(right_vals)})
    vals = left_vals or right_vals
    if not vals:
        return [0.0]
    return [_col_anchor(vals)]


def _assign_column(b, cols):
    if not b["x0"]:
        return 0
    return min(range(len(cols)), key=lambda i: abs(cols[i] - b["x0"]))


def _classify(b, body_font, page_h):
    """Classify a block; returns (label, confidence, evidence)."""
    t = b["text"].strip()
    if not t:
        return "body", 1.0, "empty"
    digits = len(NUM_RE.findall(t))
    digit_density = digits / max(len(t), 1)
    no_period = not re.search(r"[。.!?;；]\s*$", t)
    has_pipe = "|" in t
    has_tab = "\t" in t or "\\t" in t
    multi_line = t.count("\n") >= 1 or t.count("\\n") >= 1
    is_heading_re = bool(HEADING_RE.match(t)) and len(t) < 160
    bigger_font = bool(b["font"] and body_font and _num(b["font"]) > _num(body_font) + 1.5)
    smaller_font = bool(b["font"] and body_font and _num(b["font"]) < _num(body_font) - 1.5)

    # table (aligned rows): pipe/tab separators — before heading-keyword matching,
    # because a header cell like "Method | Precision | Recall" must not become a title
    if len(t) < 300 and (has_pipe or has_tab):
        return "table", 0.95, "pipe_or_tab_separator"
    # dotted subsection heading ("3.2 Attention") — must beat the multi-line
    # high-digit-density table rule below; requires a word after the number so
    # numeric table cells like "27.3\n38.1" do not qualify
    if SUBHEAD_RE.match(t) and len(t) < 200:
        return "heading", 0.85, "dotted_number_heading"
    # a display equation's "=" must beat the multi-line high-digit-density table
    # rule below, which otherwise captures wrapped equations like "FFN(x) = ... (2)"
    if "=" in t and no_period and len(t) < 200 and not CAPTION_RE.match(t):
        return "formula", 0.55, "display_equation"
    if len(t) < 300 and multi_line and digit_density > 0.15:
        return "table", 0.80, "multi_line_high_digit_density"
    # arXiv page furniture is identified by its complete text, not by its
    # extraction font size: rotated side annotations can carry a large font.
    # Check this before the larger-font-title heuristic so a page id cannot
    # become a heading (and cannot split an ordinary abstract in reading order).
    if ARXIV_LICENSE_RE.search(t) or (ARXIV_ID_RE.match(t) and len(t) < 120 and "preprint" not in t.lower()):
        return "header_footer", 0.90, "arxiv_header_footer"
    # large-font title takes priority over the generic page-edge rule
    if bigger_font:
        return "heading", 0.90, "larger_font"
    # header/footer: near page edge and short (and not a large-font title)
    if b["y1"] > 0 and page_h > 0:
        if b["y1"] < page_h * 0.10 or b["y0"] > page_h * 0.90:
            if len(t) < 120:
                return "header_footer", 0.60, "near_page_edge"
    # heading: font larger than body, or heading keyword, or short numbered title
    short_title = len(t) < 90 and not re.search(r"[。.!?;；]$", t) and not CAPTION_RE.match(t)
    numbered = re.match(r"^\s*\d+(\.\d+)*\s", t)
    if is_heading_re:
        return "heading", 0.85, "heading_keyword"
    if short_title and numbered:
        return "heading", 0.55, "numbered_short_title"
    # caption
    if CAPTION_RE.match(t) and len(t) < 300:
        return "caption", 0.80, "caption_prefix"
    # footnote
    if FOOTNOTE_RE.match(t) and smaller_font:
        return "footnote", 0.80, "footnote_prefix_small_font"
    # formula: math symbol density (tightened: requires no sentence-ending period
    # so inline math prose is not mislabelled as a formula)
    n_math = len(MATH_RE.findall(t))
    if n_math >= 4 and no_period and len(t) < 400:
        return "formula", 0.85, "math_symbols>=4_no_period"
    if n_math >= 2 and no_period and len(t) < 400:
        return "formula", 0.60, "math_symbols>=2_no_period"
    # table: high digit density (fallback, single-line numeric row); never a formula
    # nor a sentence (reference lines end with a period and must stay body)
    if digit_density > 0.18 and no_period and len(t) < 200 and n_math == 0 and "=" not in t:
        return "table", 0.45, "high_digit_density"
    return "body", 0.50, "default"


def _split_cells(line):
    """Split a table row line into cells by |, tab, literal \\t, or 2+ spaces."""
    s = line.strip()
    if "|" in s:
        cells = [c.strip() for c in s.split("|")]
        if cells and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        return cells
    if "\t" in s:
        return [c.strip() for c in s.split("\t")]
    if "\\t" in s:
        return [c.strip() for c in s.split("\\t")]
    return [c.strip() for c in re.split(r"\s{2,}", s)]


def _grid_from_lines(lines):
    """2D cell grid from per-line bboxes: cluster y0 into rows, then x0 into columns.

    This recovers the true column count of tables that pymupdf flattens into a
    single multi-line block (each cell becomes one line with its own bbox).
    """
    items = []
    for ln in lines:
        if not isinstance(ln, dict):
            continue
        t = (ln.get("t") or ln.get("text") or "").strip()
        if not t or ln.get("x0") is None or ln.get("y0") is None:
            continue
        items.append((_num(ln["y0"]), _num(ln["x0"]), t))
    if not items:
        return None
    items.sort()
    # column anchors: split distinct x0 further than 28pt apart (columns), but
    # tolerate centre-aligned numeric cells that shift a few pt within a column
    xs = sorted({x for _, x, _ in items})
    col_anchors = [xs[0]]
    for x in xs[1:]:
        if x - col_anchors[-1] > 28:
            col_anchors.append(x)
    ys = sorted({y for y, _, _ in items})
    row_anchors = [ys[0]]
    for y in ys[1:]:
        if y - row_anchors[-1] > 6:
            row_anchors.append(y)
    n_rows, n_cols = len(row_anchors), len(col_anchors)
    grid = [[""] * n_cols for _ in range(n_rows)]
    for y0, x0, t in items:
        r = min(range(n_rows), key=lambda i: abs(row_anchors[i] - y0))
        c = min(range(n_cols), key=lambda i: abs(col_anchors[i] - x0))
        grid[r][c] = (grid[r][c] + " " + t) if grid[r][c] else t
    return {"grid": grid, "n_rows": n_rows, "n_cols": n_cols}


def _reconstruct_table(text, lines=None):
    """Rebuild a table block into a 2D cell grid (rows x cols)."""
    if lines and isinstance(lines, list):
        g = _grid_from_lines(lines)
        if g and g["n_cols"] >= 2 and g["n_rows"] >= 1:
            return g
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.fullmatch(r"[\s|\-:]+", s):
            continue
        cells = _split_cells(s)
        if any(cells):
            rows.append(cells)
    if not rows:
        return {"grid": [], "n_rows": 0, "n_cols": 0}
    n_cols = max(len(r) for r in rows)
    grid = [r + [""] * (n_cols - len(r)) for r in rows]
    return {"grid": grid, "n_rows": len(rows), "n_cols": n_cols}


def _split_table_header(grid):
    if not grid:
        return [], [], False
    if len(grid) == 1:
        return [], grid, False
    first = grid[0]
    numeric = sum(1 for c in first if c and NUM_RE.search(c))
    if numeric <= len(first) * 0.5:
        return first, grid[1:], True
    return [], grid, False


def _entry(b):
    """Build a section-entry dict; tables carry header/rows + a reconstructed grid."""
    e = {"text": b["text"], "page": b["page"], "block_id": b["id"],
         "x0": b["x0"], "y0": b["y0"], "x1": b["x1"], "y1": b["y1"]}
    if b["type"] == "table":
        go = b.get("grid_override")
        if isinstance(go, dict) and go.get("grid"):
            grid = go["grid"]
            n_rows = go.get("n_rows") or len(grid)
            n_cols = go.get("n_cols") or (len(grid[0]) if grid else 0)
            rec = {"grid": grid, "n_rows": n_rows, "n_cols": n_cols,
                   "grid_override": True}
        else:
            rec = _reconstruct_table(b["text"], b.get("lines"))
        header, rows, assumed = _split_table_header(rec["grid"])
        e["header"] = header
        e["rows"] = rows
        e["table"] = {"grid": rec["grid"], "n_rows": rec["n_rows"], "n_cols": rec["n_cols"],
                      "header_assumed": assumed}
        if rec.get("grid_override"):
            e["table"]["grid_override"] = True
    elif b["type"] == "formula":
        # text form is kept as-is; no LaTeX decoding is available, so this is honest
        # "text" (not a fabricated LaTeX rendering)
        e["latex_or_text"] = b["text"]
    return e


def _new_section(title, depth, page, block_id, role):
    return {"title": title, "depth": depth, "page": page, "block_id": block_id, "role": role,
            "paragraphs": [], "tables": [], "formulas": [], "captions": [], "footnotes": []}


def _section_has_content(s):
    return any(s[k] for k in ("paragraphs", "tables", "formulas", "captions", "footnotes"))


def _append_to_section(section, b):
    bucket = {"table": "tables", "formula": "formulas", "caption": "captions",
              "footnote": "footnotes"}.get(b["type"], "paragraphs")
    section[bucket].append(_entry(b))


def _mark_front_matter(blocks, column_count, page_width):
    """Keep a wide first-page heading and its wrapped title line together.

    A two-column page can have a title and byline spanning both body columns,
    followed by independently flowing left/right text.  Only text at or above
    the first body block is eligible; an ordinary heading later in a column
    must never pull text out of the other column.  A continuation has the same
    font and lies on the next nearby line.  This is a layout rule, not a paper-
    specific text or block-id rule.
    """
    if column_count < 2 or not page_width:
        return
    for page in sorted({b["page"] for b in blocks}):
        items = [b for b in blocks if b["page"] == page and b.get("text", "").strip()]
        body_starts = [_num(b.get("y0"), 0) for b in items if b.get("type") == "body"]
        if not body_starts:
            continue
        first_body_y = min(body_starts)
        front_ids = set()
        for anchor in items:
            if anchor.get("type") != "heading":
                continue
            x0, x1 = _num(anchor.get("x0"), 0), _num(anchor.get("x1"), 0)
            if not (x0 < page_width * 0.50 < x1 and x1 - x0 >= page_width * 0.55):
                continue
            if _num(anchor.get("y0"), 0) > first_body_y + 0.01:
                continue
            front_ids.add(anchor["id"])
            font = abs(_num(anchor.get("font"), 0))
            for candidate in items:
                if candidate.get("type") != "heading" or candidate["id"] == anchor["id"]:
                    continue
                y0 = _num(candidate.get("y0"), 0)
                same_font = font > 0 and abs(abs(_num(candidate.get("font"), 0)) - font) <= 0.25
                next_line = _num(anchor.get("y0"), 0) <= y0 <= _num(anchor.get("y1"), 0) + max(4.0, font * 0.5)
                if same_font and next_line and y0 <= first_body_y + 0.01:
                    front_ids.add(candidate["id"])
        for b in items:
            if b["id"] in front_ids:
                b["column"] = 0
                b["reading_zone"] = "front_matter"


def _build_structure(pages, blocks, overrides=None):
    coords = _has_coords(blocks)
    page_width = max((p.get("width") or 0 for p in pages), default=0.0) or None
    cols = _detect_columns(blocks, page_width=page_width) if coords else ([0.0] if blocks else [])
    fonts = [_num(b["font"]) for b in blocks if b["font"] is not None]
    body_font = sorted(fonts)[len(fonts) // 2] if fonts else None
    overrides = overrides or {}
    change_records = []

    for b in blocks:
        page_h = next((p["height"] for p in pages if p["page"] == b["page"]), 0)
        b["column"] = _assign_column(b, cols) if coords else 0
        ov = overrides.get(b["id"])
        if ov and ov.get("grid_override"):
            b["grid_override"] = ov["grid_override"]
            change_records.append({"block_id": b["id"], "page": b["page"],
                                    "action": "grid_override",
                                    "reason": ov.get("reason") or "S2 table-cell correction"})
        if not b["text"].strip():
            b["type"] = "image" if b.get("kind") == "image" else "body"
            b["confidence"] = 1.0
            b["classification_evidence"] = "image" if b.get("kind") == "image" else "empty"
        else:
            label, conf, ev = _classify(b, body_font, page_h)
            if ov and ov.get("type"):
                change_records.append({"block_id": b["id"], "page": b["page"],
                                        "action": "type_override", "from_type": label,
                                        "to_type": ov["type"], "reason": ov.get("reason") or ""})
                b["override_reason"] = ov.get("reason") or "S2 correction"
                label, conf, ev = ov["type"], 1.0, "s2_override"
            elif ov:
                change_records.append({"block_id": b["id"], "page": b["page"],
                                        "action": "review_confirmed",
                                        "reason": ov.get("reason") or ""})
            b["type"] = label
            b["confidence"] = round(conf, 2)
            b["classification_evidence"] = ev

    _mark_front_matter(blocks, len(cols), page_width)
    ordered = sorted(blocks, key=lambda x: (x["page"], x["column"], x["y0"], x["id"]))

    sections = []
    preamble = _new_section("", 0, None, None, "preamble")
    current = preamble
    hf_ids = []
    image_blocks = []
    dropped = []
    for b in ordered:
        if not b["text"].strip():
            if b.get("kind") == "image":
                image_blocks.append({"id": b["id"], "page": b["page"],
                                     "x0": b["x0"], "y0": b["y0"], "x1": b["x1"], "y1": b["y1"]})
            else:
                dropped.append({"id": b["id"], "page": b["page"], "reason": "empty_text", "text": ""})
            continue
        if b["type"] == "heading":
            depth = 1
            m = re.match(r"^\s*(\d+(?:\.\d+)*)", b["text"])
            if m:
                depth = m.group(1).count(".") + 1
            current = _new_section(b["text"].strip(), depth, b["page"], b["id"], "heading")
            sections.append(current)
        elif b["type"] == "header_footer":
            hf_ids.append(b["id"])
        else:
            _append_to_section(current, b)

    if not sections:
        if _section_has_content(preamble):
            preamble["title"] = "全文"
            sections = [preamble]
        # else: leave sections empty (no blocks at all -> blocked downstream)
    else:
        if _section_has_content(preamble):
            sections.insert(0, preamble)

    low_conf = []
    for b in ordered:
        if b.get("type") in RECHECK_LABELS and b.get("confidence", 1.0) < LOW_CONFIDENCE:
            low_conf.append({"block_id": b["id"], "page": b["page"], "label": b["type"],
                             "confidence": b["confidence"], "evidence": b["classification_evidence"],
                             "text": b["text"], "x0": b["x0"], "y0": b["y0"],
                             "x1": b["x1"], "y1": b["y1"]})

    return {
        "reading_order": [b["id"] for b in ordered],
        "columns_detected": cols,
        "has_coordinates": coords,
        "sections": sections,
        "header_footer_blocks": hf_ids,
        "dropped_blocks": dropped,
        "image_blocks": image_blocks,
        "low_confidence_blocks": low_conf,
        "change_records": change_records,
        "block_count": len(blocks),
        "blocks": ordered,
    }


# --------------------------------------------------------------------------- #
# contract derivation / export helpers
# --------------------------------------------------------------------------- #

def _flatten(struct, kind):
    out = []
    for sec in struct.get("sections", []):
        out.extend(sec.get(kind, []))
    return out


def _build_fulltext_plain(struct, blocks):
    parts = []
    for bid in struct.get("reading_order", []):
        b = blocks.get(bid)
        if not b or b.get("type") == "header_footer":
            continue
        t = (b.get("text") or "").strip()
        if t:
            parts.append(t)
    return "\n\n".join(parts)


def _build_fulltext_markdown(struct, blocks):
    lines = []
    for bid in struct.get("reading_order", []):
        b = blocks.get(bid)
        if not b:
            continue
        t = (b.get("text") or "").strip()
        typ = b.get("type", "body")
        if typ == "heading":
            lines.append("## " + t)
        elif typ == "table":
            lines.append("```\n" + (b.get("text") or "") + "\n```")
        elif typ == "formula":
            lines.append("$$\n" + (b.get("text") or "") + "\n$$")
        elif typ == "caption":
            lines.append("> " + t)
        elif typ != "header_footer":
            lines.append(t)
    return "\n\n".join(x for x in lines if x.strip())


def _extract_references(struct):
    out = []
    for sec in struct.get("sections", []):
        if REF_SECTION_RE.search(sec.get("title") or ""):
            out.extend(sec.get("paragraphs", []))
    return out


def _derive_title(struct):
    for sec in struct.get("sections", []):
        if sec.get("role") == "heading" and sec.get("depth") == 1 and sec.get("title"):
            return sec["title"]
    for sec in struct.get("sections", []):
        if sec.get("title"):
            return sec["title"]
    return None


HONEST_EMPTY_SOURCES = ("not_reported", "not_applicable")
TYPE_ALIASES = {
    "string": str, "str": str, "text": str,
    "list": list, "array": list, "sequence": list,
    "object": dict, "dict": dict, "map": dict, "json": dict,
    "number": (int, float), "int": int, "integer": int, "float": float,
    "boolean": bool, "bool": bool,
}


def _norm_ws(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def _is_empty(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple, set)):
        return len(value) == 0
    return False


def _type_ok(value, hint):
    if value is None:
        return True
    want = TYPE_ALIASES.get(str(hint).strip().lower())
    if want is None:
        return True  # unknown type hint: cannot verify
    if isinstance(value, bool):
        # bool subclasses int; never silently accept it as a number
        return want is bool
    return isinstance(value, want)


def _normalize_override(raw):
    """Turn a contract.json override into (value, source, note, evidence).

    Accepted shapes:
      * plain value (backward compatible)  -> source "override", no evidence
      * {"value":..,"source":..,"note":..,"evidence":[{"page","block_id","quote"},...]}
    """
    if isinstance(raw, dict) and ("value" in raw or "source" in raw or "evidence" in raw):
        value = raw.get("value")
        source = str(raw.get("source") or "override").strip().lower()
        note = raw.get("note")
        evidence = raw.get("evidence") or []
    else:
        value, source, note, evidence = raw, "override", None, []
    if source not in ("derived", "override", "not_reported", "not_applicable"):
        source = "override"
    if isinstance(evidence, dict):
        evidence = [evidence]
    if not isinstance(evidence, list):
        evidence = []
    return value, source, note, evidence


def _page_int(ev):
    p = ev.get("page")
    if p is None:
        return None
    try:
        return int(p)
    except (TypeError, ValueError):
        return None


def _leaf_strings(value):
    out = []
    if isinstance(value, str):
        s = value.strip()
        if s:
            out.append(s)
    elif isinstance(value, dict):
        for v in value.values():
            out.extend(_leaf_strings(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            out.extend(_leaf_strings(v))
    return out


def _resolve_evidence(evidence, blocks):
    """Verify evidence quotes against source blocks (verbatim, whitespace-normalized).

    Each evidence item may carry ``page`` and/or ``block_id`` plus a verbatim ``quote``.
    A quote counts as *located* only when it matches a block whose page equals the
    declared ``page`` (if given) and whose id equals the declared ``block_id`` (if
    given). Returns ``(matched, resolved, total, located_indices)`` where:
      * ``resolved`` counts quotes whose block_id pointed at an existing block;
      * ``matched`` counts quotes whose full locator (page+block_id) AND text matched;
      * ``located_indices`` is the set of evidence indices whose page+block_id+quote all agree.
    """
    matched = resolved = 0
    located = set()
    for i, ev in enumerate(evidence):
        if not isinstance(ev, dict):
            continue
        bid = ev.get("block_id") or ev.get("id")
        quote = ev.get("quote") if ev.get("quote") is not None else ev.get("text")
        q = _norm_ws(quote)
        if not q:
            continue
        page = _page_int(ev)
        if bid and bid in blocks:
            resolved += 1
            b = blocks[bid]
            q_ok = q in _norm_ws(b.get("text", ""))
            p_ok = page is None or b.get("page") == page
            if q_ok and p_ok:
                matched += 1
                located.add(i)
        else:
            # no block_id (or unknown): locate by text, honouring a declared page
            hits = [b for b in blocks.values()
                    if q in _norm_ws(b.get("text", ""))
                    and (page is None or b.get("page") == page)]
            if hits:
                resolved += 1
                matched += 1
                located.add(i)
    return matched, resolved, len(evidence), located


def _value_grounded(value, located_quotes):
    """Verbatim grounding, NOT semantic entailment.

    Returns True only when every non-empty leaf string of ``value`` appears verbatim
    (whitespace-normalized) inside one of the located evidence quotes (or the quote is
    contained in a string value). A numeric value is grounded when its decimal/textual
    form appears verbatim in a quote. A bare boolean is never groundable from a text
    quote. This proves "the answer text was copied from an existing sentence", not that
    the sentence entails the claim — that judgement stays with the agent (recorded in
    ``note``), never claimed by this tool.
    """
    def _canon(s):
        # whitespace-normalise, then strip edge punctuation so a value that is a verbatim
        # prefix of the quote ("Attention methods." from "...methods for layout ...") still
        # grounds; internal punctuation is preserved. The verbatim core is untouched.
        return _norm_ws(s).strip(" .。．,，;；:：!！?？-—–|()[]{}")
    quotes = [q for q in (_canon(x) for x in located_quotes) if q]
    if not quotes:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        v = _canon(value)
        return bool(v) and any(v in q or q in v for q in quotes)
    if isinstance(value, (list, tuple, dict)):
        leafs = [x for x in (_canon(x) for x in _leaf_strings(value)) if x]
        return bool(leafs) and all(any(lv in q for q in quotes) for lv in leafs)
    # number: its textual form must appear verbatim in a quote
    sv = _canon(str(value))
    return bool(sv) and any(sv in q for q in quotes)


def _derive_contract(struct, blocks, key, hint):
    k = str(key).lower().strip()
    if k in ("fulltext", "text", "content", "body", "plain_text", "全文", "正文"):
        return _build_fulltext_plain(struct, blocks)
    if k in ("sections", "document_structure", "structure", "toc", "目录", "章节"):
        return struct.get("sections", [])
    if k in ("tables", "表格"):
        return _flatten(struct, "tables")
    if k in ("figures", "figure_captions", "figs", "fig", "图", "插图"):
        return [c for c in _flatten(struct, "captions")
                if re.search(r"\bfig|figure|图", c.get("text", ""), re.IGNORECASE)]
    if k in ("references", "bibliography", "refs", "参考文献", "引用", "参考"):
        return _extract_references(struct)
    if k in ("formulas", "equations", "公式", "equation"):
        return _flatten(struct, "formulas")
    if k in ("captions", "图题", "表题"):
        return _flatten(struct, "captions")
    if k in ("footnotes", "脚注", "footnote"):
        return _flatten(struct, "footnotes")
    if k in ("reading_order", "order", "顺序", "readingorder"):
        return struct.get("reading_order", [])
    if k in ("title", "metadata", "标题", "题目"):
        return _derive_title(struct)
    return None


def _csv_cell(c):
    c = "" if c is None else str(c)
    if any(ch in c for ch in (",", '"', "\n")):
        return '"' + c.replace('"', '""') + '"'
    return c


def _write_tables_csv(struct, path):
    rows = []
    for sec in struct.get("sections", []):
        for t in sec.get("tables", []):
            g = t.get("table") or {}
            grid = g.get("grid", [])
            if not grid:
                continue
            rows.append("# table %s page=%s n_rows=%s n_cols=%s"
                        % (t.get("block_id"), t.get("page"), g.get("n_rows"), g.get("n_cols")))
            for r in grid:
                rows.append(",".join(_csv_cell(c) for c in r))
    with open(path, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(rows) + ("\n" if rows else ""))


# --------------------------------------------------------------------------- #
# subcommand handlers (each returns (exit_code, payload))
# --------------------------------------------------------------------------- #

def _cmd_extract(args):
    pdf = args.pdf
    work = args.work
    if not pdf or not os.path.exists(pdf):
        return 4, {"ok": False, "error": "pdf not found: " + str(pdf)}
    os.makedirs(work, exist_ok=True)
    name = _detect_backend(args.backend)
    if name is None:
        _write_json(os.path.join(work, "extraction.json"),
                    {"ok": False, "reason": "no_local_backend", "pdf": os.path.abspath(pdf)})
        return 3, {"ok": False, "error": "no local pdf backend (pymupdf/pdfplumber/pdfminer/pypdf); "
                                         "fall back to runtime pdf-text-tool / ocr-tool",
                   "extraction": os.path.join(work, "extraction.json")}
    try:
        pages, total_chars = _extract(pdf, name)
    except Exception as exc:
        return 4, {"ok": False, "error": "extract failed via %s: %s: %s" % (name, type(exc).__name__, exc)}
    page_chars = [sum(len(b["text"]) for b in p["blocks"]) for p in pages]
    text_layer = total_chars >= 50
    _write_json(os.path.join(work, "pdf_blocks.json"),
                {"source": os.path.abspath(pdf), "backend": name,
                 "page_count": len(pages), "pages": pages})
    _write_json(os.path.join(work, "extraction.json"),
                {"ok": True, "backend": name, "pdf": os.path.abspath(pdf),
                 "page_count": len(pages), "total_chars": total_chars, "page_chars": page_chars,
                 "text_layer": text_layer, "scanned": not text_layer,
                 "source_sha256": _sha256_file(pdf)})
    return 0, {"ok": True, "backend": name, "pages": len(pages), "total_chars": total_chars,
               "text_layer": text_layer,
               "blocks": sum(len(p["blocks"]) for p in pages),
               "pdf_blocks": os.path.join(work, "pdf_blocks.json")}


def _cmd_normalize(args):
    work = args.work
    src = os.path.join(work, "pdf_blocks.json")
    if not os.path.exists(src):
        txt_path = os.path.join(work, "raw_text.txt")
        if os.path.exists(txt_path):
            with open(txt_path, "rb") as f:
                raw = f.read()
            txt = None
            for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
                try:
                    txt = raw.decode(enc)
                    break
                except Exception:
                    continue
            doc = {"text": txt or raw.decode("latin-1", "replace")}
        else:
            return 1, {"ok": False, "error": "missing pdf_blocks.json or raw_text.txt in " + work}
    else:
        doc = _read_json(src)
    pages, blocks = _normalize(doc)
    _write_json(os.path.join(work, "blocks.norm.json"), {"pages": pages, "blocks": blocks})
    return 0, {"ok": True, "pages": len(pages), "blocks": len(blocks)}


def _load_overrides(work):
    """Read $WORK/block_overrides.json → dict {block_id: entry} | None.

    Accepts either a list of entries (each with ``block_id``) or a dict keyed by
    block_id. Each entry may carry ``type`` (reclassify), ``grid_override``
    (hand-rebuilt table grid), and a human ``reason``. This is the executable
    S2 correction path (replaces the old "edit pdf_blocks.json" wording).
    """
    p = os.path.join(work, "block_overrides.json")
    if not os.path.exists(p):
        return None
    raw = _read_json(p)
    out = {}
    if isinstance(raw, list):
        for it in raw:
            if isinstance(it, dict) and it.get("block_id"):
                out[it["block_id"]] = it
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, dict):
                out[k] = v
    return out or None


def _cmd_structure(args):
    work = args.work
    norm_path = os.path.join(work, "blocks.norm.json")
    if not os.path.exists(norm_path):
        return 1, {"ok": False, "error": "missing blocks.norm.json in " + work}
    norm = _read_json(norm_path)
    struct = _build_structure(norm["pages"], norm["blocks"], overrides=_load_overrides(work))
    struct["checksum"] = _stable_hash({k: v for k, v in struct.items() if k != "checksum"})
    _write_json(os.path.join(work, "structure.json"), struct)
    return 0, {"ok": True, "sections": len(struct["sections"]),
               "columns": struct["columns_detected"], "has_coordinates": struct["has_coordinates"],
               "dropped_blocks": len(struct.get("dropped_blocks", [])),
               "low_confidence_blocks": len(struct.get("low_confidence_blocks", [])),
               "checksum": struct["checksum"]}


_INPUT_PROBE_DIRS = ("./input", "input", "../input", "work/../input", "work/input", "/input", ".")


def _resolve_input_dir(args):
    """Return the directory holding case.json, or None.

    When --input is supplied, only that directory is eligible: an invalid or
    missing directory must fail closed, never borrow another case's contract.
    Without the flag, probe common local layouts (and container /input).
    """
    explicit = getattr(args, "input", None)
    if explicit is not None:
        if os.path.isdir(explicit) and os.path.isfile(os.path.join(explicit, "case.json")):
            return explicit
        return None
    cands = []
    cands += list(_INPUT_PROBE_DIRS)
    if args.work and args.work not in ("work",):
        cands.insert(0, os.path.join(args.work, "..", "input"))
    seen = set()
    for c in cands:
        if not c or c in seen:
            continue
        seen.add(c)
        if os.path.isdir(c) and os.path.isfile(os.path.join(c, "case.json")):
            return c
    return None


def _cmd_export(args):
    work, outdir = args.work, args.output
    struct_path = os.path.join(work, "structure.json")
    if not os.path.exists(struct_path):
        return 1, {"ok": False, "error": "missing structure.json in " + work}
    struct = _read_json(struct_path)
    blocks = {b["id"]: b for b in struct.get("blocks", [])}

    indir = _resolve_input_dir(args)
    if not indir:
        return 2, {"ok": False, "error": "cannot resolve --input: no case.json found "
                   "(probed ./input, ../input, /input); pass --input <dir> so the output contract is not lost"}
    case_id = "case-unknown"
    output_contract = {}
    case_path = os.path.join(indir, "case.json")
    if case_path and os.path.exists(case_path):
        case = _read_json(case_path)
        if isinstance(case, dict):
            case_id = case.get("case_id") or case.get("id") or case_id
            output_contract = case.get("output_contract") or {}
    ci = os.path.join(work, "case_id.txt")
    if case_id == "case-unknown" and os.path.exists(ci):
        with open(ci, encoding="utf-8") as f:
            case_id = f.read().strip() or case_id

    os.makedirs(outdir, exist_ok=True)

    def _opt(name, default):
        p = os.path.join(work, name)
        return _read_json(p) if os.path.exists(p) else default

    overrides = _opt("contract.json", {})
    unreadable = _opt("unreadable.json", [])
    uncertainty = _opt("uncertainty.json", [])

    # editable artifacts
    with open(os.path.join(outdir, "fulltext.md"), "w", encoding="utf-8") as f:
        f.write(_build_fulltext_markdown(struct, blocks))
    _write_tables_csv(struct, os.path.join(outdir, "tables.csv"))

    all_blocks = struct.get("blocks", [])
    blocks_total = len(all_blocks)

    # derive contract values deterministically + bind evidence (genuinely-derived)
    contract_values = {}
    contract_check = []
    for key in output_contract:
        hint = output_contract[key]
        evidence = []
        note = None
        if key in overrides:
            value, source, note, evidence = _normalize_override(overrides[key])
        elif blocks_total == 0:
            # nothing extractable (scanned/empty): an empty derivation is NOT a real answer
            value, source, note = None, "not_derived", "no blocks extracted"
        else:
            value = _derive_contract(struct, blocks, key, hint)
            if value is None:
                source = "not_derived"
                note = "no derivation rule for field %r (hint %r)" % (key, hint)
            else:
                source = "derived"

        empty = _is_empty(value)
        matched, resolved, ev_total, located = _resolve_evidence(evidence, blocks)
        located_quotes = [
            evidence[i].get("quote") for i in sorted(located)
            if isinstance(evidence[i], dict) and evidence[i].get("quote") is not None
        ]
        grounded = _value_grounded(value, located_quotes)

        if source in HONEST_EMPTY_SOURCES and not empty:
            # contradictory: claims "not reported / not applicable" but carries a value
            category, covered = "override_unsupported", False
            note = (note + " | " if note else "") + \
                "source %s conflicts with non-empty value" % source
        elif source in HONEST_EMPTY_SOURCES:
            category, covered = source, False
        elif empty:
            if source == "derived":
                category = "derived_empty"
                note = "no %s present in extracted structure (absent from source or not extractable by this pipeline)" % key
            else:
                category = "unresolved"
            covered = False
        elif source == "derived":
            category, covered = "derived", True
        else:  # override with non-empty content
            # verbatim proof required: quote locatable (page+block_id+text) AND the value
            # text must be verbatim-groundable in the located quote — never semantic entailment
            verified = (ev_total >= 1 and matched == ev_total
                        and resolved == ev_total and grounded)
            category = "override_verified" if verified else "override_unsupported"
            covered = verified

        contract_values[key] = value
        contract_check.append({
            "field": key, "type": hint, "source": source, "category": category,
            "covered": covered, "empty": empty, "type_ok": _type_ok(value, hint),
            "evidence_total": ev_total, "evidence_matched": matched,
            "evidence_resolved": resolved, "evidence_located": len(located),
            "value_grounded": grounded, "note": note,
        })

    blocks_located = sum(1 for b in all_blocks if b.get("id"))
    tables_total = sum(1 for b in all_blocks if b.get("type") == "table")
    formulas_total = sum(1 for b in all_blocks if b.get("type") == "formula")
    table_rows_total = 0
    table_cells_total = 0
    for sec in struct.get("sections", []):
        for t in sec.get("tables", []):
            g = t.get("table") or {}
            table_rows_total += g.get("n_rows", 0)
            table_cells_total += g.get("n_rows", 0) * g.get("n_cols", 0)
    dropped_total = len(struct.get("dropped_blocks", []))
    low_conf_total = len(struct.get("low_confidence_blocks", []))
    unreadable_total = len(unreadable)
    contract_total = len(output_contract)
    contract_covered = sum(1 for c in contract_check if c.get("covered"))
    contract_empty = sum(1 for c in contract_check if c.get("empty"))
    derived_nonempty = sum(1 for c in contract_check
                           if c.get("category") == "derived" and c.get("covered"))
    unresolved = sum(1 for c in contract_check if c.get("category") == "unresolved")
    unsupported = sum(1 for c in contract_check if c.get("category") == "override_unsupported")
    type_mismatches = sum(1 for c in contract_check if not c.get("type_ok"))
    evidence_total = sum(c.get("evidence_total", 0) for c in contract_check)
    quote_matched = sum(c.get("evidence_matched", 0) for c in contract_check)
    quote_mismatched = evidence_total - quote_matched
    evidence_located = sum(c.get("evidence_located", 0) for c in contract_check)
    # override fields whose quote was located verbatim but whose value text is not
    # contained in it (i.e. the "quote exists, but does not back the answer" case)
    override_ungrounded = sum(
        1 for c in contract_check
        if c.get("category") == "override_unsupported"
        and c.get("evidence_total", 0) >= 1
        and c.get("evidence_matched", 0) == c.get("evidence_total", 0))

    ex_meta = {}
    if os.path.exists(os.path.join(work, "extraction.json")):
        ex_meta = _read_json(os.path.join(work, "extraction.json"))
    scanned = bool(ex_meta.get("scanned", False)) or ex_meta.get("text_layer") is False

    blocked_reason = None
    if blocks_total == 0:
        blocked_reason = ("no text layer (PDF scanned or empty): 0 blocks extracted; "
                          "needs OCR via runtime ocr-tool")
        status = "blocked"
    elif not struct.get("sections"):
        blocked_reason = "no sections built from extracted blocks"
        status = "blocked"
    elif unresolved > 0:
        blocked_reason = ("%d contract field(s) unresolved (empty, no explicit not_reported / "
                          "not_applicable reason)" % unresolved)
        status = "insufficient_evidence"
    elif unsupported > 0 or type_mismatches > 0 or dropped_total > 0 or unreadable_total > 0:
        parts = []
        if unsupported > 0:
            parts.append("%d field(s) not provable from evidence%s" % (
                unsupported,
                " (%d quote located but does not back the value)" % override_ungrounded
                if override_ungrounded else ""))
        if type_mismatches > 0:
            parts.append("%d type mismatch(es)" % type_mismatches)
        if dropped_total > 0:
            parts.append("%d dropped block(s)" % dropped_total)
        if unreadable_total > 0:
            parts.append("%d unreadable block(s)" % unreadable_total)
        blocked_reason = "; ".join(parts)
        status = "partial"
    else:
        status = "ok"

    sources = []
    if ex_meta:
        sources.append({"type": "pdf", "path": ex_meta.get("pdf"), "backend": ex_meta.get("backend"),
                        "page_count": ex_meta.get("page_count"), "text_layer": ex_meta.get("text_layer"),
                        "scanned": scanned,
                        "traceability": "page + bbox + block_id"})
    else:
        sources.append({"type": "pdf", "traceability": "page + bbox + block_id"})
    if case_path and os.path.exists(case_path):
        sources.append({"type": "case", "path": case_path})

    legacy_review = _opt("low_confidence_review.json", [])
    legacy_ids = set()
    for it in legacy_review if isinstance(legacy_review, list) else []:
        if isinstance(it, str):
            legacy_ids.add(it)
        elif isinstance(it, dict) and it.get("block_id"):
            legacy_ids.add(it["block_id"])
    overrides_map = _load_overrides(work) or {}
    lc_pending_all = [b.get("block_id") for b in struct.get("low_confidence_blocks", [])]
    reviewed_ids = {i for i in lc_pending_all if i in legacy_ids or i in overrides_map}
    lc_pending = [i for i in lc_pending_all if i not in reviewed_ids]
    quote_back = {
        "located": blocks_located,
        "total": blocks_total,
        "complete": blocks_located == blocks_total,
        "method": "page + block_id + x0/y0/x1/y1 逐块指回原文",
        "low_confidence_total": low_conf_total,
        "low_confidence_pending_review": lc_pending,
        "low_confidence_reviewed": sorted(reviewed_ids),
    }

    verification = {
        "pages_total": max((b["page"] for b in all_blocks), default=0),
        "blocks_total": blocks_total,
        "blocks_located": blocks_located,
        "quote_back": quote_back,
        "tables_total": tables_total,
        "formulas_total": formulas_total,
        "table_rows_total": table_rows_total,
        "table_cells_total": table_cells_total,
        "dropped_total": dropped_total,
        "low_confidence_total": low_conf_total,
        "unreadable_total": unreadable_total,
        "contract_total": contract_total,
        "contract_covered": contract_covered,
        "contract_empty": contract_empty,
        "derived_nonempty": derived_nonempty,
        "unresolved": unresolved,
        "unsupported": unsupported,
        "type_mismatches": type_mismatches,
        "evidence_total": evidence_total,
        "quote_matched": quote_matched,
        "quote_mismatched": quote_mismatched,
        "evidence_located": evidence_located,
        "override_ungrounded": override_ungrounded,
    }

    result = {
        "case_id": case_id,
        "status": status,
        "blocked_reason": blocked_reason,
        "document_structure": struct.get("sections", []),
        "reading_order": struct.get("reading_order", []),
        "columns_detected": struct.get("columns_detected", []),
        "has_coordinates": struct.get("has_coordinates", False),
        "header_footer_blocks": struct.get("header_footer_blocks", []),
        "dropped_blocks": struct.get("dropped_blocks", []),
        "image_blocks": struct.get("image_blocks", []),
        "low_confidence_blocks": struct.get("low_confidence_blocks", []),
        "block_count": struct.get("block_count", 0),
        "unreadable_blocks": unreadable,
        "uncertainty": uncertainty,
        "sources": sources,
        "change_records": (struct.get("change_records", []) or []) + [
            {"step": "extract/structure",
             "note": "multi-column order + table grid + per-block classification confidence computed deterministically"},
            {"step": "export",
             "note": "output_contract derived from structure (%d/%d covered)" % (contract_covered, contract_total)},
        ],
        "verification": verification,
        "contract_check": contract_check,
    }
    for k, v in contract_values.items():
        result[k] = v

    _write_json(os.path.join(outdir, "result.json"), result)
    return 0, {"ok": True, "result": os.path.join(outdir, "result.json"),
               "fulltext": os.path.join(outdir, "fulltext.md"),
               "tables_csv": os.path.join(outdir, "tables.csv"),
               "status": status, "verification": verification}


def _collect_covered_ids(result):
    ids = set()
    for sec in result.get("document_structure", []):
        if sec.get("block_id"):
            ids.add(sec["block_id"])
        for kind in ("paragraphs", "tables", "formulas", "captions", "footnotes"):
            for e in sec.get(kind, []):
                if e.get("block_id"):
                    ids.add(e["block_id"])
    ids.update(result.get("header_footer_blocks", []))
    ids.update(d.get("id", d.get("block_id")) for d in result.get("dropped_blocks", []))
    ids.update(i.get("id", i.get("block_id")) for i in result.get("image_blocks", []))
    return ids


def _cmd_selftest(args):
    work, outdir = args.work, args.output
    checks = []
    struct_path = os.path.join(work, "structure.json")
    result_path = os.path.join(outdir, "result.json")
    fulltext_path = os.path.join(outdir, "fulltext.md")
    tables_csv_path = os.path.join(outdir, "tables.csv")

    if not os.path.exists(struct_path):
        return 1, {"ok": False, "fail_count": 1,
                   "checks": [{"id": "C00", "name": "structure", "pass": False,
                               "detail": "missing structure.json"}]}

    indir = _resolve_input_dir(args)
    if not indir:
        return 2, {"ok": False, "fail_count": 1,
                   "checks": [{"id": "C00", "name": "input", "pass": False,
                               "detail": "cannot resolve --input: no case.json found; contract fields would be dropped"}]}

    struct = _read_json(struct_path)
    result = None
    if os.path.exists(result_path):
        try:
            result = _read_json(result_path)
        except Exception as exc:
            result = {"__error__": "%s: %s" % (type(exc).__name__, exc)}

    def check(cid, name, cond, detail=""):
        checks.append({"id": cid, "name": name, "pass": bool(cond), "detail": detail})

    # C01 result.json present & valid
    check("C01", "result.json", result is not None and isinstance(result, dict)
          and "__error__" not in result,
          "missing or invalid" if not (result and isinstance(result, dict)) else "valid")

    case = {}
    case_path = os.path.join(indir, "case.json")
    if case_path and os.path.exists(case_path):
        try:
            case = _read_json(case_path) or {}
        except Exception:
            case = {}

    # C02 case_id non-empty
    check("C02", "case_id", bool(result and isinstance(result, dict) and (result.get("case_id") or "").strip()))

    # C03 status valid
    check("C03", "status_valid", bool(result and result.get("status") in VALID_STATUS),
          "" if (result and result.get("status") in VALID_STATUS) else str(result.get("status") if result else None))

    # C04 output_contract fields present at top level
    contract = case.get("output_contract") or {}
    if not contract:
        check("C04", "contract_fields", True, "no output_contract (empty)")
    else:
        missing = [k for k in contract if result is None or k not in result]
        check("C04", "contract_fields", not missing, "missing: %s" % missing if missing else "all present")

    # C05 reading_order non-empty
    ro = struct.get("reading_order", [])
    check("C05", "reading_order", bool(ro))

    # C06 reading_order ids resolve to blocks
    block_ids = {b["id"] for b in struct.get("blocks", [])}
    unresolved = [bid for bid in ro if bid not in block_ids]
    check("C06", "reading_order_resolves", not unresolved, "unresolved: %s" % unresolved if unresolved else "all resolve")

    # C07 block coverage (no silent loss)
    if result and isinstance(result, dict):
        covered = _collect_covered_ids(result)
        lost = [bid for bid in block_ids if bid not in covered]
        check("C07", "block_coverage", not lost, "lost: %s" % lost if lost else "complete")
    else:
        check("C07", "block_coverage", False, "result missing")

    # C08 dropped blocks empty
    dropped = struct.get("dropped_blocks", [])
    check("C08", "no_dropped_blocks", not dropped, "count=%d" % len(dropped) if dropped else "none")

    # C09 per-block locator
    bad_loc = []
    for sec in struct.get("sections", []):
        for kind in ("paragraphs", "tables", "formulas", "captions", "footnotes"):
            for e in sec.get(kind, []):
                if not (e.get("block_id") and e.get("page") is not None):
                    bad_loc.append(e.get("block_id"))
                elif struct.get("has_coordinates") and not all(
                        isinstance(e.get(k), (int, float)) for k in ("x0", "y0", "x1", "y1")):
                    bad_loc.append(e.get("block_id"))
    check("C09", "block_locators", not bad_loc, "bad: %s" % bad_loc[:5] if bad_loc else "all located")

    # C10 table grids valid
    tables = _flatten(struct, "tables")
    bad_tables = []
    for t in tables:
        g = t.get("table") or {}
        grid = g.get("grid", [])
        n_rows, n_cols = g.get("n_rows", 0), g.get("n_cols", 0)
        ok = n_rows >= 1 and n_cols >= 1 and len(grid) == n_rows
        if ok:
            ok = all(len(r) == n_cols for r in grid)
        if not ok:
            bad_tables.append(t.get("block_id"))
    if tables:
        check("C10", "table_grids", not bad_tables, "bad: %s" % bad_tables if bad_tables else "all valid")
    else:
        check("C10", "table_grids", True, "no tables")

    # C11 formulas non-empty
    formulas = _flatten(struct, "formulas")
    empty_f = [f.get("block_id") for f in formulas if not (f.get("text") or "").strip()]
    check("C11", "formulas_nonempty", not empty_f,
          "empty: %s" % empty_f if empty_f else ("all non-empty" if formulas else "no formulas"))

    # C12 fulltext.md
    nonhf_chars = sum(len(b["text"]) for b in struct.get("blocks", []) if b.get("type") != "header_footer")
    if os.path.exists(fulltext_path):
        with open(fulltext_path, encoding="utf-8") as f:
            fmd = f.read()
        ok_len = len(fmd) >= max(1, int(0.5 * nonhf_chars))
        check("C12", "fulltext.md", bool(fmd.strip()) and ok_len,
              "len=%d (expect>=%d)" % (len(fmd), max(1, int(0.5 * nonhf_chars))))
    else:
        check("C12", "fulltext.md", False, "missing")

    # C13 tables.csv when tables exist
    if tables:
        check("C13", "tables.csv", os.path.exists(tables_csv_path),
              "exists" if os.path.exists(tables_csv_path) else "missing")
    else:
        check("C13", "tables.csv", True, "no tables")

    # C14 contract_check consistency
    cc = (result or {}).get("contract_check", [])
    ver = (result or {}).get("verification", {})
    covered_cc = sum(1 for c in cc if c.get("covered"))
    covered_ver = ver.get("contract_covered", covered_cc)
    check("C14", "contract_check_consistent", covered_cc == covered_ver,
          "check=%d verification=%d" % (covered_cc, covered_ver))

    # C15 determinism (checksum matches recomputed)
    if "checksum" in struct:
        recomputed = _stable_hash({k: v for k, v in struct.items() if k != "checksum"})
        check("C15", "determinism", recomputed == struct["checksum"],
              "match" if recomputed == struct["checksum"] else "mismatch")
    else:
        check("C15", "determinism", False, "no checksum field")

    # --- genuinely-derived evidence checks (read from result.verification) ---
    v = (result or {}).get("verification", {}) or {}
    cc = (result or {}).get("contract_check", []) or []

    # C16 every provided evidence quote matches its source block verbatim
    ev_total = v.get("evidence_total", 0)
    ev_matched = v.get("quote_matched", 0)
    check("C16", "quote_matched", ev_matched == ev_total,
          "matched=%d/%d" % (ev_matched, ev_total))

    # C17 no non-empty answer left without a matched quote (unsupported == 0)
    unsupported = v.get("unsupported", 0)
    check("C17", "unsupported_zero", unsupported == 0, "unsupported=%d" % unsupported)

    # C18 no empty contract field left without an honest reason (unresolved == 0)
    unresolved = v.get("unresolved", 0)
    check("C18", "unresolved_zero", unresolved == 0, "unresolved=%d" % unresolved)

    # C19 every contract value matches its declared type hint
    type_mismatches = v.get("type_mismatches", 0)
    check("C19", "type_matches", type_mismatches == 0, "type_mismatches=%d" % type_mismatches)

    # C20 an empty derivation must never be counted as covered
    empty_covered = sum(1 for c in cc if c.get("empty") and c.get("covered"))
    check("C20", "empty_not_covered", empty_covered == 0,
          "empty_but_covered=%d" % empty_covered)

    # C21 every evidence item's page+block_id+quote locator fully resolves
    ev_located = v.get("evidence_located", 0)
    check("C21", "evidence_located", ev_located == ev_total,
          "located=%d/%d" % (ev_located, ev_total))

    # C22 no override whose quote was located but whose value is not grounded in it
    ungrounded = v.get("override_ungrounded", 0)
    check("C22", "override_grounded", ungrounded == 0, "ungrounded=%d" % ungrounded)

    # C23 every low-confidence block has been reviewed (confirmed or corrected)
    qb = v.get("quote_back", {}) or {}
    lc_pending = qb.get("low_confidence_pending_review", []) or []
    check("C23", "low_conf_reviewed", not lc_pending,
          "pending=%s" % (",".join(lc_pending[:5]) + ("..." if len(lc_pending) > 5 else ""))
          if lc_pending else "all reviewed")

    fail_count = sum(1 for c in checks if not c["pass"])
    return (0 if fail_count == 0 else 1), {
        "ok": fail_count == 0, "pass_count": len(checks) - fail_count, "fail_count": fail_count,
        "checksum": struct.get("checksum"), "checks": checks}


def main(argv=None):
    # Force UTF-8 stdout/stderr so JSON output is deterministic across locales
    # (Windows pipes default to cp936/cp1252, which corrupts non-ASCII payload text).
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    argv = list(sys.argv[1:]) if argv is None else argv
    ap = argparse.ArgumentParser(prog="parse_pdf.py",
                                 description="deterministic PDF layout parsing + traceable export")
    ap.add_argument("cmd", choices=["extract", "normalize", "structure", "export", "selftest"])
    ap.add_argument("--pdf")
    ap.add_argument("--work", default="work")
    ap.add_argument("--output", default="output")
    ap.add_argument("--input", default=None,
                    help="directory holding case.json (required for export/selftest)",
                    dest="input")
    ap.add_argument("--backend", default="auto")
    args = ap.parse_args(argv)

    code, payload = 0, {}
    try:
        if args.cmd == "extract":
            code, payload = _cmd_extract(args)
        elif args.cmd == "normalize":
            code, payload = _cmd_normalize(args)
        elif args.cmd == "structure":
            code, payload = _cmd_structure(args)
        elif args.cmd == "export":
            code, payload = _cmd_export(args)
        elif args.cmd == "selftest":
            code, payload = _cmd_selftest(args)
    except Exception as exc:  # noqa: BLE001
        code, payload = 2, {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    sys.exit(code)


if __name__ == "__main__":
    main()
