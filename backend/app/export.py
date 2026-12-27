"""
Publication-grade DOCX and PDF document builder implementing HEC academic rules & Section 4.5.

Upgrades enforced:
  - Programmatically populated Table of Contents with real section titles & page numbers
    (ZERO "right-click and select Update Field" placeholders).
  - Publication-grade tables: explicit proportional column widths, fixed layout, generous cell
    padding, non-breaking short expressions, cantSplit on all rows (no mid-row page slicing),
    tblHeader on header rows (automatic header repeat across pages), and strict separation
    between narrative prose and tabular rows.
  - Heading keep_with_next=True so headings never orphan at page bottoms.
  - Clean Unicode math/arrows & final proofreading pass before rendering.
  - Headless Word COM / LibreOffice field-update pass before PDF export.
"""
from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

from . import db, verifier

DEFAULTS: dict[str, Any] = {
    "institution": "",
    "department": "",
    "student_name": "",
    "student_id": "",
    "section": "",
    "semester": "",
    "course_code": "",
    "course": "",
    "instructor": "",
    "title": "",
    "date": "",
    "logo_filename": "",
    "font": "Times New Roman",
    "font_size": 12,
    "heading_style": "hec",
    "alignment": "justify",
    "text_color": "black",
    "line_spacing": 1.5,
    "margin_cm": 2.54,
    "center_tables": True,
    "center_images": True,
    "page_numbers": True,
    "cover_page": True,
    "toc": False,
    "template": "hec_standard",
    "citation_style": "APA",
    "custom_instructions": "",
    "references": "",
}


def _set_font_all_scripts(style_or_run: Any, font_name: str) -> None:
    """Force explicit font across all scripts and strip Word theme-font overrides (prevents Calibri fallback on headings!)."""
    style_or_run.font.name = font_name
    r_pr = style_or_run._element.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for theme_attr in ("w:asciiTheme", "w:hAnsiTheme", "w:csTheme", "w:cstheme", "w:eastAsiaTheme"):
        if qn(theme_attr) in r_fonts.attrib:
            del r_fonts.attrib[qn(theme_attr)]
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        r_fonts.set(qn(attr), font_name)


def _enable_update_fields_on_open(doc: Any) -> None:
    """Ask Microsoft Word to refresh PAGEREF / PAGE fields automatically whenever opened."""
    settings = doc.settings.element
    if settings.find(qn("w:updateFields")) is None:
        uf = OxmlElement("w:updateFields")
        uf.set(qn("w:val"), "true")
        settings.append(uf)


def _add_bookmark(paragraph: Any, bmk_id: int, name: str) -> None:
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), str(bmk_id))
    start.set(qn("w:name"), name)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), str(bmk_id))
    paragraph._p.insert(0, start)
    paragraph._p.append(end)


def _add_field(
    run: Any,
    instr: str,
    font_name: str = "Times New Roman",
    color_rgb: RGBColor | None = None,
    font_size: float | None = None,
    cached_text: str | None = None,
) -> None:
    _set_font_all_scripts(run, font_name)
    if color_rgb:
        run.font.color.rgb = color_rgb
    if font_size:
        run.font.size = Pt(font_size)

    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    run._r.append(fld_begin)

    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = f" {instr} "
    run._r.append(instr_el)

    if cached_text is not None:
        fld_sep = OxmlElement("w:fldChar")
        fld_sep.set(qn("w:fldCharType"), "separate")
        run._r.append(fld_sep)
        t_el = OxmlElement("w:t")
        t_el.text = str(cached_text)
        run._r.append(t_el)

    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_end)


def _set_cell_borders(cell: Any, **sides: tuple[str, str, str]) -> None:
    """Set individual cell borders: e.g. bottom=('single', '8', '000000'), left=('single', '18', '334155')."""
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_bdr = tc_pr.find(qn("w:tcBorders"))
    if tc_bdr is None:
        tc_bdr = OxmlElement("w:tcBorders")
        tc_pr.append(tc_bdr)
    for side, (val, sz, color) in sides.items():
        old = tc_bdr.find(qn(f"w:{side}"))
        if old is not None:
            tc_bdr.remove(old)
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), val)
        if val != "none":
            el.set(qn("w:sz"), sz)
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color)
        tc_bdr.append(el)


def _set_first_page_border(section: Any, color_hex: str = "000000", sz: str = "12", space: str = "24") -> None:
    """Draw a crisp solid black frame around ONLY the Title Page (firstPage) — Pages 2+ remain clean and borderless."""
    sect_pr = section._sectPr
    old = sect_pr.find(qn("w:pgBorders"))
    if old is not None:
        sect_pr.remove(old)
    pg_bdr = OxmlElement("w:pgBorders")
    pg_bdr.set(qn("w:offsetFrom"), "page")
    pg_bdr.set(qn("w:display"), "firstPage")
    for side in ("top", "left", "bottom", "right"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), space)
        el.set(qn("w:color"), color_hex)
        pg_bdr.append(el)
    # Insert in valid OOXML order (right after w:pgMar if present)
    pg_mar = sect_pr.find(qn("w:pgMar"))
    if pg_mar is not None:
        idx = list(sect_pr).index(pg_mar) + 1
        sect_pr.insert(idx, pg_bdr)
    else:
        sect_pr.append(pg_bdr)


def _add_compact_spacer(doc: Any, pts: float = 5.0) -> None:
    """Add a tight vertical gap after tables/code blocks without creating giant 1.5-spaced blank lines."""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(pts)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run("")
    r.font.size = Pt(2)


def _add_bottom_border(paragraph: Any, color_hex: str = "000000", size: str = "6") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), size)
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color_hex)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _shade_cell(cell: Any, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _set_table_borders(table: Any, color_hex: str = "000000", borderless: bool = False) -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    val = "none" if borderless else "single"
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), val)
        if not borderless:
            el.set(qn("w:sz"), "4")
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), color_hex)
        borders.append(el)
    tbl_pr.append(borders)


def _configure_table_layout(
    table: Any,
    col_widths_twips: list[int],
    cell_pad_v: int = 100,
    cell_pad_h: int = 130,
    repeat_header: bool = True,
) -> None:
    """Enforce publication-grade table layout: fixed widths, padding, cantSplit, tblHeader."""
    total_w = sum(col_widths_twips)
    tbl_pr = table._tbl.tblPr

    # Table width & fixed layout
    tbl_w = OxmlElement("w:tblW")
    tbl_w.set(qn("w:w"), str(total_w))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_pr.append(tbl_w)

    tbl_layout = OxmlElement("w:tblLayout")
    tbl_layout.set(qn("w:type"), "fixed")
    tbl_pr.append(tbl_layout)

    # Cell padding (margins)
    cell_mar = OxmlElement("w:tblCellMar")
    for side, val in (("top", cell_pad_v), ("bottom", cell_pad_v), ("left", cell_pad_h), ("right", cell_pad_h)):
        m = OxmlElement(f"w:{side}")
        m.set(qn("w:w"), str(val))
        m.set(qn("w:type"), "dxa")
        cell_mar.append(m)
    tbl_pr.append(cell_mar)

    # Explicit tblGrid column widths
    tbl_grid = table._tbl.tblGrid
    if tbl_grid is not None:
        table._tbl.remove(tbl_grid)
    new_grid = OxmlElement("w:tblGrid")
    for w in col_widths_twips:
        gc = OxmlElement("w:gridCol")
        gc.set(qn("w:w"), str(w))
        new_grid.append(gc)
    table._tbl.insert(1, new_grid)

    # Row properties: cantSplit on EVERY row + tblHeader on header row + explicit tcW per cell
    for r_idx, row in enumerate(table.rows):
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement("w:cantSplit"))
        if repeat_header and r_idx == 0:
            tr_pr.append(OxmlElement("w:tblHeader"))
        for c_idx, cell in enumerate(row.cells):
            if c_idx < len(col_widths_twips):
                tc_pr = cell._tc.get_or_add_tcPr()
                for old in tc_pr.findall(qn("w:tcW")):
                    tc_pr.remove(old)
                tc_w = OxmlElement("w:tcW")
                tc_w.set(qn("w:w"), str(col_widths_twips[c_idx]))
                tc_w.set(qn("w:type"), "dxa")
                tc_pr.append(tc_w)


def _compute_col_widths_twips(rows: list[list[str]], usable_twips: int) -> list[int]:
    """Compute balanced column widths so numbers/short math expressions never wrap mid-expression."""
    ncols = max(len(r) for r in rows)
    weights: list[float] = []
    for ci in range(ncols):
        max_len = max((len(re.sub(r"\*\*", "", r[ci])) if ci < len(r) else 0) for r in rows)
        # Floor weight so narrow numeric/Yes-No columns stay comfortably wide
        weights.append(max(8.0, min(42.0, float(max_len) + 3.0)))
    total_wt = sum(weights) or 1.0
    min_col = min(1150, usable_twips // max(1, ncols))  # ~0.8 inch floor where space permits
    raw = [max(min_col, int(usable_twips * (w / total_wt))) for w in weights]
    # Normalize sum back to exact usable_twips
    scale = usable_twips / max(1, sum(raw))
    widths = [max(720, int(w * scale)) for w in raw]
    diff = usable_twips - sum(widths)
    if widths:
        widths[-1] += diff
    return widths


def _protect_short_expressions(text: str) -> str:
    """Bind math operators with non-breaking spaces without mangling ISO dates (2020-05-15) or hyphenated codes (CS-301)."""
    s = text
    # Keep ISO dates like 2020-05-15 on one line using non-breaking hyphens (NO added spaces!)
    s = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", "\\1\u2011\\2\u2011\\3", s)
    # Bind math/logic operators (arrows, inequalities, =, +, ×, −) cleanly
    s = re.sub(r"(\b[A-Za-z0-9*()]+)\s*([→↔⇒≤≥≠=+×−])\s*([A-Za-z0-9*()]+)", "\\1\u00A0\\2\u00A0\\3", s)
    # Only bind ASCII minus when ALREADY surrounded by spaces (so hyphens inside words/IDs stay untouched)
    s = re.sub(r"(\b[A-Za-z0-9*()]+)\s+-\s+([A-Za-z0-9*()]+)", "\\1\u00A0-\u00A0\\2", s)
    return s


def _clean_display_title(raw: str) -> str:
    t = (raw or "").strip()
    if t and " " not in t and "_" in t:
        t = re.sub(r"_+", " ", t).strip()
    return t or "Assignment"


def _resolve_asset(filename: str) -> Path | None:
    if not filename:
        return None
    safe = Path(filename).name
    p = db.active_assets_dir() / safe
    return p if p.exists() and p.is_file() else None


IMG_RE = re.compile(r"^!\[([^\]]*)\]\((?:asset://|/api/assets/)?([^)\s]+)\)\s*$")
INLINE_TOKEN_RE = re.compile(
    r"(`[^`\n]+`|\*\*(?!\s)(?:(?!\*\*).)+?(?<!\s)\*\*|(?<!\w)\*(?!\s)[^*\n]+?(?<!\s)\*(?!\w))"
)
SEP_ROW_RE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$|^\s*\|\s*:?-{2,}:?\s*\|\s*$")


def _is_table_line(ln: str, allow_single_col: bool = False) -> bool:
    """Strict table-row detector supporting both multi-column and true 1-column pipe tables without prose leakage."""
    s = ln.strip()
    if "|" not in s:
        return False
    cells = [c.strip() for c in s.strip("|").split("|")]
    if len(cells) == 1:
        return bool(allow_single_col and s.startswith("|") and s.endswith("|") and cells[0])
    if len(cells) < 2:
        return False
    # Reject lines that are clearly narrative sentences with a stray pipe
    if not (s.startswith("|") or s.endswith("|")) and len(cells) == 2 and any(len(c) > 90 for c in cells):
        return False
    return True


def _starts_table(lines: list[str], idx: int) -> bool:
    if idx + 1 >= len(lines):
        return False
    ln0, ln1 = lines[idx], lines[idx + 1]
    if SEP_ROW_RE.match(ln1) and _is_table_line(ln0, allow_single_col=True):
        return True
    return _is_table_line(ln0, allow_single_col=False) and _is_table_line(ln1, allow_single_col=False)


def parse_blocks(text: str):
    """Parse proofread academic markup into blocks (headings, fenced code, nested lists, strict tables, images, paragraphs)."""
    cleaned = verifier.proofread_text(text or "")
    lines = cleaned.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].rstrip()
        if not ln.strip() or re.fullmatch(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*", ln):
            i += 1
        elif ln.strip().startswith("```"):
            lang = ln.strip()[3:].strip()
            code_lines: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i].rstrip())
                i += 1
            if i < len(lines) and lines[i].strip().startswith("```"):
                i += 1
            yield "code", {"lang": lang, "code": "\n".join(code_lines).strip("\n")}
        elif IMG_RE.match(ln.strip()):
            m = IMG_RE.match(ln.strip())
            yield "img", {"caption": (m.group(1) or "").strip(), "filename": m.group(2).strip()}
            i += 1
        elif ln.startswith("### "):
            yield "h3", ln[4:].strip()
            i += 1
        elif ln.startswith("## "):
            yield "h2", ln[3:].strip()
            i += 1
        elif re.match(r"^[ \t]{2,}[-*•]\s+", ln):
            yield "ul2", re.sub(r"^\s*[-*•]\s+", "", ln).strip()
            i += 1
        elif re.match(r"^\s*[-*•]\s+", ln):
            yield "ul", re.sub(r"^\s*[-*•]\s+", "", ln).strip()
            i += 1
        elif re.match(r"^\s*\d+[\.\)]\s+", ln):
            yield "ol", re.sub(r"^\s*\d+[\.\)]\s+", "", ln).strip()
            i += 1
        elif _starts_table(lines, i):
            single_col_ok = bool(i + 1 < len(lines) and SEP_ROW_RE.match(lines[i + 1]))
            rows = []
            while i < len(lines) and _is_table_line(lines[i], allow_single_col=single_col_ok):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                    rows.append(cells)
                i += 1
            if len(rows) >= 2:
                yield "table", rows
            elif rows:
                yield "p", " — ".join(rows[0])
        else:
            para = [ln.strip()]
            i += 1
            while (
                i < len(lines)
                and lines[i].strip()
                and not lines[i].strip().startswith("```")
                and not re.fullmatch(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*", lines[i])
                and not IMG_RE.match(lines[i].strip())
                and not re.match(r"^(#{2,3}\s|\s*[-*•]\s|\s*\d+[\.\)]\s)", lines[i])
                and not _starts_table(lines, i)
            ):
                para.append(lines[i].strip())
                i += 1
            yield "p", " ".join(para)


def _add_inline_runs(
    par: Any,
    text: str,
    font_name: str,
    font_size: float,
    color_rgb: RGBColor,
    force_bold: bool = False,
    force_italic: bool = False,
) -> None:
    def _emit_code(code_txt: str, bold: bool, italic: bool) -> None:
        r = par.add_run(code_txt)
        _set_font_all_scripts(r, "Consolas")
        r.font.size = Pt(max(9.5, font_size - 1.5))
        r.font.color.rgb = color_rgb
        if bold:
            r.bold = True
        if italic:
            r.italic = True

    def _emit_text(txt: str, bold: bool, italic: bool) -> None:
        r = par.add_run(txt)
        _set_font_all_scripts(r, font_name)
        r.font.size = Pt(font_size)
        r.font.color.rgb = color_rgb
        if bold:
            r.bold = True
        if italic:
            r.italic = True

    tokens = INLINE_TOKEN_RE.split(text or "")
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
            _emit_code(tok[1:-1], force_bold, force_italic)
        elif tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            # Recursively render nested `inline code` inside **bold** (e.g. **Abstract Class (`Vehicle`):**)
            inner = tok[2:-2]
            for sub in re.split(r"(`[^`\n]+`)", inner):
                if not sub:
                    continue
                if sub.startswith("`") and sub.endswith("`") and len(sub) > 2:
                    _emit_code(sub[1:-1], True, force_italic)
                else:
                    _emit_text(sub, True, force_italic)
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            inner = tok[1:-1]
            for sub in re.split(r"(`[^`\n]+`)", inner):
                if not sub:
                    continue
                if sub.startswith("`") and sub.endswith("`") and len(sub) > 2:
                    _emit_code(sub[1:-1], force_bold, True)
                else:
                    _emit_text(sub, force_bold, True)
        else:
            _emit_text(tok, force_bold, force_italic)


def _estimate_toc_entries(
    sections: list[dict[str, Any]],
    has_cover: bool,
    has_toc: bool,
    has_refs: bool,
    heading_style: str,
) -> list[tuple[str, int]]:
    """Compute deterministic TOC entries (title, start_page) so the TOC is populated immediately without field placeholders."""
    start_page = 1 + (1 if has_cover else 0) + (1 if has_toc else 0)
    # Approximate capacity per page at 12pt / 1.5 line spacing: ~320 words (tables/images count extra)
    words_per_page = 320.0
    cursor_pages = 0.0
    entries: list[tuple[str, int]] = []
    for idx, sec in enumerate(sections, start=1):
        raw_label = (sec.get("heading") or f"Question {sec.get('question_number', idx)}").strip()
        label = (
            f"{idx}. {raw_label}"
            if heading_style == "numbered" and not raw_label.startswith(f"{idx}.")
            else raw_label
        )
        entries.append((label, start_page + int(math.floor(cursor_pages))))
        body = (sec.get("edited_text") or sec.get("generated_text") or "").strip()
        wc = len(body.split())
        extra_weight = 0
        for kind, payload in parse_blocks(body):
            if kind == "table":
                extra_weight += max(90, len(payload) * 28)
            elif kind == "img":
                extra_weight += 160
            elif kind == "code":
                extra_weight += max(60, len((payload.get("code") or "").splitlines()) * 14)
        cursor_pages += max(0.35, (wc + extra_weight) / words_per_page)
    if has_refs:
        entries.append(("References", start_page + int(math.floor(cursor_pages))))
    return entries


def build_docx(project: dict[str, Any], sections: list[dict[str, Any]], cfg: dict[str, Any], out: Path) -> None:
    c = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if v is not None and v != ""}}
    template = c.get("template") or "hec_standard"
    is_hec = template == "hec_standard"

    font_name = "Times New Roman" if is_hec else (c.get("font") or "Times New Roman")
    font_size = float(c.get("font_size") or 12)
    line_spacing = float(c.get("line_spacing") or 1.5)
    margin = float(c.get("margin_cm") or 2.54)
    heading_style = c.get("heading_style") or ("hec" if is_hec else "classic")
    justify_body = True if is_hec else (c.get("alignment", "justify") == "justify")
    center_tables = True if is_hec else bool(c.get("center_tables", True))
    center_images = True if is_hec else bool(c.get("center_images", True))

    black_rgb = RGBColor(0x00, 0x00, 0x00)
    body_rgb = black_rgb if (is_hec or c.get("text_color", "black") == "black") else RGBColor(0x18, 0x18, 0x1B)
    accent_rgb = black_rgb if (is_hec or c.get("text_color", "black") == "black") else RGBColor(0x1E, 0x3A, 0x8A)

    doc = Document()
    _enable_update_fields_on_open(doc)

    for sec in doc.sections:
        sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Cm(margin)
        if c["cover_page"]:
            sec.different_first_page_header_footer = True

    # Usable width in twips (1 inch = 1440 twips; 1 cm = 566.93 twips)
    page_w_twips = int(doc.sections[0].page_width.twips)
    usable_twips = max(5760, page_w_twips - int(2 * margin * 566.93))

    normal = doc.styles["Normal"]
    _set_font_all_scripts(normal, font_name)
    normal.font.size = Pt(font_size)
    normal.font.color.rgb = body_rgb
    normal.paragraph_format.line_spacing = line_spacing
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.widow_control = True
    if justify_body:
        normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY

    for lst_style_name in ("List Bullet", "List Bullet 2", "List Number"):
        try:
            ls = doc.styles[lst_style_name]
            _set_font_all_scripts(ls, font_name)
            ls.font.size = Pt(font_size)
            ls.font.color.rgb = body_rgb
            ls.paragraph_format.line_spacing = line_spacing
            ls.paragraph_format.space_after = Pt(3)
            ls.paragraph_format.widow_control = True
        except KeyError:
            pass

    h_sizes = (
        (("Heading 1", 14.0), ("Heading 2", 13.0), ("Heading 3", 12.0))
        if is_hec
        else (("Heading 1", font_size + 4), ("Heading 2", font_size + 2), ("Heading 3", font_size + 1))
    )
    for level, sz in h_sizes:
        h = doc.styles[level]
        _set_font_all_scripts(h, font_name)
        h.font.size = Pt(sz)
        h.font.bold = True
        h.font.italic = bool(is_hec and level == "Heading 3")
        h.font.color.rgb = accent_rgb if heading_style == "modern" else body_rgb
        h.paragraph_format.space_before = Pt(14 if level == "Heading 1" else 10)
        h.paragraph_format.space_after = Pt(5)
        h.paragraph_format.line_spacing = line_spacing
        h.paragraph_format.keep_with_next = True

    title = _clean_display_title(c["title"] or project.get("title") or "Assignment")
    course_display = " — ".join(
        part for part in [c.get("course_code", "").strip(), (c.get("course") or project.get("subject") or "").strip()] if part
    )
    logo_path = _resolve_asset(c.get("logo_filename", ""))

    cover_rows = [
        ("Submitted By", c.get("student_name", "")),
        ("Roll No. / Reg. No.", c.get("student_id", "")),
        ("Section / Class", c.get("section", "")),
        ("Semester", c.get("semester", "")),
        ("Course Code", c.get("course_code", "")),
        ("Course Title", c.get("course") or project.get("subject") or ""),
        ("Submitted To", c.get("instructor", "")),
        ("Submission Date", c.get("date", "")),
    ]
    cover_rows = [(k, str(v).strip()) for k, v in cover_rows if str(v or "").strip()]

    # ---------- Cover Page (Classic Framed University Title Page matching Sample) ----------
    if c["cover_page"]:
        if template in ("hec_standard", "simple_university"):
            # Crisp full-page black border ONLY on page 1 (cover page)
            _set_first_page_border(doc.sections[0], color_hex="000000", sz="12", space="24")

            # 1. University Name at TOP (Centered, ALL CAPS, Bold Times New Roman 20pt)
            if c.get("institution"):
                p_inst = doc.add_paragraph()
                p_inst.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_inst.paragraph_format.space_before = Pt(34)
                p_inst.paragraph_format.space_after = Pt(4 if c.get("department") else 18)
                p_inst.paragraph_format.line_spacing = 1.15
                r = p_inst.add_run(c["institution"].upper())
                _set_font_all_scripts(r, font_name)
                r.font.size = Pt(20)
                r.bold = True
                r.font.color.rgb = body_rgb

            if c.get("department"):
                p_dept = doc.add_paragraph()
                p_dept.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_dept.paragraph_format.space_before = Pt(0)
                p_dept.paragraph_format.space_after = Pt(14)
                p_dept.paragraph_format.line_spacing = 1.15
                r = p_dept.add_run(c["department"])
                _set_font_all_scripts(r, font_name)
                r.font.size = Pt(12.5)
                r.font.color.rgb = body_rgb

            # 2. Large Centered University Logo directly BELOW University Name
            if logo_path:
                p_logo = doc.add_paragraph()
                p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_logo.paragraph_format.space_before = Pt(10)
                p_logo.paragraph_format.space_after = Pt(28)
                p_logo.add_run().add_picture(str(logo_path), width=Inches(2.35))

            # 3. Centered Bold + Underlined Assignment Title (18pt)
            p_title = doc.add_paragraph()
            p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_title.paragraph_format.space_before = Pt(10 if logo_path else 56)
            p_title.paragraph_format.space_after = Pt(38)
            p_title.paragraph_format.line_spacing = 1.2
            r_t = p_title.add_run(title)
            _set_font_all_scripts(r_t, font_name)
            r_t.font.size = Pt(18)
            r_t.bold = True
            r_t.underline = True
            r_t.font.color.rgb = body_rgb

            # 4. Clean Indented Bold-Label + Underlined-Value Metadata Block
            def _add_cover_line(label: str, value: str, suffix: str = "") -> None:
                if not value.strip() and not suffix.strip():
                    return
                pm = doc.add_paragraph()
                pm.alignment = WD_ALIGN_PARAGRAPH.LEFT
                pm.paragraph_format.left_indent = Inches(0.6)
                pm.paragraph_format.space_before = Pt(0)
                pm.paragraph_format.space_after = Pt(12)
                pm.paragraph_format.line_spacing = 1.35

                rl = pm.add_run(f"{label}: ")
                _set_font_all_scripts(rl, font_name)
                rl.bold = True
                rl.font.size = Pt(13.5)
                rl.font.color.rgb = body_rgb

                if value.strip():
                    rv = pm.add_run(value.strip())
                    _set_font_all_scripts(rv, font_name)
                    rv.underline = True
                    rv.font.size = Pt(13.5)
                    rv.font.color.rgb = body_rgb

                if suffix.strip():
                    rs = pm.add_run(f" {suffix.strip()}")
                    _set_font_all_scripts(rs, font_name)
                    rs.font.size = Pt(13.5)
                    rs.font.color.rgb = body_rgb

            subj_val = course_display or (c.get("course") or project.get("subject") or "")
            _add_cover_line("Subject", subj_val)
            _add_cover_line("Submitted To", c.get("instructor", ""))

            s_name = (c.get("student_name") or "").strip()
            s_id = (c.get("student_id") or "").strip()
            if s_name or s_id:
                _add_cover_line("Submitted By", s_name or s_id, f"({s_id})" if (s_name and s_id) else "")

            sec_parts = [p for p in ((c.get("section") or "").strip(), (c.get("semester") or "").strip()) if p]
            if sec_parts:
                _add_cover_line("Section / Semester" if len(sec_parts) == 2 else ("Section" if c.get("section") else "Semester"), " · ".join(sec_parts))

            _add_cover_line("Submission Date", c.get("date", ""))

            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        else:
            if logo_path:
                p_logo = doc.add_paragraph()
                p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_logo.paragraph_format.space_before = Pt(12)
                p_logo.paragraph_format.space_after = Pt(14)
                p_logo.add_run().add_picture(str(logo_path), width=Inches(1.5))
            if not logo_path:
                for _ in range(2):
                    doc.add_paragraph()
            align = WD_ALIGN_PARAGRAPH.LEFT if template == "clean_academic" else WD_ALIGN_PARAGRAPH.CENTER
            if c.get("institution"):
                p_inst = doc.add_paragraph()
                p_inst.alignment = align
                p_inst.paragraph_format.space_after = Pt(6)
                r = p_inst.add_run(c["institution"])
                _set_font_all_scripts(r, font_name)
                r.font.size = Pt(13)
                r.font.color.rgb = body_rgb

            if c.get("department"):
                p_d = doc.add_paragraph()
                p_d.alignment = align
                p_d.paragraph_format.space_after = Pt(16)
                r = p_d.add_run(c["department"])
                _set_font_all_scripts(r, font_name)
                r.font.size = Pt(11.5)
                r.font.color.rgb = body_rgb

            p_title = doc.add_paragraph()
            p_title.alignment = align
            p_title.paragraph_format.space_after = Pt(12)
            r_t = p_title.add_run(title)
            _set_font_all_scripts(r_t, font_name)
            r_t.font.size = Pt(24)
            r_t.bold = True
            r_t.font.color.rgb = accent_rgb

            p_rule = doc.add_paragraph()
            p_rule.paragraph_format.space_after = Pt(28)
            _add_bottom_border(p_rule, "254EDB" if template == "clean_academic" and c.get("text_color") != "black" else "000000", "8")

            for label, val in cover_rows:
                p_m = doc.add_paragraph()
                p_m.alignment = align
                p_m.paragraph_format.space_after = Pt(6)
                r1 = p_m.add_run(f"{label}: ")
                _set_font_all_scripts(r1, font_name)
                r1.bold = True
                r1.font.size = Pt(12)
                r1.font.color.rgb = body_rgb
                r2 = p_m.add_run(val)
                _set_font_all_scripts(r2, font_name)
                r2.font.size = Pt(12)
                r2.font.color.rgb = body_rgb

            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    else:
        if logo_path:
            p_logo = doc.add_paragraph()
            p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_logo.add_run().add_picture(str(logo_path), width=Inches(1.1))
        p_t = doc.add_paragraph()
        p_t.alignment = WD_ALIGN_PARAGRAPH.CENTER if is_hec else WD_ALIGN_PARAGRAPH.LEFT
        p_t.paragraph_format.space_after = Pt(4)
        r_t = p_t.add_run(title)
        _set_font_all_scripts(r_t, font_name)
        r_t.font.size = Pt(16)
        r_t.bold = True
        r_t.font.color.rgb = accent_rgb
        if cover_rows:
            p_m = doc.add_paragraph()
            p_m.alignment = WD_ALIGN_PARAGRAPH.CENTER if is_hec else WD_ALIGN_PARAGRAPH.LEFT
            p_m.paragraph_format.space_after = Pt(12)
            _add_bottom_border(p_m, "000000" if is_hec else "D1D5DB", "4")
            r_m = p_m.add_run("  |  ".join(f"{k}: {v}" for k, v in cover_rows))
            _set_font_all_scripts(r_m, font_name)
            r_m.font.size = Pt(10.5)
            r_m.font.color.rgb = body_rgb

    # ---------- Running Header & Page Numbers ----------
    header_p = doc.sections[0].header.paragraphs[0]
    header_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hr = header_p.add_run(course_display or title)
    _set_font_all_scripts(hr, font_name)
    hr.font.size = Pt(9.5)
    hr.font.color.rgb = body_rgb if is_hec else RGBColor(0x6B, 0x72, 0x80)

    if c["page_numbers"]:
        footer_p = doc.sections[0].footer.paragraphs[0]
        footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fr_pre = footer_p.add_run("Page ")
        _set_font_all_scripts(fr_pre, font_name)
        fr_pre.font.size = Pt(10)
        fr_pre.font.color.rgb = body_rgb
        _add_field(footer_p.add_run(), "PAGE", font_name, body_rgb)

    # ---------- Populated Publication-Grade Table of Contents (Live PAGEREF Bookmarks + Cached Fallback!) ----------
    refs_clean = (c.get("references") or "").strip()
    if c["toc"]:
        h_toc = doc.add_heading("Table of Contents", level=1)
        h_toc.alignment = WD_ALIGN_PARAGRAPH.LEFT
        entries = _estimate_toc_entries(
            sections,
            has_cover=bool(c["cover_page"]),
            has_toc=True,
            has_refs=bool(refs_clean),
            heading_style=heading_style,
        )
        toc_tbl = doc.add_table(rows=len(entries) + 1, cols=2)
        toc_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_table_borders(toc_tbl, borderless=True)
        _configure_table_layout(
            toc_tbl,
            [int(usable_twips * 0.85), int(usable_twips * 0.15)],
            cell_pad_v=70,
            cell_pad_h=60,
            repeat_header=False,
        )
        # Continuous solid bottom border across BOTH header cells (no white gap in the middle!)
        for ci, h_lbl in enumerate(("Section", "Page")):
            cell = toc_tbl.cell(0, ci)
            _set_cell_borders(cell, bottom=("single", "8", "000000"))
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if ci == 1 else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_after = Pt(4)
            r = p.add_run(h_lbl)
            _set_font_all_scripts(r, font_name)
            r.bold = True
            r.font.size = Pt(12)
            r.font.color.rgb = body_rgb
        for r_idx, (sec_title, pg_num) in enumerate(entries, start=1):
            is_ref_entry = bool(refs_clean and r_idx == len(entries))
            bmk_name = "_toc_refs" if is_ref_entry else f"_toc_sec_{r_idx}"
            c_left, c_right = toc_tbl.cell(r_idx, 0), toc_tbl.cell(r_idx, 1)
            _set_cell_borders(c_left, bottom=("dotted", "4", "D1D5DB"))
            _set_cell_borders(c_right, bottom=("dotted", "4", "D1D5DB"))
            pl = c_left.paragraphs[0]
            pl.alignment = WD_ALIGN_PARAGRAPH.LEFT
            pl.paragraph_format.space_before = Pt(2)
            pl.paragraph_format.space_after = Pt(2)
            pl.paragraph_format.line_spacing = 1.25
            rl = pl.add_run(sec_title)
            _set_font_all_scripts(rl, font_name)
            rl.font.size = Pt(12)
            rl.font.color.rgb = body_rgb

            pr = c_right.paragraphs[0]
            pr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            pr.paragraph_format.space_before = Pt(2)
            pr.paragraph_format.space_after = Pt(2)
            pr.paragraph_format.line_spacing = 1.25
            # Live PAGEREF field updates automatically to exact real page in Word/LibreOffice PDF, with clean cached fallback!
            _add_field(
                pr.add_run(),
                f"PAGEREF {bmk_name} \\h",
                font_name=font_name,
                color_rgb=body_rgb,
                font_size=12.0,
                cached_text=str(pg_num),
            )
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # ---------- Sections ----------
    figure_counter = 0
    for idx, sec in enumerate(sections, start=1):
        body = (sec.get("edited_text") or sec.get("generated_text") or "").strip()
        qnum = str(sec.get("question_number", idx)).strip()
        raw_label = (sec.get("heading") or f"Question {qnum}").strip()
        blocks = list(parse_blocks(body))

        # Deduplicate leading "## Question N: Title" so the document never prints two Question headings back-to-back
        if blocks and blocks[0][0] == "h2":
            first_h2 = str(blocks[0][1]).strip()
            if re.match(rf"^Question\s*{re.escape(qnum)}\b", first_h2, re.I):
                if raw_label.lower() == f"question {qnum}".lower() and len(first_h2) > len(raw_label):
                    raw_label = first_h2
                blocks = blocks[1:]

        heading_text = (
            f"{idx}. {raw_label}"
            if heading_style == "numbered" and not raw_label.startswith(f"{idx}.")
            else raw_label
        )

        h_par = doc.add_heading(heading_text, level=1)
        h_par.alignment = WD_ALIGN_PARAGRAPH.LEFT
        _add_bookmark(h_par, idx, f"_toc_sec_{idx}")
        if heading_style == "modern" and not is_hec:
            _add_bottom_border(h_par, "E5E7EB", "4")

        h2_size = 13.0 if is_hec else (font_size + 2)
        h3_size = 12.0 if is_hec else (font_size + 1)
        h_color = accent_rgb if heading_style == "modern" else body_rgb

        for b_idx, (kind, payload) in enumerate(blocks):
            if kind == "h2":
                h2 = doc.add_heading("", level=2)
                h2.alignment = WD_ALIGN_PARAGRAPH.LEFT
                _add_inline_runs(h2, str(payload), font_name, h2_size, h_color, force_bold=True)
            elif kind == "h3":
                h3 = doc.add_heading("", level=3)
                h3.alignment = WD_ALIGN_PARAGRAPH.LEFT
                _add_inline_runs(h3, str(payload), font_name, h3_size, h_color, force_bold=True, force_italic=is_hec)
            elif kind == "code":
                lang_lbl = (payload.get("lang") or "").strip().upper()
                has_lang = bool(lang_lbl)
                code_tbl = doc.add_table(rows=2 if has_lang else 1, cols=1)
                code_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
                _set_table_borders(code_tbl, "D1D5DB")
                _configure_table_layout(code_tbl, [usable_twips], cell_pad_v=90, cell_pad_h=150, repeat_header=False)
                if has_lang:
                    hcell = code_tbl.cell(0, 0)
                    _shade_cell(hcell, "EDEDED")
                    _set_cell_borders(hcell, left=("single", "18", "334155"), bottom=("single", "4", "D1D5DB"))
                    ph = hcell.paragraphs[0]
                    ph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    ph.paragraph_format.space_before = Pt(0)
                    ph.paragraph_format.space_after = Pt(0)
                    ph.paragraph_format.line_spacing = 1.0
                    ph.paragraph_format.keep_with_next = True
                    rh = ph.add_run(lang_lbl)
                    _set_font_all_scripts(rh, "Consolas")
                    rh.bold = True
                    rh.font.size = Pt(8.0)
                    rh.font.color.rgb = RGBColor(0x33, 0x41, 0x55)
                cell = code_tbl.cell(1 if has_lang else 0, 0)
                _shade_cell(cell, "F8F8F8")
                _set_cell_borders(cell, left=("single", "18", "334155"))
                p_code = cell.paragraphs[0]
                p_code.alignment = WD_ALIGN_PARAGRAPH.LEFT
                p_code.paragraph_format.space_before = Pt(0)
                p_code.paragraph_format.space_after = Pt(0)
                p_code.paragraph_format.line_spacing = 1.15
                code_lines = (payload.get("code") or "").splitlines()
                if len(code_lines) <= 18:
                    p_code.paragraph_format.keep_together = True
                for li, cln in enumerate(code_lines):
                    r_c = p_code.add_run(cln)
                    _set_font_all_scripts(r_c, "Consolas")
                    r_c.font.size = Pt(9.5)
                    r_c.font.color.rgb = body_rgb
                    if li < len(code_lines) - 1:
                        r_c.add_break()
                _add_compact_spacer(doc, 4.0)
            elif kind == "ul2":
                p = doc.add_paragraph(style="List Bullet 2")
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify_body else WD_ALIGN_PARAGRAPH.LEFT
                _add_inline_runs(p, payload, font_name, font_size, body_rgb)
            elif kind == "ul":
                p = doc.add_paragraph(style="List Bullet")
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify_body else WD_ALIGN_PARAGRAPH.LEFT
                _add_inline_runs(p, payload, font_name, font_size, body_rgb)
            elif kind == "ol":
                p = doc.add_paragraph(style="List Number")
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify_body else WD_ALIGN_PARAGRAPH.LEFT
                _add_inline_runs(p, payload, font_name, font_size, body_rgb)
            elif kind == "img":
                img_path = _resolve_asset(payload["filename"])
                if img_path:
                    figure_counter += 1
                    p_img = doc.add_paragraph()
                    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER if center_images else WD_ALIGN_PARAGRAPH.LEFT
                    p_img.paragraph_format.space_before = Pt(8)
                    p_img.paragraph_format.space_after = Pt(4)
                    p_img.paragraph_format.keep_with_next = True
                    p_img.add_run().add_picture(str(img_path), width=Inches(4.8))
                    caption = payload.get("caption") or f"Figure {figure_counter}"
                    p_cap = doc.add_paragraph()
                    p_cap.alignment = WD_ALIGN_PARAGRAPH.CENTER if center_images else WD_ALIGN_PARAGRAPH.LEFT
                    p_cap.paragraph_format.space_after = Pt(10)
                    rc = p_cap.add_run(
                        caption if caption.lower().startswith("figure") else f"Figure {figure_counter}: {caption}"
                    )
                    _set_font_all_scripts(rc, font_name)
                    rc.italic = True
                    rc.font.size = Pt(11)
                    rc.font.color.rgb = body_rgb
            elif kind == "table" and payload:
                cols = max(len(r) for r in payload)
                norm_rows = [r + [""] * (cols - len(r)) for r in payload]
                col_widths = _compute_col_widths_twips(norm_rows, usable_twips)
                tbl = doc.add_table(rows=len(norm_rows), cols=cols)
                tbl.alignment = WD_TABLE_ALIGNMENT.CENTER if center_tables else WD_TABLE_ALIGNMENT.LEFT
                _set_table_borders(tbl, "000000")
                _configure_table_layout(tbl, col_widths, cell_pad_v=90, cell_pad_h=120, repeat_header=True)
                cell_font_sz = min(font_size, 11.0 if cols >= 5 else 11.5)
                keep_whole_table = len(norm_rows) <= 6
                for r_idx, row in enumerate(norm_rows):
                    for c_idx in range(cols):
                        val = _protect_short_expressions(row[c_idx])
                        cell = tbl.cell(r_idx, c_idx)
                        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                        p_cell = cell.paragraphs[0]
                        p_cell.alignment = WD_ALIGN_PARAGRAPH.CENTER if center_tables else WD_ALIGN_PARAGRAPH.LEFT
                        p_cell.paragraph_format.space_before = Pt(2)
                        p_cell.paragraph_format.space_after = Pt(2)
                        p_cell.paragraph_format.line_spacing = 1.15
                        if keep_whole_table and r_idx < len(norm_rows) - 1:
                            p_cell.paragraph_format.keep_with_next = True
                        _add_inline_runs(
                            p_cell,
                            val,
                            font_name,
                            cell_font_sz,
                            body_rgb,
                            force_bold=(r_idx == 0),
                        )
                        if r_idx == 0:
                            _shade_cell(cell, "F2F2F2" if is_hec else "EEF2FF")
                _add_compact_spacer(doc, 5.0)
            else:
                p = doc.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify_body else WD_ALIGN_PARAGRAPH.LEFT
                # Keep short bold lead-in labels attached to the table/list/code block directly below them
                is_lead_in = (
                    len(payload) < 95
                    and (payload.startswith("**") and (payload.endswith("**") or payload.endswith(":**") or payload.endswith("**:")))
                    and b_idx + 1 < len(blocks)
                    and blocks[b_idx + 1][0] in ("table", "code", "ul", "ol")
                )
                if is_lead_in:
                    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    p.paragraph_format.space_before = Pt(6)
                    p.paragraph_format.space_after = Pt(3)
                    p.paragraph_format.keep_with_next = True
                _add_inline_runs(p, payload, font_name, font_size, body_rgb)

    # ---------- References ----------
    if refs_clean:
        h_ref = doc.add_heading("References", level=1)
        _add_bookmark(h_ref, len(sections) + 1, "_toc_refs")
        for ln in refs_clean.splitlines():
            if ln.strip():
                p_ref = doc.add_paragraph()
                p_ref.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY if justify_body else WD_ALIGN_PARAGRAPH.LEFT
                p_ref.paragraph_format.left_indent = Cm(1.27)
                p_ref.paragraph_format.first_line_indent = Cm(-1.27)
                _add_inline_runs(p_ref, ln.strip(), font_name, font_size, body_rgb)

    doc.save(out)


def convert_to_pdf(
    docx_path: Path,
    pdf_path: Path,
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> str:
    """
    Convert finalized DOCX to PDF with live field update pass:
      1. LibreOffice headless (updates fields during conversion)
      2. Microsoft Word COM (explicitly runs doc.Fields.Update() before ExportAsFixedFormat PDF)
      3. Publication-grade ReportLab fallback (Times-Roman, Black, Justified, wrapped/centered tables)
    """
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        for cand in (
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        ):
            if Path(cand).exists():
                soffice = cand
                break

    if soffice:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(pdf_path.parent), str(docx_path)],
            check=True,
            timeout=180,
            capture_output=True,
        )
        produced = pdf_path.parent / (docx_path.stem + ".pdf")
        if produced.exists() and produced != pdf_path:
            produced.replace(pdf_path)
        if pdf_path.exists():
            return "libreoffice"

    # Microsoft Word COM with explicit field-update pass
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        word = None
        wdoc = None
        try:
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            wdoc = word.Documents.Open(str(docx_path.resolve()))
            wdoc.Fields.Update()
            for toc in wdoc.TablesOfContents:
                toc.Update()
            wdoc.ExportAsFixedFormat(str(pdf_path.resolve()), 17)  # 17 = wdExportFormatPDF
            wdoc.Close(False)
            wdoc = None
            if pdf_path.exists():
                return "microsoft_word"
        finally:
            if wdoc is not None:
                try:
                    wdoc.Close(False)
                except Exception:
                    pass
            if word is not None:
                try:
                    word.Quit()
                except Exception:
                    pass
            pythoncom.CoUninitialize()
    except Exception:
        pass

    # Clean HEC-compatible ReportLab fallback with wrapped Paragraph cells and repeatRows=1
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Image as RLImage, PageBreak, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

    c = {**DEFAULTS, **(cfg or {})}
    ss = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "HECBody",
        parent=ss["BodyText"],
        fontName="Times-Roman",
        fontSize=float(c.get("font_size") or 12),
        leading=float(c.get("font_size") or 12) * float(c.get("line_spacing") or 1.5),
        textColor=colors.black,
        alignment=TA_JUSTIFY if c.get("alignment", "justify") == "justify" else TA_LEFT,
    )
    cell_style = ParagraphStyle(
        "HECCell",
        parent=ss["BodyText"],
        fontName="Times-Roman",
        fontSize=10.5,
        leading=13,
        textColor=colors.black,
        alignment=TA_CENTER if c.get("center_tables", True) else TA_LEFT,
    )
    cell_head_style = ParagraphStyle("HECCellHead", parent=cell_style, fontName="Times-Bold")
    code_style = ParagraphStyle(
        "HECCode",
        parent=ss["Code"],
        fontName="Courier",
        fontSize=8.5,
        leading=11,
        textColor=colors.black,
        backColor=colors.Color(0.97, 0.97, 0.97),
        leftIndent=6,
        rightIndent=6,
    )
    h1_style = ParagraphStyle(
        "HECH1", parent=ss["Heading1"], fontName="Times-Bold", fontSize=14, textColor=colors.black, keepWithNext=True
    )
    h2_style = ParagraphStyle(
        "HECH2", parent=ss["Heading2"], fontName="Times-Bold", fontSize=13, textColor=colors.black, keepWithNext=True
    )
    center_style = ParagraphStyle("HECCenter", parent=body_style, alignment=TA_CENTER, fontName="Times-Roman")
    title_style = ParagraphStyle("HECTitle", parent=h1_style, fontSize=18, alignment=TA_CENTER, spaceAfter=12)

    def _rl_markup(raw_txt: str) -> str:
        """Convert inline **bold**, *italic*, and `code` (including nested `code` inside **bold**) to ReportLab XML."""
        def _sub_code(inner: str) -> str:
            res_p: list[str] = []
            for sub in re.split(r"(`[^`\n]+`)", inner):
                if not sub:
                    continue
                if sub.startswith("`") and sub.endswith("`") and len(sub) > 2:
                    res_p.append(f'<font name="Courier" size="10">{escape(sub[1:-1])}</font>')
                else:
                    res_p.append(escape(sub))
            return "".join(res_p)

        parts = INLINE_TOKEN_RE.split(raw_txt or "")
        out_p: list[str] = []
        for tok in parts:
            if not tok:
                continue
            if tok.startswith("`") and tok.endswith("`") and len(tok) > 2:
                out_p.append(f'<font name="Courier" size="10">{escape(tok[1:-1])}</font>')
            elif tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
                out_p.append(f"<b>{_sub_code(tok[2:-2])}</b>")
            elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
                out_p.append(f"<i>{_sub_code(tok[1:-1])}</i>")
            else:
                out_p.append(escape(tok))
        return "".join(out_p)

    story: list[Any] = []
    title = _clean_display_title(c.get("title") or project.get("title") or "Assignment")
    logo_path = _resolve_asset(c.get("logo_filename", ""))
    usable_pt = A4[0] - 2 * float(c.get("margin_cm") or 2.54) * 28.35

    cover_meta_style = ParagraphStyle(
        "HECCoverMeta",
        parent=body_style,
        fontName="Times-Roman",
        fontSize=13.5,
        leading=20,
        leftIndent=38,
        spaceAfter=10,
        alignment=TA_LEFT,
    )
    uni_style = ParagraphStyle(
        "HECUni", parent=title_style, fontName="Times-Bold", fontSize=20, leading=24, spaceBefore=26, spaceAfter=6
    )

    if c.get("cover_page", True):
        if c.get("institution"):
            story.append(Paragraph(f"<b>{escape(str(c['institution']).upper())}</b>", uni_style))
        if c.get("department"):
            story.append(Paragraph(escape(str(c["department"])), center_style))
        story.append(Spacer(1, 14))
        if logo_path:
            img = RLImage(str(logo_path), width=168, height=168, kind="proportional")
            img.hAlign = "CENTER"
            story.append(img)
            story.append(Spacer(1, 24))
        else:
            story.append(Spacer(1, 34))
        story.append(Paragraph(f"<b><u>{escape(str(title))}</u></b>", title_style))
        story.append(Spacer(1, 28))

        subj_txt = " — ".join(
            p for p in (str(c.get("course_code") or "").strip(), str(c.get("course") or project.get("subject") or "").strip()) if p
        )
        s_name = str(c.get("student_name") or "").strip()
        s_id = str(c.get("student_id") or "").strip()
        sec_parts = [p for p in (str(c.get("section") or "").strip(), str(c.get("semester") or "").strip()) if p]
        meta_lines: list[str] = []
        if subj_txt:
            meta_lines.append(f"<b>Subject:</b> <u>{escape(subj_txt)}</u>")
        if c.get("instructor"):
            meta_lines.append(f"<b>Submitted To:</b> <u>{escape(str(c['instructor']).strip())}</u>")
        if s_name or s_id:
            if s_name and s_id:
                meta_lines.append(f"<b>Submitted By:</b> <u>{escape(s_name)}</u> ({escape(s_id)})")
            else:
                meta_lines.append(f"<b>Submitted By:</b> <u>{escape(s_name or s_id)}</u>")
        if sec_parts:
            lbl = "Section / Semester" if len(sec_parts) == 2 else ("Section" if c.get("section") else "Semester")
            meta_lines.append(f"<b>{lbl}:</b> <u>{escape(' · '.join(sec_parts))}</u>")
        if c.get("date"):
            meta_lines.append(f"<b>Submission Date:</b> <u>{escape(str(c['date']).strip())}</u>")
        for ml in meta_lines:
            story.append(Paragraph(ml, cover_meta_style))
        story.append(PageBreak())

    sub_bullet_style = ParagraphStyle("HECSubBullet", parent=body_style, leftIndent=24)

    for sec in sections:
        heading = sec.get("heading") or f"Question {sec.get('question_number', '')}"
        story.append(Paragraph(escape(str(heading)), h1_style))
        story.append(Spacer(1, 4))
        for kind, payload in parse_blocks(sec.get("edited_text") or sec.get("generated_text") or ""):
            if kind in ("h2", "h3"):
                story.append(Paragraph(_rl_markup(str(payload)), h2_style))
            elif kind == "code":
                story.append(Preformatted(payload.get("code") or "", code_style))
                story.append(Spacer(1, 6))
            elif kind == "ul2":
                story.append(Paragraph(f"&circ; {_rl_markup(str(payload))}", sub_bullet_style))
            elif kind in ("ul", "ol"):
                story.append(Paragraph(f"&bull; {_rl_markup(str(payload))}", body_style))
            elif kind == "img":
                ip = _resolve_asset(payload["filename"])
                if ip:
                    im = RLImage(str(ip), width=320, height=220, kind="proportional")
                    im.hAlign = "CENTER"
                    story.append(im)
                    if payload.get("caption"):
                        story.append(Paragraph(f"<i>{escape(payload['caption'])}</i>", center_style))
            elif kind == "table" and payload:
                cols = max(len(r) for r in payload)
                norm = [r + [""] * (cols - len(r)) for r in payload]
                twips = _compute_col_widths_twips(norm, int(usable_pt * 20))
                col_pts = [w / 20.0 for w in twips]
                rl_rows = [
                    [
                        Paragraph(
                            _rl_markup(_protect_short_expressions(cell)),
                            cell_head_style if r_i == 0 else cell_style,
                        )
                        for cell in row
                    ]
                    for r_i, row in enumerate(norm)
                ]
                tbl = Table(rl_rows, colWidths=col_pts, repeatRows=1, hAlign="CENTER")
                tbl.setStyle(TableStyle([
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.Color(0.95, 0.95, 0.95)),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]))
                story.append(tbl)
                story.append(Spacer(1, 8))
            else:
                story.append(Paragraph(_rl_markup(str(payload)), body_style))
            story.append(Spacer(1, 5))

    if (c.get("references") or "").strip():
        story.append(Paragraph("References", h1_style))
        for ln in str(c["references"]).splitlines():
            if ln.strip():
                story.append(Paragraph(escape(ln.strip()), body_style))
                story.append(Spacer(1, 4))

    def _draw_cover_border(canvas: Any, _doc: Any) -> None:
        if c.get("cover_page", True):
            canvas.saveState()
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(1.4)
            m = 26
            canvas.rect(m, m, A4[0] - 2 * m, A4[1] - 2 * m)
            canvas.restoreState()

    SimpleDocTemplate(str(pdf_path), pagesize=A4).build(story, onFirstPage=_draw_cover_border)
    return "reportlab_fallback"
