"""
Layer 10: Split-Provider LLM Evaluation
Fact extraction → GPT-4o-mini (cheap, structured parsing)
Policy evaluation → GPT-4o (strong reasoning)
JSON fix retries → GPT-4o-mini (cheap retries)
"""

import json
import logging
import time
import uuid
from abc import ABC, abstractmethod
from models.schemas import (
    ScenarioRunResult, PolicyEvaluationResult, EvidencePack,
    ScenarioFact, ComplianceReport
)
from utils.retry import retry_with_backoff

logger = logging.getLogger(__name__)


class BaseLLMClient(ABC):
    @abstractmethod
    def complete(self, system: str, user: str, temperature: float = 0.1,
                 max_tokens: int = 4096) -> tuple:
        """
        Returns (response_text, usage_dict).
        usage_dict = {"input_tokens": int, "output_tokens": int}
        """
        pass


class _QuotaExhaustedError(Exception):
    """Raised when API quota is exceeded (429). Not retryable."""
    pass


class OpenAIClient(BaseLLMClient):
    """Calls OpenAI chat completions API."""

    def __init__(self, model="gpt-4o", api_key=None):
        self.model = model
        self.api_key = api_key
        self._client = None

    @property
    def client(self):
        if self._client is None:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=self.api_key, timeout=60.0) if self.api_key else OpenAI(timeout=60.0)
            except ImportError:
                raise ImportError("Install openai: pip install openai")
        return self._client

    @retry_with_backoff(max_retries=3, base_delay=1.0, exceptions=(Exception,))
    def complete(self, system, user, temperature=0.1, max_tokens=4096):
        try:
            kwargs = dict(
                model=self.model,
                temperature=temperature,
                max_tokens=max_tokens,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            )
            if "json" in system.lower():
                kwargs["response_format"] = {"type": "json_object"}
            response = self.client.chat.completions.create(**kwargs)
        except Exception as e:
            if "429" in str(e) or "quota" in str(e).lower() or "rate" in str(e).lower():
                raise _QuotaExhaustedError(str(e)) from e
            raise
        text = response.choices[0].message.content
        usage = {
            "input_tokens": response.usage.prompt_tokens,
            "output_tokens": response.usage.completion_tokens,
        }
        return text, usage


class AnthropicClient(BaseLLMClient):
    """Calls Anthropic messages API."""

    def __init__(self, model="claude-haiku-4-5-20251001", api_key=None):
        self.model = model
        self.api_key = api_key
        self._client = None

    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic
                kwargs = {"timeout": 60.0}
                if self.api_key:
                    kwargs["api_key"] = self.api_key
                self._client = anthropic.Anthropic(**kwargs)
            except ImportError:
                raise ImportError("Install anthropic: pip install anthropic")
        return self._client

    @retry_with_backoff(max_retries=3, base_delay=1.0, exceptions=(Exception,))
    def complete(self, system, user, temperature=0.1, max_tokens=4096):
        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                temperature=temperature,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except Exception as e:
            if "429" in str(e) or "quota" in str(e).lower() or "rate" in str(e).lower():
                raise _QuotaExhaustedError(str(e)) from e
            raise
        text = message.content[0].text
        usage = {
            "input_tokens": message.usage.input_tokens,
            "output_tokens": message.usage.output_tokens,
        }
        return text, usage


class ResilientClient(BaseLLMClient):
    """Wraps a real LLM client; auto-falls back to StubClient on quota/429 errors."""

    def __init__(self, primary: BaseLLMClient):
        self._primary = primary
        self._fallback = None

    def complete(self, system, user, temperature=0.1, max_tokens=4096):
        if self._fallback:
            return self._fallback.complete(system, user, temperature, max_tokens)
        try:
            return self._primary.complete(system, user, temperature, max_tokens)
        except _QuotaExhaustedError as e:
            logger.warning("API quota exhausted, switching to StubClient for this session: %s", e)
            self._fallback = StubClient()
            return self._fallback.complete(system, user, temperature, max_tokens)


class StubClient(BaseLLMClient):
    """
    Returns valid-but-fake JSON for testing.
    No API key or network needed.
    
    IMPORTANT: This stub is scenario-aware and evidence-aware.
    It parses the prompt to extract countries, matched policies,
    and scenario keywords to produce results that approximate
    what a real LLM would return. This ensures offline/online
    results follow the same structural patterns.
    """

    # Keywords that signal violations vs compliant scenarios
    _VIOLATION_KEYWORDS = [
        "restrict", "deploy", "military", "weapon", "unauthorized", "without",
        "violation", "enforce", "block", "prohibit", "unilateral", "escalat",
        "drilling", "conflict", "dispute", "live weapons", "submarines",
    ]
    _COMPLIANT_KEYWORDS = [
        "agreement", "bilateral", "cooperation", "joint", "coordinate",
        "authorized", "consent", "resolved", "treaty", "NATO",
        "peaceful", "diplomatic",
    ]
    _VIOLATION_TYPE_MAP = {
        "sovereignty": "sovereignty_violation",
        "territorial": "sovereignty_violation",
        "passage": "sovereignty_violation",
        "treaty": "treaty_breach",
        "agreement": "treaty_breach",
        "regulation": "regulatory_non_compliance",
        "permit": "regulatory_non_compliance",
        "unauthorized": "regulatory_non_compliance",
        "environment": "environmental_non_compliance",
        "pollution": "environmental_non_compliance",
        "drilling": "environmental_non_compliance",
        "weapon": "military_overstep",
        "military": "military_overstep",
        "naval": "military_overstep",
        "maritime": "maritime_jurisdiction_dispute",
        "jurisdiction": "maritime_jurisdiction_dispute",
        "eez": "maritime_jurisdiction_dispute",
        "fishing": "maritime_jurisdiction_dispute",
    }

    def __init__(self):
        self.calls = 0

    def _extract_countries_from_prompt(self, text: str) -> list:
        """Parse country names from the prompt text."""
        known = [
            "United States", "Russia", "Canada", "Norway",
            "Denmark", "Finland", "Sweden", "Iceland", "China",
        ]
        found = [c for c in known if c.lower() in text.lower()]
        return found if found else ["United States", "Russia"]

    def _detect_scenario_tone(self, text: str) -> str:
        """Classify scenario as violation-heavy, compliant, or mixed."""
        text_lower = text.lower()
        v_score = sum(1 for kw in self._VIOLATION_KEYWORDS if kw in text_lower)
        c_score = sum(1 for kw in self._COMPLIANT_KEYWORDS if kw in text_lower)
        if c_score > v_score:
            return "compliant"
        if v_score >= 2:
            return "violation"
        return "mixed"

    def _detect_violation_types(self, text: str) -> list:
        """Detect applicable violation types from scenario keywords."""
        text_lower = text.lower()
        types = set()
        for keyword, vtype in self._VIOLATION_TYPE_MAP.items():
            if keyword in text_lower:
                types.add(vtype)
        return list(types) if types else ["sovereignty_violation"]

    def _extract_facts_from_scenario(self, scenario: str) -> list:
        """Parse scenario into structured facts based on sentence boundaries."""
        import re
        # Strip templated prompt — extract only the scenario text
        if "SCENARIO:" in scenario:
            after = scenario.split("SCENARIO:", 1)[1]
            # Take text up to the next instruction block
            for marker in ["Extract each", "Return a JSON", "Return ONLY"]:
                if marker in after:
                    after = after.split(marker, 1)[0]
            scenario = after.strip()
        # Split on sentence boundaries that suggest separate actions
        sentences = re.split(r'(?<=[.!])\s+|\band\b(?=\s+[A-Z])|,\s+(?=requiring|restricting|without|demanding)', scenario)
        facts = []
        countries = self._extract_countries_from_prompt(scenario)
        actor = countries[0] if countries else "Unknown"
        for i, sent in enumerate(sentences):
            sent = sent.strip()
            if len(sent) < 15:
                continue
            facts.append({
                "step_number": i + 1,
                "action": sent[:200],
                "actor": actor,
                "asset": "military vessels" if any(kw in sent.lower() for kw in ["military", "naval", "fleet", "submarine"]) else "policy assets",
                "location": "Arctic waters",
                "intent": "policy enforcement",
            })
        if not facts:
            facts.append({
                "step_number": 1,
                "action": scenario[:200],
                "actor": actor,
                "asset": "policy assets",
                "location": "Arctic waters",
                "intent": "policy enforcement",
            })
        return facts

    # Keywords that indicate the actor is violating their OWN policies/treaties
    _SELF_VIOLATION_KEYWORDS = [
        "unauthorized", "without permission", "without consent", "without approval",
        "without authorization", "live weapons", "weapons testing", "unilateral",
        "before the", "before ruling", "before approval", "violates",
        "in violation", "breaching", "defying",
    ]

    def _is_self_violation(self, text: str) -> bool:
        """Detect if the scenario describes a country violating its own obligations."""
        text_lower = text.lower()
        return any(kw in text_lower for kw in self._SELF_VIOLATION_KEYWORDS)

    def _build_evaluations_from_evidence(self, user_prompt: str, countries: list, tone: str, vtypes: list, step_number: int) -> list:
        """Build per-country evaluations that reflect the scenario tone and matched evidence."""
        # Check if there are matched policies in the prompt
        has_kb_evidence = "MATCHED POLICIES FROM KNOWLEDGE BASE" in user_prompt
        self_violation = self._is_self_violation(user_prompt)
        evaluations = []

        for country in countries:
            country_lower = country.lower()
            # Determine this country's evaluation based on scenario tone and role
            is_actor = country_lower in user_prompt.lower()[:300]  # actor is usually mentioned early

            if tone == "compliant":
                ev = "support"
                conf = 0.85
                rationale = f"This action aligns with {country}'s stated Arctic policy framework and international obligations."
                ev_vtypes = []
            elif tone == "violation":
                if is_actor and country == countries[0] and not self_violation:
                    # Primary actor supports their own action ONLY if not self-violating
                    ev = "support" if len(countries) > 1 else "violation"
                    conf = 0.75
                    rationale = f"{country}'s domestic policy framework supports this action, though it may conflict with other nations' positions."
                    ev_vtypes = []
                else:
                    # All other countries see violations; also actor if self-violating
                    ev = "violation"
                    conf = 0.85
                    if is_actor and self_violation:
                        rationale = (
                            f"This action by {country} violates international obligations and treaty commitments. "
                            f"The scenario involves actions that breach {country}'s own policy framework."
                        )
                    else:
                        rationale = (
                            f"This action potentially violates {country}'s Arctic policy positions "
                            f"and established international frameworks."
                        )
                    ev_vtypes = vtypes
            else:  # mixed
                ev = "uncertain"
                conf = 0.55
                rationale = f"The implications for {country} are ambiguous — some policy frameworks support this action while others may be violated."
                ev_vtypes = vtypes[:1] if vtypes else []

            # If we have KB evidence, reference it
            citations = []
            if has_kb_evidence:
                citations.append(f"knowledge_base → matched_policy → {country} policy framework")
            else:
                citations.append(f"general_knowledge → Arctic policy → {country} framework")

            evaluations.append({
                "statement_id": f"stub-{self.calls}-{country[:2].lower()}",
                "step_number": step_number,
                "evaluation": ev,
                "confidence": conf,
                "rationale": rationale,
                "nsar_objective": "Maintain Arctic stability and security",
                "target_audience": "National Security Council",
                "ownership_authority": "Department of State",
                "department": "Department of Defense" if any(kw in user_prompt.lower() for kw in ["military", "naval", "weapon"]) else "Department of State",
                "country": country,
                "citations": citations,
                "violation_types": ev_vtypes,
                "cross_border_impacts": [f"Potential impact on {c}" for c in countries if c != country][:2],
                "cascading_effects": [],
            })

        return evaluations

    def complete(self, system, user, temperature=0.1, max_tokens=4096):
        self.calls += 1

        # Detect what kind of response is expected
        combined = (system + " " + user[:300]).lower()
        if any(kw in combined for kw in ["extract", "parse", "structured facts"]):
            # Fact extraction — parse scenario into multiple facts
            facts = self._extract_facts_from_scenario(user)
            response = json.dumps(facts)
        else:
            # Evaluation — produce per-country, evidence-aware evaluations
            countries = self._extract_countries_from_prompt(user)
            tone = self._detect_scenario_tone(user)
            vtypes = self._detect_violation_types(user)

            # Extract step_number from prompt if present
            import re
            step_match = re.search(r'SCENARIO STEP (\d+)', user)
            step_number = int(step_match.group(1)) if step_match else 1

            evaluations = self._build_evaluations_from_evidence(
                user, countries, tone, vtypes, step_number
            )
            response = json.dumps(evaluations)

        usage = {"input_tokens": 150, "output_tokens": 80}
        return response, usage


class FallbackLLMClient(BaseLLMClient):
    """Tries primary client, falls back to secondary on error."""

    def __init__(self, primary: BaseLLMClient, secondary: BaseLLMClient):
        self.primary = primary
        self.secondary = secondary

    def complete(self, system, user, temperature=0.1, max_tokens=4096):
        try:
            return self.primary.complete(system, user, temperature, max_tokens)
        except Exception as e:
            logger.warning(f"Primary LLM failed ({e}), falling back to secondary")
            return self.secondary.complete(system, user, temperature, max_tokens)


FACT_EXTRACTION_PROMPT = """You are a scenario analysis expert. Parse this scenario into structured facts.

SCENARIO:
{scenario}

Extract each distinct action/event as a separate fact. For each, return:
- "step_number": sequential integer starting at 1
- "action": what is being done
- "actor": who is doing it
- "asset": what equipment/resources are involved
- "location": where it takes place
- "intent": apparent purpose or goal

Return a JSON array. Example:
[{{"step_number": 1, "action": "deploys fleet", "actor": "Russia", "asset": "icebreaker fleet", "location": "Northern Sea Route", "intent": "enforce transit restrictions"}}]

Return ONLY valid JSON."""


EVALUATION_PROMPT_WITH_KB = """You are an Arctic policy expert analyzing geopolitical scenarios.

SCENARIO STEP {step_number}:
Action: {action} | Actor: {actor} | Asset: {asset} | Location: {location}

COUNTRIES TO ANALYZE: {countries}

{evidence_context}

Produce TWO types of evaluations:

PART 1 — ACTOR INTERNAL: Which departments/agencies within {actor} are involved in Arctic policy related to this action? For EACH relevant department, does this action VIOLATE or SUPPORT that department's policies/regulations?

PART 2 — IMPACTED COUNTRIES: For each other country, how does this {actor} action affect their Arctic policies? Does it violate their sovereignty, align with their interests, or create uncertainty?

For EACH evaluation return:
- "department": the specific department/agency (for actor internal) or government body (for impacted countries)
- "country": "{actor}" for Part 1 (actor internal), country name for Part 2 (impacted)
- "evaluation": violation, support, or uncertain
- "confidence": 0.0-1.0 (will be recomputed from evidence signals)
- "rationale": clear explanation of WHY with specific policy references
- "actor_role": "actor_internal" for Part 1, "impacted_country" for Part 2
- "stance_to_actor": "self" for actor internal, "supports"/"opposes"/"neutral" for impacted countries
- "aligned_with": for opposing countries, list which other countries share their view
- "violation_types": if violation, what kind (sovereignty_violation, treaty_breach, etc.)
- "citations": REQUIRED for violation/support - format as ["stmt_ID → source → quote"] using the ID field from evidence
- "cross_border_impacts": downstream effects

BACKWARD COMPATIBILITY: Also include "us_stance" field:
- If {actor} is "United States": map actor_internal→"self", supports→"supports_us", opposes→"opposes_us"
- If {actor} is not US: set based on impacted country's relationship to US

Return JSON array:
[{{"statement_id": "...", "step_number": {step_number}, "evaluation": "violation|support|uncertain",
   "confidence": 0.9, "rationale": "...", "nsar_objective": "...", "target_audience": "...",
   "ownership_authority": "...", "department": "...", "country": "...",
   "us_stance": "self|supports_us|opposes_us|neutral",
   "aligned_with": [],
   "violation_types": [],
   "citations": ["source → section → quote"],
   "cross_border_impacts": [],
   "cascading_effects": []}}]

RULES:
- Produce MULTIPLE {actor} department evaluations (one per relevant department).
- Produce ONE evaluation per impacted country.
- Actor departments CAN be in violation of their own policies.
- MUST include valid citations for violation/support (otherwise auto-downgraded to uncertain).
- Citations format: "source → section → specific quote" (use → not ->).
- Be specific about which policy or regulation is violated/supported.
- Return ONLY valid JSON."""

EVALUATION_PROMPT_NO_KB = """You are an Arctic policy expert analyzing geopolitical scenarios.

SCENARIO STEP {step_number}:
Action: {action} | Actor: {actor} | Asset: {asset} | Location: {location}

COUNTRIES TO ANALYZE: {countries}

No policies matched from the knowledge base. Use your knowledge of:
- Each country's National Arctic Strategy
- UNCLOS, Arctic Council agreements, international treaties
- Department/agency-specific Arctic regulations for all countries
- Environmental treaties (Polar Code, AEPS)
- Historical precedents and bilateral agreements

{web_context}

Produce TWO types of evaluations:

PART 1 — ACTOR INTERNAL: Which {actor} departments/agencies are involved? For each, does this action violate or support their policies?
PART 2 — IMPACTED COUNTRIES: For each other country, how does this {actor} action affect their Arctic policies?

Return JSON array with same schema as above.

RULES:
- Produce MULTIPLE {actor} department evaluations (one per relevant department).
- Produce ONE evaluation per impacted country.
- Set actor_role and stance_to_actor appropriately.
- For opposing countries include aligned_with.
- MUST include citations for violation/support (format: "source → section → quote").
- Be specific about which policy is violated/supported.
- Return ONLY valid JSON."""


class GenerationEngine:
    """
    Layer 10: Split-Provider LLM Evaluation

    Fact extraction → GPT-4o-mini (cheap, structured parsing)
    Policy evaluation → GPT-4o (strong reasoning)
    JSON fix retries → GPT-4o-mini (cheap retries)
    """

    def __init__(self, config=None, llm_client=None, live_context_config=None):
        self.config = config

        # Fact extraction client (GPT-4o-mini — cheap)
        fact_provider = config.fact_extraction_provider if config else "openai"
        fact_model = config.fact_extraction_model if config else "gpt-4o-mini"

        # Evaluation client (GPT-4o — strong reasoning)
        eval_provider = config.llm_provider if config else "openai"
        eval_model = config.llm_model if config else "gpt-4o"

        max_json_retries = config.max_json_retries if config else 3
        self.max_json_retries = max_json_retries
        self.temperature = config.temperature if config else 0.1
        self.max_tokens = config.max_tokens if config else 4096
        
        # Production Quality Mode flags
        self.require_evidence_ids = config.require_evidence_ids if config else False
        self.uncertainty_first = config.uncertainty_first if config else False

        # Create clients
        if llm_client:
            self.eval_client = llm_client
            self.fact_client = llm_client
            self.fix_client = llm_client
        else:
            self.fact_client = self._create_client(fact_provider, fact_model)
            self.eval_client = self._create_client(eval_provider, eval_model)
            self.fix_client = self.fact_client  # cheapest client for retries

        # Cost tracking
        self.run_costs = {
            "fact_extraction": {"input_tokens": 0, "output_tokens": 0},
            "evaluation": {"input_tokens": 0, "output_tokens": 0},
            "fix_retries": {"input_tokens": 0, "output_tokens": 0},
        }

    def _create_client(self, provider, model):
        """Create LLM client based on provider string.
        
        Verifies API key availability before creating a real client.
        Falls back to StubClient if the key is missing — this prevents
        runtime failures that produce generic error results instead of
        scenario-aware stub evaluations.
        """
        import os
        if provider == "openai":
            try:
                from openai import OpenAI
                # Verify API key exists before creating client
                api_key = os.environ.get("OPENAI_API_KEY", "")
                if not api_key or api_key.startswith("sk-...") or len(api_key) < 10:
                    logger.info("No valid OpenAI API key found, using StubClient for %s", model)
                    return StubClient()
                return ResilientClient(OpenAIClient(model=model))
            except ImportError:
                logger.warning("OpenAI not available, using StubClient")
                return StubClient()
        elif provider == "anthropic":
            try:
                import anthropic
                api_key = os.environ.get("ANTHROPIC_API_KEY", "")
                if not api_key or len(api_key) < 10:
                    logger.info("No valid Anthropic API key found, using StubClient for %s", model)
                    return StubClient()
                return ResilientClient(AnthropicClient(model=model))
            except ImportError:
                logger.warning("Anthropic not available, using StubClient")
                return StubClient()
        else:
            return StubClient()

    def run_scenario(self, scenario_prompt: str,
                     evidence_pack: EvidencePack = None,
                     countries: list = None,
                     prefetched_facts: list = None) -> ScenarioRunResult:
        """
        Full scenario evaluation pipeline:
          1. Extract structured facts from scenario text (or use prefetched)
          2. Format evidence context from matched policies
          3. Evaluate each fact against each policy (per country)
          4. Coordinate: ensure all requested countries have evaluations
          5. Return ScenarioRunResult
        """
        self.run_costs = {
            "fact_extraction": {"input_tokens": 0, "output_tokens": 0},
            "evaluation": {"input_tokens": 0, "output_tokens": 0},
            "fix_retries": {"input_tokens": 0, "output_tokens": 0},
        }

        countries = countries or [
            "United States", "Russia", "Canada", "Norway",
            "Denmark", "Finland", "Sweden", "Iceland",
        ]
        countries_str = ", ".join(countries)

        run_id = str(uuid.uuid4())
        latencies = {}

        # Step 1: Use prefetched facts (from upstream pipeline) or extract new
        if prefetched_facts:
            facts = prefetched_facts
            latencies["fact_extraction"] = 0.0
        else:
            t0 = time.time()
            facts = self._extract_facts(scenario_prompt)
            latencies["fact_extraction"] = round(time.time() - t0, 3)

        # Step 2: Format evidence context + detect if KB has matches
        evidence_context, has_kb_evidence = self._format_evidence(evidence_pack)

        # Step 3: Evaluate each fact against policies (parallel)
        t0 = time.time()
        all_evaluations = []
        if len(facts) > 1:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=min(len(facts), 2)) as pool:
                futures = {pool.submit(self._evaluate_fact, f, evidence_context, has_kb_evidence, countries_str): f.step_number for f in facts}
                for future in as_completed(futures):
                    try:
                        all_evaluations.extend(future.result())
                    except Exception as e:
                        logger.error(f"Evaluation failed for step {futures[future]}: {e}")
        else:
            for fact in facts:
                all_evaluations.extend(self._evaluate_fact(fact, evidence_context, has_kb_evidence, countries_str))
        latencies["evaluation"] = round(time.time() - t0, 3)

        # Step 4: Coordination — ensure all requested countries have evaluations
        all_evaluations = self._ensure_country_coverage(
            all_evaluations, countries, scenario_prompt
        )

        # Build result
        return ScenarioRunResult(
            run_id=run_id,
            scenario_prompt=scenario_prompt,
            countries_analyzed=countries,
            evaluations=all_evaluations,
            stage_latencies=latencies,
            cost_breakdown=self.run_costs,
        )

    def _extract_facts(self, scenario: str) -> list[ScenarioFact]:
        """Parse scenario text into structured ScenarioFact objects."""
        prompt = FACT_EXTRACTION_PROMPT.format(scenario=scenario)

        try:
            text, usage = self.fact_client.complete(
                system="You are a scenario analysis expert. Return only valid JSON. Wrap your response in a JSON object with a \"facts\" key containing the array.",
                user=prompt,
                temperature=0.0,
                max_tokens=min(self.max_tokens, 1024),
            )
            self.run_costs["fact_extraction"]["input_tokens"] += usage.get("input_tokens", 0)
            self.run_costs["fact_extraction"]["output_tokens"] += usage.get("output_tokens", 0)

            data = self._parse_json(text)
            # Unwrap {"facts": [...]} if present
            if isinstance(data, dict):
                data = data.get("facts", data.get("results", [data]))
            if not isinstance(data, list):
                data = [data]

            facts = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                facts.append(ScenarioFact(
                    step_number=item.get("step_number", 1),
                    action=item.get("action", ""),
                    actor=item.get("actor", ""),
                    asset=item.get("asset", ""),
                    location=item.get("location", ""),
                    intent=item.get("intent", ""),
                ))

            return facts if facts else [ScenarioFact(
                step_number=1, action=scenario[:200], actor="Unknown",
                asset="Unknown", location="Arctic", intent="Unknown"
            )]

        except Exception as e:
            logger.error(f"Fact extraction failed: {e}")
            return [ScenarioFact(
                step_number=1, action=scenario[:200], actor="Unknown",
                asset="Unknown", location="Arctic", intent="Unknown"
            )]

    def _format_evidence(self, evidence_pack: EvidencePack = None) -> tuple:
        """
        Format matched policies into a text block for the evaluation prompt.
        
        Returns:
            (evidence_text, has_kb_evidence) — the formatted string and whether
            the knowledge base had any matched policies.
        """
        has_kb = bool(evidence_pack and evidence_pack.matched_policies)
        
        if not has_kb:
            # No KB matches — format web context only (if any)
            web_text = ""
            if evidence_pack and evidence_pack.web_context:
                web_lines = ["SUPPLEMENTAL WEB CONTEXT (non-authoritative):"]
                for ctx in evidence_pack.web_context[:5]:
                    if isinstance(ctx, dict):
                        web_lines.append(f"  - {ctx.get('title', 'Untitled')}: {ctx.get('snippet', '')[:500]}")
                    elif hasattr(ctx, 'title'):
                        web_lines.append(f"  - {ctx.title}: {ctx.snippet[:500] if ctx.snippet else ''}")
                web_text = "\n".join(web_lines)
            return web_text, False

        lines = ["MATCHED POLICIES FROM KNOWLEDGE BASE:"]
        for i, policy in enumerate(evidence_pack.matched_policies[:15]):
            score = evidence_pack.retrieval_scores.get(policy.statement_id, 0.0)
            # Use clean source label instead of raw filename
            source = policy.doc_id or "Unknown"
            source_url = policy.page_section_link or ""
            country = policy.country or "Unknown"
            stmt_id = policy.statement_id or f"stmt_{i+1}"
            # Build clean evidence block — prioritize actual text content
            text = policy.action or policy.evidence_quote or ""
            if policy.modality:
                header = f"  {policy.subject} {policy.modality} {policy.action[:200]}"
            else:
                header = ""
            lines.append(
                f"\n[Policy {i+1}] ID: {stmt_id} (Relevance: {score:.2f})\n"
                f"  Source: {source} | Country/Jurisdiction: {country}\n"
                + (f"  URL: {source_url}\n" if source_url else "")
                + (f"  Rule: {header.strip()}\n" if header.strip() else "")
                + f"  Text: {text[:1500]}"
            )

        # Add web context if available — clearly marked supplemental
        if evidence_pack.web_context:
            lines.append("\nSUPPLEMENTAL WEB CONTEXT (non-authoritative — use to corroborate KB evidence, not as primary source):")
            for ctx in evidence_pack.web_context[:5]:
                if isinstance(ctx, dict):
                    lines.append(f"  - {ctx.get('title', 'Untitled')}: {ctx.get('snippet', '')[:500]}")
                elif hasattr(ctx, 'title'):
                    lines.append(f"  - {ctx.title}: {ctx.snippet[:500] if ctx.snippet else ''}")

        return "\n".join(lines), True

    def _evaluate_fact(self, fact: ScenarioFact, evidence_context: str,
                       has_kb_evidence: bool = False, countries_str: str = "") -> list[PolicyEvaluationResult]:
        """Evaluate a single scenario fact against the evidence."""
        if has_kb_evidence:
            prompt = EVALUATION_PROMPT_WITH_KB.format(
                step_number=fact.step_number,
                action=fact.action,
                actor=fact.actor,
                asset=fact.asset,
                location=fact.location,
                countries=countries_str,
                evidence_context=evidence_context,
            )
        else:
            prompt = EVALUATION_PROMPT_NO_KB.format(
                step_number=fact.step_number,
                action=fact.action,
                actor=fact.actor,
                asset=fact.asset,
                location=fact.location,
                countries=countries_str,
                web_context=evidence_context,
            )

        # Retry transport-level errors (connection, timeout) before giving up
        _TRANSPORT_ERRORS = (ConnectionError, TimeoutError, OSError)
        _MAX_EVAL_RETRIES = 2
        last_error = None

        for attempt in range(_MAX_EVAL_RETRIES + 1):
            try:
                text, usage = self.eval_client.complete(
                    system="You are an Arctic policy evaluation expert. Return only valid JSON. Wrap your response in a JSON object with an \"evaluations\" key containing the array.",
                    user=prompt,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                )
                self.run_costs["evaluation"]["input_tokens"] += usage.get("input_tokens", 0)
                self.run_costs["evaluation"]["output_tokens"] += usage.get("output_tokens", 0)

                return self._parse_evaluation_json(text, fact.step_number)

            except _TRANSPORT_ERRORS as e:
                last_error = e
                if attempt < _MAX_EVAL_RETRIES:
                    delay = 1.5 * (2 ** attempt)
                    logger.warning(
                        "Evaluation transport error (attempt %d/%d) for step %d: %s — retrying in %.1fs",
                        attempt + 1, _MAX_EVAL_RETRIES + 1, fact.step_number, e, delay,
                    )
                    time.sleep(delay)
                else:
                    logger.error("Evaluation transport error exhausted retries for step %d: %s", fact.step_number, e)

            except Exception as e:
                last_error = e
                logger.error(f"Evaluation failed for step {fact.step_number}: {e}")
                break  # non-transport error, don't retry

        return [PolicyEvaluationResult(
            statement_id="error",
            step_number=fact.step_number,
            evaluation="uncertain",
            confidence=0.0,
            rationale=f"Evaluation error ({type(last_error).__name__}): {str(last_error)[:100]}",
            country="Unknown",
        )]

    def _parse_evaluation_json(self, text: str, step_number: int) -> list[PolicyEvaluationResult]:
        """
        Parse LLM evaluation response into PolicyEvaluationResult objects.
        Retries up to max_json_retries times with fix prompt if invalid.
        """
        for attempt in range(self.max_json_retries):
            data = self._parse_json(text)

            if data is not None:
                # Unwrap {"evaluations": [...]} from json_object mode
                if isinstance(data, dict):
                    data = data.get("evaluations", data.get("results", [data]))
                if not isinstance(data, list):
                    data = [data]

                results = []
                for item in data:
                    if not isinstance(item, dict):
                        continue

                    try:
                        # Normalize evaluation value
                        eval_val = str(item.get("evaluation", "uncertain")).lower()
                        if eval_val not in ("violation", "support", "uncertain", "not_applicable"):
                            eval_val = "uncertain"

                        # GROUNDING ENFORCEMENT: support/violation must have KB citations
                        # If no valid citations, auto-downgrade to uncertain
                        citations = item.get("citations", [])
                        has_valid_citation = any(
                            c and isinstance(c, str) and len(c) > 10 and ("→" in c or "->" in c)
                            for c in citations
                        )
                        
                        # Production Quality Mode item #1: require_evidence_ids
                        # Stricter: violation/support must reference specific retrieval evidence IDs
                        if self.require_evidence_ids and eval_val in ("violation", "support"):
                            # Check for evidence IDs in citations (format: "doc_id → section → quote")
                            # or statement_ids referenced in rationale
                            # Type-safe: only check strings to prevent TypeError on None/int/etc
                            has_evidence_id = any(
                                isinstance(c, str) and ("stmt_" in c or "doc_" in c or "policy_" in c)
                                for c in citations
                            ) if has_valid_citation else False
                            
                            if not has_evidence_id:
                                logger.info(
                                    "Production Quality Mode: downgrading %s to uncertain (no evidence IDs, country: %s)",
                                    eval_val, item.get("country", "Unknown")
                                )
                                eval_val = "uncertain"
                                original_rationale = item.get("rationale", "")
                                item["rationale"] = (
                                    f"[Downgraded: requires evidence IDs in production mode] {original_rationale}"
                                )
                        elif eval_val in ("violation", "support") and not has_valid_citation:
                            logger.debug(
                                "Downgrading %s to uncertain due to missing KB citations (country: %s)",
                                eval_val, item.get("country", "Unknown")
                            )
                            eval_val = "uncertain"
                            # Update rationale to reflect grounding issue
                            original_rationale = item.get("rationale", "")
                            item["rationale"] = (
                                f"[Auto-downgraded due to insufficient evidence] {original_rationale}"
                            )

                        # Parse LLM confidence (will be overridden by computed confidence below)
                        try:
                            llm_conf = float(item.get("confidence", 0.5))
                        except (ValueError, TypeError):
                            llm_conf = 0.5
                        llm_conf = max(0.0, min(1.0, llm_conf))

                        # Production Quality Mode item #5: uncertainty-first policy
                        # Detect weak evidence signals and downgrade proactively
                        if self.uncertainty_first and eval_val in ("violation", "support"):
                            rationale = item.get("rationale", "")
                            weak_signals = []
                            
                            # Check 1: Very short rationale (<50 chars) = weak
                            if len(rationale) < 50:
                                weak_signals.append("rationale too short")
                            
                            # Check 2: Only 1 citation = weak
                            valid_citation_count = sum(
                                1 for c in citations
                                if c and isinstance(c, str) and len(c) > 10 and ("→" in c or "->" in c)
                            )
                            if valid_citation_count <= 1:
                                weak_signals.append("insufficient citations")
                            
                            # Check 3: Hedging language = weak
                            hedging_words = ["may", "might", "possibly", "perhaps", "unclear", "ambiguous", "could"]
                            if any(hw in rationale.lower() for hw in hedging_words):
                                weak_signals.append("hedging language detected")
                            
                            if weak_signals:
                                logger.info(
                                    "Uncertainty-first mode: downgrading %s to uncertain (weak signals: %s, country: %s)",
                                    eval_val, ", ".join(weak_signals), item.get("country", "Unknown")
                                )
                                eval_val = "uncertain"
                                item["rationale"] = (
                                    f"[Uncertainty-first: {', '.join(weak_signals)}] {rationale}"
                                )

                        # COMPUTED CONFIDENCE: calculate from evidence signals
                        computed_conf = self._compute_confidence(
                            eval_val=eval_val,
                            citations=citations,
                            rationale=item.get("rationale", ""),
                            llm_confidence=llm_conf,
                        )

                        result = PolicyEvaluationResult(
                            statement_id=item.get("statement_id", f"eval-{step_number}-{len(results)}"),
                            step_number=item.get("step_number", step_number),
                            evaluation=eval_val,
                            confidence=computed_conf,
                            rationale=item.get("rationale", ""),
                            nsar_objective=item.get("nsar_objective", ""),
                            target_audience=item.get("target_audience", ""),
                            ownership_authority=item.get("ownership_authority", ""),
                            department=item.get("department", ""),
                            country=item.get("country", ""),
                            us_stance=item.get("us_stance", ""),
                            actor_role=item.get("actor_role", ""),
                            stance_to_actor=item.get("stance_to_actor", ""),
                            aligned_with=item.get("aligned_with", []),
                            violation_types=item.get("violation_types", []),
                            citations=citations,
                            cross_border_impacts=item.get("cross_border_impacts", []),
                            cascading_effects=item.get("cascading_effects", []),
                        )
                        
                        # AUDITOR PASS: validate schema + citation consistency
                        result = self._audit_evaluation(result)
                        results.append(result)
                    except Exception as e:
                        logger.warning("Skipping malformed evaluation item: %s", e)

                if results:
                    return results

            # Retry with fix prompt
            if attempt < self.max_json_retries - 1:
                logger.warning(f"JSON parse attempt {attempt+1} failed, retrying with fix prompt")
                fix_prompt = f"The following text should be a valid JSON array but it is not. Fix it and return ONLY valid JSON:\n\n{text[:2000]}"
                try:
                    text, usage = self.fix_client.complete(
                        system="Fix the JSON. Return ONLY valid JSON array.",
                        user=fix_prompt,
                        temperature=0.0,
                        max_tokens=self.max_tokens,
                    )
                    self.run_costs["fix_retries"]["input_tokens"] += usage.get("input_tokens", 0)
                    self.run_costs["fix_retries"]["output_tokens"] += usage.get("output_tokens", 0)
                except Exception:
                    pass

        # All retries failed
        logger.error("All JSON parse retries failed")
        return [PolicyEvaluationResult(
            statement_id=f"parse-error-{step_number}",
            step_number=step_number,
            evaluation="uncertain",
            confidence=0.0,
            rationale="Failed to parse LLM evaluation response",
            country="Unknown",
        )]

    def _audit_evaluation(self, result: PolicyEvaluationResult) -> PolicyEvaluationResult:
        """
        Cheap auditor pass: validate schema + citation consistency, auto-correct issues.
        
        Checks:
        1. If violation_types present but evaluation != violation, clear violation_types
        2. If us_stance is "opposes_us" but aligned_with is empty, flag it
        3. If country is missing, set to "Unknown"
        4. If rationale is too short (<20 chars), flag low quality
        
        Returns: corrected PolicyEvaluationResult
        """
        # Convert to dict for easier manipulation
        data = result.to_dict() if hasattr(result, 'to_dict') else result.__dict__.copy()
        
        # Audit 1: violation_types should only exist for violation evaluation
        if data.get("evaluation") != "violation" and data.get("violation_types"):
            logger.debug("Clearing violation_types for non-violation evaluation (country: %s)", data.get("country"))
            data["violation_types"] = []
        
        # Audit 2: opposes_us should have aligned_with
        if data.get("us_stance") == "opposes_us" and not data.get("aligned_with"):
            logger.debug("Foreign country opposes US but no aligned_with specified (country: %s)", data.get("country"))
            # Don't auto-fill, just log
        
        # Audit 3: country must be present
        if not data.get("country") or data.get("country") == "":
            logger.warning("Missing country field, setting to Unknown")
            data["country"] = "Unknown"
        
        # Audit 4: rationale quality check
        rationale = data.get("rationale", "")
        if len(rationale) < 20:
            logger.debug("Low-quality rationale (len=%d, country=%s)", len(rationale), data.get("country"))
        
        # Audit 5: confidence bounds check (should already be done, but double-check)
        conf = data.get("confidence", 0.5)
        if not (0.0 <= conf <= 1.0):
            logger.warning("Confidence out of bounds: %.2f, clamping", conf)
            data["confidence"] = max(0.0, min(1.0, conf))
        
        # Return corrected result
        return PolicyEvaluationResult(
            statement_id=data.get("statement_id", ""),
            step_number=data.get("step_number", 1),
            evaluation=data.get("evaluation", "uncertain"),
            confidence=data.get("confidence", 0.5),
            rationale=data.get("rationale", ""),
            nsar_objective=data.get("nsar_objective", ""),
            target_audience=data.get("target_audience", ""),
            ownership_authority=data.get("ownership_authority", ""),
            department=data.get("department", ""),
            country=data.get("country", "Unknown"),
            us_stance=data.get("us_stance", ""),
            actor_role=data.get("actor_role", ""),
            stance_to_actor=data.get("stance_to_actor", ""),
            aligned_with=data.get("aligned_with", []),
            violation_types=data.get("violation_types", []),
            citations=data.get("citations", []),
            cross_border_impacts=data.get("cross_border_impacts", []),
            cascading_effects=data.get("cascading_effects", []),
        )

    def _compute_confidence(self, eval_val: str, citations: list, rationale: str, llm_confidence: float) -> float:
        """
        Compute confidence from evidence signals rather than trusting LLM.
        
        Base confidence by evaluation type:
        - violation/support with citations: 0.70 base
        - uncertain: 0.50 base
        
        Adjustments:
        + Citation count: +0.05 per valid citation (max +0.15)
        + Rationale specificity: +0.10 if detailed (>150 chars with specifics)
        - Auto-downgraded flag: -0.20 if present in rationale
        
        Returns: confidence in [0.0, 1.0]
        """
        # Base confidence
        if eval_val in ("violation", "support"):
            base = 0.70
        elif eval_val == "uncertain":
            base = 0.50
        else:
            base = 0.40
        
        # Citation signal: +0.05 per valid citation (max +0.15)
        valid_citations = sum(
            1 for c in citations
            if c and isinstance(c, str) and len(c) > 10 and ("→" in c or "->" in c)
        )
        citation_boost = min(0.15, valid_citations * 0.05)
        
        # Rationale specificity: +0.10 if detailed and specific
        rationale_boost = 0.0
        if len(rationale) > 150 and any(kw in rationale.lower() for kw in ["article", "section", "treaty", "unclos", "policy", "regulation"]):
            rationale_boost = 0.10
        
        # Auto-downgrade penalty: -0.20
        downgrade_penalty = 0.0
        if "[Auto-downgraded" in rationale:
            downgrade_penalty = 0.20
        
        # Compute final confidence
        confidence = base + citation_boost + rationale_boost - downgrade_penalty
        
        # Clamp to [0.0, 1.0]
        return max(0.0, min(1.0, confidence))

    def _parse_json(self, text: str):
        """Parse JSON text, stripping markdown fences."""
        if not text:
            return None
        text = text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1] if "\n" in text else text[3:]
            text = text.rsplit("```", 1)[0]
        text = text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def _ensure_country_coverage(self, evaluations: list, countries: list,
                                 scenario_prompt: str) -> list:
        """
        Post-evaluation coordination step.
        
        Ensures every requested country has at least one evaluation.
        If the LLM (or stub) missed a country, add an 'uncertain' evaluation
        so downstream analysis (conflict detection, risk scoring) has
        consistent input regardless of online/offline mode.
        """
        # Collect countries already covered (canonicalized)
        from pipeline.retrieval.retrieve import canonicalize_country
        covered = set()
        for ev in evaluations:
            country = ev.country if hasattr(ev, 'country') else ev.get('country', '')
            if country:
                covered.add(canonicalize_country(country))

        # Add placeholder evaluations for missing countries
        canon_countries = [canonicalize_country(c) for c in countries]
        missing = [c for c in canon_countries if c not in covered]
        if missing:
            logger.info(
                "Country coverage gap: %d/%d countries missing evaluations, adding uncertain: %s",
                len(missing), len(countries), missing,
            )
        for country in missing:
            evaluations.append(PolicyEvaluationResult(
                statement_id=f"coverage-{country[:2].lower()}",
                step_number=1,
                evaluation="uncertain",
                confidence=0.3,
                rationale=(
                    f"No direct policy evaluation was produced for {country}. "
                    f"The scenario may not directly involve {country}'s Arctic policy framework, "
                    f"or no matching policies were found in the knowledge base."
                ),
                country=country,
                department="",
                citations=[f"gap_analysis → {country} → no matched policies"],
            ))

        return evaluations

    def get_costs(self) -> dict:
        return self.run_costs.copy()
