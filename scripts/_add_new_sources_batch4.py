#!/usr/bin/env python3
"""Add batch-4 source URLs — remaining LOW priority gaps.

  1. Arctic health & pandemic preparedness
  2. Space, satellite & remote sensing
  3. Maritime insurance depth
  4. US presidential executive orders & NSPMs
  5. Academic legal foundations
  6. Antarctic Treaty comparison
  7. Emerging topics (methane, CCS, wildfire, dual-use stations, AC reform, Greenland independence)
  8. Subsea cables (EU/NATO policy supplement)
  9. Arctic search & rescue (SAR agreements)
  10. Nuclear safety & environmental remediation (Kola)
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
    # 1. ARCTIC HEALTH & PANDEMIC PREPAREDNESS
    # ═══════════════════════════════════════════════════════════════════════════

    # SDWG health projects
    "https://sdwg.org/what-we-do/projects/?theme=health",
    # Arctic Council One Health
    "https://arctic-council.org/news/one-health-in-the-arctic/",
    # Circumpolar health
    "https://www.circumpolarhealthjournal.net/",
    # AMAP human health assessment
    "https://www.amap.no/documents/doc/amap-assessment-2021-human-health-in-the-arctic/3875",

    # ═══════════════════════════════════════════════════════════════════════════
    # 2. SPACE, SATELLITE & REMOTE SENSING
    # ═══════════════════════════════════════════════════════════════════════════

    # ESA Copernicus Arctic monitoring
    "https://www.copernicus.eu/en/copernicus-services/climate-change",
    "https://climate.copernicus.eu/arctic",
    # Norwegian Space Agency
    "https://www.romsenter.no/en",
    # NOAA Arctic observations
    "https://arctic.noaa.gov/report-card/",
    "https://www.noaa.gov/arctic",
    # NASA Arctic-Boreal Vulnerability Experiment
    "https://above.nasa.gov/",
    # ESA CryoSat mission
    "https://www.esa.int/Applications/Observing_the_Earth/FutureEO/CryoSat",

    # ═══════════════════════════════════════════════════════════════════════════
    # 3. MARITIME INSURANCE DEPTH
    # ═══════════════════════════════════════════════════════════════════════════

    # Lloyd's Arctic risk report
    "https://www.lloyds.com/news-and-insights/risk-reports/library/arctic-opening-opportunity-and-risk-in-the-high-north",
    # DNV class rules for polar ships
    "https://www.dnv.com/maritime/insights/topics/polar-code/",
    "https://www.dnv.com/maritime/insights/topics/arctic-shipping/",
    # Allianz Global Arctic risk
    "https://www.agcs.allianz.com/news-and-insights/reports/shipping-safety.html",
    # Joint Hull Committee
    "https://www.lmalloyds.com/LMA/Underwriting/Marine/JHC/Joint_Hull.aspx",

    # ═══════════════════════════════════════════════════════════════════════════
    # 4. US PRESIDENTIAL EXECUTIVE ORDERS & NSPMs
    # ═══════════════════════════════════════════════════════════════════════════

    # Trump Arctic EOs (2025)
    "https://www.whitehouse.gov/presidential-actions/unleashing-alaskas-extraordinary-resource-potential/",
    "https://www.whitehouse.gov/presidential-actions/declaring-a-national-energy-emergency/",
    # Biden Arctic memoranda
    "https://bidenwhitehouse.archives.gov/briefing-room/statements-releases/2024/05/07/fact-sheet-biden-harris-administration-announces-new-actions-on-arctic/",
    # National Strategy for the Arctic Region (2022)
    "https://bidenwhitehouse.archives.gov/wp-content/uploads/2022/10/National-Strategy-for-the-Arctic-Region.pdf",
    # NSPD-66 / HSPD-25 (Bush Arctic policy — still foundational)
    "https://irp.fas.org/offdocs/nspd/nspd-66.htm",
    # Congressional Research Service Arctic report
    "https://crsreports.congress.gov/product/pdf/IF/IF11498",

    # ═══════════════════════════════════════════════════════════════════════════
    # 5. ACADEMIC LEGAL FOUNDATIONS
    # ═══════════════════════════════════════════════════════════════════════════

    # UNCLOS Part VI (continental shelf) — primary text
    "https://www.un.org/depts/los/convention_agreements/texts/unclos/part6.htm",
    # UNCLOS Part V (EEZ)
    "https://www.un.org/depts/los/convention_agreements/texts/unclos/part5.htm",
    # UNCLOS Part XII (marine environment protection)
    "https://www.un.org/depts/los/convention_agreements/texts/unclos/part12.htm",
    # Fish Stocks Agreement
    "https://www.un.org/depts/los/convention_agreements/convention_overview_fish_stocks.htm",
    # Spitsbergen/Svalbard Treaty (1920) text
    "https://www.jus.uio.no/english/services/library/treaties/01/1-11/svalbard-treaty.html",
    # Central Arctic Ocean Fisheries Agreement (2018) — CAOFA
    "https://www.mofa.go.jp/files/000449233.pdf",
    # Arctic Ocean Conference outcomes
    "https://arcticportal.org/arctic-governance/international-cooperation",

    # ═══════════════════════════════════════════════════════════════════════════
    # 6. ANTARCTIC TREATY COMPARISON
    # ═══════════════════════════════════════════════════════════════════════════

    # Antarctic Treaty text
    "https://www.ats.aq/e/antarctictreaty.html",
    # Antarctic Treaty System overview
    "https://www.ats.aq/e/ats.html",
    # Protocol on Environmental Protection (Madrid Protocol)
    "https://www.ats.aq/e/protocol.html",
    # Why no Arctic Treaty — comparative analysis
    "https://www.thearcticinstitute.org/why-there-is-no-arctic-treaty/",
    # British Antarctic Survey — governance overview
    "https://www.bas.ac.uk/about/antarctica/the-antarctic-treaty/",

    # ═══════════════════════════════════════════════════════════════════════════
    # 7. EMERGING TOPICS
    # ═══════════════════════════════════════════════════════════════════════════

    # Arctic methane & tipping points
    "https://www.nature.com/articles/s43017-022-00358-w",
    "https://www.amap.no/documents/doc/amap-assessment-2015-methane-as-an-arctic-climate-forcer/1285",
    # Carbon capture — Northern Lights (Norway)
    "https://norlights.com/",
    "https://norlights.com/what-we-do/",
    # Arctic wildfire
    "https://www.copernicus.eu/en/media/image-day-gallery/arctic-wildfires",
    "https://www.nature.com/articles/s41586-021-03550-w",
    # Dual-use research stations
    "https://www.thearcticinstitute.org/china-yellow-river-station-arctic-ambitions/",
    # Arctic Council reform post-Ukraine
    "https://www.thearcticinstitute.org/future-arctic-council-after-russias-invasion-ukraine/",
    "https://www.chathamhouse.org/2022/06/arctic-council-after-russias-invasion-ukraine",
    "https://www.sipri.org/commentary/essay/2023/future-arctic-governance-without-russia",
    # Greenland independence movement
    "https://www.chathamhouse.org/2024/12/greenland-independence-what-know",
    "https://www.cfr.org/backgrounder/greenland-independence",

    # ═══════════════════════════════════════════════════════════════════════════
    # 8. SUBSEA CABLES (EU/NATO supplement)
    # ═══════════════════════════════════════════════════════════════════════════

    # EU subsea cable security recommendation (2024)
    "https://digital-strategy.ec.europa.eu/en/library/recommendation-security-and-resilience-submarine-cable-infrastructures",
    # NATO MARCOM and undersea infrastructure
    "https://www.nato.int/cps/en/natohq/topics_163896.htm",

    # ═══════════════════════════════════════════════════════════════════════════
    # 9. ARCTIC SAR AGREEMENTS
    # ═══════════════════════════════════════════════════════════════════════════

    # Arctic SAR Agreement (2011)
    "https://oaarchive.arctic-council.org/items/1f4b2e65-6ada-4f3d-8b5e-5b3d77e66fa9",
    # Arctic Oil Spill Preparedness Agreement (2013)
    "https://oaarchive.arctic-council.org/items/6e0e0f53-80c5-4944-9e5f-c5e4b3c34d63",
    # Arctic Scientific Cooperation Agreement (2017)
    "https://oaarchive.arctic-council.org/items/5c373a35-5765-4a52-8a9b-e2a82900bbc1",

    # ═══════════════════════════════════════════════════════════════════════════
    # 10. NUCLEAR SAFETY & KOLA REMEDIATION
    # ═══════════════════════════════════════════════════════════════════════════

    # IAEA Kola Peninsula environmental remediation
    "https://www.iaea.org/topics/remediation",
    # Norway-Russia nuclear safety cooperation
    "https://www.regjeringen.no/en/topics/foreign-affairs/international-law/nuclear-safety/id2076895/",
    # Bellona Foundation Arctic nuclear reports
    "https://bellona.org/arctic",
    "https://bellona.org/nuclear-issues",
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

        additions = "\n# ── New domains (gap-fill batch 4) ──\n"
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
        ("Arctic Health & Pandemic", 0, 4),
        ("Space / Satellite / Remote Sensing", 4, 11),
        ("Maritime Insurance Depth", 11, 16),
        ("US Presidential EOs & NSPMs", 16, 22),
        ("Academic Legal Foundations", 22, 29),
        ("Antarctic Treaty Comparison", 29, 34),
        ("Emerging Topics", 34, 46),
        ("Subsea Cables (supplement)", 46, 48),
        ("Arctic SAR Agreements", 48, 51),
        ("Nuclear Safety & Kola", 51, len(NEW_URLS)),
    ]

    print(f"\nNew URLs by category:")
    for cat, start, end in categories:
        cat_urls = [u for u in NEW_URLS[start:end]
                    if u.strip().rstrip("/") in seen]
        print(f"  {cat}: {len(cat_urls)}")


if __name__ == "__main__":
    main()
