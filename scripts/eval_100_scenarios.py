#!/usr/bin/env python3
"""
Evaluation harness: run 100 scenario queries against the live backend
and collect timing, quality, and structural metrics for pattern analysis.

Usage:
    python scripts/eval_100_scenarios.py [--start N] [--end M] [--concurrency 2]

Results are saved incrementally to data/eval/eval_100_results.jsonl
Final summary is written to data/eval/eval_100_summary.json

── Full Eval Execution Guide ──────────────────────────────────────────────
These eval scripts require real LLM API keys and a populated curated.db.
They are NOT run in CI (too expensive / slow).

To run locally:
    export OPENAI_API_KEY="sk-..."
    export EXA_API_KEY="exa-..."
    python scripts/eval_100_scenarios.py

CI only validates eval data integrity (schema, IDs, types) via:
    python -m pytest tests/test_eval_data.py -v

To run eval-marked pytest tests (if any exist):
    python -m pytest -m eval --tb=short
────────────────────────────────────────────────────────────────────────────
"""

import argparse
import asyncio
import json
import os
import time
from pathlib import Path

# Force unbuffered output for background execution
os.environ["PYTHONUNBUFFERED"] = "1"

import httpx

BASE_URL = os.environ.get("EVAL_BASE_URL", "http://localhost:8000")
RESULTS_DIR = Path("data/eval")
RESULTS_FILE = RESULTS_DIR / "eval_100_results.jsonl"
SUMMARY_FILE = RESULTS_DIR / "eval_100_summary.json"

# ── 100 Scenarios ──────────────────────────────────────────────────────
SCENARIOS = [
    "The US Department of the Treasury expands sanctions on a Russian Arctic LNG project and pressures allied firms in Norway to stop providing maritime insurance. What other US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard increases joint Arctic search-and-rescue exercises with Norway near the Barents Sea after a rise in commercial shipping traffic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy funds a large Arctic critical-minerals processing partnership in northern Norway to reduce dependence on Russian supply chains. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State pushes for stronger NATO surveillance flights over the Norwegian and Barents Seas in response to Russian military activity. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US National Oceanic and Atmospheric Administration proposes a new US-Norway data-sharing agreement for Arctic oceanographic monitoring that excludes Russian participation. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of the Interior supports opening additional Arctic offshore leasing in Alaska to offset energy market disruptions caused by sanctions on Russia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Homeland Security increases scrutiny of cargo entering Alaska from ports that have transshipped through northern Norway and then near Russian Arctic routes. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce promotes a 'trusted Arctic supply chains' initiative with Norway that excludes firms with any Russian ownership exposure. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy escorts a research vessel through a disputed Arctic maritime area to demonstrate support for open scientific access. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Environmental Protection Agency urges tighter controls on black-carbon emissions from Arctic shipping, even if compliance raises costs for allied operators in Norway. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government backs a subsea cable project linking Alaska, northern Norway, and other Arctic partners to reduce reliance on routes vulnerable to Russian interference. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports reopening limited Arctic scientific dialogue with Russia to manage pollution and fisheries despite broader geopolitical tensions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense deploys additional missile-tracking assets to northern Norway with Norwegian consent. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce discourages the export of dual-use cold-weather drilling equipment to firms operating in the Russian Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard seeks expanded port access in northern Norway for logistics, refueling, and Arctic patrol support. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State publicly supports Norwegian enforcement actions against Russian fishing vessels suspected of violating rules around Svalbard. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of the Treasury authorizes a narrow sanctions waiver so Norwegian companies can provide emergency safety equipment to Russian Arctic civilian shipping. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense proposes routine bomber task-force flights through Arctic airspace coordinated with Norway. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy and Norway launch a joint initiative on Arctic offshore wind to compete with Russian hydrocarbon influence in the region. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports an international moratorium on deep-sea mining in the Arctic Ocean until stronger environmental rules are in place. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy increases under-ice submarine patrols in areas where Russia is expanding military infrastructure. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce funds market incentives for Arctic Indigenous communities in Norway to preferentially buy goods from NATO-aligned producers instead of Russian suppliers. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department presses Norway to tighten restrictions on Russian tourism and private yacht access in northern ports. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard and Norway establish a standing Arctic oil-spill response task force that would also respond to incidents involving Russian shipping. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports classifying parts of Arctic telecom infrastructure as critical national security assets, limiting foreign investment including Russian-linked capital. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy conducts a FONOP near the Northern Sea Route to challenge what it sees as excessive Russian maritime claims. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of the Interior expands protected habitat designations in Alaska that constrain future military infrastructure siting. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State advocates for stronger Indigenous consultation standards across Arctic governance forums, including in projects meant to counter Russia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy backs small modular reactor cooperation with Norway for remote Arctic communities and installations. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US National Science Foundation seeks to continue selective climate research data exchanges with Russian Arctic institutions despite sanctions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Homeland Security expands customs screening of Arctic seafood imports due to concerns about laundering Russian-origin products through third countries. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports a stronger Norwegian military presence around Svalbard after repeated Russian political signaling. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy deploys autonomous maritime surveillance systems in Arctic waters shared with NATO allies but close to Russian patrol patterns. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce pushes export controls on advanced ice-navigation software to firms with operations in the Russian Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government proposes new Arctic shipping standards requiring real-time emissions and route reporting, increasing compliance burdens on allied fleets. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department supports Norwegian mediation to avoid a fisheries enforcement clash with Russia in the Barents Sea. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense asks Norway to host prepositioned supplies for Arctic contingency operations. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government launches a public diplomacy campaign encouraging Arctic consumers in allied countries to reduce purchases of Russian fuel, seafood, and metals. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard boards a vessel in international waters north of Norway suspected of sanctions evasion involving Russian cargo. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy promotes a trans-Arctic hydrogen corridor with Norway that sidelines Russian exporters. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports new restrictions on cruise tourism in ecologically fragile Arctic areas, including routes popular with Norwegian operators. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department pushes for NATO to treat attacks on Arctic undersea cables as triggers for alliance-level consultation and response. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy transits a surface combatant through waters near Franz Josef Land to challenge what it views as excessive Russian control over navigation. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce supports reshoring rare-earth processing to Alaska and Norway while pressuring Arctic allies to limit Russian mineral imports. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State urges Norway to restrict the activities of Russian state-affiliated research vessels in its Arctic ports. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government funds broadband and satellite resilience projects for remote Arctic communities in NATO states to reduce vulnerability to Russian disruption. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense increases Arctic exercises that temporarily disrupt civilian fishing areas used by Norwegian communities. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Environmental Protection Agency supports a ban on heavy fuel oil use in more Arctic waters, even though this could increase shipping costs for allied supply chains. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard and NOAA conduct expanded Arctic domain awareness patrols that share data with Norway but not with Russia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Treasury works with Norway to freeze assets linked to Russian Arctic infrastructure investors, even at the risk of commercial retaliation. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports a negotiated confidence-building arrangement with Russia to reduce incidents between military aircraft in the European Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense proposes stationing more intelligence, surveillance, and reconnaissance assets in northern Norway focused on Russian submarine activity. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce restricts US participation in an Arctic logistics expo if Russian state-owned firms are invited. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports broader marine protected areas in the Arctic Ocean that constrain future commercial fishing access. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy escorts allied vessels through a contested Arctic strait to reinforce the principle of transit rights. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy seeks closer nuclear safety cooperation with Norway because of risks from Russian reactors and military installations in the Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department backs Norwegian efforts to keep Svalbard governance disputes from escalating into a broader NATO-Russia confrontation. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of the Interior pauses Arctic drilling permits after Indigenous consultation objections, despite arguments about strategic competition with Russia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard proposes a mandatory vessel-tracking regime for parts of the Arctic to reduce collision and spill risks. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government encourages Norway to reduce scientific exchange agreements with Russian Arctic institutions in favor of NATO-only research consortia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports greater Indigenous participation in Arctic Council-style cooperation mechanisms even when strategic tensions with Russia are high. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy conducts an intelligence-focused transit near Russian Arctic military infrastructure without entering waters Russia clearly controls. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce works with Norwegian businesses to certify 'Russia-free Arctic supply chains' for seafood and shipping services. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Homeland Security seeks tighter visa scrutiny for Russian maritime workers entering through allied Arctic ports. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government funds expanded Arctic airfield infrastructure in Alaska and northern Norway that can support both civilian resilience and military mobility. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department endorses a limited maritime incident hotline with Russia for deconfliction in the Arctic while maintaining strong deterrence messaging. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy supports emergency fuel-stockpiling cooperation with Norway to reduce dependence on Russian Arctic energy disruptions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy stages a multinational exercise near a Russian-declared warning zone during peak fishing season. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce offers incentives to Arctic communities in allied countries to source telecommunications hardware from trusted suppliers rather than Russian-linked firms. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Environmental Protection Agency and NOAA support stricter ballast-water enforcement in Arctic waters to prevent invasive species spread. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports a legal challenge to excessive Russian Arctic maritime claims through international legal and diplomatic channels rather than naval operations. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard participates in a joint rescue of a distressed Russian-flagged vessel in Arctic waters despite ongoing sanctions tensions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense requests expanded satellite ground stations in northern Norway for Arctic missile warning and communications. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government promotes alternative shipping corridors and port investments with Norway to reduce the strategic importance of Russian Arctic routes. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State pushes back on Norwegian efforts to preserve some practical fisheries cooperation with Russia. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce and Treasury coordinate a crackdown on Arctic sanctions evasion through shell companies registered in allied jurisdictions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy sends an ice-capable vessel to operate near a disputed continental shelf claim to reinforce open-access norms. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of the Interior supports expanded subsistence protections for Alaska Native communities that limit some commercial extraction plans. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government backs new screening of foreign investment in Arctic ports and logistics hubs, with special concern about Russian-linked capital. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State encourages Norway to support a broader Arctic code of conduct for military and coast guard vessels. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard increases icebreaker presence in the Arctic to support sovereignty, safety, and strategic access goals. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy promotes joint carbon-capture projects in northern Norway to preserve allied Arctic energy production while reducing emissions. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US State Department supports an international agreement limiting military exercises near sensitive Indigenous hunting areas in the Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy conducts a highly publicized Arctic transit to signal deterrence after Russia announces new controls over parts of the Northern Sea Route. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce supports tax credits for Arctic allied firms that replace Russian suppliers with North American or Nordic alternatives. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports a temporary pause on commercial fishing in a newly accessible Arctic zone because climate change has altered ecosystems and monitoring is weak. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Homeland Security increases cyber cooperation with Norway to protect Arctic energy and port infrastructure from Russian-linked attacks. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State advocates for a narrow humanitarian exception allowing medical cooperation with Russian Arctic communities during a cross-border disease outbreak. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Defense establishes a new Arctic operational headquarters focused on the North Atlantic and European Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Coast Guard and Norway begin coordinated enforcement against illegal, unreported, and unregulated fishing that may involve Russian vessels or intermediaries. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce discourages Arctic universities and technology incubators from partnering with Russian marine-navigation firms. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government supports expanded marine scientific protected zones that also happen to constrain future Russian resource access narratives. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy deploys unmanned underwater vehicles in the Arctic for seabed mapping in areas where Russia is also active. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State endorses a Norwegian-led diplomatic initiative to prevent Svalbard disputes from spilling into broader NATO-Russia military competition. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Energy and Commerce support Arctic refinery and processing investments in allied countries to absorb market share lost by Russian Arctic exporters. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government proposes mandatory transparency rules for ships using Arctic routes, including ownership disclosure and sanctions-exposure reporting. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of State supports restoring limited coast-guard-to-coast-guard dialogue with Russia to reduce operational misunderstandings in the Arctic. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Navy conducts a joint operation with Norway to demonstrate access through a disputed Arctic maritime area while avoiding use of force. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US Department of Commerce funds Arctic port modernization in allied countries to draw cargo away from Russian-controlled routes and services. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
    "The US government encourages Norway to adopt stronger due-diligence rules so Arctic public procurement does not indirectly support Russian strategic sectors. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies.",
]

assert len(SCENARIOS) == 100, f"Expected 100 scenarios, got {len(SCENARIOS)}"


def _extract_metrics(idx: int, scenario: str, resp: dict, elapsed_s: float) -> dict:
    """Extract structured metrics from a pipeline response.

    The pipeline response has report fields at the TOP LEVEL (not nested under 'report').
    Key structure: bluf, executive_summary, authorities_and_constraints, recommended_actions,
    key_findings, risk, assessments, diagnostics, comparison_fairness, abstention_decisions, etc.
    """
    diag = resp.get("diagnostics", {})

    # Report structure check — fields are at top level
    has_bluf = bool(resp.get("bluf"))
    has_exec_summary = bool(resp.get("executive_summary"))
    has_authorities = bool(resp.get("authorities_and_constraints"))
    has_recommended = bool(resp.get("recommended_actions"))
    has_key_findings = bool(resp.get("key_findings"))
    has_decision_matrix = bool(resp.get("decision_matrix"))
    has_legal_caveats = bool(resp.get("legal_caveats"))
    has_evidence_gaps = bool(resp.get("evidence_gaps"))

    # Authorities structure — objects vs strings?
    auths = resp.get("authorities_and_constraints", [])
    if not isinstance(auths, list):
        auths = []
    auth_objects = sum(1 for a in auths if isinstance(a, dict))
    auth_strings = sum(1 for a in auths if isinstance(a, str))

    # Recommended actions structure
    recs = resp.get("recommended_actions", [])
    if not isinstance(recs, list):
        recs = []
    rec_objects = sum(1 for r in recs if isinstance(r, dict))
    rec_strings = sum(1 for r in recs if isinstance(r, str))

    # Assessments (per-country/agency evaluations)
    assessments = resp.get("assessments", [])
    countries_in_assessments = set()
    agency_data = {}  # {country: {agency: {satisfied: N, not_satisfied: N}}}
    for a in assessments:
        country = a.get("country", "")
        agency = a.get("agency", "")
        countries_in_assessments.add(country)
        if country not in agency_data:
            agency_data[country] = {}
        if agency not in agency_data[country]:
            agency_data[country][agency] = {
                "satisfied": 0,
                "not_satisfied": 0,
                "total_objectives": 0,
            }
        agency_data[country][agency]["total_objectives"] += 1
        # satisfaction_level or alignment
        alignment = a.get("alignment", a.get("satisfaction_level", ""))
        if alignment in (
            "satisfied",
            "aligned",
            "strongly_aligned",
            "partially_aligned",
        ):
            agency_data[country][agency]["satisfied"] += 1
        elif alignment in (
            "not_satisfied",
            "opposed",
            "strongly_opposed",
            "partially_opposed",
            "misaligned",
        ):
            agency_data[country][agency]["not_satisfied"] += 1

    country_obj_counts = {}
    for c, agencies in agency_data.items():
        total_objs = sum(v["total_objectives"] for v in agencies.values())
        country_obj_counts[c] = {
            "agencies": len(agencies),
            "total_objectives": total_objs,
            "agency_names": list(agencies.keys()),
        }

    # Evidence quality from diagnostics
    evidence_quality = diag.get("evidence_quality", {})

    # Retrieval diagnostics
    source_manifest = resp.get("source_manifest", {})
    total_sources = source_manifest.get("total_sources", 0)
    total_chunks = source_manifest.get("total_chunks", 0)
    tier_mix = source_manifest.get("tier_mix", {})
    evidence_chunks = diag.get("evidence_chunks", 0)
    objectives_retrieved = diag.get("objectives_retrieved", 0)

    # Timing from diagnostics
    timing = {
        "total_s": round(elapsed_s, 2),
        "total_ms_diag": diag.get("total_ms"),
        "parse_ms": diag.get("parse_ms"),
        "retrieval_ms": diag.get("retrieval_ms"),
        "evaluation_ms": diag.get("evaluation_ms"),
        "composition_ms": diag.get("composition_ms"),
        "analysis_ms": diag.get("analysis_ms"),
    }

    # Risk
    risk = resp.get("risk", {})
    overall_risk = risk.get("overall") if isinstance(risk, dict) else None
    overall_risk_score = risk.get("overall_score") if isinstance(risk, dict) else None
    risk_dimensions = risk.get("dimensions", {}) if isinstance(risk, dict) else {}

    # Confidence decomposition
    confidence_decomp = resp.get("confidence_decomposition", {})

    # Claim audit from diagnostics
    claim_audit_diag = diag.get("claim_audit", {})

    # Claim groundings
    resp.get("claim_groundings", [])
    grounding_stats = {
        "total": diag.get("claim_grounding_total", 0),
        "supported": diag.get("claim_grounding_supported", 0),
        "partial": diag.get("claim_grounding_partial", 0),
        "unrelated": diag.get("claim_grounding_unrelated", 0),
    }

    # Fairness
    fairness = resp.get("comparison_fairness", {})
    fairness_score = (
        fairness.get("fairness_score") if isinstance(fairness, dict) else None
    )
    fairness_imbalances = (
        fairness.get("imbalances", []) if isinstance(fairness, dict) else []
    )

    # Abstention
    abstention_decisions = resp.get("abstention_decisions", [])
    abstention_triggered = sum(
        1
        for a in abstention_decisions
        if isinstance(a, dict) and a.get("level") == "ABSTAIN"
    )
    hedge_triggered = sum(
        1
        for a in abstention_decisions
        if isinstance(a, dict) and a.get("level") == "HEDGE"
    )

    # Trust summary
    trust_summary = resp.get("trust_summary", {})

    # Defensibility scorecard
    defensibility = resp.get("defensibility_scorecard", {})

    # Citations
    citations = resp.get("citations", [])
    citation_details = resp.get("citation_details", [])

    # Policy graph
    policy_graph = resp.get("policy_graph", {})

    # Calibration
    calibration = resp.get("calibration", {})

    # Violations and conflicts
    violations = resp.get("violations_by_country", {})
    structured_conflicts = resp.get("structured_conflicts", [])
    policy_gaps = resp.get("policy_gaps", [])

    return {
        "idx": idx,
        "scenario_short": scenario[:120],
        "elapsed_s": round(elapsed_s, 2),
        "status": "success",
        "countries_parsed": diag.get("countries", []),
        "n_countries": len(diag.get("countries", [])),
        "n_actions_parsed": len(resp.get("parsed_actions", [])),
        "n_assessments": len(assessments),
        "timing": timing,
        "retrieval": {
            "evidence_chunks": evidence_chunks,
            "objectives_retrieved": objectives_retrieved,
            "total_sources": total_sources,
            "total_chunks": total_chunks,
            "tier_mix": tier_mix,
        },
        "report_structure": {
            "has_bluf": has_bluf,
            "has_exec_summary": has_exec_summary,
            "has_authorities": has_authorities,
            "has_recommended": has_recommended,
            "has_key_findings": has_key_findings,
            "has_decision_matrix": has_decision_matrix,
            "has_legal_caveats": has_legal_caveats,
            "has_evidence_gaps": has_evidence_gaps,
            "n_authorities": len(auths),
            "auth_objects": auth_objects,
            "auth_strings": auth_strings,
            "n_recommended": len(recs),
            "rec_objects": rec_objects,
            "rec_strings": rec_strings,
            "n_key_findings": len(resp.get("key_findings", [])),
            "bluf_length": len(resp.get("bluf", "")),
            "exec_summary_length": len(resp.get("executive_summary", "")),
        },
        "country_evaluations": country_obj_counts,
        "evidence_quality": evidence_quality,
        "risk": {
            "overall": overall_risk,
            "overall_score": overall_risk_score,
            "dimensions": risk_dimensions,
        },
        "confidence": confidence_decomp,
        "claim_audit": claim_audit_diag,
        "claim_groundings": grounding_stats,
        "fairness": {
            "score": fairness_score,
            "n_imbalances": len(fairness_imbalances),
            "countries_analyzed": fairness.get("countries_analyzed", [])
            if isinstance(fairness, dict)
            else [],
        },
        "abstention": {
            "total_decisions": len(abstention_decisions),
            "triggered": abstention_triggered,
            "hedged": hedge_triggered,
        },
        "trust": trust_summary,
        "defensibility": defensibility,
        "n_citations": len(citations),
        "n_citation_details": len(citation_details),
        "policy_graph": {
            "nodes": policy_graph.get("node_count", 0),
            "edges": policy_graph.get("edge_count", 0),
        },
        "calibration": calibration,
        "violations": {
            c: len(v) if isinstance(v, list) else 0 for c, v in violations.items()
        },
        "n_conflicts": len(structured_conflicts),
        "n_policy_gaps": len(policy_gaps),
    }


async def run_single(client: httpx.AsyncClient, idx: int, scenario: str) -> dict:
    """Run a single scenario through /scenario/analyze and return metrics."""
    t0 = time.time()
    try:
        resp = await client.post(
            f"{BASE_URL}/scenario/analyze",
            json={
                "scenario_text": scenario,
                "use_web": False,
                "include_evidence": False,
            },
            timeout=300.0,  # 5 min per scenario
        )
        elapsed = time.time() - t0

        if resp.status_code != 200:
            return {
                "idx": idx,
                "scenario_short": scenario[:120],
                "elapsed_s": round(elapsed, 2),
                "status": "error",
                "error": f"HTTP {resp.status_code}: {resp.text[:500]}",
            }

        data = resp.json()
        return _extract_metrics(idx, scenario, data, elapsed)

    except Exception as e:
        elapsed = time.time() - t0
        return {
            "idx": idx,
            "scenario_short": scenario[:120],
            "elapsed_s": round(elapsed, 2),
            "status": "error",
            "error": f"{type(e).__name__}: {str(e)[:500]}",
        }


def _already_completed() -> set[int]:
    """Read existing results to find completed scenario indices."""
    done = set()
    if RESULTS_FILE.exists():
        with open(RESULTS_FILE) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("status") == "success":
                        done.add(rec["idx"])
                except json.JSONDecodeError:
                    pass
    return done


def _safe_stat(values: list, key: str = None) -> dict:
    """Compute min/max/mean/median for a list of numbers."""
    if not values:
        return {"min": 0, "max": 0, "mean": 0, "median": 0}
    s = sorted(values)
    n = len(s)
    return {
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
        "mean": round(sum(s) / n, 2),
        "median": round(s[n // 2], 2),
    }


def _build_summary(results: list[dict]) -> dict:
    """Build aggregate summary from all results."""
    successes = [r for r in results if r["status"] == "success"]
    errors = [r for r in results if r["status"] == "error"]

    if not successes:
        return {
            "total": len(results),
            "successes": 0,
            "errors": len(errors),
            "error_details": [
                {"idx": r["idx"], "error": r.get("error", "")[:200]} for r in errors
            ],
        }

    n = len(successes)
    times = sorted([r["elapsed_s"] for r in successes])

    # ── Report structure coverage ──
    struct_keys = [
        "has_bluf",
        "has_exec_summary",
        "has_authorities",
        "has_recommended",
        "has_key_findings",
        "has_decision_matrix",
        "has_legal_caveats",
        "has_evidence_gaps",
    ]
    struct_rates = {}
    for k in struct_keys:
        count = sum(1 for r in successes if r.get("report_structure", {}).get(k))
        struct_rates[k] = round(count / n * 100, 1)

    # ── Authority/recommendation format ──
    total_auths = sum(r["report_structure"]["n_authorities"] for r in successes)
    total_auth_obj = sum(r["report_structure"]["auth_objects"] for r in successes)
    total_auth_str = sum(r["report_structure"]["auth_strings"] for r in successes)
    total_recs = sum(r["report_structure"]["n_recommended"] for r in successes)
    total_rec_obj = sum(r["report_structure"]["rec_objects"] for r in successes)
    total_rec_str = sum(r["report_structure"]["rec_strings"] for r in successes)

    # ── Retrieval stats ──
    evidence_chunks = [r["retrieval"]["evidence_chunks"] for r in successes]
    objectives = [r["retrieval"]["objectives_retrieved"] for r in successes]
    total_sources = [r["retrieval"]["total_sources"] for r in successes]

    # Tier mix aggregation
    all_tier_mixes = {}
    for r in successes:
        for tier, count in r["retrieval"].get("tier_mix", {}).items():
            all_tier_mixes[tier] = all_tier_mixes.get(tier, 0) + count

    # ── Country parsing ──
    country_freq = {}
    n_countries_per_run = [r.get("n_countries", 0) for r in successes]
    for r in successes:
        for c in r.get("countries_parsed", []):
            country_freq[c] = country_freq.get(c, 0) + 1

    # ── Assessment stats ──
    n_assessments = [r.get("n_assessments", 0) for r in successes]

    # ── Agency coverage per country ──
    agency_coverage = {}
    for r in successes:
        for c, cdata in r.get("country_evaluations", {}).items():
            if c not in agency_coverage:
                agency_coverage[c] = {
                    "total_agencies": 0,
                    "total_objectives": 0,
                    "runs": 0,
                    "all_agencies": {},
                }
            agency_coverage[c]["total_agencies"] += cdata["agencies"]
            agency_coverage[c]["total_objectives"] += cdata["total_objectives"]
            agency_coverage[c]["runs"] += 1
            for a in cdata.get("agency_names", []):
                agency_coverage[c]["all_agencies"][a] = (
                    agency_coverage[c]["all_agencies"].get(a, 0) + 1
                )

    # ── Risk level distribution ──
    risk_levels = {}
    risk_scores = [
        r["risk"]["overall_score"]
        for r in successes
        if r.get("risk", {}).get("overall_score") is not None
    ]
    for r in successes:
        level = r.get("risk", {}).get("overall")
        if level:
            risk_levels[level] = risk_levels.get(level, 0) + 1

    # Risk dimension aggregation
    dim_scores = {}
    for r in successes:
        dims = r.get("risk", {}).get("dimensions", {})
        if isinstance(dims, dict):
            for dim, info in dims.items():
                score = info.get("score") if isinstance(info, dict) else info
                if isinstance(score, (int, float)):
                    dim_scores.setdefault(dim, []).append(score)

    # ── Confidence ──
    conf_components = {}
    for r in successes:
        conf = r.get("confidence", {})
        if isinstance(conf, dict):
            for k, v in conf.items():
                if isinstance(v, (int, float)):
                    conf_components.setdefault(k, []).append(v)

    # ── Claim groundings ──
    grounding_supported = [
        r["claim_groundings"]["supported"]
        for r in successes
        if r.get("claim_groundings")
    ]
    grounding_partial = [
        r["claim_groundings"].get("partial", 0)
        for r in successes
        if r.get("claim_groundings")
    ]
    grounding_grounded = [
        r["claim_groundings"]["supported"] + r["claim_groundings"].get("partial", 0)
        for r in successes
        if r.get("claim_groundings")
    ]
    grounding_total = [
        r["claim_groundings"]["total"] for r in successes if r.get("claim_groundings")
    ]

    # ── Fairness ──
    fairness_scores = [
        r["fairness"]["score"]
        for r in successes
        if r.get("fairness", {}).get("score") is not None
    ]
    fairness_imbalanced = sum(
        1 for r in successes if r.get("fairness", {}).get("n_imbalances", 0) > 0
    )

    # ── Abstention ──
    abstention_triggered = sum(
        r.get("abstention", {}).get("triggered", 0) for r in successes
    )
    hedge_triggered = sum(r.get("abstention", {}).get("hedged", 0) for r in successes)
    abstention_total_decisions = sum(
        r.get("abstention", {}).get("total_decisions", 0) for r in successes
    )

    # ── Trust ──
    trust_levels = {}
    for r in successes:
        level = r.get("trust", {}).get("level")
        if level:
            trust_levels[level] = trust_levels.get(level, 0) + 1

    # ── Citations ──
    n_citations = [r.get("n_citations", 0) for r in successes]

    # ── Policy graph ──
    graph_nodes = [r.get("policy_graph", {}).get("nodes", 0) for r in successes]
    graph_edges = [r.get("policy_graph", {}).get("edges", 0) for r in successes]

    # ── Violations/conflicts/gaps ──
    n_conflicts = [r.get("n_conflicts", 0) for r in successes]
    n_gaps = [r.get("n_policy_gaps", 0) for r in successes]

    # ── Calibration ──
    ece_vals = [
        r.get("calibration", {}).get("ece")
        for r in successes
        if r.get("calibration", {}).get("ece") is not None
    ]
    brier_vals = [
        r.get("calibration", {}).get("brier_score")
        for r in successes
        if r.get("calibration", {}).get("brier_score") is not None
    ]

    # ── BLUF length ──
    bluf_lengths = [
        r["report_structure"]["bluf_length"]
        for r in successes
        if r["report_structure"].get("bluf_length")
    ]
    exec_lengths = [
        r["report_structure"]["exec_summary_length"]
        for r in successes
        if r["report_structure"].get("exec_summary_length")
    ]

    # ── Error patterns ──
    error_types = {}
    for r in errors:
        err_msg = r.get("error", "")
        if "timeout" in err_msg.lower() or "TimeoutError" in err_msg:
            etype = "timeout"
        elif "429" in err_msg or "rate" in err_msg.lower():
            etype = "rate_limit"
        elif "500" in err_msg:
            etype = "server_error"
        else:
            etype = "other"
        error_types[etype] = error_types.get(etype, 0) + 1

    return {
        "total": len(results),
        "successes": n,
        "errors": len(errors),
        "error_types": error_types,
        "error_details": [
            {"idx": r["idx"], "error": r.get("error", "")[:200]} for r in errors
        ],
        "timing": {
            "min_s": round(min(times), 2),
            "max_s": round(max(times), 2),
            "mean_s": round(sum(times) / n, 2),
            "median_s": round(times[n // 2], 2),
            "p95_s": round(times[int(n * 0.95)], 2),
            "total_minutes": round(sum(times) / 60, 1),
        },
        "report_structure_rates_pct": struct_rates,
        "authority_format": {
            "total": total_auths,
            "objects": total_auth_obj,
            "strings": total_auth_str,
            "object_rate_pct": round(total_auth_obj / max(total_auths, 1) * 100, 1),
            "avg_per_report": round(total_auths / n, 1),
        },
        "recommendation_format": {
            "total": total_recs,
            "objects": total_rec_obj,
            "strings": total_rec_str,
            "object_rate_pct": round(total_rec_obj / max(total_recs, 1) * 100, 1),
            "avg_per_report": round(total_recs / n, 1),
        },
        "bluf_length": _safe_stat(bluf_lengths),
        "exec_summary_length": _safe_stat(exec_lengths),
        "retrieval": {
            "evidence_chunks": _safe_stat(evidence_chunks),
            "objectives_retrieved": _safe_stat(objectives),
            "total_sources": _safe_stat(total_sources),
            "tier_mix_totals": all_tier_mixes,
        },
        "countries_parsed_freq": dict(
            sorted(country_freq.items(), key=lambda x: -x[1])
        ),
        "countries_per_run": _safe_stat(n_countries_per_run),
        "assessments_per_run": _safe_stat(n_assessments),
        "agency_coverage": {
            c: {
                "runs": v["runs"],
                "avg_agencies": round(v["total_agencies"] / v["runs"], 1),
                "avg_objectives": round(v["total_objectives"] / v["runs"], 1),
                "top_agencies": dict(
                    sorted(v["all_agencies"].items(), key=lambda x: -x[1])[:15]
                ),
            }
            for c, v in sorted(agency_coverage.items(), key=lambda x: -x[1]["runs"])
        },
        "risk": {
            "level_distribution": risk_levels,
            "score_stats": _safe_stat(risk_scores),
            "dimension_means": {
                dim: round(sum(scores) / len(scores), 3)
                for dim, scores in sorted(dim_scores.items())
            },
        },
        "confidence": {k: _safe_stat(v) for k, v in sorted(conf_components.items())},
        "claim_groundings": {
            "total": _safe_stat(grounding_total),
            "supported": _safe_stat(grounding_supported),
            "partial": _safe_stat(grounding_partial),
            "grounded": _safe_stat(grounding_grounded),
            "support_rate_pct": (
                round(sum(grounding_supported) / max(sum(grounding_total), 1) * 100, 1)
                if grounding_total
                else 0
            ),
            "grounded_rate_pct": (
                round(sum(grounding_grounded) / max(sum(grounding_total), 1) * 100, 1)
                if grounding_total
                else 0
            ),
        },
        "fairness": {
            "score_stats": _safe_stat(fairness_scores),
            "runs_with_imbalances": fairness_imbalanced,
            "imbalance_rate_pct": round(fairness_imbalanced / n * 100, 1),
        },
        "abstention": {
            "total_decisions": abstention_total_decisions,
            "triggered": abstention_triggered,
            "hedged": hedge_triggered,
            "trigger_rate_pct": round(
                abstention_triggered / max(abstention_total_decisions, 1) * 100, 1
            ),
            "hedge_rate_pct": round(
                hedge_triggered / max(abstention_total_decisions, 1) * 100, 1
            ),
        },
        "trust_levels": trust_levels,
        "citations": _safe_stat(n_citations),
        "policy_graph": {
            "nodes": _safe_stat(graph_nodes),
            "edges": _safe_stat(graph_edges),
        },
        "conflicts_per_run": _safe_stat(n_conflicts),
        "policy_gaps_per_run": _safe_stat(n_gaps),
        "calibration": {
            "ece": _safe_stat(ece_vals),
            "brier_score": _safe_stat(brier_vals),
        },
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=int, default=0, help="Start index (0-based)")
    parser.add_argument("--end", type=int, default=100, help="End index (exclusive)")
    parser.add_argument(
        "--concurrency", type=int, default=2, help="Max concurrent requests"
    )
    parser.add_argument(
        "--resume", action="store_true", help="Skip already-completed scenarios"
    )
    args = parser.parse_args()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    # Determine which scenarios to run
    indices = list(range(args.start, min(args.end, len(SCENARIOS))))
    if args.resume:
        done = _already_completed()
        indices = [i for i in indices if i not in done]
        print(f"Resuming: {len(done)} already done, {len(indices)} remaining")

    if not indices:
        print("All scenarios already completed!")
        # Still build summary from existing results
        all_results = []
        with open(RESULTS_FILE) as f:
            for line in f:
                if line.strip():
                    all_results.append(json.loads(line))
        summary = _build_summary(all_results)
        with open(SUMMARY_FILE, "w") as f:
            json.dump(summary, f, indent=2)
        print(f"Summary written to {SUMMARY_FILE}")
        return

    print(f"Running {len(indices)} scenarios (indices {indices[0]}–{indices[-1]})")
    print(f"Concurrency: {args.concurrency}")
    print(f"Results: {RESULTS_FILE}")
    print()

    sem = asyncio.Semaphore(args.concurrency)
    completed = 0
    total = len(indices)

    async def run_with_sem(client, idx):
        nonlocal completed
        async with sem:
            print(
                f"  [{idx + 1:3d}/100] Starting: {SCENARIOS[idx][:80]}...", flush=True
            )
            result = await run_single(client, idx, SCENARIOS[idx])
            completed += 1
            status = result["status"]
            elapsed = result["elapsed_s"]
            emoji = "OK" if status == "success" else "ERR"
            print(
                f"  [{idx + 1:3d}/100] {emoji}  {elapsed:6.1f}s  ({completed}/{total} done)",
                flush=True,
            )

            # Write incrementally
            with open(RESULTS_FILE, "a") as f:
                f.write(json.dumps(result) + "\n")

            return result

    async with httpx.AsyncClient() as client:
        tasks = [run_with_sem(client, i) for i in indices]
        await asyncio.gather(*tasks)

    # Load all results (including from previous runs) for summary
    all_results = []
    seen_idx = set()
    with open(RESULTS_FILE) as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                idx = rec["idx"]
                # Keep latest result per index
                if idx not in seen_idx:
                    all_results.append(rec)
                    seen_idx.add(idx)

    summary = _build_summary(all_results)
    with open(SUMMARY_FILE, "w") as f:
        json.dump(summary, f, indent=2)

    print()
    print(f"{'=' * 60}")
    print("EVALUATION COMPLETE")
    print(f"{'=' * 60}")
    print(f"Total:      {summary['total']}")
    print(f"Successes:  {summary['successes']}")
    print(f"Errors:     {summary['errors']}")
    if summary.get("timing"):
        t = summary["timing"]
        print(
            f"Timing:     mean={t['mean_s']}s  median={t['median_s']}s  p95={t['p95_s']}s"
        )
        print(f"Total run:  {t['total_minutes']} minutes")
    print(f"\nResults: {RESULTS_FILE}")
    print(f"Summary: {SUMMARY_FILE}")


if __name__ == "__main__":
    asyncio.run(main())
