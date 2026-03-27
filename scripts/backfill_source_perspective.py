"""
Backfill source_perspective, publisher_type, evidence_class, authority_tier,
and nation_position_strength for sources stuck at 'unknown' defaults, plus
remediate local mirror rows that were over-classified as official_primary.

Root cause: the existing backfill_source_metadata.py only classifies via URL
domain matching, so ~610 local-file sources and ~133 web sources on generic
domains never got classified despite having strong title/doc_type/country signals.

Strategy:
  Pass 1 — Title/source identity matching (secondary overrides win)
  Pass 2 — doc_type + country → derive perspective & publisher_type
  Pass 3 — Conservative filename/path fallback for local files
  Pass 4 — Cascade: re-derive evidence_class, authority_tier,
            nation_position_strength, nation_position_confidence
  Pass 5 — Correct already-tagged High_Confidence_Gov_Docs mirrors when the
            mirrored title clearly belongs to an external analytical/news source

Usage:
    python scripts/backfill_source_perspective.py              # dry-run
    python scripts/backfill_source_perspective.py --apply      # commit
"""

import argparse
import logging
import os
import re
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH
from scripts.backfill_source_metadata import canonicalize_doc_type

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# Pass 1: doc_type + country → perspective & publisher_type
# ─────────────────────────────────────────────────────────────

# Sources with these doc_types AND a recognized country are official primary
_OFFICIAL_DOC_TYPES = {"official_policy_strategy", "statute_regulation", "treaty_text"}

# doc_type → publisher_type fallback when domain is unknown
_DOC_TYPE_TO_PUBLISHER_TYPE = {
    "official_policy_strategy": "government_ministry",
    "statute_regulation": "government_ministry",
    "treaty_text": "io",
    "doctrine_manual": "military",
    "guidance_memo": "government_ministry",
    "press_release_statement": "government_ministry",
}


def _pass1_doc_type(doc_type: str | None, country: str | None) -> dict | None:
    """Derive perspective from doc_type + country. Returns update dict or None."""
    if not doc_type:
        return None

    dt = doc_type.strip().lower()

    # Treaty texts are international law — official_primary but IO publisher
    if dt == "treaty_text":
        return {
            "source_perspective": "official_primary",
            "publisher_type": "io",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "legal_instrument",
        }

    # Statutes/regulations → official primary (with or without country)
    if dt == "statute_regulation":
        return {
            "source_perspective": "official_primary",
            "publisher_type": "government_ministry" if country else "io",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "legal_instrument",
        }

    # Official policy/strategy with ANY country → official primary
    if dt == "official_policy_strategy" and country:
        return {
            "source_perspective": "official_primary",
            "publisher_type": "government_ministry",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "official_policy_text",
        }

    # Official policy/strategy for International/EU → official_primary but IO
    if dt == "official_policy_strategy" and country in ("International", "EU"):
        return {
            "source_perspective": "official_primary",
            "publisher_type": "io",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "official_policy_text",
        }

    # analysis_report → analytical_secondary
    if dt == "analysis_report":
        return {
            "source_perspective": "analytical_secondary",
            "publisher_type": "think_tank",
            "evidence_class": "secondary",
            "authorship_role": "external_analyst",
            "policy_expression_type": "analysis",
        }

    # news → news_reporting
    if dt == "news":
        return {
            "source_perspective": "news_reporting",
            "publisher_type": "media",
            "evidence_class": "secondary",
            "authorship_role": "journalist",
            "policy_expression_type": "unknown",
        }

    return None


# ─────────────────────────────────────────────────────────────
# Pass 2: Title pattern → perspective
# ─────────────────────────────────────────────────────────────

_TITLE_OFFICIAL_PRIMARY = re.compile(
    r"(?:National|Arctic|Defense|Defence|Military|Maritime|Foreign\s+Policy|Security)\s+"
    r"(?:Strategy|Policy|Doctrine|Framework|Plan|Directive|Roadmap|White\s*Paper|Report\s+to\s+the\s+Storting)|"
    r"Meld\.?\s*St\.|Storting|"
    r"Presidential\s+Directive|Executive\s+Order|"
    r"Department\s+of\s+(?:Defense|State|Homeland)|"
    r"Ministry\s+of\s+(?:Defence|Foreign|Defense)|"
    r"Coast\s+Guard|USCG|"
    r"Regjeringen|regjeringen|"
    r"Statement\s+of\s+Foreign\s+Policy|"
    r"Arctic\s+(?:and\s+Northern\s+)?Policy\s+Framework|"
    r"DOD.*(?:Arctic|Strategy)|"
    r"Air\s+(?:and\s+Space\s+)?Forces?\s+(?:Arctic|Strategy)|"
    r"Navy\s+(?:Arctic|Strategy)|"
    r"Arctic\s+Research\s+Commission|"
    r"Blueprint\s+for\s+Arctic\s+Leadership|"
    r"True\s+North\s+Strong|"
    r"Foreign.*Security.*Policy|"
    r"Government\.?\s+(?:of|White\s+Paper)|"
    r"Securing\s+U\.S\.|"
    r"Border\s+Guard|"
    r"Offshore\s+Directorate|"
    r"Canada.s\s+Arctic|"
    r"U\.S\.\s+Sanctions|"
    r"Congressional\s+Research|Congress\b|"
    r"Full\s+text:\s+.*Policy|"
    r"Arctic\s+Policy\s+of|"
    r"Preparing\s+the.*Armed\s+Forces|"
    r"Search\s+and\s+(?:R|r)escue|"
    r"EUR-Lex|"
    r"Hydrogen.*Report.*ACEP|"
    r"Alaska.*(?:Strategy|Report|Plan)|"
    r"Arctic.*Engagement|"
    r"Arctic.*(?:Chairmanship|Declaration)|"
    r"Kiruna\s+Declaration|Reykjavik\s+Declaration|Fairbanks\s+Declaration|"
    r"NORDEFCO",
    re.I,
)

_TITLE_OFFICIAL_ADJACENT = re.compile(
    r"Polar\s+(?:Research|Institute)|"
    r"Fridtjof\s+Nansen|"
    r"NUPI|"
    r"Rosatom|"
    r"Sami\s+(?:Parliament|Council|people)|Samediggi|Sámiráđđi|"
    r"Barents\s+(?:cooperation|Council)|"
    r"FOI-R--|Swedish\s+Defence\s+Research|"
    r"Arctia|Finnish\s+(?:Border|Icebreaker)",
    re.I,
)

_TITLE_ANALYTICAL = re.compile(
    r"SIPRI|CSIS|RAND|Brookings|Chatham\s+House|Carnegie|ASIL|"
    r"Arctic\s+Institute|Wilson\s+Center|"
    r"CIGI|Council\s+on\s+Foreign\s+Relations|"
    r"European\s+Council\s+on\s+Foreign\s+Relations|ECFR|"
    r"Royal\s+United\s+Services\s+Institute|RUSI|"
    r"NCLOS\s+Blog|European\s+Law\s+Blog|International\s+Law\s+Observer|"
    r"Center\s+for\s+International\s+Maritime\s+Security|"
    r"Defence\s+Horizon\s+Journal|Jordan\s+Russia\s+Center|"
    r"Climate\s+Change\s+Laws\s+of\s+the\s+World|"
    r"Haavind|Civil\s+Rights\s+Defenders|"
    r"Analysis|Brief(?:ing)?|Commentary|"
    r"Working\s+Paper|Policy\s+Brief|"
    r"Backgrounder|"
    r"Perspectives?\s+on|"
    r"Geopolitics|"
    r"CHAILLOT|Stiftung|"
    r"Maintaining.*Cooperation|"
    r"Interests\s+in\s+the\s+Arctic|"
    r"Evolving.*Security|"
    r"Arctic\s+Security.*Archives|"
    r"Planning\s+for.*Regional",
    re.I,
)

_TITLE_ANALYTICAL_SUFFIX = re.compile(
    r"\|\s*(?:"
    r"The\s+Arctic\s+Institute|"
    r"Royal\s+United\s+Services\s+Institute|"
    r"Wilson\s+Center|"
    r"European\s+Council\s+on\s+Foreign\s+Relations|"
    r"SIPRI|Carnegie|Brookings|RAND|CSIS|"
    r"Center\s+for\s+International\s+Maritime\s+Security|"
    r"Jordan\s+Russia\s+Center|"
    r"The\s+Defence\s+Horizon\s+Journal|"
    r"Statista"
    r")",
    re.I,
)

_TITLE_ACADEMIC = re.compile(
    r"Journal|Review\s+(?:of|Volume)|"
    r"University|Professor|PhD|"
    r"Research\s+(?:Paper|Article|Study)|"
    r"Thesis|Dissertation|"
    r"Cambridge\s+(?:Core|University)|"
    r"Nature\s+(?:Reviews|Communications)|"
    r"Springer|Arctic\s+Yearbook|"
    r"Polar\s+Record",
    re.I,
)

_TITLE_NEWS = re.compile(
    r"Reuters|BBC|TASS|Xinhua|"
    r"High\s+North\s+News|Arctic\s+Today|"
    r"Barents\s+Observer|"
    r"Polar\s+Journal|Statista|"
    r"Lloyd.s|Allianz|Shipping\s+Review|"
    r"Safety\s+and\s+Shipping",
    re.I,
)


def _pass2_title(title: str, url: str) -> dict | None:
    """Derive perspective from title patterns.

    Secondary-source identity wins over policy-topic words. This prevents
    mirrored blog posts and think-tank pieces from being upgraded to
    ``official_primary`` just because the title mentions "strategy", "policy",
    or a government instrument.
    """
    combined = title or ""
    if url and url.startswith("file://"):
        combined += " " + os.path.basename(url.replace("file://", ""))

    if _TITLE_NEWS.search(combined):
        return {
            "source_perspective": "news_reporting",
            "publisher_type": "media",
            "evidence_class": "secondary",
            "authorship_role": "journalist",
            "policy_expression_type": "unknown",
        }

    if _TITLE_ANALYTICAL.search(combined) or _TITLE_ANALYTICAL_SUFFIX.search(combined):
        return {
            "source_perspective": "analytical_secondary",
            "publisher_type": "think_tank",
            "evidence_class": "secondary",
            "authorship_role": "external_analyst",
            "policy_expression_type": "analysis",
        }

    if _TITLE_ACADEMIC.search(combined):
        return {
            "source_perspective": "academic_research",
            "publisher_type": "academic",
            "evidence_class": "secondary",
            "authorship_role": "external_analyst",
            "policy_expression_type": "analysis",
        }

    if _TITLE_OFFICIAL_PRIMARY.search(combined):
        return {
            "source_perspective": "official_primary",
            "publisher_type": "government_ministry",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "official_policy_text",
        }

    if _TITLE_OFFICIAL_ADJACENT.search(combined):
        return {
            "source_perspective": "official_adjacent",
            "publisher_type": "government_ministry",
            "evidence_class": "primary",
            "authorship_role": "official_spokesperson",
            "policy_expression_type": "implementation_signal",
        }

    return None


# ─────────────────────────────────────────────────────────────
# Pass 3: Filename/path patterns for local files
# ─────────────────────────────────────────────────────────────

_PATH_GOV = re.compile(r"High_Confidence_Gov_Docs", re.I)
_PATH_OFFICIAL_HINTS = re.compile(
    r"regjeringen|government|ministry|department|directorate|commission|"
    r"storting|stortinget|congress|parliament|coast\s+guard|noaa|"
    r"federal\s+law|law\s+no\.?|decree|directive|executive\s+order|"
    r"treaty|convention|charter|doctrine|white\s*paper|"
    r"official\s+statement|report\s+card",
    re.I,
)
_SECONDARY_OVERRIDE_PERSPECTIVES = frozenset(
    {"analytical_secondary", "academic_research", "news_reporting", "opinion"}
)


def _pass3_path(title: str, url: str) -> dict | None:
    """Conservative local-file fallback for obviously official mirrored docs."""
    if not url or not url.startswith("file://"):
        return None
    if _PATH_GOV.search(url):
        combined = f"{title} {os.path.basename(url.replace('file://', ''))}"
        if not _PATH_OFFICIAL_HINTS.search(combined):
            return None
        return {
            "source_perspective": "official_primary",
            "publisher_type": "government_ministry",
            "evidence_class": "primary",
            "authorship_role": "primary_policy_issuer",
            "policy_expression_type": "official_policy_text",
        }
    return None


def _doc_type_for_perspective(perspective: str) -> str | None:
    """Return a conservative doc_type for reclassified secondary sources."""
    if perspective == "news_reporting":
        return "news"
    if perspective in ("analytical_secondary", "academic_research", "opinion"):
        return "analysis_report"
    return None


def _classify_source(
    title: str, url: str, doc_type: str | None, country: str | None
) -> tuple[dict | None, str | None]:
    """Classify a source using secondary-first title signals, then doc_type, then path."""
    result = _pass2_title(title, url)
    if result:
        return result, "title"

    result = _pass1_doc_type(doc_type, country)
    if result:
        return result, "doc_type"

    result = _pass3_path(title, url)
    if result:
        return result, "path"

    return None, None


def _classify_mirror_override(title: str, url: str) -> tuple[dict | None, str | None]:
    """Return a corrective classification for mirrored local files, if obvious.

    Only downgrades when the title/source identity explicitly indicates an
    external secondary source. Ambiguous local mirrors are left untouched.
    """
    if not url or not url.startswith("file://") or not _PATH_GOV.search(url):
        return None, None

    result = _pass2_title(title, url)
    if result and result["source_perspective"] in _SECONDARY_OVERRIDE_PERSPECTIVES:
        result = dict(result)
        new_doc_type = _doc_type_for_perspective(result["source_perspective"])
        if new_doc_type:
            result["doc_type"] = canonicalize_doc_type(new_doc_type)
        return result, "mirror_override"

    return None, None


# ─────────────────────────────────────────────────────────────
# Pass 4: Cascade — derive authority_tier + position_strength
# ─────────────────────────────────────────────────────────────


def _derive_authority_tier(perspective: str, doc_type: str | None) -> int:
    """Derive authority tier from perspective + doc_type."""
    dt = (doc_type or "").lower()
    if perspective == "official_primary":
        if dt in ("treaty_text", "statute_regulation"):
            return 1
        return 1 if dt in ("official_policy_strategy", "doctrine_manual") else 2
    if perspective == "official_adjacent":
        return 2
    return 3


def _derive_position_strength(perspective: str, publisher_type: str) -> str:
    if perspective == "official_primary":
        if publisher_type in ("government_ministry", "military", "parliament"):
            return "direct"
        if publisher_type == "io":
            return "strong_indirect"
        return "strong_indirect"
    if perspective == "official_adjacent":
        return "weak_indirect"
    if perspective in ("analytical_secondary", "academic_research"):
        return "interpretive"
    if perspective in ("news_reporting", "opinion"):
        return "speculative"
    return "unknown"


_CONF_MAP = {
    "direct": 0.95,
    "strong_indirect": 0.80,
    "weak_indirect": 0.55,
    "interpretive": 0.35,
    "speculative": 0.15,
    "unknown": 0.10,
}


# ─────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────


def backfill_perspective(db_path: str, apply: bool = False):
    if not os.path.exists(db_path):
        print(f"DB not found: {db_path}")
        return

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    # Target A: sources with unknown or missing perspective
    rows_unknown = con.execute(
        "SELECT source_id, title, canonical_url, doc_type, country, "
        "source_perspective, publisher_type, evidence_class, authority_tier "
        "FROM sources WHERE source_perspective IS NULL OR source_perspective = '' OR source_perspective = 'unknown'"
    ).fetchall()

    # Target B: mirrored files already tagged as official_primary that the
    # title/source identity reveals are actually external secondary sources.
    rows_override = con.execute(
        "SELECT source_id, title, canonical_url, doc_type, country, "
        "source_perspective, publisher_type, evidence_class, authority_tier "
        "FROM sources "
        "WHERE canonical_url LIKE 'file://%High_Confidence_Gov_Docs%' "
        "AND source_perspective = 'official_primary'"
    ).fetchall()

    print(f"Found {len(rows_unknown)} sources with unknown perspective")
    print(
        f"Found {len(rows_override)} mirrored official_primary sources eligible for review\n"
    )

    unknown_updates: list[tuple[str, dict]] = []
    override_updates: list[tuple[str, dict]] = []

    for row in rows_unknown:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        doc_type = row["doc_type"]
        country = row["country"]

        result, method = _classify_source(title, url, doc_type, country)

        if result:
            # Pass 4 — cascade derived fields
            perspective = result["source_perspective"]
            pub_type = result["publisher_type"]
            result["authority_tier"] = _derive_authority_tier(perspective, doc_type)
            strength = _derive_position_strength(perspective, pub_type)
            result["nation_position_strength"] = strength
            result["nation_position_confidence"] = _CONF_MAP.get(strength, 0.10)
            result["is_policy_attributable"] = (
                1 if strength in ("direct", "strong_indirect") else 0
            )
            result["_method"] = method
            unknown_updates.append((sid, result))

    for row in rows_override:
        sid = row["source_id"]
        title = row["title"] or ""
        url = row["canonical_url"] or ""
        doc_type = row["doc_type"]

        result, method = _classify_mirror_override(title, url)
        if not result:
            continue

        perspective = result["source_perspective"]
        pub_type = result["publisher_type"]
        result["authority_tier"] = _derive_authority_tier(
            perspective, result.get("doc_type") or doc_type
        )
        strength = _derive_position_strength(perspective, pub_type)
        result["nation_position_strength"] = strength
        result["nation_position_confidence"] = _CONF_MAP.get(strength, 0.10)
        result["is_policy_attributable"] = (
            1 if strength in ("direct", "strong_indirect") else 0
        )
        result["_method"] = method
        override_updates.append((sid, result))

    # ── Report ──
    perspective_counts: Counter = Counter()
    method_counts: Counter = Counter()
    for _, upd in unknown_updates + override_updates:
        perspective_counts[upd["source_perspective"]] += 1
        method_counts[upd["_method"]] += 1

    remaining = len(rows_unknown) - len(unknown_updates)

    print("=" * 60)
    print("RECLASSIFICATION SUMMARY")
    print("=" * 60)
    print(f"  Total unknown:       {len(rows_unknown)}")
    print(f"  Reclassified:        {len(unknown_updates)}")
    print(f"  Still unknown:       {remaining}")
    print(f"  Mirror corrections:  {len(override_updates)}")
    print()
    print("New perspective distribution:")
    for p, c in perspective_counts.most_common():
        print(f"  {p:25s} {c:4d}")
    print()
    print("By method:")
    for m, c in method_counts.most_common():
        print(f"  {m:25s} {c:4d}")

    if apply:
        print()
        print("APPLYING CHANGES...")
        cur = con.cursor()
        for sid, upd in unknown_updates:
            cur.execute(
                """UPDATE sources SET
                    source_perspective = ?,
                    publisher_type = ?,
                    evidence_class = ?,
                    authorship_role = ?,
                    policy_expression_type = ?,
                    authority_tier = MIN(COALESCE(authority_tier, 3), ?),
                    nation_position_strength = ?,
                    nation_position_confidence = ?,
                    is_policy_attributable = CASE
                        WHEN is_policy_attributable = 1 THEN 1
                        ELSE ?
                    END
                WHERE source_id = ? AND (source_perspective IS NULL OR source_perspective = '' OR source_perspective = 'unknown')""",
                (
                    upd["source_perspective"],
                    upd["publisher_type"],
                    upd["evidence_class"],
                    upd["authorship_role"],
                    upd["policy_expression_type"],
                    upd["authority_tier"],
                    upd["nation_position_strength"],
                    upd["nation_position_confidence"],
                    upd["is_policy_attributable"],
                    sid,
                ),
            )
        for sid, upd in override_updates:
            cur.execute(
                """UPDATE sources SET
                    source_perspective = ?,
                    publisher_type = ?,
                    evidence_class = ?,
                    authorship_role = ?,
                    policy_expression_type = ?,
                    authority_tier = ?,
                    nation_position_strength = ?,
                    nation_position_confidence = ?,
                    is_policy_attributable = ?,
                    doc_type = COALESCE(?, doc_type)
                WHERE source_id = ?""",
                (
                    upd["source_perspective"],
                    upd["publisher_type"],
                    upd["evidence_class"],
                    upd["authorship_role"],
                    upd["policy_expression_type"],
                    upd["authority_tier"],
                    upd["nation_position_strength"],
                    upd["nation_position_confidence"],
                    upd["is_policy_attributable"],
                    upd.get("doc_type"),
                    sid,
                ),
            )
        con.commit()
        print(f"  Updated {len(unknown_updates) + len(override_updates)} sources")

        # Show new totals
        print()
        print("UPDATED DISTRIBUTIONS:")
        for field in [
            "source_perspective",
            "evidence_class",
            "authority_tier",
            "publisher_type",
        ]:
            print(f"\n  {field}:")
            for r in con.execute(
                f"SELECT COALESCE({field},'NULL'), COUNT(*) FROM sources GROUP BY 1 ORDER BY 2 DESC"
            ).fetchall():
                print(f"    {str(r[0]):25s} {r[1]:4d}")
    else:
        print("\n  DRY RUN — use --apply to commit")

    con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--db", default=CURATED_DB_PATH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    backfill_perspective(args.db, apply=args.apply)
