"""Export endpoints — generate downloadable reports in military-standard formats."""

import io
import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

router = APIRouter(tags=["export"])


class ExportRequest(BaseModel):
    """Request body for report export. Accepts the full scenario analysis result."""

    bluf: str = ""
    executive_summary: str = ""
    key_findings: list[str] = Field(default_factory=list)
    authorities_and_constraints: list[dict] = Field(default_factory=list)
    contested_positions: list[dict] = Field(default_factory=list)
    recommended_actions: list[dict] = Field(default_factory=list)
    decision_matrix: list[dict] = Field(default_factory=list)
    legal_caveats: list[str] = Field(default_factory=list)
    cross_country_impacts: list[dict] = Field(default_factory=list)
    scenario_summary: str = ""
    risk: dict = Field(default_factory=dict)
    citations: list[str] = Field(default_factory=list)
    citation_details: list[dict] = Field(default_factory=list)


@router.post("/export/docx")
async def export_docx(req: ExportRequest):
    """Generate a DOCX legal memorandum from scenario analysis results.

    Returns a downloadable .docx file formatted as a military legal brief.
    """
    try:
        buf = _build_legal_memo_docx(req)
    except Exception as e:
        log.error("DOCX export failed: %s", e)
        raise HTTPException(500, "Failed to generate document.")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"arctic_legal_brief_{timestamp}.docx"

    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _build_legal_memo_docx(req: ExportRequest) -> io.BytesIO:
    """Build a DOCX legal memorandum from analysis results."""
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc = Document()

    # ── Page setup ──
    section = doc.sections[0]
    section.top_margin = Inches(1)
    section.bottom_margin = Inches(1)
    section.left_margin = Inches(1.25)
    section.right_margin = Inches(1.25)

    # ── Header block (military memo format) ──
    _add_header_block(doc, req)

    # ── BLUF ──
    if req.bluf:
        _add_section_heading(doc, "BOTTOM LINE UP FRONT (BLUF)")
        p = doc.add_paragraph(req.bluf)
        p.style.font.size = Pt(11)

    # ── Executive Summary ──
    if req.executive_summary:
        _add_section_heading(doc, "EXECUTIVE SUMMARY")
        p = doc.add_paragraph(req.executive_summary)
        p.style.font.size = Pt(11)

    # ── Key Findings ──
    if req.key_findings:
        _add_section_heading(doc, "KEY FINDINGS")
        for i, finding in enumerate(req.key_findings, 1):
            p = doc.add_paragraph(f"{i}. {finding}")
            p.paragraph_format.space_after = Pt(4)

    # ── Authorities & Constraints ──
    if req.authorities_and_constraints:
        _add_section_heading(doc, "APPLICABLE LEGAL AUTHORITIES")
        for auth in req.authorities_and_constraints:
            p = doc.add_paragraph()
            run = p.add_run(auth.get("authority", ""))
            run.bold = True
            run.font.size = Pt(11)

            status = auth.get("status", "")
            if status:
                run = p.add_run(f"  [{status.upper()}]")
                run.font.size = Pt(9)
                run.font.color.rgb = (
                    RGBColor(0x22, 0xC5, 0x5E)
                    if status == "established"
                    else RGBColor(0xEA, 0xB3, 0x08)
                    if status == "contested"
                    else RGBColor(0x63, 0x66, 0xF1)
                )

            applies = auth.get("applies_because", "")
            if applies:
                doc.add_paragraph(
                    f"Applies because: {applies}"
                ).paragraph_format.left_indent = Inches(0.3)

            constraint = auth.get("constraint", "")
            if constraint:
                doc.add_paragraph(
                    f"Constraint: {constraint}"
                ).paragraph_format.left_indent = Inches(0.3)

    # ── Contested Legal Positions ──
    if req.contested_positions:
        _add_section_heading(doc, "CONTESTED LEGAL POSITIONS")
        for i, cp in enumerate(req.contested_positions, 1):
            issue = cp.get("issue", "")
            if issue:
                p = doc.add_paragraph()
                run = p.add_run(f"Issue {i}: {issue}")
                run.bold = True
                run.font.size = Pt(11)

            for ap in cp.get("actor_positions", []) or []:
                actor = ap.get("actor", "")
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.3)
                run = p.add_run(actor)
                run.bold = True
                run.font.size = Pt(10)

                position = ap.get("position", "")
                if position:
                    p = doc.add_paragraph(f"Position: {position}")
                    p.paragraph_format.left_indent = Inches(0.5)

                legal_basis = ap.get("legal_basis", []) or []
                if legal_basis:
                    p = doc.add_paragraph(
                        f"Legal Basis: {', '.join(str(lb) for lb in legal_basis)}"
                    )
                    p.paragraph_format.left_indent = Inches(0.5)

                weakness = ap.get("weakness", "")
                if weakness:
                    p = doc.add_paragraph(f"Weakness: {weakness}")
                    p.paragraph_format.left_indent = Inches(0.5)

                ev_ids = ap.get("evidence_ids", []) or []
                if ev_ids:
                    p = doc.add_paragraph(
                        f"Evidence IDs: {', '.join(str(e) for e in ev_ids)}"
                    )
                    p.paragraph_format.left_indent = Inches(0.5)

            triggers = cp.get("decision_triggers", []) or []
            if triggers:
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.3)
                run = p.add_run("Decision-Changing Facts:")
                run.bold = True
                run.font.size = Pt(10)
                for t in triggers:
                    pp = doc.add_paragraph(f"• {t}")
                    pp.paragraph_format.left_indent = Inches(0.5)

            op_effect = cp.get("operational_effect", "")
            if op_effect:
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.3)
                run = p.add_run("Operational Effect: ")
                run.bold = True
                run.font.size = Pt(10)
                p.add_run(op_effect).font.size = Pt(10)

    # ── Recommended Actions ──
    if req.recommended_actions:
        _add_section_heading(doc, "RECOMMENDED COURSES OF ACTION")
        for i, action in enumerate(req.recommended_actions, 1):
            risk = action.get("risk_level", "unknown").upper()
            p = doc.add_paragraph()
            run = p.add_run(f"COA {i} [{risk} RISK]: ")
            run.bold = True
            p.add_run(action.get("action", ""))

            basis = action.get("legal_basis", "")
            if basis:
                doc.add_paragraph(
                    f"Legal Basis: {basis}"
                ).paragraph_format.left_indent = Inches(0.3)

            trigger = action.get("trigger", "")
            if trigger:
                doc.add_paragraph(
                    f"Trigger: {trigger}"
                ).paragraph_format.left_indent = Inches(0.3)

            for field_label, field_key in [
                ("Benefit", "benefit"),
                ("Downside", "downside"),
                ("Escalation Risk", "escalation_risk"),
                ("Switch Trigger", "switch_trigger"),
                ("Considerations", "considerations"),
            ]:
                val = action.get(field_key, "")
                if val:
                    doc.add_paragraph(
                        f"{field_label}: {val}"
                    ).paragraph_format.left_indent = Inches(0.3)

    # ── Decision Matrix ──
    if req.decision_matrix:
        _add_section_heading(doc, "DECISION MATRIX")
        table = doc.add_table(rows=1, cols=4)
        table.style = "Table Grid"
        headers = ["Condition", "Legal Regime", "Action Required", "Risk if Violated"]
        for i, h in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = h
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.bold = True
                    run.font.size = Pt(9)

        for row_data in req.decision_matrix:
            row = table.add_row()
            row.cells[0].text = row_data.get("condition", "")
            row.cells[1].text = row_data.get("legal_regime", "")
            row.cells[2].text = row_data.get("action_required", "")
            row.cells[3].text = row_data.get("risk_if_violated", "")
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(9)

    # ── Legal Caveats ──
    if req.legal_caveats:
        _add_section_heading(doc, "LEGAL CAVEATS AND UNRESOLVED QUESTIONS")
        for caveat in req.legal_caveats:
            doc.add_paragraph(caveat, style="List Bullet")

    # ── Cross-Country Impacts ──
    if req.cross_country_impacts:
        _add_section_heading(doc, "CROSS-COUNTRY IMPACTS")
        for impact in req.cross_country_impacts:
            desc = impact.get("description", "")
            countries = ", ".join(impact.get("countries_affected", []))
            if desc:
                doc.add_paragraph(f"{desc} (Affects: {countries})")

    # ── Risk Assessment ──
    risk = req.risk
    if risk and risk.get("overall_score") is not None:
        _add_section_heading(doc, "RISK ASSESSMENT")
        overall = risk.get("overall", "unknown").upper()
        score = risk.get("overall_score", 0)
        doc.add_paragraph(f"Overall Risk Level: {overall} ({round(score * 100)}%)")

        dimensions = risk.get("dimensions", [])
        if dimensions:
            for dim in dimensions:
                name = dim.get("name", dim.get("dimension", ""))
                dscore = dim.get("score", 0)
                doc.add_paragraph(f"  {name}: {round(dscore * 100)}%")

    # ── Sources Cited ──
    if req.citation_details:
        _add_section_heading(doc, "SOURCES CITED")
        for i, cite in enumerate(req.citation_details, 1):
            sid = cite.get("source_id", "")
            title = cite.get("title", "Unknown")
            tier = cite.get("tier", "")
            url = cite.get("url", "")
            line = f"{i}. [{sid}] {title}"
            if tier:
                line += f" (Tier: {tier})"
            p = doc.add_paragraph(line)
            p.paragraph_format.space_after = Pt(2)
            if url:
                run = p.add_run(f"\n   {url}")
                run.font.size = Pt(8)
                run.font.color.rgb = RGBColor(0x63, 0x66, 0xF1)

    # ── Footer ──
    doc.add_paragraph()
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(
        f"Generated by Arctic Policy Intelligence Engine | {datetime.now().strftime('%d %B %Y %H:%M UTC')}\n"
        "UNCLASSIFIED // FOR OFFICIAL USE ONLY"
    )
    run.font.size = Pt(8)
    run.font.color.rgb = RGBColor(0x99, 0x99, 0x99)

    # ── Serialize ──
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf


def _add_header_block(doc, req: ExportRequest):
    """Add military memo header block."""
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    # Classification banner
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("UNCLASSIFIED // FOR OFFICIAL USE ONLY")
    run.bold = True
    run.font.size = Pt(10)
    run.font.color.rgb = RGBColor(0x22, 0x8B, 0x22)

    # Memo header
    doc.add_paragraph()
    header_lines = [
        ("MEMORANDUM FOR:", "Decision Authority"),
        ("FROM:", "Arctic Policy Intelligence Engine (Automated Analysis)"),
        (
            "SUBJECT:",
            req.scenario_summary[:120]
            if req.scenario_summary
            else "Arctic Policy Analysis",
        ),
        ("DATE:", datetime.now().strftime("%d %B %Y")),
    ]
    for label, value in header_lines:
        p = doc.add_paragraph()
        run = p.add_run(label + " ")
        run.bold = True
        run.font.size = Pt(11)
        p.add_run(value).font.size = Pt(11)

    # Separator
    doc.add_paragraph("_" * 72)


def _add_section_heading(doc, title: str):
    """Add a section heading with consistent formatting."""
    from docx.shared import Pt

    doc.add_paragraph()
    p = doc.add_paragraph()
    run = p.add_run(title)
    run.bold = True
    run.font.size = Pt(12)
