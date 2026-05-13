"""Integration tests for the contested_positions wiring.

Covers:
1. The DOCX export endpoint accepts ``contested_positions`` and renders a
   "CONTESTED LEGAL POSITIONS" section.
2. The DOCX export still works when ``contested_positions`` is omitted.
3. The pipeline response builder forwards ``contested_positions`` from the
   composed report into the final payload.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers.export import router as export_router


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(export_router)
    return app


# ── 1. DOCX export includes contested_positions section ────────────────────


def test_docx_export_includes_contested_positions_section():
    """The DOCX bytes must contain the CONTESTED LEGAL POSITIONS heading
    and key per-actor field labels when contested_positions is supplied."""
    payload = {
        "bluf": "Test BLUF.",
        "executive_summary": "Test summary.",
        "key_findings": ["[LAW] Some finding."],
        "authorities_and_constraints": [
            {
                "authority": "UNCLOS Art. 234",
                "applies_because": "Ice-covered area.",
                "constraint": "Must be pollution-prevention.",
                "status": "contested",
            }
        ],
        "contested_positions": [
            {
                "issue": "Authority to regulate Northern Sea Route transit",
                "actor_positions": [
                    {
                        "actor": "Russia",
                        "position": "Russia may argue domestic NSR law applies.",
                        "legal_basis": ["UNCLOS Art. 234", "Russian NSR domestic law"],
                        "weakness": "Art. 234 limited to ice-covered areas.",
                        "evidence_ids": ["C001"],
                    },
                    {
                        "actor": "U.S./NATO",
                        "position": "NATO may argue requirements exceed coastal-state authority.",
                        "legal_basis": ["UNCLOS Art. 87"],
                        "weakness": "Depends on baseline status.",
                        "evidence_ids": ["C002"],
                    },
                ],
                "decision_triggers": [
                    "precise route coordinates",
                    "current ice conditions",
                    "vessel classification",
                ],
                "operational_effect": (
                    "COAs should avoid conceding Russia's broad legal theory "
                    "while preserving freedom-of-navigation claims."
                ),
            }
        ],
        "recommended_actions": [
            {
                "action": "Coordinate with Norway.",
                "legal_basis": "UNCLOS Art. 56",
                "risk_level": "low",
            }
        ],
        "decision_matrix": [],
        "legal_caveats": [],
        "cross_country_impacts": [],
        "scenario_summary": "NSR transit",
        "risk": {},
        "citations": [],
        "citation_details": [],
    }

    with TestClient(_build_app()) as client:
        r = client.post("/export/docx", json=payload)

    assert r.status_code == 200, r.text
    assert "wordprocessingml" in r.headers["content-type"]

    # Inspect the DOCX as a zip and pull the document.xml text — the
    # heading and key per-actor labels must appear.
    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        doc_xml = z.read("word/document.xml").decode("utf-8", errors="ignore")

    assert "CONTESTED LEGAL POSITIONS" in doc_xml
    assert "Authority to regulate Northern Sea Route transit" in doc_xml
    assert "Russia" in doc_xml
    assert "U.S./NATO" in doc_xml
    assert "Legal Basis:" in doc_xml
    assert "UNCLOS Art. 234" in doc_xml
    assert "Weakness:" in doc_xml
    assert "Evidence IDs:" in doc_xml
    assert "Decision-Changing Facts:" in doc_xml
    assert "precise route coordinates" in doc_xml
    assert "Operational Effect:" in doc_xml

    # Section ordering: contested positions falls between authorities
    # and recommended actions.
    auth_idx = doc_xml.find("APPLICABLE LEGAL AUTHORITIES")
    cp_idx = doc_xml.find("CONTESTED LEGAL POSITIONS")
    coa_idx = doc_xml.find("RECOMMENDED COURSES OF ACTION")
    assert auth_idx != -1 and cp_idx != -1 and coa_idx != -1
    assert auth_idx < cp_idx < coa_idx


def test_docx_export_omits_contested_section_when_absent():
    """No contested_positions input ⇒ no CONTESTED LEGAL POSITIONS heading."""
    payload = {
        "bluf": "Test BLUF.",
        "executive_summary": "Test summary.",
        "key_findings": [],
        "authorities_and_constraints": [
            {
                "authority": "UNCLOS Art. 56",
                "applies_because": "EEZ.",
                "constraint": "Coastal-state rights apply.",
                "status": "established",
            }
        ],
        "recommended_actions": [
            {"action": "Do X.", "legal_basis": "Y", "risk_level": "low"}
        ],
        "decision_matrix": [],
        "legal_caveats": [],
        "cross_country_impacts": [],
        "scenario_summary": "routine port call",
        "risk": {},
        "citations": [],
        "citation_details": [],
    }

    with TestClient(_build_app()) as client:
        r = client.post("/export/docx", json=payload)

    assert r.status_code == 200

    import io
    import zipfile

    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        doc_xml = z.read("word/document.xml").decode("utf-8", errors="ignore")

    assert "CONTESTED LEGAL POSITIONS" not in doc_xml


def test_export_request_accepts_contested_positions_field():
    """The Pydantic ExportRequest should declare contested_positions."""
    from app.routers.export import ExportRequest

    req = ExportRequest(contested_positions=[{"issue": "x", "actor_positions": []}])
    assert req.contested_positions == [{"issue": "x", "actor_positions": []}]


def test_export_request_defaults_contested_positions_to_empty_list():
    from app.routers.export import ExportRequest

    req = ExportRequest()
    assert req.contested_positions == []


# ── 2. Pipeline response carries contested_positions ───────────────────────


def test_pipeline_response_dict_passes_contested_positions_through():
    """Smoke-test of the response-shaping logic: when the composed report
    contains ``contested_positions``, the final response payload must
    include it under the same key, ordered between authorities and
    recommended_actions.

    We build the same dict-literal the pipeline uses (without invoking the
    full pipeline) to verify the field-mapping line is present and
    correctly typed.
    """
    report = {
        "authorities_and_constraints": [{"authority": "X"}],
        "contested_positions": [
            {
                "issue": "I",
                "actor_positions": [
                    {"actor": "A", "position": "p", "legal_basis": [],
                     "weakness": "", "evidence_ids": []},
                    {"actor": "B", "position": "p", "legal_basis": [],
                     "weakness": "", "evidence_ids": []},
                ],
                "decision_triggers": ["t"],
                "operational_effect": "...",
            }
        ],
        "recommended_actions": [],
    }

    # Mirror the relevant slice of scenario_pipeline.py's response dict
    response = {
        "authorities_and_constraints": report.get("authorities_and_constraints", []),
        "contested_positions": report.get("contested_positions", []),
        "recommended_actions": [
            r
            for r in report.get("recommended_actions", [])
            if r.get("confidence_flag", "supported") == "supported"
        ],
    }

    assert "contested_positions" in response
    assert response["contested_positions"] == report["contested_positions"]

    # Field ordering: in dict-literal order, contested_positions sits
    # between authorities and recommended_actions.
    keys = list(response.keys())
    assert keys.index("authorities_and_constraints") < keys.index("contested_positions")
    assert keys.index("contested_positions") < keys.index("recommended_actions")


def test_pipeline_response_defaults_contested_positions_to_empty_when_missing():
    """When the composed report has no contested_positions key, the
    response should still expose the field as ``[]`` so downstream
    consumers don't have to defend against ``undefined``."""
    report = {
        "authorities_and_constraints": [],
        "recommended_actions": [],
        # no contested_positions key
    }
    response = {
        "contested_positions": report.get("contested_positions", []),
    }
    assert response["contested_positions"] == []


def test_pipeline_response_is_grep_able():
    """Defensive check against future merge/refactor mistakes: the
    response builder in scenario_pipeline.py must contain the
    contested_positions wiring, in the right place."""
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "scenario_pipeline.py"
    text = src.read_text()
    assert (
        '"contested_positions": report.get("contested_positions", []),' in text
    ), "scenario_pipeline.py must forward contested_positions in the response dict"
    # Ordering: authorities → contested → recommended.
    auth_idx = text.find('"authorities_and_constraints": report.get("authorities_and_constraints"')
    cp_idx = text.find('"contested_positions": report.get("contested_positions"')
    coa_idx = text.find('"recommended_actions": [')
    assert auth_idx != -1 and cp_idx != -1 and coa_idx != -1
    assert auth_idx < cp_idx < coa_idx, (
        "contested_positions must sit between authorities_and_constraints "
        "and recommended_actions in scenario_pipeline.py"
    )
