"""Authority classification: tier definitions, sub-tier weights, tiered allowlist."""

import os
import yaml
from dataclasses import dataclass, field

from app.config.core import ALLOWLIST_PATH


# Doc types that represent binding / formal authority (Tier 1A)
TIER_1A_DOC_TYPES = frozenset(
    {
        "treaty_text",
        "statute_regulation",
        "official_policy_strategy",
        "doctrine_manual",
    }
)

# Sub-tier weight mapping
_SUB_TIER_WEIGHTS: dict[str, float] = {
    "1A": 1.0,
    "1B": 0.80,
    "2": 0.6,
    "3": 0.3,
    "disallowed": 0.0,
}


def weight_for_sub_tier(sub_tier: str) -> float:
    """Return authority weight for a sub-tier: 1A=1.0, 1B=0.80, 2=0.6, 3=0.3."""
    return _SUB_TIER_WEIGHTS.get(sub_tier, 0.3)


# ── Binding status classification ──
# Distinguishes binding international law from soft law, domestic policy, and commentary.
# Critical for JAG officers who need to know if a source creates legal obligations.

_BINDING_LAW_DOC_TYPES = frozenset(
    {
        "treaty_text",
        "statute_regulation",
        "convention",
        "protocol",
        "executive_order",
        "regulation",
    }
)
_SOFT_LAW_DOC_TYPES = frozenset(
    {
        "declaration",
        "resolution",
        "communique",
        "guidelines",
        "official_policy_strategy",
        "doctrine_manual",
        "guidance_memo",
    }
)
_DOMESTIC_POLICY_DOC_TYPES = frozenset(
    {
        "national_strategy",
        "white_paper",
        "presidential_directive",
        "agency_report",
        "budget_document",
    }
)


def classify_binding_status(doc_type: str | None, instrument: str | None = None) -> str:
    """Classify a source's legal binding status.

    Returns one of:
      - "binding_international" — treaties, conventions, UNCLOS provisions
      - "binding_domestic" — statutes, executive orders, regulations
      - "soft_law" — declarations, resolutions, Arctic Council communiques
      - "policy" — national strategies, white papers, doctrine
      - "commentary" — academic analysis, news, opinion
      - "unknown" — insufficient metadata
    """
    dt = (doc_type or "").lower().strip()
    inst = (instrument or "").lower().strip()

    # Check instrument field for treaty indicators
    if inst and any(
        kw in inst for kw in ("unclos", "treaty", "convention", "protocol", "agreement")
    ):
        return "binding_international"

    if dt in _BINDING_LAW_DOC_TYPES:
        # Distinguish international vs domestic
        if dt in ("treaty_text", "convention", "protocol"):
            return "binding_international"
        return "binding_domestic"

    if dt in _SOFT_LAW_DOC_TYPES:
        return "soft_law"

    if dt in _DOMESTIC_POLICY_DOC_TYPES:
        return "policy"

    if dt in ("analytical_paper", "news_article", "opinion", "blog", "report"):
        return "commentary"

    return "unknown"


_allowlist_lock = __import__("threading").Lock()


@dataclass(frozen=True)
class TieredAllowlist:
    """Domain allowlist with authority tiers and weights."""

    official_primary: list[str]  # weight 1.0 — Government, IGO, treaty bodies
    trusted_secondary: list[
        str
    ]  # weight 0.6 — Think tanks, academic, quality journalism
    disallowed: list[str]  # weight 0.0 — Never include
    _domain_to_tier: dict = field(default_factory=dict, repr=False)
    _domain_to_weight: dict = field(default_factory=dict, repr=False)

    def flat_allowed(self) -> list[str]:
        """Union of official_primary + trusted_secondary (backward compat)."""
        return list(self.official_primary) + list(self.trusted_secondary)

    def tier_for_domain(self, domain: str) -> str:
        """Return tier name for a domain. Tries suffix matching. Returns 'unknown' if unrecognised."""
        d = domain.lower().strip()
        if d in self._domain_to_tier:
            return self._domain_to_tier[d]
        for known_d, tier in self._domain_to_tier.items():
            if d.endswith("." + known_d):
                return tier
        return "unknown"

    def weight_for_domain(self, domain: str) -> float:
        """Return authority weight: official_primary=1.0, trusted_secondary=0.6, unknown=0.3, disallowed=0.0."""
        d = domain.lower().strip()
        if d in self._domain_to_weight:
            return self._domain_to_weight[d]
        for known_d, w in self._domain_to_weight.items():
            if d.endswith("." + known_d):
                return w
        return 0.3

    def is_disallowed(self, domain: str) -> bool:
        d = domain.lower().strip()
        return any(d == dd or d.endswith("." + dd) for dd in self.disallowed)

    def sub_tier_for_source(self, domain: str, doc_type: str | None = None) -> str:
        """Classify a source into authority sub-tier.

        Returns '1A' | '1B' | '2' | '3' | 'disallowed'.

        For official_primary domains, distinguishes binding authority (1A) from
        non-binding official content (1B) based on doc_type.
        """
        if self.is_disallowed(domain):
            return "disallowed"
        tier = self.tier_for_domain(domain)
        if tier == "official_primary":
            if doc_type and doc_type in TIER_1A_DOC_TYPES:
                return "1A"
            return "1B"  # conservative default for official sources
        if tier == "trusted_secondary":
            return "2"
        return "3"


_tiered_cache: TieredAllowlist | None = None
_tiered_cache_mtime: float = 0.0


def load_tiered_allowlist() -> TieredAllowlist:
    """Load tiered domain allowlist from YAML. Cached by file mtime. Thread-safe.

    Supports both the new tiered format (``tiers:`` key) and the old flat format
    (``domains:`` key) for backward compatibility.
    """
    global _tiered_cache, _tiered_cache_mtime

    if not os.path.exists(ALLOWLIST_PATH):
        return TieredAllowlist([], [], [], {}, {})

    try:
        current_mtime = os.path.getmtime(ALLOWLIST_PATH)
    except OSError:
        current_mtime = 0.0

    with _allowlist_lock:
        if _tiered_cache is not None and current_mtime == _tiered_cache_mtime:
            return _tiered_cache

        with open(ALLOWLIST_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        tiers = data.get("tiers", {})

        if not tiers and "domains" in data:
            # Old flat format — treat everything as trusted_secondary
            domains = [
                d.strip().lower()
                for d in data["domains"]
                if isinstance(d, str) and d.strip()
            ]
            result = TieredAllowlist(
                official_primary=[],
                trusted_secondary=domains,
                disallowed=[],
                _domain_to_tier={d: "trusted_secondary" for d in domains},
                _domain_to_weight={d: 0.6 for d in domains},
            )
        else:
            from app.retrievers.web_enrichment import normalize_domain as _norm

            def _clean(lst):
                return [
                    d.strip().lower() for d in lst if isinstance(d, str) and d.strip()
                ]

            official = _clean(tiers.get("official_primary", []))
            secondary = _clean(tiers.get("trusted_secondary", []))
            disallowed = _clean(tiers.get("disallowed", []))

            d2t: dict[str, str] = {}
            d2w: dict[str, float] = {}
            for d in official:
                d2t[d] = "official_primary"
                d2w[d] = 1.0
                nd = _norm(d)
                if nd != d:
                    d2t[nd] = "official_primary"
                    d2w[nd] = 1.0
            for d in secondary:
                d2t[d] = "trusted_secondary"
                d2w[d] = 0.6
                nd = _norm(d)
                if nd != d:
                    d2t[nd] = "trusted_secondary"
                    d2w[nd] = 0.6
            for d in disallowed:
                d2t[d] = "disallowed"
                d2w[d] = 0.0
                nd = _norm(d)
                if nd != d:
                    d2t[nd] = "disallowed"
                    d2w[nd] = 0.0

            result = TieredAllowlist(
                official_primary=official,
                trusted_secondary=secondary,
                disallowed=disallowed,
                _domain_to_tier=d2t,
                _domain_to_weight=d2w,
            )

        _tiered_cache = result
        _tiered_cache_mtime = current_mtime
        return result


def load_allowlist_domains() -> list[str]:
    """Load domain allowlist from YAML. Returns flat list (backward compat).

    Delegates to ``load_tiered_allowlist().flat_allowed()``.
    """
    return load_tiered_allowlist().flat_allowed()
