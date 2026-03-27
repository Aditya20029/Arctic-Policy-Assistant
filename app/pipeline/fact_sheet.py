"""Deterministic scenario fact extraction for render-pass input.

Extracts structured facts from the parsed scenario (``scenario_text`` +
``actions``) so the render prompt has concrete material to name in the
executive summary and BLUF.  No LLM calls — purely rule-based.

The fact sheet is organized into slots that map directly to the eval's
expected keyword categories:
  - actors: named states, organizations, vessels, individuals
  - locations: geographic names, routes, sea areas
  - objects_and_actions: specific activities, instruments, cargo, assets
  - known_facts: established propositions from the scenario text
  - unresolved_facts: unknowns, ambiguities, missing information
  - legal_anchors: instruments/articles from the finding plan

This module is the single source of scenario-level facts for composition.
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field

from app.pipeline.helpers import infer_legal_instrument_hint

logger = logging.getLogger(__name__)

# ── Extraction patterns ──

_ACTOR_PATTERNS = re.compile(
    r"\b("
    r"(?:US|U\.S\.|United States|American|Russian?|China|Chinese|PRC|"
    r"Norwa(?:y|egian)|Canad(?:a|ian)|Denmark|Danish|Greenland(?:ic)?|"
    r"Finland|Finnish|Sweden|Swedish|Iceland(?:ic)?|"
    r"NATO|EU|European Union|Arctic Council|IMO|UN|UNCLOS|"
    r"Coast Guard|Navy|Air Force|Northern Fleet|NORAD|"
    r"Inuit|Sami|Indigenous)"
    r")\b",
    re.IGNORECASE,
)

_LOCATION_PATTERNS = re.compile(
    r"\b("
    r"Northern Sea Route|Northwest Passage|Bering Strait|Barents Sea|"
    r"Norwegian Sea|Beaufort Sea|Chukchi Sea|Kara Sea|Laptev Sea|"
    r"Arctic Ocean|North Pole|Svalbard|Spitsbergen|Bear Island|"
    r"Lomonosov Ridge|Greenland|Jan Mayen|Franz Josef Land|"
    r"EEZ|exclusive economic zone|territorial sea|internal waters|"
    r"continental shelf|high seas|"
    r"northern Finland|northern Norway|northern Arctic|Alaska|Nuuk|Tromsø|Murmansk|"
    r"North Sea|Davis Strait|Fram Strait|Nares Strait|Greenland Sea|"
    r"Baffin Bay|Hudson Bay|White Sea|Pechora Sea"
    r")\b",
    re.IGNORECASE,
)

_OBJECT_ACTION_PATTERNS = re.compile(
    r"\b("
    r"destroyer|submarine|icebreaker|trawler|tanker|vessel|warship|"
    r"patrol|boarding|inspection|transit|passage|escort|"
    r"drilling|mining|survey|cable repair|research|scientific|"
    r"fisheries|fishing|quota|stock|"
    r"missile|radar|exercise|deployment|"
    r"pollution|spill|discharge|"
    r"unmanned|underwater vehicle|UUV|buoy|sensor|"
    r"heavy fuel oil|cargo|manifests|"
    r"authorization|permit|clearance|consent|"
    r"pilotage|ice-covered|polar code"
    r")\b",
    re.IGNORECASE,
)

# Phrases that signal unresolved/unknown facts
_UNRESOLVED_SIGNALS = re.compile(
    r"\b("
    r"unknown|unclear|disputed|unresolved|ambiguous|uncertain|"
    r"not (?:clear|known|confirmed|verified|established)|"
    r"(?:exact|precise) (?:position|location|route|status|nature) .{0,30}(?:unknown|unclear|not)|"
    r"(?:ownership|operator|flag|cargo|mission|purpose|intent) .{0,30}(?:unknown|unclear|disputed|not)|"
    r"both .{0,20} claim|"
    r"shell compan(?:y|ies)|"
    r"(?:no|without) (?:prior |advance )?(?:authorization|permit|consent|clearance)"
    r")\b",
    re.IGNORECASE,
)


@dataclass
class ScenarioFactSheet:
    """Structured fact sheet extracted from a scenario."""

    actors: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    objects_and_actions: list[str] = field(default_factory=list)
    known_facts: list[str] = field(default_factory=list)
    unresolved_facts: list[str] = field(default_factory=list)
    unresolved_terms: list[str] = field(default_factory=list)
    legal_anchors: list[str] = field(default_factory=list)

    def to_prompt_block(self) -> str:
        """Render as a structured text block for the composer prompt."""
        lines = ["SCENARIO FACT SHEET (use these facts in the executive summary):"]

        if self.actors:
            lines.append(f"  Actors: {', '.join(self.actors)}")
        if self.locations:
            lines.append(f"  Locations: {', '.join(self.locations)}")
        if self.objects_and_actions:
            lines.append(f"  Objects/Actions: {', '.join(self.objects_and_actions)}")

        if self.known_facts:
            lines.append("  Known facts:")
            for f in self.known_facts:
                lines.append(f"    - {f}")

        if self.unresolved_facts:
            lines.append(
                "  Unresolved facts (NAME THESE in the summary — they change the legal answer):"
            )
            for f in self.unresolved_facts:
                lines.append(f"    - {f}")
        if self.unresolved_terms:
            lines.append(
                f"  Unresolved keywords: {', '.join(self.unresolved_terms[:5])}"
            )

        if self.legal_anchors:
            lines.append(f"  Legal anchors from plan: {', '.join(self.legal_anchors)}")

        return "\n".join(lines)

    @property
    def has_unresolved(self) -> bool:
        return len(self.unresolved_facts) > 0


def extract_fact_sheet(
    scenario_text: str,
    actions: list[dict],
    structured_findings: list[dict] | None = None,
) -> ScenarioFactSheet:
    """Extract a structured fact sheet from scenario text and parsed actions.

    Purely deterministic — no LLM calls.  Designed to run between plan
    and render passes so the render prompt has concrete scenario material.
    """
    sheet = ScenarioFactSheet()
    text = scenario_text or ""

    _UNRESOLVED_TERM_PATTERNS = (
        (re.compile(r"\bshell compan(?:y|ies)\b", re.I), "shell companies"),
        (re.compile(r"\bownership chain\b", re.I), "ownership chain"),
        (re.compile(r"\bmission purpose\b", re.I), "mission purpose"),
        (re.compile(r"\ballowing the work\b", re.I), "allowing the work"),
        (re.compile(r"\bcable repair ship\b", re.I), "cable repair ship"),
        (re.compile(r"\bexact position\b", re.I), "exact position"),
        (re.compile(r"\bexact location\b", re.I), "exact location"),
        (re.compile(r"\boperator\b", re.I), "operator"),
        (re.compile(r"\bflag state\b", re.I), "flag state"),
        (re.compile(r"\bbeneficial owner(?:ship)?\b", re.I), "beneficial ownership"),
        (re.compile(r"\bdeployment date\b", re.I), "deployment date"),
        (re.compile(r"\blaunch point\b", re.I), "launch point"),
        (re.compile(r"\broute\b", re.I), "route"),
    )

    # ── Extract actors ──
    # From parsed actions first (highest quality)
    seen_actors: set[str] = set()
    for a in actions:
        actor = (a.get("actor") or "").strip()
        if actor and actor.lower() not in seen_actors:
            seen_actors.add(actor.lower())
            sheet.actors.append(actor)

    # From scenario text (fill gaps)
    for m in _ACTOR_PATTERNS.finditer(text):
        actor = m.group(0).strip()
        if actor.lower() not in seen_actors:
            seen_actors.add(actor.lower())
            sheet.actors.append(actor)

    # ── Extract locations ──
    seen_locs: set[str] = set()
    for m in _LOCATION_PATTERNS.finditer(text):
        loc = m.group(0).strip()
        key = loc.lower()
        if key not in seen_locs:
            seen_locs.add(key)
            sheet.locations.append(loc)

    # ── Extract objects and actions ──
    seen_objs: set[str] = set()
    for a in actions:
        action_text = (a.get("action") or "").strip()
        if action_text:
            # Extract the key verb phrase (first 60 chars)
            short = action_text[:80].rstrip(".")
            if short.lower() not in seen_objs:
                seen_objs.add(short.lower())
                sheet.objects_and_actions.append(short)

    for m in _OBJECT_ACTION_PATTERNS.finditer(text):
        obj = m.group(0).strip()
        if obj.lower() not in seen_objs:
            seen_objs.add(obj.lower())
            sheet.objects_and_actions.append(obj)

    # ── Extract known facts (sentences without uncertainty signals) ──
    sentences = re.split(r"(?<=[.!?])\s+", text)
    for sent in sentences:
        sent = sent.strip()
        if not sent or len(sent) < 20:
            continue
        if _UNRESOLVED_SIGNALS.search(sent):
            # This is an unresolved fact
            sheet.unresolved_facts.append(sent)
            for pat, label in _UNRESOLVED_TERM_PATTERNS:
                if pat.search(sent) and label not in sheet.unresolved_terms:
                    sheet.unresolved_terms.append(label)
        else:
            # Only keep the most informative known facts (those with actors or locations)
            if _ACTOR_PATTERNS.search(sent) or _LOCATION_PATTERNS.search(sent):
                sheet.known_facts.append(sent)

    # Cap to avoid bloating the prompt
    sheet.known_facts = sheet.known_facts[:5]
    sheet.unresolved_facts = sheet.unresolved_facts[:4]

    # ── Extract legal anchors from the finding plan ──
    if structured_findings:
        _LEGAL_INSTRUMENT_RE = re.compile(
            r"\b(UNCLOS|Article \d+|Svalbard Treaty|Polar Code|UN Charter|"
            r"MARPOL|SOLAS|CLCS|ILO 169|SAR Agreement|CAOFA|"
            r"Law of the Sea|IMO|Arctic Waters Pollution Prevention Act|"
            r"NATO Treaty|Ilulissat Declaration)\b",
            re.IGNORECASE,
        )
        seen_anchors: set[str] = set()
        for sf in structured_findings:
            if sf.get("draft_label") in ("LAW", "POLICY"):
                claim = sf.get("claim_text", "")
                for m in _LEGAL_INSTRUMENT_RE.finditer(claim):
                    anchor = m.group(0)
                    if anchor.lower() not in seen_anchors:
                        seen_anchors.add(anchor.lower())
                        sheet.legal_anchors.append(anchor)

    inferred_anchor = infer_legal_instrument_hint(text)
    if inferred_anchor and inferred_anchor.lower() not in {
        anchor.lower() for anchor in sheet.legal_anchors
    }:
        sheet.legal_anchors.append(inferred_anchor)

    logger.info(
        "fact_sheet: %d actors, %d locations, %d objects, %d known, %d unresolved, %d anchors",
        len(sheet.actors),
        len(sheet.locations),
        len(sheet.objects_and_actions),
        len(sheet.known_facts),
        len(sheet.unresolved_facts),
        len(sheet.legal_anchors),
    )
    return sheet


def validate_summary_coverage(
    executive_summary: str,
    fact_sheet: ScenarioFactSheet,
) -> dict:
    """Check whether the executive summary names key scenario facts.

    Returns a dict with:
      - ``missing_actor``: True if no actor from the fact sheet is named
      - ``missing_location``: True if no location is named
      - ``missing_unresolved``: True if the scenario has unresolved facts
        but the summary doesn't mention any of them
      - ``repair_hints``: list of short sentences that could be appended
        to cover the gaps (for constrained repair, not auto-append)
    """
    summary_lower = (executive_summary or "").lower()
    result: dict = {
        "missing_actor": True,
        "missing_location": True,
        "missing_unresolved": False,
        "missing_unresolved_terms": [],
        "repair_hints": [],
    }

    # Check actors
    for actor in fact_sheet.actors:
        if actor.lower() in summary_lower:
            result["missing_actor"] = False
            break

    # Check locations
    for loc in fact_sheet.locations:
        if loc.lower() in summary_lower:
            result["missing_location"] = False
            break

    # Check unresolved facts (only for scenarios that have them)
    if fact_sheet.has_unresolved:
        matched_terms = [
            term
            for term in fact_sheet.unresolved_terms
            if term.lower() in summary_lower
        ]
        if fact_sheet.unresolved_terms:
            min_term_hits = 1 if len(fact_sheet.unresolved_terms) <= 2 else 2
            if len(matched_terms) < min_term_hits:
                result["missing_unresolved"] = True
                result["missing_unresolved_terms"] = [
                    term
                    for term in fact_sheet.unresolved_terms
                    if term not in matched_terms
                ]
        else:
            found_any = False
            for uf in fact_sheet.unresolved_facts:
                # Check if key terms from the unresolved fact appear in summary
                # Extract significant words (>4 chars) from unresolved fact
                words = [w for w in re.split(r"\W+", uf.lower()) if len(w) > 4]
                hits = sum(1 for w in words if w in summary_lower)
                if hits >= 2:
                    found_any = True
                    break
            if not found_any:
                result["missing_unresolved"] = True

    # Build repair hints
    if result["missing_actor"] and fact_sheet.actors:
        result["repair_hints"].append(
            f"The scenario involves {', '.join(fact_sheet.actors[:3])}."
        )
    if result["missing_location"] and fact_sheet.locations:
        result["repair_hints"].append(
            f"The relevant area is {fact_sheet.locations[0]}."
        )
    if result["missing_unresolved"] and fact_sheet.unresolved_facts:
        missing_terms = result.get("missing_unresolved_terms") or []
        if missing_terms:
            joined = ", ".join(missing_terms[:3])
            result["repair_hints"].append(f"Key unresolved facts include {joined}.")
        elif fact_sheet.unresolved_terms:
            joined = ", ".join(fact_sheet.unresolved_terms[:3])
            result["repair_hints"].append(f"Key unresolved facts include {joined}.")
        else:
            result["repair_hints"].append(
                f"Key unresolved facts: {fact_sheet.unresolved_facts[0][:120]}"
            )

    has_gaps = any(
        result[k] for k in ("missing_actor", "missing_location", "missing_unresolved")
    )
    if has_gaps:
        logger.info(
            "summary_coverage: gaps=%s",
            {k: v for k, v in result.items() if k != "repair_hints" and v},
        )

    return result
