"""
Convert Backend_Architecture_Report.md to a professional Word document.
"""

import re
from pathlib import Path

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import nsdecls
from docx.oxml import parse_xml

# ── paths ──────────────────────────────────────────────────────
DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"
MD_PATH = DOCS_DIR / "Backend_Architecture_Report.md"
DOCX_PATH = DOCS_DIR / "Backend_Architecture_Report.docx"


# ── style helpers ──────────────────────────────────────────────


def set_cell_shading(cell, color_hex: str):
    """Apply background shading to a table cell."""
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{color_hex}" w:val="clear"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def add_formatted_run(
    paragraph,
    text: str,
    bold=False,
    italic=False,
    font_name="Calibri",
    font_size=None,
    color=None,
    code=False,
):
    """Add a run with formatting to a paragraph."""
    run = paragraph.add_run(text)
    run.font.name = font_name
    if font_size:
        run.font.size = Pt(font_size)
    if bold:
        run.bold = True
    if italic:
        run.italic = True
    if color:
        run.font.color.rgb = RGBColor(*color)
    if code:
        run.font.name = "Consolas"
        run.font.size = Pt(8.5)
        run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x2E)
    return run


def parse_inline(paragraph, text: str, base_size=11, base_font="Calibri"):
    """Parse inline markdown (bold, italic, inline code) into runs."""
    # Pattern: **bold**, *italic*, `code`
    tokens = re.split(r"(\*\*.*?\*\*|\*.*?\*|`[^`]+`)", text)
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**"):
            add_formatted_run(
                paragraph,
                tok[2:-2],
                bold=True,
                font_name=base_font,
                font_size=base_size,
            )
        elif tok.startswith("*") and tok.endswith("*") and not tok.startswith("**"):
            add_formatted_run(
                paragraph,
                tok[1:-1],
                italic=True,
                font_name=base_font,
                font_size=base_size,
            )
        elif tok.startswith("`") and tok.endswith("`"):
            add_formatted_run(paragraph, tok[1:-1], code=True)
        else:
            add_formatted_run(paragraph, tok, font_name=base_font, font_size=base_size)


# ── document setup ─────────────────────────────────────────────


def setup_document(doc: Document):
    """Configure page layout, default styles, headers/footers."""
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.8)
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)

    # Default style
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Calibri"
    font.size = Pt(11)
    font.color.rgb = RGBColor(0x1A, 0x1A, 0x2E)
    pf = style.paragraph_format
    pf.space_after = Pt(4)
    pf.space_before = Pt(2)
    pf.line_spacing = 1.15

    # Heading styles
    for level, (size, color_tuple) in {
        1: (22, (0x0B, 0x22, 0x65)),
        2: (16, (0x0F, 0x3D, 0x91)),
        3: (13, (0x1A, 0x56, 0xB8)),
        4: (11.5, (0x2A, 0x6E, 0xCF)),
    }.items():
        hs = doc.styles[f"Heading {level}"]
        hs.font.name = "Calibri"
        hs.font.size = Pt(size)
        hs.font.bold = True
        hs.font.color.rgb = RGBColor(*color_tuple)
        hs.paragraph_format.space_before = Pt(18 if level <= 2 else 12)
        hs.paragraph_format.space_after = Pt(6)
        hs.paragraph_format.keep_with_next = True


def add_cover_page(doc: Document):
    """Add a professional title/cover page."""
    for _ in range(6):
        doc.add_paragraph("")

    # Title
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("ARCTIC POLICY INTELLIGENCE ENGINE")
    run.font.name = "Calibri"
    run.font.size = Pt(28)
    run.font.bold = True
    run.font.color.rgb = RGBColor(0x0B, 0x22, 0x65)

    # Subtitle
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("Backend Architecture Report")
    run.font.name = "Calibri"
    run.font.size = Pt(20)
    run.font.color.rgb = RGBColor(0x0F, 0x3D, 0x91)

    # Divider line
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("━" * 50)
    run.font.color.rgb = RGBColor(0x0F, 0x3D, 0x91)
    run.font.size = Pt(12)

    doc.add_paragraph("")

    # Metadata
    meta_lines = [
        ("Project:", "Team Watchtower — 202610-001"),
        ("Classification:", "Technical Documentation — Internal"),
        ("Version:", "Deep-Dive Edition"),
        ("Date:", "March 29, 2026"),
        ("Codebase:", "~15,000+ lines of Python across 80+ modules"),
    ]
    for label, value in meta_lines:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        add_formatted_run(
            p, label + " ", bold=True, font_size=11, color=(0x0F, 0x3D, 0x91)
        )
        add_formatted_run(p, value, font_size=11, color=(0x33, 0x33, 0x33))

    doc.add_page_break()


def extract_headings_from_md(md_path: Path) -> list[tuple[int, str]]:
    """Extract all ## and ### headings from the markdown file."""
    headings = []
    for line in md_path.read_text(encoding="utf-8").split("\n"):
        stripped = line.strip()
        if stripped.startswith("### "):
            headings.append((3, stripped[4:]))
        elif stripped.startswith("## "):
            headings.append((2, stripped[3:]))
    return headings


def add_table_of_contents(doc: Document, md_path: Path):
    """Build a static, pre-populated Table of Contents from MD headings."""
    doc.add_heading("Table of Contents", level=1)
    doc.add_paragraph("")  # spacer

    headings = extract_headings_from_md(md_path)

    for level, title in headings:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(1)
        p.paragraph_format.space_before = Pt(1)

        if level == 2:
            # Section heading — bold, navy, no indent
            p.paragraph_format.left_indent = Inches(0)
            add_formatted_run(
                p, title, bold=True, font_size=11, color=(0x0B, 0x22, 0x65)
            )
        elif level == 3:
            # Subsection — regular, indented, grey
            p.paragraph_format.left_indent = Inches(0.35)
            add_formatted_run(
                p, title, bold=False, font_size=10, color=(0x44, 0x44, 0x44)
            )

    doc.add_page_break()


# ── markdown parsing ───────────────────────────────────────────


def parse_md_table(lines: list[str], doc: Document):
    """Parse a markdown table into a styled Word table."""
    # Filter out separator lines (|---|---|)
    data_lines = []
    for line in lines:
        stripped = line.strip().strip("|").strip()
        if stripped and not re.match(r"^[\s\-:|]+$", stripped):
            data_lines.append(line)

    if not data_lines:
        return

    rows_data = []
    for line in data_lines:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows_data.append(cells)

    if not rows_data:
        return

    num_cols = max(len(r) for r in rows_data)
    # Pad rows
    for r in rows_data:
        while len(r) < num_cols:
            r.append("")

    table = doc.add_table(rows=len(rows_data), cols=num_cols)
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    table.style = "Table Grid"

    for i, row_data in enumerate(rows_data):
        row = table.rows[i]
        for j, cell_text in enumerate(row_data):
            cell = row.cells[j]
            cell.text = ""
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.space_before = Pt(2)

            if i == 0:
                # Header row
                set_cell_shading(cell, "0B2265")
                add_formatted_run(
                    p, cell_text, bold=True, font_size=9.5, color=(0xFF, 0xFF, 0xFF)
                )
            else:
                # Alternate row shading
                if i % 2 == 0:
                    set_cell_shading(cell, "F0F4FA")
                parse_inline(p, cell_text, base_size=9.5)

    doc.add_paragraph("")  # spacing


def parse_code_block(lines: list[str], doc: Document):
    """Render a code/diagram block with monospace styling and background."""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.left_indent = Inches(0.2)

    # Add shading to the paragraph
    pPr = p._p.get_or_add_pPr()
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="F5F5F0" w:val="clear"/>')
    pPr.append(shading)

    text = "\n".join(lines)
    run = p.add_run(text)
    run.font.name = "Consolas"
    run.font.size = Pt(7.5)
    run.font.color.rgb = RGBColor(0x1A, 0x1A, 0x2E)


def convert_md_to_docx(md_path: Path, docx_path: Path):
    """Main conversion: read .md, produce .docx."""
    doc = Document()
    setup_document(doc)
    add_cover_page(doc)
    add_table_of_contents(doc, md_path)

    raw = md_path.read_text(encoding="utf-8")
    lines = raw.split("\n")

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # ── skip the MD title (# Arctic ...) ──
        if stripped.startswith("# ") and i < 5:
            i += 1
            continue

        # ── horizontal rule ──
        if stripped == "---":
            # Add a subtle divider
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = p.add_run("─" * 80)
            run.font.size = Pt(6)
            run.font.color.rgb = RGBColor(0xBB, 0xBB, 0xBB)
            i += 1
            continue

        # ── headings ──
        if stripped.startswith("#### "):
            doc.add_heading(stripped[5:], level=4)
            i += 1
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:], level=3)
            i += 1
            continue
        if stripped.startswith("## "):
            text = stripped[3:]
            doc.add_heading(text, level=2)
            i += 1
            continue

        # ── code / diagram blocks ──
        if stripped.startswith("```"):
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            parse_code_block(code_lines, doc)
            i += 1  # skip closing ```
            continue

        # ── tables ──
        if "|" in stripped and stripped.startswith("|"):
            table_lines = []
            while (
                i < len(lines)
                and "|" in lines[i].strip()
                and lines[i].strip().startswith("|")
            ):
                table_lines.append(lines[i])
                i += 1
            parse_md_table(table_lines, doc)
            continue

        # ── numbered list items ──
        num_match = re.match(r"^(\d+)\.\s+(.*)", stripped)
        if num_match:
            p = doc.add_paragraph(style="List Number")
            p.paragraph_format.left_indent = Inches(0.4)
            p.paragraph_format.space_after = Pt(3)
            parse_inline(p, num_match.group(2), base_size=11)
            i += 1
            continue

        # ── bullet list items ──
        if stripped.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            p.paragraph_format.left_indent = Inches(0.4)
            p.paragraph_format.space_after = Pt(3)
            parse_inline(p, stripped[2:], base_size=11)
            i += 1
            continue

        # ── empty lines ──
        if not stripped:
            i += 1
            continue

        # ── regular paragraphs ──
        p = doc.add_paragraph()
        parse_inline(p, stripped, base_size=11)
        i += 1

    # ── footer ──
    section = doc.sections[0]
    footer = section.footer
    footer.is_linked_to_previous = False
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = fp.add_run(
        "Arctic Policy Intelligence Engine — Backend Architecture Report — CONFIDENTIAL"
    )
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)
    run.font.name = "Calibri"

    # ── page numbers ──
    add_page_numbers(doc)

    doc.save(str(docx_path))
    print(f"✅ Saved: {docx_path}")
    print(f"   Size: {docx_path.stat().st_size / 1024:.0f} KB")


def add_page_numbers(doc: Document):
    """Add page numbers to the footer."""
    section = doc.sections[0]
    footer = section.footer
    p = footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT

    run = p.add_run()
    fld_char_begin = parse_xml(f'<w:fldChar {nsdecls("w")} w:fldCharType="begin"/>')
    run._r.append(fld_char_begin)

    run2 = p.add_run()
    instr = parse_xml(
        f'<w:instrText {nsdecls("w")} xml:space="preserve"> PAGE </w:instrText>'
    )
    run2._r.append(instr)

    run3 = p.add_run()
    fld_char_separate = parse_xml(
        f'<w:fldChar {nsdecls("w")} w:fldCharType="separate"/>'
    )
    run3._r.append(fld_char_separate)

    run4 = p.add_run("1")
    run4.font.size = Pt(8)
    run4.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

    run5 = p.add_run()
    fld_char_end = parse_xml(f'<w:fldChar {nsdecls("w")} w:fldCharType="end"/>')
    run5._r.append(fld_char_end)


if __name__ == "__main__":
    convert_md_to_docx(MD_PATH, DOCX_PATH)
