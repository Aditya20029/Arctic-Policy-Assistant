#!/usr/bin/env python3
"""Add batch-3 source URLs — HIGH + MEDIUM priority gaps.

HIGH:
  1. Finland (worst country gap)
  2. Iceland (second-worst)
  3. Northwest Passage governance
  4. Arctic Council Ministerial Declarations archive
  5. 2024-2025 strategy documents
  6. Observer state primary docs (retry/supplement)

MEDIUM:
  7. AC Working Group substantive reports (AMAP, CAFF, PAME, SDWG, ACAP)
  8. IMO / WMO / IAEA
  9. Critical minerals & rare earths
  10. Icebreaker fleets
  11. BBNJ Treaty (2023)
  12. Arctic tourism / cruise
  13. BEAC (Barents Euro-Arctic Council)
"""
import csv
import yaml
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "data" / "source_registry.csv"
ALLOWLIST = ROOT / "data" / "allowlist_domains.yaml"

NEW_URLS = [
    # ═══════════════════════════════════════════════════════════════════════════
    # 1. FINLAND — WORST COUNTRY GAP
    # ═══════════════════════════════════════════════════════════════════════════

    # Finland Arctic Strategy (2021)
    "https://julkaisut.valtioneuvosto.fi/handle/10024/163247",
    "https://valtioneuvosto.fi/en/areas-of-activity/arctic-policy",
    # Finland's Arctic Council chairship (2017-2019)
    "https://arctic-council.org/about/previous-chairmanships/finland-chair/",
    # Finnish Border Guard Arctic operations
    "https://www.raja.fi/en/border_guard/arctic_operations",
    # Finnish Defence Forces
    "https://puolustusvoimat.fi/en/about-us/tasks-and-composition",
    "https://puolustusvoimat.fi/en/press-releases/2024",
    # FIIA Arctic publications
    "https://www.fiia.fi/en/research/arctic",
    "https://www.fiia.fi/en/publication/finlands-nato-membership-and-the-arctic",
    # Arctic Centre research
    "https://www.arcticcentre.org/EN/research",
    "https://www.arcticcentre.org/EN/research/arctic-governance",
    # Finland transport — Arctic railway corridor
    "https://vayla.fi/en/transport-network/projects/arctic-railway",
    # Finnish Lapland development
    "https://www.lapland.fi/business/arctic-business/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 2. ICELAND — SECOND-WORST GAP
    # ═══════════════════════════════════════════════════════════════════════════

    # Iceland's Arctic Policy (Parliamentary Resolution)
    "https://www.government.is/topics/foreign-affairs/arctic-region/",
    "https://www.government.is/diplomatic-missions/embassy-article/2021/10/14/Icelands-Policy-on-Matters-Concerning-the-Arctic-Region-Parliamentary-resolution/",
    # Arctic Circle Assembly
    "https://www.arcticcircle.org/assemblies",
    "https://www.arcticcircle.org/about",
    # Stefansson Arctic Institute
    "https://www.svs.is/en",
    "https://www.svs.is/en/research",
    # Icelandic Coast Guard
    "https://www.lhg.is/english/about-us/vessels",
    # Ocean Cluster
    "https://www.sjavarklasinn.is/en/",
    # Iceland Chairship of the Arctic Council (2019-2021)
    "https://arctic-council.org/about/previous-chairmanships/iceland-chair/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 3. NORTHWEST PASSAGE GOVERNANCE
    # ═══════════════════════════════════════════════════════════════════════════

    # Canada's NWP internal waters claim
    "https://www.international.gc.ca/world-monde/issues_development-enjeux_developpement/environment-environnement/arctic-arctique.aspx",
    "https://www.canada.ca/en/army/corporate/1-canadian-ranger-patrol-group.html",
    # Canadian NWP shipping regulations
    "https://tc.canada.ca/en/marine-transportation/arctic-shipping",
    "https://tc.canada.ca/en/marine-transportation/arctic-shipping/arctic-waters-pollution-prevention-act",
    # Nunavut Impact Review Board
    "https://www.nirb.ca/",
    # NWP legal analysis
    "https://www.cigionline.org/articles/northwest-passage-dispute/",
    "https://www.thearcticinstitute.org/northwest-passage-shipping-route-geopolitics/",
    # NWP transit history and precedent
    "https://www.thecanadianencyclopedia.ca/en/article/northwest-passage",

    # ═══════════════════════════════════════════════════════════════════════════
    # 4. ARCTIC COUNCIL MINISTERIAL DECLARATIONS ARCHIVE
    # ═══════════════════════════════════════════════════════════════════════════

    # Ottawa Declaration (1996) — founding document
    "https://oaarchive.arctic-council.org/items/2e1c0f6c-b8d3-4bab-8f8d-e0919b2aa8d8",
    # Barrow Declaration (2000)
    "https://oaarchive.arctic-council.org/items/e3c43578-e094-4544-9788-3e2f8033fcbc",
    # Inari Declaration (2002)
    "https://oaarchive.arctic-council.org/items/b9e81752-44b0-4c67-bd88-d479b2e70ec4",
    # Salekhard Declaration (2006)
    "https://oaarchive.arctic-council.org/items/7367e70c-1380-4265-b672-8a2d4ef0d4de",
    # Tromsoe Declaration (2009)
    "https://oaarchive.arctic-council.org/items/f3c53c85-b7c2-4c68-94b4-a1b4990a2a6c",
    # Nuuk Declaration (2011)
    "https://oaarchive.arctic-council.org/items/f7e1a5cb-3867-4142-bc81-7f4d05ea0d7e",
    # Iqaluit Declaration (2015)
    "https://oaarchive.arctic-council.org/items/63e5cdfe-c535-4592-86a0-e0be14b0f489",
    # Reykjavik Declaration (2021)
    "https://oaarchive.arctic-council.org/items/e3b6caf4-157b-48cf-bebc-66eb770e4dda",

    # ═══════════════════════════════════════════════════════════════════════════
    # 5. 2024-2025 STRATEGY DOCUMENTS
    # ═══════════════════════════════════════════════════════════════════════════

    # NATO's first Arctic strategy (2024)
    "https://www.nato.int/cps/en/natohq/topics_127802.htm",
    "https://www.nato.int/cps/en/natohq/official_texts.htm",
    # UK Integrated Review Refresh 2023
    "https://www.gov.uk/government/publications/integrated-review-refresh-2023-responding-to-a-more-contested-and-volatile-world",
    # Canada updated Arctic and Northern Policy Framework
    "https://www.rcaanc-cirnac.gc.ca/eng/1560523306861/1560523330587",
    # Denmark Kingdom Arctic strategy
    "https://um.dk/en/foreign-policy/the-arctic",
    "https://www.fmn.dk/en/topics/arctic/",
    # Sweden Arctic Strategy (2020 + updates)
    "https://www.government.se/information-material/2020/11/swedens-strategy-for-the-arctic-region/",
    # Norway High North white paper (latest)
    "https://www.regjeringen.no/en/topics/high-north/id1154/",
    "https://www.regjeringen.no/en/whatsnew/press-releases/2024/id3054073/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 6. OBSERVER STATE PRIMARY DOCS (supplement failed ingestions)
    # ═══════════════════════════════════════════════════════════════════════════

    # Singapore (entirely absent)
    "https://www.mfa.gov.sg/Overseas-Mission/Geneva/Mission-Updates/2022/05/Arctic-Council-Observer",
    "https://www.thearcticinstitute.org/countries/singapore/",
    # Germany
    "https://www.auswaertiges-amt.de/en/aussenpolitik/themen/arktispolitik",
    "https://www.thearcticinstitute.org/countries/germany/",
    # France
    "https://www.diplomatie.gouv.fr/en/french-foreign-policy/climate-and-environment/arctic/",
    # Italy
    "https://www.thearcticinstitute.org/countries/italy/",
    # Poland
    "https://www.thearcticinstitute.org/countries/poland/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 7. AC WORKING GROUP SUBSTANTIVE REPORTS
    # ═══════════════════════════════════════════════════════════════════════════

    # AMAP assessments
    "https://www.amap.no/documents/doc/arctic-climate-change-update-2021-key-trends-and-impacts/3594",
    "https://www.amap.no/documents/doc/amap-assessment-2021-mercury-in-the-arctic/3665",
    "https://www.amap.no/documents/doc/amap-assessment-2021-impacts-of-short-lived-climate-forcers-on-arctic-climate-air-quality-and-human-health/3614",

    # CAFF reports
    "https://www.caff.is/work/projects/arctic-biodiversity-assessment/",
    "https://www.caff.is/marine/marine-monitoring-publications/state-of-the-arctic-marine-biodiversity-report",
    "https://www.caff.is/actions-for-arctic-biodiversity",

    # PAME shipping & marine
    "https://pame.is/arctic-shipping/arctic-shipping-status-reports/",
    "https://pame.is/mpa/",
    "https://pame.is/projects/arctic-marine-shipping/arctic-marine-shipping-assessment-amsa/",

    # SDWG human development
    "https://sdwg.org/what-we-do/projects/arctic-human-development-report/",
    "https://sdwg.org/what-we-do/projects/",

    # ACAP (entirely absent)
    "https://arctic-council.org/about/working-groups/acap/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 8. IMO / WMO / IAEA
    # ═══════════════════════════════════════════════════════════════════════════

    # IMO HFO ban in Arctic
    "https://www.imo.org/en/MediaCentre/HotTopics/Pages/Polar-default.aspx",
    "https://www.imo.org/en/MediaCentre/PressBriefings/Pages/HFO-Arctic.aspx",
    # WMO Arctic
    "https://wmo.int/activities/arctic-and-antarctic",
    "https://globalcryospherewatch.org/",
    # IAEA nuclear safety (icebreakers, Kola waste)
    "https://www.iaea.org/topics/nuclear-safety",
    "https://www.iaea.org/newscenter/news/iaea-report-on-radioactive-waste-and-spent-fuel-management",

    # ═══════════════════════════════════════════════════════════════════════════
    # 9. CRITICAL MINERALS & RARE EARTHS
    # ═══════════════════════════════════════════════════════════════════════════

    "https://single-market-economy.ec.europa.eu/sectors/raw-materials/areas-specific-interest/critical-raw-materials/critical-raw-materials-act_en",
    "https://www.canada.ca/en/campaign/critical-minerals-in-canada.html",
    "https://govmin.gl/minerals/",
    "https://www.doi.gov/critical-minerals",

    # ═══════════════════════════════════════════════════════════════════════════
    # 10. ICEBREAKER FLEETS
    # ═══════════════════════════════════════════════════════════════════════════

    # Russia nuclear icebreakers
    "https://rosatom.ru/en/rosatom-group/nuclear-icebreaker-fleet/",
    # US Polar Security Cutter
    "https://www.uscg.mil/Acquisition/Polar-Security-Cutter/",
    # CRS icebreaker report
    "https://crsreports.congress.gov/product/pdf/RL/RL34391",
    # Finland/Sweden icebreakers
    "https://www.arctia.fi/en.html",
    # Canada's icebreaker program
    "https://www.canada.ca/en/public-services-procurement/services/defence-equipment/polar-icebreaker.html",

    # ═══════════════════════════════════════════════════════════════════════════
    # 11. BBNJ TREATY (2023)
    # ═══════════════════════════════════════════════════════════════════════════

    "https://www.un.org/bbnj/",
    "https://www.un.org/bbnj/sites/www.un.org.bbnj/files/bbnj_agreement_advance_unedited.pdf",
    "https://www.thearcticinstitute.org/bbnj-treaty-arctic-implications/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 12. ARCTIC TOURISM / CRUISE
    # ═══════════════════════════════════════════════════════════════════════════

    "https://www.aeco.no/",
    "https://www.aeco.no/guidelines/",
    "https://pame.is/arctic-shipping-best-practice-information-forum/",
    "https://www.sysselmesteren.no/en/tourism/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 13. BEAC (BARENTS EURO-ARCTIC COUNCIL)
    # ═══════════════════════════════════════════════════════════════════════════

    "https://barents-council.org/",
    "https://barents-council.org/about-us",
    "https://barents-council.org/themes/environment",
    "https://www.barentsinfo.fi/beac/",
]


def main():
    # Load existing URLs
    existing = set()
    with open(REGISTRY) as f:
        reader = csv.reader(f)
        next(reader)  # skip header
        for row in reader:
            if row:
                existing.add(row[0].strip().rstrip("/"))

    # Deduplicate new URLs
    to_add = []
    seen = set()
    for url in NEW_URLS:
        normalized = url.strip().rstrip("/")
        if normalized not in existing and normalized not in seen:
            to_add.append(url.strip())
            seen.add(normalized)

    print(f"Existing URLs: {len(existing)}")
    print(f"New URLs (after dedup): {len(to_add)}")

    if not to_add:
        print("No new URLs to add.")
        return

    # Extract new domains
    existing_domains = set()
    with open(ALLOWLIST) as f:
        data = yaml.safe_load(f)
        existing_domains = set(data.get("domains", []))

    new_domains = set()
    for url in to_add:
        domain = urlparse(url).netloc
        if domain and domain not in existing_domains:
            new_domains.add(domain)

    print(f"\nNew domains to add to allowlist ({len(new_domains)}):")
    for d in sorted(new_domains):
        print(f"  - {d}")

    # Update allowlist
    if new_domains:
        with open(ALLOWLIST) as f:
            content = f.read()

        additions = "\n# ── New domains (gap-fill batch 3) ──\n"
        for d in sorted(new_domains):
            additions += f"- {d}\n"

        content = content.rstrip() + "\n" + additions
        with open(ALLOWLIST, "w") as f:
            f.write(content)
        print(f"\n✓ Added {len(new_domains)} new domains to allowlist")

    # Append to source registry
    with open(REGISTRY, "a") as f:
        for url in to_add:
            f.write(f"{url}\n")
    print(f"✓ Added {len(to_add)} new URLs to source registry")

    # Print summary
    categories = [
        ("Finland", 0, 12),
        ("Iceland", 12, 22),
        ("Northwest Passage", 22, 30),
        ("Ministerial Declarations", 30, 38),
        ("2024-2025 Strategies", 38, 48),
        ("Observer States (supplement)", 48, 55),
        ("AC Working Group Reports", 55, 67),
        ("IMO / WMO / IAEA", 67, 73),
        ("Critical Minerals", 73, 77),
        ("Icebreaker Fleets", 77, 82),
        ("BBNJ Treaty", 82, 85),
        ("Arctic Tourism / Cruise", 85, 89),
        ("BEAC", 89, len(NEW_URLS)),
    ]

    print(f"\nNew URLs by category:")
    for cat, start, end in categories:
        cat_urls = [u for u in NEW_URLS[start:end]
                    if u.strip().rstrip("/") in seen]
        print(f"  {cat}: {len(cat_urls)}")


if __name__ == "__main__":
    main()
