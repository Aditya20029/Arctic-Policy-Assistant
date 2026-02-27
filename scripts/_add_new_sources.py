#!/usr/bin/env python3
"""Add new source URLs to the registry and update the domain allowlist."""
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
    # CATEGORY 1: RUSSIAN PRIMARY SOURCES
    # ═══════════════════════════════════════════════════════════════════════════

    # Official Russian Arctic strategy & policy
    "http://en.kremlin.ru/acts/news/62947",
    "http://en.kremlin.ru/acts/news/70570",
    "http://en.kremlin.ru/events/president/news/69084",
    "http://en.kremlin.ru/events/president/news/66098",
    "https://mid.ru/en/foreign_policy/fundamental_documents/1860586/",
    "https://government.ru/en/docs/all/",  # Russian government docs portal

    # Northern Sea Route regulations
    "http://www.nsra.ru/en/home.html",
    "http://www.nsra.ru/en/ofitsialnaya_informatsiya/pravila_plavaniya.html",
    "http://www.nsra.ru/en/ofitsialnaya_informatsiya/zakon_o_smp.html",
    "https://nsr.rosatom.ru/en/",

    # Russian Maritime Doctrine (full English translation)
    "https://dnnlgwick.blob.core.windows.net/portals/0/NWCDepartments/Russia%20Maritime%20Studies%20Institute/20220731_ENG_RUS_Maritime_Doctrine_FINALtxt.pdf",
    "https://www.govinfo.gov/content/pkg/GOVPUB-D208_200-PURL-gpo145188/pdf/GOVPUB-D208_200-PURL-gpo145188.pdf",

    # Russia CLCS submissions
    "https://www.un.org/depts/los/clcs_new/submissions_files/submission_rus_rev2.htm",

    # Wilson Center – Russia Arctic analysis
    "https://www.wilsoncenter.org/publication/kennan-cable-no24-russian-foreign-policy-the-arctic-balancing-cooperation-and",
    "https://www.wilsoncenter.org/blog-post/no-17-arctic-component-russias-new-maritime-doctrine",
    "https://www.wilsoncenter.org/blog-post/arctic-development-reflects-russias-thorny-civil-military-relations",

    # Russia Matters
    "https://www.russiamatters.org/analysis/russias-military-posture-arctic-managing-hard-power-low-tension-environment",
    "https://www.russiamatters.org/analysis/russias-arctic-policy-poses-growing-nuclear-threat",

    # ECFR
    "https://ecfr.eu/publication/the-bear-beneath-the-ice-russias-ambitions-in-the-arctic/",
    "https://ecfr.eu/article/commentary_strategy_on_ice_has_russia_already_won_the_scramble_for_the_arct/",

    # Carnegie
    "https://carnegieendowment.org/2021/03/29/russia-in-arctic-critical-examination-pub-84181",
    "https://carnegieendowment.org/russia-eurasia/politika/2024/10/russia-arctic-nuclear-threat",
    "https://carnegieendowment.org/russia-eurasia/politika/2025/02/russia-china-arctic-views",

    # SWP Berlin
    "https://www.swp-berlin.org/10.18449/2020C57/",
    "https://www.swp-berlin.org/10.18449/2022RP03/",

    # SIPRI, Arctic Institute, RUSI, Belfer
    "https://www.sipri.org/commentary/essay/2020/russias-new-arctic-policy-document-signals-continuity-rather-change",
    "https://www.thearcticinstitute.org/arctic-2023-russian-foreign-policy-concept/",
    "https://www.thearcticinstitute.org/russias-arctic-military-and-security-part-two/",
    "https://www.thearcticinstitute.org/2022-russian-maritime-doctrine-implications-nato-future-great-power-competition-arctic/",
    "https://www.thearcticinstitute.org/fog-war-russia-raises-stakes-russian-arctic-straits/",
    "https://www.thearcticinstitute.org/more-political-theatrics-russia-wants-denunciate-unclos-arctic-leave-performances-bolshoi/",
    "https://www.rusi.org/explore-our-research/publications/commentary/russias-2021-national-security-strategy-cool-change-forecasted-polar-regions",
    "https://www.belfercenter.org/publication/russias-arctic-shelf-bid-and-commission-limits-continental-shelf-explained",
    "https://www.belfercenter.org/publication/new-russian-law-northern-sea-route-navigation-gathering-arctic-storm-or-tempest-teapot",
    "https://www.belfercenter.org/publication/dire-straits-russian-arctic-options-and-challenges-potential-us-fonop-northern-sea",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 2: ECONOMIC & TRADE
    # ═══════════════════════════════════════════════════════════════════════════

    # Arctic Economic Council
    "https://arcticeconomiccouncil.com/publications/",
    "https://arcticeconomiccouncil.com/reports/arctic-mining-report-2024/",
    "https://arcticeconomiccouncil.com/about/arctic-investment-protocol/",
    "https://arcticeconomiccouncil.com/reports/connectivity-infrastructure-in-the-arctic-2021/",
    "https://arcticeconomiccouncil.com/workinggroups/investments-infrastructure-working-group/",

    # Arctic shipping & NSR economics
    "https://www.thearcticinstitute.org/future-northern-sea-route-golden-waterway-niche/",
    "https://www.highnorthnews.com/en/russias-arctic-yamal-lng-gas-plant-saw-record-287-cargo-loadings-2024",
    "https://www.highnorthnews.com/en/deepening-russia-china-relations-continue-drive-oil-gas-and-container-traffic-along-arctic-shipping",
    "https://www.highnorthnews.com/en/race-arctic-cables-2030",

    # Oil/gas extraction policy
    "https://www.sodir.no/en/whats-new/publications/reports/resource-report/resource-report-2024/",
    "https://www.sodir.no/en/whats-new/news/general-news/2023/the-gas-bank-in-the-barents-sea/",
    "https://www.boem.gov/oil-gas-energy/national-program/national-ocs-oil-and-gas-leasing-program",

    # Rare earth mining
    "https://www.csis.org/analysis/greenland-rare-earths-and-arctic-security",
    "https://www.oxfordenergy.org/publications/can-the-arctic-be-a-significant-contributor-of-critical-minerals-for-the-global-energy-transition/",

    # Arctic fisheries
    "https://www.neafc.org/",
    "https://www.neafc.org/managing_fisheries/measures/current",
    "https://vlab.noaa.gov/web/caofa",
    "https://www.thearcticinstitute.org/need-shared-pan-arctic-fisheries-governance-complex/",

    # Infrastructure investment
    "https://www.cfr.org/report/arctic-imperatives",
    "https://www.csis.org/analysis/arctic-economics-21st-century",
    "https://arctic-council.org/about/working-groups/sdwg/",
    "https://arctic.noaa.gov/2025-arctic-vision-and-strategy/",
    "https://www.highnorthnews.com/en/russia-earn-160bn-taxes-northern-sea-route-2035-arctic-region-accounts-75-percent-gdp",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 3: INDIGENOUS RIGHTS
    # ═══════════════════════════════════════════════════════════════════════════

    # Inuit Circumpolar Council
    "https://www.inuitcircumpolar.com/",
    "https://www.inuitcircumpolar.com/icc-international/icc-charter/",
    "https://www.inuitcircumpolar.com/position-papers/inuit-circumpolar-council-position-paper-safeguarding-and-strengthening-the-arctic-council/",

    # Sami Parliaments & Saami Council
    "https://sametinget.no/aktuelt/statement-12th-ministerial-meeting-of-the-arctic-council.15028.aspx",
    "https://samediggi.fi/en/",
    "https://www.saamicouncil.net/en/arctic-and-environmental-unit",
    "https://www.saamicouncil.net/en/climate-change-in-sapmi",

    # Arctic Council Permanent Participants
    "https://arctic-council.org/about/permanent-participants/",
    "https://www.arcticpeoples.com/",
    "https://aleut-international.org/",
    "https://gwichincouncil.com/",
    "https://arcticathabaskancouncil.com/",

    # FPIC and ILO 169 implementation
    "https://www.ohchr.org/en/indigenous-peoples/consultation-and-free-prior-and-informed-consent-fpic",
    "https://www.ohchr.org/en/special-procedures/sr-indigenous-peoples",
    "https://www.regjeringen.no/en/topics/indigenous-peoples-and-minorities/urfolk/the-ilo-convention-on-the-rights-of-indi/id487963/",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 4: CLIMATE & ENVIRONMENT
    # ═══════════════════════════════════════════════════════════════════════════

    # AMAP
    "https://www.amap.no/",
    "https://www.amap.no/publications",
    "https://climate.amap.no/",

    # CAFF
    "https://www.caff.is/",
    "https://www.caff.is/publications",
    "https://www.caff.is/work/projects/arctic-biodiversity-assessment/",
    "https://arcticbiodiversity.is/",

    # PAME
    "https://pame.is/",
    "https://pame.is/ourwork/arctic-shipping/previous-shipping-projects/arctic-marine-shipping-assessment/",

    # SDWG
    "https://sdwg.org/",
    "https://oaarchive.arctic-council.org/handle/11374/4",

    # Permafrost monitoring
    "https://gtnp.arcticportal.org/",

    # National Arctic strategies
    "https://www.regjeringen.no/en/documents/arctic_policy/id2830120/",
    "https://www.international.gc.ca/gac-amc/publications/transparency-transparence/arctic-arctique/arctic-policy-politique-arctique.aspx?lang=eng",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 5: DISPUTE RESOLUTION & LEGAL
    # ═══════════════════════════════════════════════════════════════════════════

    # CLCS
    "https://www.un.org/depts/los/clcs_new/commission_submissions.htm",
    "https://www.un.org/depts/los/clcs_new/clcs_home.htm",
    "https://www.un.org/Depts/los/clcs_new/submissions_files/submission_can_70_2013.htm",

    # ITLOS
    "https://www.itlos.org/en/main/cases/list-of-cases/request-for-an-advisory-opinion-submitted-by-the-commission-of-small-island-states-on-climate-change-and-international-law-request-for-advisory-opinion-submitted-to-the-tribunal/",

    # Bilateral maritime agreements
    "https://www.un.org/depts/los/LEGISLATIONANDTREATIES/PDFFILES/TREATIES/NOR-RUS2010.PDF",
    "https://www.asil.org/insights/volume/14/issue/34/norway-and-russia-agree-maritime-boundary-barents-sea-and-arctic-ocean",
    "https://www.state.gov/wp-content/uploads/2020/02/US_Russia_1990.pdf",

    # Svalbard Treaty disputes
    "https://www.thearcticinstitute.org/norwegian-svalbard-policy-respected-contested/",

    # Arctic Council Ministerial Declarations archive
    "https://oaarchive.arctic-council.org/handle/11374/83",
    "https://2009-2017.state.gov/r/pa/prs/ps/2013/05/209405.htm",

    # Ilulissat Declaration
    "https://arcticportal.org/images/stories/pdf/Ilulissat-declaration.pdf",
    "https://www.swp-berlin.org/en/publication/the-ilulissat-declaration-of-the-arctic-coastal-states",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 6: CHINA'S ARCTIC STRATEGY
    # ═══════════════════════════════════════════════════════════════════════════

    # China's Arctic White Paper
    "https://www.fmprc.gov.cn/eng/zy/wjzc/202405/t20240531_11367520.html",

    # Polar Silk Road
    "https://www.thearcticinstitute.org/china-polar-silk-road-long-game-failed-strategy/",
    "https://www.thearcticinstitute.org/chinas-adaptive-diplomacy-economic-statecraft-fragmented-arctic-order/",

    # Chinese Arctic research
    "https://english.www.gov.cn/news/202404/30/content_WS6630f4dcc6d0868f4e8e69af.html",

    # Think tank analysis on China
    "https://features.csis.org/hiddenreach/china-polar-research-facility/",
    "https://www.csis.org/analysis/chinas-arctic-dream",
    "https://thediplomat.com/2024/08/us-department-of-defense-arctic-strategy-and-china/",
    "https://jamestown.org/program/the-role-of-the-arctic-in-chinese-naval-strategy/",
    "https://www.nbr.org/publication/chinas-new-arctic-policy-legal-questions-and-practical-challenges/",
    "https://www.stimson.org/2018/intricacy-chinas-arctic-policy/",

    # CAOFA – China's role
    "https://thediplomat.com/2021/06/china-and-the-agreement-to-prevent-unregulated-high-seas-fisheries-in-the-central-arctic-ocean/",
    "https://www.thearcticinstitute.org/charting-new-waters-chinas-role-arctic-fisheries-agreement-arctic-research/",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 7: GREENLAND AUTONOMY
    # ═══════════════════════════════════════════════════════════════════════════

    # Self-Government Act
    "https://english.stm.dk/media/4vgewyoh/gl-selvstyrelov-uk.pdf",

    # Greenland's Arctic strategy
    "https://arcticyearbook.com/arctic-yearbook/2024/2024-briefing-notes/538-nothing-about-us-without-us-what-can-we-learn-from-greenland-s-new-arctic-strategy-2024-2033",
    "https://www.highnorthnews.com/en/greenland-new-arctic-strategy-defense-diplomacy-and-peace",

    # Greenland resources & mining
    "https://www.atlanticcouncil.org/dispatches/greenlands-critical-minerals-require-patient-statecraft/",

    # Greenland-Denmark defense
    "https://www.diis.dk/en/research/dont-get-greenlands-role-in-arctic-security-wrong",
    "https://www.diis.dk/en/research/american-ambitions-in-greenland-pose-key-dilemmas-the-kingdom-of-denmark-in-nato",
    "https://www.diis.dk/en/research/greenland-obviously-has-its-own-defense-policy",

    # Greenland-US relations
    "https://www.belfercenter.org/research-analysis/explainer-geopolitical-significance-greenland",
    "https://www.diis.dk/en/research/why-would-greenlanders-take-a-deal-from-trump-that-gives-them-less-than-they-already",

    # Greenland foreign policy
    "https://www.thearcticinstitute.org/greenland-stakes-course-defense-diplomacy/",

    # ═══════════════════════════════════════════════════════════════════════════
    # CATEGORY 8: TECHNOLOGY, CYBER & INFRASTRUCTURE
    # ═══════════════════════════════════════════════════════════════════════════

    # Arctic submarine cables
    "https://www.farnorthfiber.com/news",

    # GNSS jamming
    "https://aerospace.csis.org/data/gps-jamming-in-the-arctic-circle/",

    # Satellite communications
    "https://polarconnection.org/oneweb-satellites-arctic/",

    # Cyber defence
    "https://ccdcoe.org/",

    # Icebreaker modernization
    "https://www.dhs.gov/news/2025/11/19/dhs-hosts-icebreaker-collaboration-effort-pact-ministerial-meeting-advance-arctic",

    # Arctic telecommunications
    "https://www.wilsoncenter.org/event/arctic-telecommunications-and-data-infrastructure-quintillions-solution-north-america",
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

        additions = "\n# ── New domains (gap-fill batch) ──\n"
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
    categories = {
        "Russian Primary": (0, 35),
        "Economic & Trade": (35, 60),
        "Indigenous Rights": (60, 76),
        "Climate & Environment": (76, 92),
        "Dispute Resolution": (92, 105),
        "China Arctic": (105, 118),
        "Greenland Autonomy": (118, 128),
        "Tech & Infrastructure": (128, 135),
    }

    print(f"\nTotal new URLs by category:")
    for cat, (start, end) in categories.items():
        cat_urls = [u for u in NEW_URLS[start:end] if u.strip().rstrip("/") in seen]
        print(f"  {cat}: {len(cat_urls)}")


if __name__ == "__main__":
    main()
