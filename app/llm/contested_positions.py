"""
Contested Legal Positions overlay.

Modular extension that runs *after* the main legal report has been composed.
For scenarios involving contested maritime law, sovereignty claims, disputed
zones, baselines, internal waters, EEZ/high-seas, UNCLOS Art. 234, FONOPs,
domestic law vs international law, or competing state positions, this module
produces a structured ``contested_positions`` array that names each contested
issue, the position of each major actor, the legal basis they would invoke,
the weakness in that position, the decision-relevant facts, and the
operational effect on COAs.

This is an EXTENSION. It does not modify or weaken existing evidence-first
behavior, authority-tier enforcement, citation checking, support maps, BLUF
controls, diagnostics, or recommended actions. When the trigger heuristic
does not fire, no LLM call is made and the field is simply absent.
"""

from __future__ import annotations

import json
import logging
import re

from langfuse import observe

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    llm_call_with_retry,
)
from app.text_utils import sanitize_text, safe_truncate, sanitize_prompt_field

_log = logging.getLogger(__name__)


# ── Trigger detection ─────────────────────────────────────────────────────────
# The overlay only fires when the scenario plausibly involves contested legal
# interpretations. We keep the keyword set tight and well-anchored so it does
# not fire for routine factual or domestic-only scenarios.

_CONTESTED_KEYWORDS: tuple[str, ...] = (
    # UNCLOS articles that are commonly contested in Arctic context
    "article 234", "art. 234", "art 234",
    "article 87", "art. 87", "art 87",
    "article 58", "art. 58", "art 58",
    "article 17", "art. 17", "art 17",
    "article 19", "art. 19", "art 19",
    "article 76", "art. 76", "art 76",
    # Maritime zones / baselines
    "internal waters", "territorial sea", "territorial waters",
    "exclusive economic zone", "eez",
    "high seas",
    "baseline", "baselines", "straight baseline",
    "continental shelf",
    # Navigation regimes
    "innocent passage", "transit passage",
    "freedom of navigation", "fonop", "fonops",
    # Specific Arctic disputes
    "northern sea route", "nsr",
    "northwest passage",
    "svalbard", "spitsbergen",
    "barents sea",
    # Sovereignty / dispute language
    "sovereignty claim", "sovereign claim", "sovereignty dispute",
    "disputed water", "contested water", "contested zone",
    "competing claim", "overlapping claim",
    "jurisdictional dispute",
    "maritime delimitation", "maritime boundary",
    # Domestic vs international law tension
    "russian nsr law", "domestic nsr", "nsr regulation",
    "icebreaker escort", "pilotage requirement",
    "permit requirement",
)

# Authority-status signal: if the main composer flagged any authority as
# "contested" or "emerging", the scenario almost certainly warrants a
# contested-positions section.
_CONTESTED_AUTHORITY_STATUSES: frozenset[str] = frozenset({"contested", "emerging"})


def needs_contested_overlay(
    scenario_summary: str,
    actions: list[dict] | None,
    report: dict | None,
) -> bool:
    """Return True if the scenario plausibly involves contested legal positions.

    Triggers when:
    1. Scenario summary or any action text contains a contested-legal keyword, OR
    2. The composed report flagged ≥1 authority as ``contested`` or ``emerging``,
       OR
    3. The composed report's BLUF / executive summary references contested
       legal terms (e.g., "freedom of navigation", "Article 234").

    This keeps the overlay strictly opt-in — routine factual or
    purely-domestic scenarios will not trigger it.
    """
    bag = (scenario_summary or "").lower()
    for a in actions or []:
        bag += " " + str(a.get("action", "")).lower()
        bag += " " + str(a.get("location", "")).lower()
        bag += " " + str(a.get("domain", "")).lower()

    if report:
        bag += " " + str(report.get("bluf", "")).lower()
        bag += " " + str(report.get("executive_summary", "")).lower()
        # Authority-status signal
        for auth in report.get("authorities_and_constraints", []) or []:
            if isinstance(auth, dict):
                if str(auth.get("status", "")).lower() in _CONTESTED_AUTHORITY_STATUSES:
                    return True

    return any(kw in bag for kw in _CONTESTED_KEYWORDS)


# ── Schema for the overlay ────────────────────────────────────────────────────

CONTESTED_POSITIONS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "contested_positions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "issue": {
                        "type": "string",
                        "description": (
                            "ONE short sentence naming the contested legal "
                            "question (e.g., 'Authority to regulate Northern "
                            "Sea Route transit')."
                        ),
                    },
                    "actor_positions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "actor": {
                                    "type": "string",
                                    "description": "State or coalition (e.g., 'Russia', 'U.S./NATO', 'Norway').",
                                },
                                "position": {
                                    "type": "string",
                                    "description": "ONE-TWO sentences: the legal argument this actor would make. Begin with the actor's name; use 'may argue' / 'is likely to argue' framing.",
                                },
                                "legal_basis": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "2-4 specific legal instruments / articles the actor relies on (e.g., 'UNCLOS Art. 234', 'Russian NSR domestic law').",
                                },
                                "weakness": {
                                    "type": "string",
                                    "description": "ONE sentence: the credible counter or limit on this position (scope, jurisdictional reach, fact-dependence).",
                                },
                                "evidence_ids": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "source_ids from VALID SOURCE IDS supporting this position. May be empty when evidence is silent.",
                                },
                            },
                            "required": [
                                "actor",
                                "position",
                                "legal_basis",
                                "weakness",
                                "evidence_ids",
                            ],
                            "additionalProperties": False,
                        },
                        "minItems": 2,
                        "description": "2-4 actor positions. At minimum cover the two principal sides; add a third if a non-aligned/coastal third party is materially affected.",
                    },
                    "decision_triggers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 2,
                        "description": "3-6 decision-changing facts: the specific data points that would tip the legal answer one way or the other (route coordinates, baseline classification, ice conditions, vessel status, regulatory purpose).",
                    },
                    "operational_effect": {
                        "type": "string",
                        "description": "ONE-TWO sentences: how this contested issue should shape COAs without conceding any actor's broad legal theory.",
                    },
                },
                "required": [
                    "issue",
                    "actor_positions",
                    "decision_triggers",
                    "operational_effect",
                ],
                "additionalProperties": False,
            },
            "description": "1-3 contested legal issues. Only include issues that are genuinely contested in international law for THIS scenario.",
        },
    },
    "required": ["contested_positions"],
    "additionalProperties": False,
}


CONTESTED_POSITIONS_PROMPT = """You are a legal analyst producing a CONTESTED LEGAL POSITIONS section for an Arctic decision memo.

The base legal brief has already been written. Your single job is to surface
the contested interpretations — the places where competent international
lawyers genuinely disagree — and lay out each side's strongest argument,
its weakness, the facts that would resolve it, and the operational effect
on COAs.

WHEN TO PRODUCE A CONTESTED ISSUE:
Only include an issue if it satisfies ALL of:
  - Multiple states have plausible, defensible legal interpretations.
  - The disagreement turns on a real legal ambiguity (treaty scope,
    customary law, baselines, jurisdictional reach) — not on missing facts
    alone.
  - The outcome materially changes what the commander can lawfully do.

If the scenario raises NO genuinely contested legal question, return
``contested_positions: []``. Do NOT manufacture controversy where the law is
settled.

TYPICAL CONTESTED TOPICS IN ARCTIC SCENARIOS:
  - UNCLOS Art. 234 scope (ice-covered areas, pollution-prevention only,
    application to EEZ vs internal waters vs high-seas transit).
  - Russian NSR domestic law vs UNCLOS freedom-of-navigation / transit
    regimes.
  - Baseline classification (internal waters vs territorial sea vs EEZ).
  - Coastal-state authority over EEZ for navigation-control purposes.
  - FONOP legality and signal value.
  - Norway-Russia maritime delimitation, Svalbard zone disputes.
  - Domestic-law-vs-international-law conflicts in cyber, infrastructure,
    or environmental enforcement.

PER-ACTOR DISCIPLINE:
  - ``actor`` is a state or coalition.
  - ``position`` uses HEDGED framing: "may argue", "is likely to argue",
    "would contend". The actor's argument is not adopted as truth.
  - ``legal_basis`` lists the specific instruments / articles the actor
    relies on. Be specific (e.g., "UNCLOS Art. 234", not "UNCLOS").
  - ``weakness`` is the credible counter or scope limit — what undermines
    the position. ONE sentence.
  - ``evidence_ids`` lists ONLY source_ids from the VALID SOURCE IDS list
    provided in the user input. If no evidence directly supports the
    position, return an EMPTY array — never invent IDs.

DECISION TRIGGERS:
3-6 specific facts that would resolve which side is correct (route
coordinates, baseline status, ice conditions, vessel class, whether the
measure is pollution-prevention vs navigation-control). These should map
directly to the brief's decision_matrix and legal_caveats.

OPERATIONAL EFFECT:
ONE-TWO sentences. State how COAs should be shaped without conceding any
actor's broad legal theory. Example pattern: "COAs should avoid conceding
Russia's broad legal theory while preserving freedom-of-navigation claims
and minimizing escalation."

GENERAL RULES:
  - 1-3 contested issues. Quality over quantity.
  - Cite NO URLs and NO internal IDs (ea_*, claim_*).
  - Stay tied to the scenario — no abstract treatise on UNCLOS.
  - Never use mandatory language ("must", "shall", "is required to") about
    what a state's position will be — these are ARGUMENTS, not rulings.

Return JSON matching the schema.""".strip()


# ── Sanitization helpers ──────────────────────────────────────────────────────

_URL_RE = re.compile(r"https?://[^\s)\]>\"']+")
_INTERNAL_TOKEN_RE = re.compile(r"\bea_\d+\b|\bclaim_\d+\b", re.I)


def _strip_urls_and_tokens(text: str) -> str:
    """Drop URLs and internal assertion/claim IDs from user-facing strings."""
    if not isinstance(text, str) or not text:
        return text
    cleaned = _URL_RE.sub("", text)
    cleaned = _INTERNAL_TOKEN_RE.sub("", cleaned)
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    return cleaned


def sanitize_contested_positions(
    positions: list[dict] | None,
    valid_source_ids: list[str] | None,
) -> list[dict]:
    """Scrub URLs, internal tokens, and phantom citations from the overlay.

    - URLs and assertion IDs are stripped from every text field.
    - ``evidence_ids`` is filtered to the supplied ``valid_source_ids``.
    - Empty actor positions, blank issues, and entries with <2 actors are
      dropped (the section requires multi-actor framing to be useful).
    """
    if not positions:
        return []
    valid_set = set(valid_source_ids or [])
    cleaned: list[dict] = []
    for cp in positions:
        if not isinstance(cp, dict):
            continue
        issue = _strip_urls_and_tokens(cp.get("issue", ""))
        if not issue:
            continue

        actor_positions: list[dict] = []
        for ap in cp.get("actor_positions", []) or []:
            if not isinstance(ap, dict):
                continue
            actor = _strip_urls_and_tokens(ap.get("actor", ""))
            position = _strip_urls_and_tokens(ap.get("position", ""))
            if not actor or not position:
                continue
            legal_basis = [
                _strip_urls_and_tokens(str(lb))
                for lb in (ap.get("legal_basis") or [])
                if str(lb).strip()
            ]
            weakness = _strip_urls_and_tokens(ap.get("weakness", ""))
            ev_ids_raw = ap.get("evidence_ids") or []
            if valid_set:
                ev_ids = [eid for eid in ev_ids_raw if eid in valid_set]
            else:
                ev_ids = [str(eid) for eid in ev_ids_raw if str(eid).strip()]
            actor_positions.append(
                {
                    "actor": actor,
                    "position": position,
                    "legal_basis": legal_basis,
                    "weakness": weakness,
                    "evidence_ids": ev_ids,
                }
            )

        if len(actor_positions) < 2:
            # A single-actor "contested" entry is just one position — drop it.
            continue

        decision_triggers = [
            _strip_urls_and_tokens(str(t))
            for t in (cp.get("decision_triggers") or [])
            if str(t).strip()
        ]
        operational_effect = _strip_urls_and_tokens(cp.get("operational_effect", ""))

        cleaned.append(
            {
                "issue": issue,
                "actor_positions": actor_positions,
                "decision_triggers": decision_triggers,
                "operational_effect": operational_effect,
            }
        )
    return cleaned


# ── Overlay generation ────────────────────────────────────────────────────────


def _build_overlay_input(
    scenario_summary: str,
    actions: list[dict],
    report: dict,
    valid_source_ids: list[str],
) -> str:
    """Compact prompt input: scenario + actions + the legal core that has
    already been written. The overlay is downstream of the legal report,
    so we feed it the BLUF, authorities, key findings, and caveats — not
    raw evidence chunks."""
    parts: list[str] = []
    parts.append(f"SCENARIO: {sanitize_prompt_field(scenario_summary, 2000)}\n")

    parts.append("ACTIONS:")
    for a in actions or []:
        parts.append(
            f"  - {sanitize_prompt_field(a.get('actor', '?'), 200)}: "
            f"{sanitize_prompt_field(a.get('action', '?'), 500)} "
            f"[{sanitize_prompt_field(a.get('domain', ''), 100)}]"
        )
    parts.append("")

    bluf = sanitize_text(report.get("bluf", ""))
    if bluf:
        parts.append("LEGAL CORE — BLUF:")
        parts.append(safe_truncate(bluf, 800))
        parts.append("")

    authorities = report.get("authorities_and_constraints") or []
    if authorities:
        parts.append("LEGAL CORE — AUTHORITIES:")
        for auth in authorities[:6]:
            if not isinstance(auth, dict):
                continue
            parts.append(
                f"  - {sanitize_text(auth.get('authority', ''))} "
                f"[{auth.get('status', 'established')}]: "
                f"{safe_truncate(sanitize_text(auth.get('constraint', '')), 200)}"
            )
        parts.append("")

    findings = report.get("key_findings") or []
    if findings:
        parts.append("LEGAL CORE — KEY FINDINGS:")
        for f in findings[:7]:
            parts.append(f"  - {safe_truncate(sanitize_text(str(f)), 400)}")
        parts.append("")

    caveats = report.get("legal_caveats") or []
    if caveats:
        parts.append("LEGAL CORE — UNRESOLVED:")
        for c in caveats[:5]:
            parts.append(f"  - {safe_truncate(sanitize_text(str(c)), 300)}")
        parts.append("")

    if valid_source_ids:
        # Limit to keep prompt compact; the LLM only needs a pool to choose from.
        parts.append(f"VALID SOURCE IDS: {', '.join(valid_source_ids[:120])}")

    return "\n".join(parts)


@observe(name="contested-positions-overlay")
async def generate_contested_positions(
    openai_key: str,
    model: str,
    scenario_summary: str,
    actions: list[dict],
    report: dict,
    valid_source_ids: list[str] | None = None,
    reasoning_effort: str = "low",
) -> list[dict] | None:
    """Generate the contested_positions overlay.

    Returns the sanitized list of contested issues, or None on failure
    (the caller should treat None as 'no overlay' and continue silently).
    """
    client = get_openai_client(openai_key)
    user_text = _build_overlay_input(
        scenario_summary, actions, report, list(valid_source_ids or [])
    )

    try:
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": CONTESTED_POSITIONS_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": reasoning_effort},
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "contested_positions",
                        "strict": True,
                        "schema": CONTESTED_POSITIONS_SCHEMA,
                    }
                },
            ),
            timeout=120,
        )
    except Exception as exc:
        _log.info("contested_positions: LLM call failed (%s)", exc)
        return None

    record_usage(resp, model, stage="contested_positions")
    raw = extract_response_text(resp)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        _log.info("contested_positions: JSON parse failed")
        return None

    positions = parsed.get("contested_positions") or []
    return sanitize_contested_positions(positions, list(valid_source_ids or []))
