#!/usr/bin/env python3
"""Add batch-2 source URLs to the registry and update the domain allowlist.

Gap areas covered:
  1. Japan Arctic Policy
  2. South Korea Arctic Policy
  3. India Arctic Policy
  4. EU Arctic Policy (updates)
  5. Bilateral Agreements (Hans Island, Jan Mayen, Beaufort Sea)
  6. Seabed Mining (ISA, environmental assessments)
  7. Insurance & Classification Societies (DNV, Lloyd's, Polar Code)
  8. Military Exercises (Cold Response, ICEX, Trident Juncture)
  9. Open-Access Academic Journals & Research
"""
import csv
import yaml
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "data" / "source_registry.csv"
ALLOWLIST = ROOT / "data" / "allowlist_domains.yaml"

# ── NEW URLS BY CATEGORY ──────────────────────────────────────────────────────

NEW_URLS = [
    # ═══════════════════════════════════════════════════════════════════════════
    # 1. JAPAN ARCTIC POLICY
    # ═══════════════════════════════════════════════════════════════════════════

    # Japan's Arctic Policy (MOFA)
    "https://www.mofa.go.jp/files/000090197.pdf",
    "https://www.mofa.go.jp/a_o/na/page4e_000863.html",
    "https://www.mofa.go.jp/policy/environment/arctic/index.html",

    # Japan Arctic research & engagement
    "https://www.spf.org/en/global-data/arctic.html",
    "https://www.nipr.ac.jp/english/outline/",
    "https://www.thearcticinstitute.org/countries/japan/",
    "https://arcticyearbook.com/arctic-yearbook/2019/2019-scholarly-papers/325-japan-s-arctic-policy-strategic-priorities-and-future-trajectory",

    # ═══════════════════════════════════════════════════════════════════════════
    # 2. SOUTH KOREA ARCTIC POLICY
    # ═══════════════════════════════════════════════════════════════════════════

    # Korea's Arctic Policy Master Plan
    "https://www.kopri.re.kr/eng/htmlContents/content/idx/85/cnt_code/en_index_050100.do",
    "https://www.thearcticinstitute.org/countries/south-korea/",
    "https://arcticyearbook.com/arctic-yearbook/2019/2019-scholarly-papers/330-south-korea-s-arctic-policy-progress-and-prospects",
    "https://www.sipri.org/commentary/topical-backgrounder/2020/south-koreas-growing-arctic-ambitions",

    # ═══════════════════════════════════════════════════════════════════════════
    # 3. INDIA ARCTIC POLICY
    # ═══════════════════════════════════════════════════════════════════════════

    # India's Arctic Policy (2022)
    "https://www.moes.gov.in/programmes/indias-arctic-policy",
    "https://www.thearcticinstitute.org/countries/india/",
    "https://www.orfonline.org/research/indias-arctic-policy",
    "https://www.orfonline.org/expert-speak/indias-evolving-approach-to-the-arctic",
    "https://arcticyearbook.com/arctic-yearbook/2022/2022-briefing-notes/489-india-s-first-arctic-policy-document-a-mixed-bag",
    "https://www.idsa.in/idsacomments/indias-arctic-policy_RNDas_200322",

    # ═══════════════════════════════════════════════════════════════════════════
    # 4. EU ARCTIC POLICY (UPDATES)
    # ═══════════════════════════════════════════════════════════════════════════

    # EU Joint Communication on Arctic (2021 update)
    "https://www.eeas.europa.eu/eeas/eu-arctic-policy_en",
    "https://www.europarl.europa.eu/doceo/document/TA-9-2021-0413_EN.html",
    "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:52021JC0027",
    "https://www.europarl.europa.eu/thinktank/en/document/EPRS_BRI(2021)698766",
    "https://eu-arctic-forum.org/resources/",
    "https://www.thearcticinstitute.org/european-unions-evolving-arctic-engagement-key-developments-future-directions/",
    "https://maritime-forum.ec.europa.eu/theme/arctic_en",

    # ═══════════════════════════════════════════════════════════════════════════
    # 5. BILATERAL AGREEMENTS & BOUNDARY TREATIES
    # ═══════════════════════════════════════════════════════════════════════════

    # Hans Island Settlement (2022 Canada-Denmark)
    "https://www.international.gc.ca/country-pays/denmark-danemark/hans_island-ile_hans.aspx?lang=eng",
    "https://www.thearcticinstitute.org/canada-denmark-reach-agreement-hans-island-territorial-dispute/",
    "https://www.bbc.com/news/world-europe-61796040",

    # Jan Mayen Treaty (Norway-Iceland continental shelf)
    "https://www.regjeringen.no/en/topics/foreign-affairs/international-law/jan-mayen/id2077696/",
    "https://www.thearcticinstitute.org/jan-mayen-continental-shelf-conciliation/",

    # Beaufort Sea Dispute (Canada-US)
    "https://www.thearcticinstitute.org/a-delineation-dispute-the-canada-us-beaufort-sea-boundary/",
    "https://www.cigionline.org/articles/beaufort-sea-boundary-dispute/",

    # Norway-Russia Barents Sea Treaty (2010)
    "https://www.regjeringen.no/en/topics/foreign-affairs/international-law/treaty-with-russia-on-maritime-delimitation/id2008645/",

    # Lomonosov Ridge overlapping claims
    "https://www.thearcticinstitute.org/continental-shelf-claims-arctic-explained/",
    "https://www.belfercenter.org/publication/overlapping-continental-shelf-claims-arctic",

    # ═══════════════════════════════════════════════════════════════════════════
    # 6. SEABED MINING & ISA
    # ═══════════════════════════════════════════════════════════════════════════

    # International Seabed Authority
    "https://www.isa.org.jm/the-mining-code/",
    "https://www.isa.org.jm/exploration-contracts/",

    # Norway deep-sea mining (supplementary)
    "https://www.stortinget.no/en/In-English/About-the-Storting/News-archive/Front-page-news/2023-2024/the-storting-votes-in-favour-of-opening-areas-for-seabed-mineral-activities/",
    "https://www.regjeringen.no/en/topics/energy/mineral-activities-on-the-continental-shelf/id2862643/",

    # Environmental assessments for seabed mining
    "https://www.iucn.org/resources/issues-brief/deep-sea-mining",
    "https://www.nature.com/articles/s44183-023-00022-y",

    # ═══════════════════════════════════════════════════════════════════════════
    # 7. INSURANCE, CLASSIFICATION & MARITIME SAFETY
    # ═══════════════════════════════════════════════════════════════════════════

    # DNV (Det Norske Veritas)
    "https://www.dnv.com/maritime/insights/topics/polar-code/",
    "https://www.dnv.com/maritime/insights/topics/arctic-shipping/",

    # Lloyd's of London Arctic risk
    "https://www.lloyds.com/news-and-insights/risk-reports/library/arctic-opening-opportunity-and-risk-in-the-high-north",

    # IMO Polar Code (supplementary)
    "https://www.imo.org/en/MediaCentre/HotTopics/Pages/Polar-default.aspx",
    "https://wwwcdn.imo.org/localresources/en/MediaCentre/HotTopics/Documents/POLAR%20CODE%20TEXT%20AS%20ADOPTED.pdf",

    # Arctic SAR & emergency response
    "https://eppr.org/",
    "https://eppr.org/projects/",
    "https://www.arcticcoastguardforum.com/",

    # P&I Club guidance
    "https://www.gard.no/web/articles?documentId=20651894",

    # ═══════════════════════════════════════════════════════════════════════════
    # 8. MILITARY EXERCISES & SECURITY OPERATIONS
    # ═══════════════════════════════════════════════════════════════════════════

    # NATO Cold Response
    "https://www.forsvaret.no/en/exercises/cold-response",
    "https://www.nato.int/cps/en/natohq/news_193102.htm",

    # US Navy ICEX
    "https://www.navy.mil/Press-Office/News-Stories/Article/2960994/us-navy-kicks-off-ice-exercise-2022-in-the-arctic/",
    "https://www.usni.org/magazines/proceedings/2022/january/arctic-operational-imperative",

    # NATO Trident Juncture
    "https://www.nato.int/cps/en/natohq/news_158620.htm",

    # Nordic military cooperation (NORDEFCO)
    "https://www.nordefco.org/the-basics-about-nordefco",
    "https://www.nordefco.org/NORDEFCO-Annual-Reports",

    # Arctic military strategy documents
    "https://media.defense.gov/2024/Jul/22/2003507411/-1/-1/0/DOD-ARCTIC-STRATEGY.PDF",
    "https://www.army.mil/article/254553/army_arctic_strategy",
    "https://www.af.mil/Portals/1/documents/2020SAF/July/ArcticStrategy.pdf",
    "https://www.uscg.mil/Portals/0/Images/arctic/Arctic_Strategic_Outlook_APR_2019.pdf",

    # ═══════════════════════════════════════════════════════════════════════════
    # 9. OPEN-ACCESS ACADEMIC JOURNALS & RESEARCH
    # ═══════════════════════════════════════════════════════════════════════════

    # Arctic journal (University of Calgary / Arctic Institute of North America)
    "https://journalhosting.ucalgary.ca/index.php/arctic",
    "https://journalhosting.ucalgary.ca/index.php/arctic/issue/archive",

    # Polar Record (Cambridge University Press)
    "https://www.cambridge.org/core/journals/polar-record",

    # Polar Geography (Taylor & Francis)
    "https://www.tandfonline.com/toc/tpog20/current",

    # Arctic Review on Law and Politics
    "https://arcticreview.no/",

    # Arctic Yearbook (key scholarly platform)
    "https://arcticyearbook.com/",
    "https://arcticyearbook.com/arctic-yearbook/2024",
    "https://arcticyearbook.com/arctic-yearbook/2023",

    # SIPRI Arctic program
    "https://www.sipri.org/research/conflict-and-peace/climate-change-and-risk/arctic",

    # FNI (Fridtjof Nansen Institute) Arctic publications
    "https://www.fni.no/publications",

    # Scott Polar Research Institute
    "https://www.spri.cam.ac.uk/resources/",

    # Wilson Center Polar Institute
    "https://www.wilsoncenter.org/program/polar-institute",
    "https://www.wilsoncenter.org/program/polar-institute/publications",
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

        additions = "\n# ── New domains (gap-fill batch 2) ──\n"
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

    # Print summary by category
    categories = [
        ("Japan Arctic Policy", 0, 7),
        ("South Korea Arctic Policy", 7, 11),
        ("India Arctic Policy", 11, 17),
        ("EU Arctic Policy", 17, 24),
        ("Bilateral Agreements", 24, 34),
        ("Seabed Mining & ISA", 34, 40),
        ("Insurance & Classification", 40, 49),
        ("Military Exercises", 49, 62),
        ("Academic Journals & Research", 62, len(NEW_URLS)),
    ]

    print(f"\nNew URLs by category:")
    for cat, start, end in categories:
        cat_urls = [u for u in NEW_URLS[start:end]
                    if u.strip().rstrip("/") in seen]
        print(f"  {cat}: {len(cat_urls)}")


if __name__ == "__main__":
    main()
