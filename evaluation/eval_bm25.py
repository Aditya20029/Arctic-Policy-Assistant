"""
Retrieval Evaluation -- Arctic Policy Intelligence Engine

Rigorous evaluation with:
  - 120 policy statements (8 nations) including hard negatives
  - 25 queries: keyword, paraphrase, semantic, cross-domain
  - Graded relevance (0-3) with strict judgments
  - Bootstrap 95% confidence intervals
  - 6 strategies: BM25, SBERT, Hybrid, each +/- cross-encoder reranker

Usage:
  python evaluation/eval_bm25.py                # Run full evaluation
  python evaluation/eval_bm25.py --report       # Save report files
  python evaluation/eval_bm25.py --verbose      # Per-query details
"""

import json
import math
import os
import random
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from models.schemas import PolicyStatement
from pipeline.retrieval.bm25_retriever import BM25Retriever, tokenize


# =====================================================================
# Corpus: 120 statements — 15 per country, with hard negatives
# =====================================================================
# Hard negatives: docs that share topic/country but are NOT relevant
# to specific queries (e.g., Norway fisheries doc for a Norway military
# query). This forces retrieval to distinguish within-country docs.

def build_corpus():
    stmts = []
    def _ps(**kw):
        stmts.append(PolicyStatement(**kw))

    # ── United States (15) ────────────────────────────────────────
    _ps(statement_id="US-001", country="United States", department="Department of Defense",
        subject="US Navy", modality="shall",
        action="maintain freedom of navigation in Arctic waters",
        conditions="consistent with international law", jurisdiction_scope="international_waters",
        evidence_quote="The United States shall maintain freedom of navigation and overflight in the Arctic region.")
    _ps(statement_id="US-002", country="United States", department="Department of State",
        subject="United States", modality="shall",
        action="assert sovereign rights over the US EEZ off Alaska",
        conditions="in accordance with UNCLOS", jurisdiction_scope="EEZ",
        evidence_quote="The US asserts sovereign rights over its exclusive economic zone extending 200 nautical miles from Alaska.")
    _ps(statement_id="US-003", country="United States", department="Coast Guard",
        subject="US Coast Guard", modality="shall",
        action="patrol Arctic shipping lanes and enforce maritime safety",
        conditions="during ice-free navigation season", jurisdiction_scope="territorial_sea",
        evidence_quote="The Coast Guard shall patrol Arctic shipping lanes to enforce maritime safety standards.")
    _ps(statement_id="US-004", country="United States", department="NOAA",
        subject="NOAA", modality="shall",
        action="conduct environmental monitoring of Arctic ecosystems",
        conditions="as part of the Arctic Research Program", jurisdiction_scope="EEZ",
        evidence_quote="NOAA shall conduct ongoing environmental monitoring and research in Arctic waters.")
    _ps(statement_id="US-005", country="United States", department="Department of Interior",
        subject="Department of Interior", modality="may",
        action="authorize oil and gas exploration on the outer continental shelf",
        conditions="subject to environmental review", jurisdiction_scope="continental_shelf",
        evidence_quote="The Secretary may authorize exploration activities on the Arctic outer continental shelf.")
    _ps(statement_id="US-006", country="United States", department="Department of Defense",
        subject="US Air Force", modality="shall",
        action="maintain radar stations and early warning systems across Arctic Alaska",
        conditions="as part of NORAD agreement", jurisdiction_scope="airspace",
        evidence_quote="The US Air Force shall maintain Arctic radar installations for continental defense.")
    _ps(statement_id="US-007", country="United States", department="Department of State",
        subject="United States", modality="shall",
        action="participate in Arctic Council working groups on sustainable development",
        conditions="as a founding member", jurisdiction_scope="unspecified",
        evidence_quote="The US shall actively participate in Arctic Council sustainable development initiatives.")
    _ps(statement_id="US-008", country="United States", department="EPA",
        subject="EPA", modality="shall",
        action="regulate emissions from Arctic industrial facilities under the Clean Air Act",
        conditions="including offshore platforms", jurisdiction_scope="EEZ",
        evidence_quote="EPA shall enforce Clean Air Act standards for all Arctic industrial operations.")
    _ps(statement_id="US-009", country="United States", department="Department of Commerce",
        subject="United States", modality="shall",
        action="promote commercial shipping through Arctic routes as ice diminishes",
        conditions="subject to safety regulations", jurisdiction_scope="international_waters",
        evidence_quote="The US shall facilitate commercial Arctic shipping while maintaining safety standards.")
    _ps(statement_id="US-010", country="United States", department="Fish and Wildlife Service",
        subject="US Fish and Wildlife Service", modality="shall",
        action="protect polar bear habitat in the Arctic National Wildlife Refuge",
        conditions="under the Endangered Species Act", jurisdiction_scope="territorial_sea",
        evidence_quote="The Service shall protect critical polar bear habitat in Arctic Alaska.")
    _ps(statement_id="US-011", country="United States", department="Department of Defense",
        subject="US Army Corps of Engineers", modality="shall",
        action="construct deep-water port facilities in northern Alaska",
        conditions="to support Arctic operations", jurisdiction_scope="territorial_sea",
        evidence_quote="The Army Corps shall develop port infrastructure to support increased Arctic activity.")
    _ps(statement_id="US-012", country="United States", department="NOAA",
        subject="NOAA", modality="shall",
        action="map the US extended continental shelf beyond 200 nautical miles",
        conditions="using multibeam sonar surveys", jurisdiction_scope="continental_shelf",
        evidence_quote="NOAA shall complete bathymetric mapping of the US Arctic extended continental shelf.")
    _ps(statement_id="US-013", country="United States", department="Department of Homeland Security",
        subject="DHS", modality="shall",
        action="screen all vessels entering US Arctic waters for security threats",
        conditions="under maritime domain awareness programs", jurisdiction_scope="territorial_sea",
        evidence_quote="DHS shall maintain maritime domain awareness in Arctic approaches to US territory.")
    _ps(statement_id="US-014", country="United States", department="Department of Energy",
        subject="DOE", modality="shall",
        action="fund research into Arctic renewable energy including tidal and wind power",
        conditions="through the Arctic Energy Office", jurisdiction_scope="EEZ",
        evidence_quote="DOE shall invest in renewable energy research for Arctic communities.")
    _ps(statement_id="US-015", country="United States", department="Bureau of Ocean Energy Management",
        subject="BOEM", modality="shall",
        action="conduct lease sales for offshore wind energy development in Arctic waters",
        conditions="following environmental impact statements", jurisdiction_scope="EEZ",
        evidence_quote="BOEM shall manage offshore renewable energy leasing in Arctic federal waters.")

    # ── Russia (15) ───────────────────────────────────────────────
    _ps(statement_id="RU-001", country="Russia", department="Ministry of Transport",
        subject="Russian Federation", modality="shall",
        action="regulate transit through the Northern Sea Route requiring permits for foreign vessels",
        conditions="under Russian federal law", jurisdiction_scope="territorial_sea",
        evidence_quote="All foreign vessels transiting the Northern Sea Route shall obtain a permit from the Russian authorities.")
    _ps(statement_id="RU-002", country="Russia", department="Ministry of Defense",
        subject="Russian Navy", modality="shall",
        action="maintain military presence and patrol Arctic waters along the Northern Sea Route",
        conditions="to protect sovereignty", jurisdiction_scope="EEZ",
        evidence_quote="The Russian Navy shall maintain continuous patrol and military presence in Arctic waters.")
    _ps(statement_id="RU-003", country="Russia", department="Ministry of Natural Resources",
        subject="Russia", modality="shall",
        action="pursue continental shelf claims including the Lomonosov Ridge before the UN CLCS",
        conditions="based on geological surveys", jurisdiction_scope="continental_shelf",
        evidence_quote="Russia shall submit evidence to the CLCS supporting its extended continental shelf claim over the Lomonosov Ridge.")
    _ps(statement_id="RU-004", country="Russia", department="Ministry of Energy",
        subject="Russian state companies", modality="shall",
        action="develop oil and gas resources in the Arctic continental shelf",
        conditions="as a strategic national priority", jurisdiction_scope="continental_shelf",
        evidence_quote="Development of Arctic hydrocarbon resources shall be a strategic priority for the Russian Federation.")
    _ps(statement_id="RU-005", country="Russia", department="Ministry of Defense",
        subject="Russian military", modality="shall",
        action="deploy icebreaker fleet to enforce Northern Sea Route regulations",
        conditions="including escort requirements", jurisdiction_scope="territorial_sea",
        evidence_quote="Military icebreakers shall enforce transit regulations and provide escort services on the Northern Sea Route.")
    _ps(statement_id="RU-006", country="Russia", department="Ministry of Education",
        subject="Russian Academy of Sciences", modality="shall",
        action="conduct polar research expeditions to study Arctic climate change",
        conditions="through annual research programs", jurisdiction_scope="unspecified",
        evidence_quote="The Academy shall organize annual Arctic research expeditions to monitor environmental changes.")
    _ps(statement_id="RU-007", country="Russia", department="Ministry of Transport",
        subject="Rosatom", modality="shall",
        action="operate nuclear-powered icebreaker fleet for commercial Arctic shipping",
        conditions="as the designated NSR operator", jurisdiction_scope="territorial_sea",
        evidence_quote="Rosatom shall operate nuclear icebreakers to facilitate year-round Northern Sea Route navigation.")
    _ps(statement_id="RU-008", country="Russia", department="Ministry of Defense",
        subject="Russian Northern Fleet", modality="shall",
        action="establish new military bases on Arctic islands including Franz Josef Land",
        conditions="to strengthen northern defense perimeter", jurisdiction_scope="territorial_sea",
        evidence_quote="The Northern Fleet shall establish permanent military installations on Arctic archipelagos.")
    _ps(statement_id="RU-009", country="Russia", department="Ministry of Natural Resources",
        subject="Russia", modality="shall",
        action="establish protected nature reserves in Arctic territories",
        conditions="to preserve biodiversity", jurisdiction_scope="territorial_sea",
        evidence_quote="Russia shall designate new Arctic nature reserves to protect vulnerable ecosystems.")
    _ps(statement_id="RU-010", country="Russia", department="Ministry of Economic Development",
        subject="Russia", modality="shall",
        action="develop Arctic cities and infrastructure for permanent settlement",
        conditions="through the Arctic Development Strategy 2035", jurisdiction_scope="unspecified",
        evidence_quote="Russia shall invest in Arctic urban development and transportation infrastructure.")
    _ps(statement_id="RU-011", country="Russia", department="Ministry of Foreign Affairs",
        subject="Russia", modality="shall",
        action="negotiate bilateral fisheries agreements with Norway in the Barents Sea",
        conditions="based on joint stock assessments", jurisdiction_scope="EEZ",
        evidence_quote="Russia shall cooperate with Norway on sustainable fisheries management in shared Barents Sea stocks.")
    _ps(statement_id="RU-012", country="Russia", department="Ministry of Communications",
        subject="Russia", modality="shall",
        action="deploy undersea fiber optic cables along the Northern Sea Route",
        conditions="to improve Arctic telecommunications", jurisdiction_scope="territorial_sea",
        evidence_quote="Russia shall develop Arctic telecommunications infrastructure including submarine cables.")
    _ps(statement_id="RU-013", country="Russia", department="Ministry of Transport",
        subject="Russia", modality="shall",
        action="impose mandatory ice-class hull requirements for all NSR vessels",
        conditions="based on ice conditions classification", jurisdiction_scope="territorial_sea",
        evidence_quote="All vessels transiting the NSR shall meet minimum ice-class hull standards.")
    _ps(statement_id="RU-014", country="Russia", department="Ministry of Defense",
        subject="Russian Air Force", modality="shall",
        action="conduct long-range bomber patrols over the Arctic Ocean",
        conditions="as part of strategic deterrence", jurisdiction_scope="airspace",
        evidence_quote="Strategic aviation shall conduct regular Arctic patrol flights.")
    _ps(statement_id="RU-015", country="Russia", department="Ministry of Energy",
        subject="Gazprom", modality="shall",
        action="develop the Shtokman gas field in the Barents Sea",
        conditions="using subsea production technology", jurisdiction_scope="continental_shelf",
        evidence_quote="Gazprom shall proceed with development of the Shtokman condensate field.")

    # ── Canada (15) ───────────────────────────────────────────────
    _ps(statement_id="CA-001", country="Canada", department="Department of National Defence",
        subject="Canada", modality="shall",
        action="assert sovereignty over the Northwest Passage as internal waters",
        conditions="under Canadian law", jurisdiction_scope="territorial_sea",
        evidence_quote="Canada considers the Northwest Passage to be internal waters subject to full Canadian sovereignty.")
    _ps(statement_id="CA-002", country="Canada", department="Transport Canada",
        subject="Transport Canada", modality="shall",
        action="enforce the Arctic Waters Pollution Prevention Act for all vessels in Canadian Arctic waters",
        conditions="within 200 nautical miles", jurisdiction_scope="EEZ",
        evidence_quote="The Arctic Waters Pollution Prevention Act shall apply to all vessels navigating within 200 nm of Canadian Arctic coastline.")
    _ps(statement_id="CA-003", country="Canada", department="Indigenous Affairs",
        subject="Canada", modality="shall",
        action="protect Indigenous rights and traditional land use in Arctic territories",
        conditions="in consultation with Inuit communities", jurisdiction_scope="territorial_sea",
        evidence_quote="Arctic policy decisions shall be made in consultation with Indigenous peoples and respect their traditional rights.")
    _ps(statement_id="CA-004", country="Canada", department="Canadian Rangers",
        subject="Canadian Rangers", modality="shall",
        action="conduct sovereignty patrols in remote Arctic regions",
        conditions="year-round", jurisdiction_scope="territorial_sea",
        evidence_quote="The Canadian Rangers shall conduct regular sovereignty patrols across the Canadian Arctic Archipelago.")
    _ps(statement_id="CA-005", country="Canada", department="Environment Canada",
        subject="Environment Canada", modality="shall",
        action="monitor and protect Arctic marine ecosystems and wildlife",
        conditions="under the Species at Risk Act", jurisdiction_scope="EEZ",
        evidence_quote="Environment Canada shall monitor Arctic marine ecosystems and enforce species protection regulations.")
    _ps(statement_id="CA-006", country="Canada", department="Natural Resources Canada",
        subject="Canada", modality="may",
        action="issue permits for mineral exploration in Nunavut and Northwest Territories",
        conditions="subject to Indigenous consultation and environmental assessment", jurisdiction_scope="territorial_sea",
        evidence_quote="Mineral exploration permits in Arctic territories require Indigenous consultation.")
    _ps(statement_id="CA-007", country="Canada", department="Department of National Defence",
        subject="Royal Canadian Navy", modality="shall",
        action="operate Arctic offshore patrol ships in northern waters",
        conditions="as part of the National Shipbuilding Strategy", jurisdiction_scope="territorial_sea",
        evidence_quote="The Navy shall deploy Harry DeWolf-class patrol vessels for Arctic operations.")
    _ps(statement_id="CA-008", country="Canada", department="Fisheries and Oceans Canada",
        subject="DFO", modality="shall",
        action="manage Arctic char and turbot fisheries in northern waters",
        conditions="based on scientific stock assessments", jurisdiction_scope="EEZ",
        evidence_quote="DFO shall set sustainable harvest levels for Arctic fisheries.")
    _ps(statement_id="CA-009", country="Canada", department="Transport Canada",
        subject="Canada", modality="shall",
        action="require all vessels in Arctic waters to carry ice navigators",
        conditions="during winter navigation season", jurisdiction_scope="territorial_sea",
        evidence_quote="Vessels operating in Canadian Arctic ice zones shall carry qualified ice navigators.")
    _ps(statement_id="CA-010", country="Canada", department="Canadian Space Agency",
        subject="CSA", modality="shall",
        action="operate RADARSAT satellites for Arctic ice monitoring and surveillance",
        conditions="providing data to government agencies", jurisdiction_scope="unspecified",
        evidence_quote="CSA shall maintain satellite surveillance capability for Arctic maritime domain awareness.")
    _ps(statement_id="CA-011", country="Canada", department="Parks Canada",
        subject="Parks Canada", modality="shall",
        action="establish marine protected areas in the Arctic Archipelago",
        conditions="under the Canada National Marine Conservation Areas Act", jurisdiction_scope="territorial_sea",
        evidence_quote="Parks Canada shall designate new marine conservation areas in Arctic waters.")
    _ps(statement_id="CA-012", country="Canada", department="Global Affairs Canada",
        subject="Canada", modality="shall",
        action="negotiate Arctic boundary delimitation with Denmark in the Lincoln Sea",
        conditions="through bilateral diplomacy", jurisdiction_scope="continental_shelf",
        evidence_quote="Canada shall pursue boundary delimitation in the Lincoln Sea with the Kingdom of Denmark.")
    _ps(statement_id="CA-013", country="Canada", department="Infrastructure Canada",
        subject="Canada", modality="shall",
        action="invest in northern transportation infrastructure including all-weather roads",
        conditions="under the Arctic and Northern Policy Framework", jurisdiction_scope="unspecified",
        evidence_quote="Canada shall improve transportation links to Arctic communities.")
    _ps(statement_id="CA-014", country="Canada", department="Health Canada",
        subject="Health Canada", modality="shall",
        action="address health disparities in Inuit and northern communities",
        conditions="through dedicated Arctic health programs", jurisdiction_scope="unspecified",
        evidence_quote="Health Canada shall improve healthcare delivery in remote Arctic communities.")
    _ps(statement_id="CA-015", country="Canada", department="RCMP",
        subject="RCMP", modality="shall",
        action="maintain law enforcement presence in Arctic communities",
        conditions="including marine enforcement patrols", jurisdiction_scope="territorial_sea",
        evidence_quote="The RCMP shall provide policing services to all Arctic communities.")

    # ── Norway (15) ───────────────────────────────────────────────
    _ps(statement_id="NO-001", country="Norway", department="Ministry of Foreign Affairs",
        subject="Norway", modality="shall",
        action="maintain sovereignty over Svalbard while respecting treaty obligations",
        conditions="under the Svalbard Treaty of 1920", jurisdiction_scope="territorial_sea",
        evidence_quote="Norway exercises sovereignty over Svalbard in accordance with the 1920 Svalbard Treaty.")
    _ps(statement_id="NO-002", country="Norway", department="Ministry of Petroleum",
        subject="Norway", modality="shall",
        action="regulate oil and gas exploration in the Barents Sea with strict environmental standards",
        conditions="subject to environmental impact assessment", jurisdiction_scope="EEZ",
        evidence_quote="Oil and gas exploration in the Barents Sea shall comply with strict Norwegian environmental standards.")
    _ps(statement_id="NO-003", country="Norway", department="Fisheries Directorate",
        subject="Norwegian Fisheries Directorate", modality="shall",
        action="manage fisheries in the Norwegian EEZ and Svalbard fisheries protection zone",
        conditions="based on scientific quotas", jurisdiction_scope="EEZ",
        evidence_quote="Fisheries management in Norwegian Arctic waters shall be based on scientific stock assessments and sustainable quotas.")
    _ps(statement_id="NO-004", country="Norway", department="Ministry of Defense",
        subject="Norwegian Armed Forces", modality="shall",
        action="participate in NATO Arctic defense exercises and maintain northern border security",
        conditions="as a NATO ally", jurisdiction_scope="territorial_sea",
        evidence_quote="Norway shall participate in NATO Arctic exercises and maintain defense readiness in northern regions.")
    _ps(statement_id="NO-005", country="Norway", department="Ministry of Foreign Affairs",
        subject="Norway", modality="shall",
        action="enforce the Barents Sea boundary agreement with Russia",
        conditions="following the 2010 bilateral treaty", jurisdiction_scope="EEZ",
        evidence_quote="The 2010 Norway-Russia Barents Sea boundary agreement shall be fully implemented and enforced.")
    _ps(statement_id="NO-006", country="Norway", department="Norwegian Polar Institute",
        subject="Norwegian Polar Institute", modality="shall",
        action="conduct long-term climate monitoring at research stations in Svalbard",
        conditions="as part of international research programs", jurisdiction_scope="territorial_sea",
        evidence_quote="The Polar Institute shall maintain climate observation stations in Ny-Alesund.")
    _ps(statement_id="NO-007", country="Norway", department="Ministry of Trade",
        subject="Norway", modality="shall",
        action="promote sustainable tourism in Svalbard with strict environmental regulations",
        conditions="limiting visitor numbers and activities", jurisdiction_scope="territorial_sea",
        evidence_quote="Tourism in Svalbard shall be managed to minimize environmental impact.")
    _ps(statement_id="NO-008", country="Norway", department="Coast Guard",
        subject="Norwegian Coast Guard", modality="shall",
        action="conduct fisheries inspections and search-and-rescue operations in Arctic waters",
        conditions="year-round in the Barents Sea and Svalbard zone", jurisdiction_scope="EEZ",
        evidence_quote="The Coast Guard shall maintain continuous presence for fisheries enforcement and SAR in northern waters.")
    _ps(statement_id="NO-009", country="Norway", department="Ministry of Petroleum",
        subject="Equinor", modality="shall",
        action="operate the Snohvit LNG facility and Johan Castberg oil field in the Barents Sea",
        conditions="under Norwegian petroleum regulations", jurisdiction_scope="continental_shelf",
        evidence_quote="Equinor shall develop and operate petroleum installations in the Norwegian Barents Sea.")
    _ps(statement_id="NO-010", country="Norway", department="Ministry of Environment",
        subject="Norway", modality="shall",
        action="ban heavy fuel oil use in waters around Svalbard",
        conditions="to protect the marine environment", jurisdiction_scope="territorial_sea",
        evidence_quote="Norway shall prohibit the use of heavy fuel oil in Svalbard waters.")
    _ps(statement_id="NO-011", country="Norway", department="Ministry of Defense",
        subject="Norwegian Intelligence Service", modality="shall",
        action="monitor Russian military activity near Norwegian Arctic borders",
        conditions="as part of national security", jurisdiction_scope="airspace",
        evidence_quote="The Intelligence Service shall maintain surveillance of military activities near northern borders.")
    _ps(statement_id="NO-012", country="Norway", department="Ministry of Local Government",
        subject="Norway", modality="shall",
        action="support Sami reindeer herding rights in northern Norway",
        conditions="under the Finnmark Act", jurisdiction_scope="unspecified",
        evidence_quote="Sami traditional reindeer herding rights shall be protected in northern Norway.")
    _ps(statement_id="NO-013", country="Norway", department="Ministry of Education",
        subject="University of Tromso", modality="shall",
        action="serve as the leading institution for Arctic research and education",
        conditions="as the Arctic University of Norway", jurisdiction_scope="unspecified",
        evidence_quote="UiT shall be the primary Norwegian institution for Arctic academic research.")
    _ps(statement_id="NO-014", country="Norway", department="Ministry of Transport",
        subject="Norway", modality="shall",
        action="maintain shipping lanes and navigational aids in northern Norwegian waters",
        conditions="including the Barents Sea corridor", jurisdiction_scope="EEZ",
        evidence_quote="Norway shall ensure safe navigation in Arctic shipping corridors.")
    _ps(statement_id="NO-015", country="Norway", department="Ministry of Foreign Affairs",
        subject="Norway", modality="shall",
        action="chair the Arctic Council working group on Arctic marine environment protection",
        conditions="during its council chairmanship", jurisdiction_scope="unspecified",
        evidence_quote="Norway shall lead PAME working group efforts during its Arctic Council chairmanship.")

    # ── Denmark/Greenland (15) ────────────────────────────────────
    _ps(statement_id="DK-001", country="Denmark", department="Ministry of Foreign Affairs",
        subject="Kingdom of Denmark", modality="shall",
        action="support Greenland self-governance while maintaining defense and foreign policy authority",
        conditions="under the Self-Governance Act", jurisdiction_scope="territorial_sea",
        evidence_quote="The Kingdom of Denmark shall support Greenland self-governance while retaining authority over defense and foreign affairs.")
    _ps(statement_id="DK-002", country="Denmark", department="Geological Survey",
        subject="Denmark", modality="shall",
        action="pursue continental shelf claims over the Lomonosov Ridge through the UN CLCS",
        conditions="based on scientific evidence", jurisdiction_scope="continental_shelf",
        evidence_quote="Denmark shall submit its extended continental shelf claim over the Lomonosov Ridge to the CLCS.")
    _ps(statement_id="DK-003", country="Denmark", department="Joint Arctic Command",
        subject="Joint Arctic Command", modality="shall",
        action="maintain military surveillance and search-and-rescue capability around Greenland",
        conditions="year-round", jurisdiction_scope="territorial_sea",
        evidence_quote="The Joint Arctic Command shall maintain continuous surveillance and SAR capability in Greenland waters.")
    _ps(statement_id="DK-004", country="Denmark", department="Ministry of Foreign Affairs",
        subject="Denmark and Canada", modality="shall",
        action="implement the 2022 Hans Island agreement dividing sovereignty of the island",
        conditions="as agreed bilaterally", jurisdiction_scope="territorial_sea",
        evidence_quote="Denmark and Canada shall implement the 2022 agreement dividing Hans Island along a mutually agreed boundary.")
    _ps(statement_id="DK-005", country="Denmark", department="Ministry of Environment",
        subject="Denmark", modality="shall",
        action="protect the Arctic environment around Greenland from pollution and climate impacts",
        conditions="under international environmental agreements", jurisdiction_scope="EEZ",
        evidence_quote="Denmark shall protect the marine environment around Greenland in accordance with international environmental treaties.")
    _ps(statement_id="DK-006", country="Denmark", department="Greenland Government",
        subject="Greenland", modality="shall",
        action="manage mineral and rare earth mining licenses in Greenland",
        conditions="under Greenland self-governance mineral rights", jurisdiction_scope="territorial_sea",
        evidence_quote="Greenland shall exercise authority over mineral resource extraction within its territory.")
    _ps(statement_id="DK-007", country="Denmark", department="Ministry of Foreign Affairs",
        subject="Denmark", modality="shall not",
        action="allow foreign military bases on Greenland without Danish government consent",
        conditions="under the Danish constitution", jurisdiction_scope="territorial_sea",
        evidence_quote="Foreign military installations on Greenland require explicit Danish government authorization.")
    _ps(statement_id="DK-008", country="Denmark", department="Greenland Government",
        subject="Greenland", modality="shall",
        action="develop sustainable fisheries as the primary economic sector",
        conditions="with quotas set by Greenland Fisheries License Control", jurisdiction_scope="EEZ",
        evidence_quote="Greenland fisheries shall be managed sustainably as the foundation of the economy.")
    _ps(statement_id="DK-009", country="Denmark", department="Danish Meteorological Institute",
        subject="DMI", modality="shall",
        action="monitor Greenland ice sheet mass balance and sea level contribution",
        conditions="through the PROMICE network", jurisdiction_scope="unspecified",
        evidence_quote="DMI shall maintain continuous monitoring of Greenland ice sheet changes.")
    _ps(statement_id="DK-010", country="Denmark", department="Joint Arctic Command",
        subject="Danish Navy", modality="shall",
        action="operate inspection vessels and Knud Rasmussen-class patrol ships around Greenland",
        conditions="for sovereignty assertion and fisheries enforcement", jurisdiction_scope="EEZ",
        evidence_quote="The Danish Navy shall patrol Greenland waters with dedicated Arctic patrol vessels.")
    _ps(statement_id="DK-011", country="Denmark", department="Ministry of Foreign Affairs",
        subject="Denmark", modality="shall",
        action="oppose Chinese infrastructure investment in Greenland that poses security risks",
        conditions="in coordination with NATO allies", jurisdiction_scope="unspecified",
        evidence_quote="Denmark shall assess foreign investment in Greenland for national security implications.")
    _ps(statement_id="DK-012", country="Denmark", department="Greenland Government",
        subject="Greenland", modality="shall",
        action="ban uranium mining in Greenland",
        conditions="following the 2021 parliamentary decision", jurisdiction_scope="territorial_sea",
        evidence_quote="Greenland has banned uranium mining and associated radioactive mineral extraction.")
    _ps(statement_id="DK-013", country="Denmark", department="Ministry of Transport",
        subject="Denmark", modality="shall",
        action="maintain air transport links to remote Greenland communities",
        conditions="as essential public service", jurisdiction_scope="unspecified",
        evidence_quote="Air Greenland shall maintain scheduled service to all inhabited settlements.")
    _ps(statement_id="DK-014", country="Denmark", department="Greenland Government",
        subject="Greenland", modality="shall",
        action="promote Inuit cultural heritage and language preservation",
        conditions="through education and cultural programs", jurisdiction_scope="unspecified",
        evidence_quote="Greenland shall protect and promote Kalaallisut language and Inuit cultural traditions.")
    _ps(statement_id="DK-015", country="Denmark", department="Ministry of Foreign Affairs",
        subject="Denmark", modality="shall",
        action="coordinate Arctic search-and-rescue with Iceland and Canada under ICAO agreements",
        conditions="for the Greenland flight information region", jurisdiction_scope="airspace",
        evidence_quote="Denmark shall maintain SAR coordination for the Greenland FIR.")

    # ── Finland (15) ──────────────────────────────────────────────
    _ps(statement_id="FI-001", country="Finland", department="Ministry of Foreign Affairs",
        subject="Finland", modality="shall",
        action="promote Arctic cooperation through the Arctic Council and EU Arctic policy",
        conditions="as an Arctic Council member", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall actively promote multilateral Arctic cooperation through the Arctic Council.")
    _ps(statement_id="FI-002", country="Finland", department="Ministry of Defense",
        subject="Finnish Defence Forces", modality="shall",
        action="participate in NATO Arctic defense cooperation following NATO accession",
        conditions="as a NATO member since 2023", jurisdiction_scope="airspace",
        evidence_quote="Finland shall participate in NATO Arctic defense exercises and cooperation as a new member.")
    _ps(statement_id="FI-003", country="Finland", department="Ministry of Transport",
        subject="Finland", modality="shall",
        action="develop Arctic shipping and icebreaker capabilities",
        conditions="to support Northern Sea Route commerce", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall develop its icebreaker fleet and Arctic shipping expertise.")
    _ps(statement_id="FI-004", country="Finland", department="Ministry of Environment",
        subject="Finland", modality="shall",
        action="support Arctic environmental research and climate change adaptation",
        conditions="through the Finnish Meteorological Institute", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall support Arctic climate research and environmental monitoring programs.")
    _ps(statement_id="FI-005", country="Finland", department="Ministry of Economic Affairs",
        subject="Finland", modality="shall",
        action="promote sustainable economic development in the Barents region",
        conditions="in cooperation with neighboring Arctic states", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall promote sustainable economic activities in the Barents Euro-Arctic region.")
    _ps(statement_id="FI-006", country="Finland", department="Ministry of Defense",
        subject="Finnish Border Guard", modality="shall",
        action="secure the 1,340 km border with Russia in Arctic Lapland",
        conditions="with enhanced surveillance technology", jurisdiction_scope="territorial_sea",
        evidence_quote="The Border Guard shall maintain security along the Finnish-Russian Arctic border.")
    _ps(statement_id="FI-007", country="Finland", department="Ministry of Education",
        subject="University of Lapland", modality="shall",
        action="conduct research on Arctic indigenous governance and Sami rights",
        conditions="as a leading Arctic social science institution", jurisdiction_scope="unspecified",
        evidence_quote="The University of Lapland shall advance research on Arctic indigenous governance.")
    _ps(statement_id="FI-008", country="Finland", department="Ministry of Transport",
        subject="Finland", modality="shall",
        action="develop the Arctic railway corridor connecting Rovaniemi to the Norwegian coast",
        conditions="subject to environmental and Sami rights assessment", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall assess the feasibility of an Arctic Ocean railway connection.")
    _ps(statement_id="FI-009", country="Finland", department="Ministry of Economic Affairs",
        subject="Finland", modality="shall",
        action="export icebreaker technology and Arctic maritime expertise globally",
        conditions="as a key national industry", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall promote its world-leading icebreaker and Arctic technology industry.")
    _ps(statement_id="FI-010", country="Finland", department="Sami Parliament",
        subject="Finland", modality="shall",
        action="consult the Sami Parliament on all legislation affecting Sami homeland areas",
        conditions="under the Act on the Sami Parliament", jurisdiction_scope="unspecified",
        evidence_quote="The Sami Parliament shall be consulted on matters affecting Sami culture and livelihoods.")
    _ps(statement_id="FI-011", country="Finland", department="Ministry of Environment",
        subject="Finland", modality="shall",
        action="protect Arctic wetlands and peatlands in Finnish Lapland",
        conditions="under EU Habitats Directive", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall conserve Arctic peatland ecosystems in northern regions.")
    _ps(statement_id="FI-012", country="Finland", department="Ministry of Defense",
        subject="Finnish Air Force", modality="shall",
        action="integrate F-35 fighter operations into NATO Arctic air policing",
        conditions="following aircraft delivery", jurisdiction_scope="airspace",
        evidence_quote="The Finnish Air Force shall contribute to NATO Arctic air defense with F-35 capabilities.")
    _ps(statement_id="FI-013", country="Finland", department="Ministry of Interior",
        subject="Finland", modality="shall",
        action="manage cross-border cooperation with Sweden and Norway in the North Calotte region",
        conditions="through the Nordic cooperation framework", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall maintain cross-border cooperation in the North Calotte area.")
    _ps(statement_id="FI-014", country="Finland", department="Ministry of Agriculture",
        subject="Finland", modality="shall",
        action="support reindeer herding as a traditional Sami livelihood in Lapland",
        conditions="with compensation for predator losses", jurisdiction_scope="unspecified",
        evidence_quote="Finland shall protect reindeer herding as a culturally significant Arctic livelihood.")
    _ps(statement_id="FI-015", country="Finland", department="VTT Technical Research Centre",
        subject="VTT", modality="shall",
        action="develop Arctic construction and cold-climate engineering standards",
        conditions="for infrastructure in extreme conditions", jurisdiction_scope="unspecified",
        evidence_quote="VTT shall advance engineering standards for Arctic infrastructure development.")

    # ── Sweden (15) ───────────────────────────────────────────────
    _ps(statement_id="SE-001", country="Sweden", department="Ministry of Foreign Affairs",
        subject="Sweden", modality="shall",
        action="contribute to Arctic Council working groups on climate and environment",
        conditions="as an Arctic Council member", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall actively contribute to Arctic Council working groups on environmental protection.")
    _ps(statement_id="SE-002", country="Sweden", department="Ministry of Defense",
        subject="Swedish Armed Forces", modality="shall",
        action="integrate into NATO Arctic defense framework following 2024 accession",
        conditions="as a new NATO member", jurisdiction_scope="airspace",
        evidence_quote="Sweden shall integrate its defense capabilities into NATO Arctic operations.")
    _ps(statement_id="SE-003", country="Sweden", department="Ministry of Environment",
        subject="Sweden", modality="shall",
        action="lead Arctic climate change mitigation efforts",
        conditions="through international cooperation", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall take a leadership role in Arctic climate change mitigation and adaptation.")
    _ps(statement_id="SE-004", country="Sweden", department="Ministry of Enterprise",
        subject="Sweden", modality="shall",
        action="support Arctic mining and mineral extraction with environmental safeguards",
        conditions="subject to environmental review", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall support responsible mineral extraction in Arctic regions with strict environmental safeguards.")
    _ps(statement_id="SE-005", country="Sweden", department="Ministry of Foreign Affairs",
        subject="Sweden", modality="shall",
        action="promote indigenous Sami rights in Arctic policy decisions",
        conditions="in consultation with Sami Parliament", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall ensure Sami rights are respected in all Arctic policy decisions.")
    _ps(statement_id="SE-006", country="Sweden", department="Ministry of Defense",
        subject="Swedish Navy", modality="shall",
        action="conduct submarine operations in Arctic and Baltic waters",
        conditions="as part of NATO maritime defense", jurisdiction_scope="territorial_sea",
        evidence_quote="The Swedish Navy shall contribute submarine capabilities to NATO northern operations.")
    _ps(statement_id="SE-007", country="Sweden", department="LKAB",
        subject="LKAB", modality="shall",
        action="mine iron ore and rare earth elements in Arctic Kiruna region",
        conditions="under Swedish mining regulations", jurisdiction_scope="unspecified",
        evidence_quote="LKAB shall continue iron ore mining and develop rare earth extraction in Kiruna.")
    _ps(statement_id="SE-008", country="Sweden", department="Ministry of Environment",
        subject="Sweden", modality="shall",
        action="monitor Arctic biodiversity in Swedish Lapland mountain regions",
        conditions="through national environmental monitoring programs", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall conduct long-term biodiversity monitoring in Arctic mountain ecosystems.")
    _ps(statement_id="SE-009", country="Sweden", department="Swedish Space Corporation",
        subject="SSC", modality="shall",
        action="operate the Esrange Space Center for Arctic satellite launches and research",
        conditions="in Kiruna, northern Sweden", jurisdiction_scope="airspace",
        evidence_quote="SSC shall maintain Esrange as a premier facility for Arctic space operations.")
    _ps(statement_id="SE-010", country="Sweden", department="Ministry of Defense",
        subject="Swedish Armed Forces", modality="shall",
        action="host NATO Arctic warfare training exercises in northern Sweden",
        conditions="at the Norrbotten Regiment", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall provide Arctic training facilities for NATO forces.")
    _ps(statement_id="SE-011", country="Sweden", department="Sami Parliament",
        subject="Sweden", modality="shall",
        action="recognize Sami land rights and traditional resource use in Arctic Sweden",
        conditions="following Supreme Court rulings", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall respect Sami traditional land use rights as affirmed by courts.")
    _ps(statement_id="SE-012", country="Sweden", department="Ministry of Infrastructure",
        subject="Sweden", modality="shall",
        action="maintain the Malmbanan railway for Arctic iron ore transport to Narvik",
        conditions="as critical national infrastructure", jurisdiction_scope="unspecified",
        evidence_quote="The Malmbanan railway shall be maintained for Arctic mineral transport.")
    _ps(statement_id="SE-013", country="Sweden", department="Ministry of Environment",
        subject="Sweden", modality="shall",
        action="implement EU Arctic biodiversity targets in Swedish Lapland",
        conditions="under the EU Biodiversity Strategy 2030", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall meet EU biodiversity conservation targets in its Arctic regions.")
    _ps(statement_id="SE-014", country="Sweden", department="FOI Defence Research Agency",
        subject="FOI", modality="shall",
        action="research Arctic security threats including hybrid warfare and cyber attacks",
        conditions="for NATO and national defense planning", jurisdiction_scope="unspecified",
        evidence_quote="FOI shall analyze emerging Arctic security challenges for defense planning.")
    _ps(statement_id="SE-015", country="Sweden", department="Ministry of Foreign Affairs",
        subject="Sweden", modality="shall",
        action="advocate for observer state engagement in Arctic Council decisions",
        conditions="including China, Japan, and South Korea", jurisdiction_scope="unspecified",
        evidence_quote="Sweden shall promote inclusive Arctic governance with observer state participation.")

    # ── Iceland (15) ──────────────────────────────────────────────
    _ps(statement_id="IS-001", country="Iceland", department="Ministry of Foreign Affairs",
        subject="Iceland", modality="shall",
        action="protect fishing rights in Icelandic EEZ and the Banana Hole",
        conditions="based on historic fishing rights", jurisdiction_scope="EEZ",
        evidence_quote="Iceland shall protect its fishing rights in the EEZ and assert historic rights in the Banana Hole.")
    _ps(statement_id="IS-002", country="Iceland", department="Ministry of Environment",
        subject="Iceland", modality="shall",
        action="promote marine environmental protection in Arctic waters",
        conditions="through OSPAR and Arctic Council", jurisdiction_scope="EEZ",
        evidence_quote="Iceland shall promote marine environmental protection through international frameworks.")
    _ps(statement_id="IS-003", country="Iceland", department="Ministry of Foreign Affairs",
        subject="Iceland", modality="shall",
        action="maintain observer status engagement with non-Arctic states in Arctic Council",
        conditions="as a founding member", jurisdiction_scope="unspecified",
        evidence_quote="Iceland shall engage with observer states to promote inclusive Arctic governance.")
    _ps(statement_id="IS-004", country="Iceland", department="Coast Guard",
        subject="Icelandic Coast Guard", modality="shall",
        action="conduct fisheries enforcement and maritime surveillance around Iceland",
        conditions="year-round", jurisdiction_scope="EEZ",
        evidence_quote="The Icelandic Coast Guard shall enforce fisheries regulations and conduct maritime surveillance.")
    _ps(statement_id="IS-005", country="Iceland", department="Ministry of Industries",
        subject="Iceland", modality="may",
        action="authorize geothermal and renewable energy research in Arctic waters",
        conditions="subject to environmental assessment", jurisdiction_scope="EEZ",
        evidence_quote="Iceland may authorize renewable energy research activities in its Arctic maritime zones.")
    _ps(statement_id="IS-006", country="Iceland", department="Marine Research Institute",
        subject="MRI", modality="shall",
        action="conduct stock assessments for cod, capelin, and other Arctic fish species",
        conditions="providing scientific advice for quota setting", jurisdiction_scope="EEZ",
        evidence_quote="MRI shall provide scientific basis for Icelandic fisheries management decisions.")
    _ps(statement_id="IS-007", country="Iceland", department="Ministry of Foreign Affairs",
        subject="Iceland", modality="shall",
        action="oppose militarization of the Arctic and promote the region as a zone of peace",
        conditions="through diplomatic channels", jurisdiction_scope="unspecified",
        evidence_quote="Iceland shall advocate for the Arctic to remain a region of low tension and peaceful cooperation.")
    _ps(statement_id="IS-008", country="Iceland", department="National Energy Authority",
        subject="Iceland", modality="shall",
        action="develop geothermal energy expertise for export to Arctic nations",
        conditions="as a renewable energy leader", jurisdiction_scope="unspecified",
        evidence_quote="Iceland shall share geothermal energy technology with other Arctic states.")
    _ps(statement_id="IS-009", country="Iceland", department="Ministry of Transport",
        subject="Iceland", modality="shall",
        action="develop Icelandic ports as transshipment hubs for Arctic shipping routes",
        conditions="leveraging geographic position", jurisdiction_scope="territorial_sea",
        evidence_quote="Iceland shall develop port infrastructure to serve growing Arctic maritime traffic.")
    _ps(statement_id="IS-010", country="Iceland", department="University of Iceland",
        subject="University of Iceland", modality="shall",
        action="conduct volcanological and glaciological research relevant to Arctic climate",
        conditions="through the Institute of Earth Sciences", jurisdiction_scope="unspecified",
        evidence_quote="The University shall maintain Arctic geoscience research programs.")
    _ps(statement_id="IS-011", country="Iceland", department="Directorate of Immigration",
        subject="Iceland", modality="shall",
        action="manage seasonal labor migration for Arctic fishing and tourism industries",
        conditions="under Icelandic labor law", jurisdiction_scope="unspecified",
        evidence_quote="Iceland shall regulate labor migration to meet Arctic industry workforce needs.")
    _ps(statement_id="IS-012", country="Iceland", department="Ministry of Environment",
        subject="Iceland", modality="shall",
        action="protect Arctic seabird colonies including puffin nesting sites",
        conditions="under the Nature Conservation Act", jurisdiction_scope="EEZ",
        evidence_quote="Iceland shall protect seabird breeding colonies in its Arctic territories.")
    _ps(statement_id="IS-013", country="Iceland", department="Coast Guard",
        subject="Icelandic Coast Guard", modality="shall",
        action="participate in joint Arctic search-and-rescue exercises with neighboring states",
        conditions="under the Arctic SAR Agreement", jurisdiction_scope="international_waters",
        evidence_quote="The Coast Guard shall participate in multilateral Arctic SAR exercises.")
    _ps(statement_id="IS-014", country="Iceland", department="Ministry of Finance",
        subject="Iceland", modality="shall",
        action="invest sovereign wealth fund revenues in Arctic sustainable development",
        conditions="following responsible investment guidelines", jurisdiction_scope="unspecified",
        evidence_quote="Iceland shall direct investment toward sustainable Arctic economic development.")
    _ps(statement_id="IS-015", country="Iceland", department="Ministry of Foreign Affairs",
        subject="Iceland", modality="shall",
        action="strengthen bilateral relations with Greenland on shared Arctic interests",
        conditions="including fisheries and environmental cooperation", jurisdiction_scope="EEZ",
        evidence_quote="Iceland shall deepen cooperation with Greenland on Arctic maritime issues.")

    return stmts


# =====================================================================
# Queries: 25 with keyword, paraphrase, semantic, and cross-domain
# =====================================================================
# Types:
#   K = keyword (terms overlap with relevant docs)
#   P = paraphrase (same meaning, different words)
#   S = semantic (conceptual, no keyword overlap)
#   X = cross-domain (spans multiple topics/countries)

RETRIEVAL_QUERIES = [
    # ── Keyword queries (K) — baseline, should be easy for BM25 ──
    {
        "id": "K-01",
        "type": "keyword",
        "query": "Russia Northern Sea Route transit permit requirements for foreign vessels",
        "relevant": {"RU-001": 3, "RU-005": 2, "RU-007": 2, "RU-013": 2, "RU-002": 1},
    },
    {
        "id": "K-02",
        "type": "keyword",
        "query": "Canada Northwest Passage sovereignty internal waters",
        "relevant": {"CA-001": 3, "CA-004": 2, "CA-007": 2, "CA-002": 1, "CA-009": 1},
    },
    {
        "id": "K-03",
        "type": "keyword",
        "query": "Norway Svalbard Treaty sovereignty fisheries protection zone",
        "relevant": {"NO-001": 3, "NO-003": 2, "NO-007": 1, "NO-008": 1},
    },
    {
        "id": "K-04",
        "type": "keyword",
        "query": "Denmark Greenland continental shelf Lomonosov Ridge CLCS claim",
        "relevant": {"DK-002": 3, "RU-003": 2, "US-012": 1},
    },
    {
        "id": "K-05",
        "type": "keyword",
        "query": "Finland Sweden NATO Arctic defense exercises",
        "relevant": {"FI-002": 3, "SE-002": 3, "FI-012": 2, "SE-010": 2, "NO-004": 1},
    },
    # ── Paraphrase queries (P) — same intent, different wording ──
    {
        "id": "P-01",
        "type": "paraphrase",
        "query": "restrictions on vessel passage through Russia's northern maritime corridor",
        # Same intent as K-01 but avoids "Northern Sea Route", "transit", "permit"
        "relevant": {"RU-001": 3, "RU-005": 2, "RU-007": 2, "RU-013": 2, "RU-002": 1},
    },
    {
        "id": "P-02",
        "type": "paraphrase",
        "query": "Ottawa's position that the waterway between its Arctic islands is domestic territory",
        # Same intent as K-02 but avoids "Northwest Passage", "sovereignty", "internal waters"
        "relevant": {"CA-001": 3, "CA-004": 2, "CA-007": 2, "CA-002": 1},
    },
    {
        "id": "P-03",
        "type": "paraphrase",
        "query": "who controls the seabed beyond national jurisdiction near the North Pole",
        # Same intent as K-04 but avoids "Lomonosov", "CLCS", "continental shelf"
        "relevant": {"DK-002": 3, "RU-003": 3, "US-012": 1},
    },
    {
        "id": "P-04",
        "type": "paraphrase",
        "query": "Nordic countries joining the Atlantic alliance for cold-region military cooperation",
        # Same intent as K-05 but avoids "NATO", "Finland", "Sweden", "Arctic defense"
        "relevant": {"FI-002": 3, "SE-002": 3, "FI-012": 2, "SE-010": 1, "NO-004": 1},
    },
    {
        "id": "P-05",
        "type": "paraphrase",
        "query": "preventing contamination of polar seas near the Canadian coastline",
        # Paraphrase of Arctic pollution prevention
        "relevant": {"CA-002": 3, "CA-005": 2, "CA-011": 2, "NO-010": 1, "DK-005": 1},
    },
    # ── Semantic queries (S) — conceptual, minimal keyword overlap ──
    {
        "id": "S-01",
        "type": "semantic",
        "query": "how do indigenous communities participate in governance of the far north",
        # Conceptual — about indigenous governance, not specific keywords
        "relevant": {"CA-003": 3, "SE-005": 3, "FI-010": 3, "NO-012": 2, "SE-011": 2,
                     "FI-007": 2, "DK-014": 1, "FI-014": 1},
    },
    {
        "id": "S-02",
        "type": "semantic",
        "query": "competition between nations for undersea hydrocarbon deposits in polar regions",
        # Conceptual — about oil/gas competition
        "relevant": {"RU-004": 3, "US-005": 3, "NO-002": 2, "NO-009": 2, "RU-015": 2,
                     "DK-006": 1},
    },
    {
        "id": "S-03",
        "type": "semantic",
        "query": "keeping the high north free from armed conflict and military escalation",
        # Conceptual — about Arctic peace/demilitarization
        "relevant": {"IS-007": 3, "NO-004": 1, "RU-008": 1, "SE-014": 1},
    },
    {
        "id": "S-04",
        "type": "semantic",
        "query": "melting glaciers and rising oceans threatening coastal populations",
        # Conceptual — about climate change impacts
        "relevant": {"DK-009": 3, "FI-004": 2, "SE-003": 2, "NO-006": 2, "IS-010": 1,
                     "RU-006": 1},
    },
    {
        "id": "S-05",
        "type": "semantic",
        "query": "traditional herding practices of circumpolar peoples being disrupted by development",
        # Conceptual — about Sami/indigenous livelihoods
        "relevant": {"NO-012": 3, "FI-014": 3, "SE-011": 2, "FI-010": 2, "SE-005": 1,
                     "CA-003": 1},
    },
    # ── Cross-domain queries (X) — span multiple topics/countries ──
    {
        "id": "X-01",
        "type": "cross-domain",
        "query": "military icebreaker operations and commercial shipping escort in polar waters",
        # Spans military + commercial + icebreakers across countries
        "relevant": {"RU-005": 3, "RU-007": 3, "FI-003": 2, "FI-009": 2, "CA-007": 1,
                     "US-003": 1},
    },
    {
        "id": "X-02",
        "type": "cross-domain",
        "query": "rare earth minerals and strategic resource extraction in the Arctic",
        # Spans mining across Sweden, Greenland
        "relevant": {"SE-007": 3, "DK-006": 3, "SE-004": 2, "CA-006": 2, "DK-012": 1},
    },
    {
        "id": "X-03",
        "type": "cross-domain",
        "query": "satellite surveillance and radar monitoring of Arctic maritime activity",
        # Spans space/tech + maritime surveillance
        "relevant": {"CA-010": 3, "SE-009": 2, "US-006": 2, "NO-011": 2, "US-013": 1,
                     "DK-003": 1},
    },
    {
        "id": "X-04",
        "type": "cross-domain",
        "query": "bilateral fisheries management agreements in shared Arctic waters",
        # Spans fisheries across multiple countries
        "relevant": {"RU-011": 3, "NO-003": 3, "NO-005": 2, "IS-001": 2, "CA-008": 1,
                     "DK-008": 1, "IS-006": 1},
    },
    {
        "id": "X-05",
        "type": "cross-domain",
        "query": "building ports and transportation infrastructure for the polar region",
        # Spans infrastructure across countries
        "relevant": {"US-011": 3, "IS-009": 3, "FI-008": 2, "CA-013": 2, "SE-012": 2,
                     "RU-010": 1, "NO-014": 1},
    },
    # ── Hard queries (H) — designed to confuse retrieval ──
    {
        "id": "H-01",
        "type": "hard",
        "query": "Norwegian military activities near the Russian border",
        # Hard: many Norway military docs, but only NO-011 and NO-004 are about Russia border
        "relevant": {"NO-011": 3, "NO-004": 2, "FI-006": 1},
    },
    {
        "id": "H-02",
        "type": "hard",
        "query": "environmental regulations for offshore drilling in the Barents Sea",
        # Hard: must distinguish Barents drilling regs from general Arctic drilling
        "relevant": {"NO-002": 3, "NO-009": 2, "RU-015": 2, "NO-010": 1, "US-008": 1},
    },
    {
        "id": "H-03",
        "type": "hard",
        "query": "Greenland's path toward independence from Denmark",
        # Hard: about self-governance, not general Denmark-Greenland docs
        "relevant": {"DK-001": 3, "DK-006": 2, "DK-014": 1, "DK-012": 1},
    },
    {
        "id": "H-04",
        "type": "hard",
        "query": "Chinese and foreign investment security concerns in the Arctic",
        # Hard: very few docs about China/foreign investment
        "relevant": {"DK-011": 3, "DK-007": 2, "SE-015": 1},
    },
    {
        "id": "H-05",
        "type": "hard",
        "query": "renewable energy development as alternative to fossil fuels in polar regions",
        # Hard: must distinguish renewable from oil/gas docs
        "relevant": {"IS-005": 3, "IS-008": 3, "US-014": 2, "US-015": 2, "SE-003": 1},
    },
]


# =====================================================================
# IR Metrics
# =====================================================================

def precision_at_k(retrieved_ids, relevant_ids, k):
    top_k = retrieved_ids[:k]
    if not top_k:
        return 0.0
    return sum(1 for rid in top_k if rid in relevant_ids) / k

def recall_at_k(retrieved_ids, relevant_ids, k):
    if not relevant_ids:
        return 1.0
    top_k = retrieved_ids[:k]
    return sum(1 for rid in top_k if rid in relevant_ids) / len(relevant_ids)

def mean_reciprocal_rank(retrieved_ids, relevant_ids):
    for i, rid in enumerate(retrieved_ids):
        if rid in relevant_ids:
            return 1.0 / (i + 1)
    return 0.0

def ndcg_at_k(retrieved_ids, relevance_grades, k):
    def dcg(ids, grades, n):
        score = 0.0
        for i, rid in enumerate(ids[:n]):
            rel = grades.get(rid, 0)
            score += rel / math.log2(i + 2)
        return score
    actual_dcg = dcg(retrieved_ids, relevance_grades, k)
    ideal_order = sorted(relevance_grades.keys(), key=lambda x: relevance_grades[x], reverse=True)
    ideal_dcg = dcg(ideal_order, relevance_grades, k)
    if ideal_dcg == 0:
        return 0.0
    return actual_dcg / ideal_dcg

def average_precision(retrieved_ids, relevant_ids):
    if not relevant_ids:
        return 1.0
    hits = 0
    sum_prec = 0.0
    for i, rid in enumerate(retrieved_ids):
        if rid in relevant_ids:
            hits += 1
            sum_prec += hits / (i + 1)
    return sum_prec / len(relevant_ids)

def bootstrap_ci(values, n_bootstrap=1000, ci=0.95, seed=42):
    """Bootstrap 95% confidence interval for the mean."""
    rng = random.Random(seed)
    n = len(values)
    if n == 0:
        return 0.0, 0.0, 0.0
    means = []
    for _ in range(n_bootstrap):
        sample = [rng.choice(values) for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[int((1 - ci) / 2 * n_bootstrap)]
    hi = means[int((1 + ci) / 2 * n_bootstrap)]
    return sum(values) / n, lo, hi


# =====================================================================
# Evaluation Runner
# =====================================================================

class BM25Evaluation:
    def __init__(self, verbose=False):
        self.verbose = verbose
        self.corpus = build_corpus()
        self.queries = RETRIEVAL_QUERIES
        self.results = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "corpus_size": len(self.corpus),
            "num_queries": len(self.queries),
            "query_types": {
                "keyword": sum(1 for q in self.queries if q["type"] == "keyword"),
                "paraphrase": sum(1 for q in self.queries if q["type"] == "paraphrase"),
                "semantic": sum(1 for q in self.queries if q["type"] == "semantic"),
                "cross-domain": sum(1 for q in self.queries if q["type"] == "cross-domain"),
                "hard": sum(1 for q in self.queries if q["type"] == "hard"),
            },
            "strategies": {},
        }

    def run(self):
        print("=" * 70)
        print("RETRIEVAL EVALUATION -- Arctic Policy Intelligence Engine")
        print("=" * 70)
        print(f"  Corpus:  {len(self.corpus)} policy statements (8 nations)")
        print(f"  Queries: {len(self.queries)} ({self.results['query_types']})")
        print()

        self._evaluate_bm25_only()
        self._evaluate_sbert_only()
        self._evaluate_hybrid_sbert()
        self._evaluate_bm25_rerank()
        self._evaluate_sbert_rerank()
        self._evaluate_hybrid_sbert_rerank()

        self._print_comparison()
        return self.results

    # ── Strategy implementations ──────────────────────────────────

    def _evaluate_bm25_only(self):
        print("-" * 70)
        print("STRATEGY 1: BM25 Only (Pyserini Lucene)")
        print("-" * 70)
        bm25 = BM25Retriever()
        t0 = time.time()
        bm25.index_statements(self.corpus)
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s ({bm25.status()['backend']})")
        metrics = self._evaluate_strategy("bm25_only", lambda q, k: bm25.search(q, top_k=k))
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["bm25_only"] = metrics

    def _evaluate_sbert_only(self):
        print("-" * 70)
        print("STRATEGY 2: SBERT Only (all-MiniLM-L6-v2)")
        print("-" * 70)
        from pipeline.indexing.index import IndexingEngine
        from config.settings import IndexingConfig
        config = IndexingConfig(embedder_type="sbert", embedding_model="all-MiniLM-L6-v2",
                                vector_store_type="stub", dimension=384)
        indexer = IndexingEngine(config)
        t0 = time.time()
        indexer.add_statements(self.corpus)
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s")
        metrics = self._evaluate_strategy("sbert_only", lambda q, k: indexer.search(q, top_k=k))
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["sbert_only"] = metrics

    def _evaluate_hybrid_sbert(self):
        print("-" * 70)
        print("STRATEGY 3: Hybrid (BM25 + SBERT, 70/30)")
        print("-" * 70)
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from pipeline.retrieval.retrieve import RetrievalEngine
        from config.settings import IndexingConfig, RetrievalConfig
        idx_config = IndexingConfig(embedder_type="sbert", embedding_model="all-MiniLM-L6-v2",
                                    vector_store_type="stub", dimension=384)
        indexer = IndexingEngine(idx_config)
        metadata = SQLiteMetadataStore(":memory:")
        t0 = time.time()
        indexer.add_statements(self.corpus)
        metadata.store_statements(self.corpus)
        engine = RetrievalEngine(indexer, metadata, RetrievalConfig())
        engine.rebuild_bm25_index()
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s")
        def search_fn(query, top_k):
            pack = engine.search(query, top_k=top_k)
            return [(s, pack.retrieval_scores.get(s.statement_id, 0.0)) for s in pack.matched_policies]
        metrics = self._evaluate_strategy("hybrid_bm25_sbert", search_fn)
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["hybrid_bm25_sbert"] = metrics

    def _evaluate_bm25_rerank(self):
        print("-" * 70)
        print("STRATEGY 4: BM25 + Cross-Encoder Reranker")
        print("-" * 70)
        from pipeline.retrieval.reranker import CrossEncoderReranker
        bm25 = BM25Retriever()
        reranker = CrossEncoderReranker()
        t0 = time.time()
        bm25.index_statements(self.corpus)
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s")
        def search_fn(query, top_k):
            candidates = bm25.search(query, top_k=top_k * 3)
            return reranker.rerank(query, candidates, top_k=top_k)
        metrics = self._evaluate_strategy("bm25_rerank", search_fn)
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["bm25_rerank"] = metrics

    def _evaluate_sbert_rerank(self):
        print("-" * 70)
        print("STRATEGY 5: SBERT + Cross-Encoder Reranker")
        print("-" * 70)
        from pipeline.indexing.index import IndexingEngine
        from pipeline.retrieval.reranker import CrossEncoderReranker
        from config.settings import IndexingConfig
        config = IndexingConfig(embedder_type="sbert", embedding_model="all-MiniLM-L6-v2",
                                vector_store_type="stub", dimension=384)
        indexer = IndexingEngine(config)
        reranker = CrossEncoderReranker()
        t0 = time.time()
        indexer.add_statements(self.corpus)
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s")
        def search_fn(query, top_k):
            candidates = indexer.search(query, top_k=top_k * 3)
            return reranker.rerank(query, candidates, top_k=top_k)
        metrics = self._evaluate_strategy("sbert_rerank", search_fn)
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["sbert_rerank"] = metrics

    def _evaluate_hybrid_sbert_rerank(self):
        print("-" * 70)
        print("STRATEGY 6: Hybrid (BM25+SBERT) + Cross-Encoder Reranker")
        print("-" * 70)
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from pipeline.retrieval.retrieve import RetrievalEngine
        from pipeline.retrieval.reranker import CrossEncoderReranker
        from config.settings import IndexingConfig, RetrievalConfig
        idx_config = IndexingConfig(embedder_type="sbert", embedding_model="all-MiniLM-L6-v2",
                                    vector_store_type="stub", dimension=384)
        indexer = IndexingEngine(idx_config)
        metadata = SQLiteMetadataStore(":memory:")
        reranker = CrossEncoderReranker()
        t0 = time.time()
        indexer.add_statements(self.corpus)
        metadata.store_statements(self.corpus)
        engine = RetrievalEngine(indexer, metadata, RetrievalConfig(), reranker=reranker)
        engine.rebuild_bm25_index()
        index_time = time.time() - t0
        print(f"  Index: {index_time:.3f}s")
        def search_fn(query, top_k):
            pack = engine.search(query, top_k=top_k)
            return [(s, pack.retrieval_scores.get(s.statement_id, 0.0)) for s in pack.matched_policies]
        metrics = self._evaluate_strategy("hybrid_sbert_rerank", search_fn)
        metrics["index_time_s"] = round(index_time, 4)
        self.results["strategies"]["hybrid_sbert_rerank"] = metrics

    # ── Core evaluation logic ─────────────────────────────────────

    def _evaluate_strategy(self, name, search_fn):
        k_values = [3, 5, 10]
        all_metrics = {f"{m}@{k}": [] for k in k_values for m in ["p", "r", "ndcg"]}
        all_mrr, all_ap = [], []
        by_type = defaultdict(lambda: defaultdict(list))
        total_time = 0.0
        per_query = []

        for rq in self.queries:
            query = rq["query"]
            relevant = rq["relevant"]
            relevant_set = set(relevant.keys())
            qtype = rq["type"]

            t0 = time.time()
            results = search_fn(query, max(k_values))
            elapsed = time.time() - t0
            total_time += elapsed

            retrieved_ids = [stmt.statement_id for stmt, _ in results]

            mrr = mean_reciprocal_rank(retrieved_ids, relevant_set)
            ap = average_precision(retrieved_ids, relevant_set)
            all_mrr.append(mrr)
            all_ap.append(ap)
            by_type[qtype]["mrr"].append(mrr)
            by_type[qtype]["ap"].append(ap)

            q_metrics = {"id": rq["id"], "type": qtype, "mrr": round(mrr, 3), "ap": round(ap, 3)}

            for k in k_values:
                p = precision_at_k(retrieved_ids, relevant_set, k)
                r = recall_at_k(retrieved_ids, relevant_set, k)
                n = ndcg_at_k(retrieved_ids, relevant, k)
                all_metrics[f"p@{k}"].append(p)
                all_metrics[f"r@{k}"].append(r)
                all_metrics[f"ndcg@{k}"].append(n)
                by_type[qtype][f"ndcg@{k}"].append(n)
                q_metrics[f"p@{k}"] = round(p, 3)
                q_metrics[f"r@{k}"] = round(r, 3)
                q_metrics[f"ndcg@{k}"] = round(n, 3)

            per_query.append(q_metrics)

            if self.verbose:
                top_ids = retrieved_ids[:5]
                hits = [rid for rid in top_ids if rid in relevant_set]
                print(f"  [{rq['id']}] MRR={mrr:.2f} AP={ap:.2f} | Top-5: {top_ids} | Hits: {hits}")

        # Aggregate with confidence intervals
        metrics = {"per_query": per_query}
        metrics["avg_query_time_ms"] = round(total_time / max(len(self.queries), 1) * 1000, 1)

        for metric_name, values in [("MRR", all_mrr), ("MAP", all_ap)]:
            mean, lo, hi = bootstrap_ci(values)
            metrics[metric_name] = {"mean": round(mean, 3), "ci95_lo": round(lo, 3), "ci95_hi": round(hi, 3)}

        for k in k_values:
            for prefix, key in [("P", "p"), ("R", "r"), ("nDCG", "ndcg")]:
                values = all_metrics[f"{key}@{k}"]
                mean, lo, hi = bootstrap_ci(values)
                metrics[f"{prefix}@{k}"] = {"mean": round(mean, 3), "ci95_lo": round(lo, 3), "ci95_hi": round(hi, 3)}

        # Per-type breakdown
        type_breakdown = {}
        for qtype, type_metrics in by_type.items():
            type_breakdown[qtype] = {}
            for mname, vals in type_metrics.items():
                type_breakdown[qtype][mname] = round(sum(vals) / len(vals), 3) if vals else 0
        metrics["by_type"] = type_breakdown

        # Print summary
        print(f"\n  {'Metric':<12} {'Mean':>8} {'95% CI':>16}")
        print(f"  {'-'*38}")
        for m in ["MRR", "MAP"] + [f"{p}@{k}" for k in k_values for p in ["P", "R", "nDCG"]]:
            d = metrics[m]
            print(f"  {m:<12} {d['mean']:>8.3f} [{d['ci95_lo']:.3f}, {d['ci95_hi']:.3f}]")
        print(f"  {'Query ms':<12} {metrics['avg_query_time_ms']:>7.1f}ms")

        # Per-type summary
        print(f"\n  nDCG@10 by query type:")
        for qtype in ["keyword", "paraphrase", "semantic", "cross-domain", "hard"]:
            if qtype in type_breakdown and "ndcg@10" in type_breakdown[qtype]:
                print(f"    {qtype:<14} {type_breakdown[qtype]['ndcg@10']:.3f}")
        print()

        return metrics

    def _print_comparison(self):
        print("=" * 70)
        print("COMPARISON SUMMARY (mean [95% CI])")
        print("=" * 70)

        strategies = self.results["strategies"]
        names = list(strategies.keys())
        key_metrics = ["MRR", "MAP", "P@3", "P@5", "P@10", "R@10", "nDCG@5", "nDCG@10"]

        # Compact header
        header = f"  {'Metric':<10}"
        for name in names:
            short = name.replace("hybrid_bm25_", "hyb_").replace("_rerank", "+rr").replace("_only", "")
            header += f" {short:>12}"
        print(header)
        print(f"  {'-' * (10 + 13 * len(names))}")

        for metric in key_metrics:
            row = f"  {metric:<10}"
            for name in names:
                d = strategies[name].get(metric, {})
                mean = d.get("mean", 0)
                row += f" {mean:>12.3f}"
            print(row)

        # Timing
        print()
        row = f"  {'Query ms':<10}"
        for name in names:
            val = strategies[name].get("avg_query_time_ms", 0)
            row += f" {val:>11.1f}ms"
        print(row)

        # Per-type nDCG@10 breakdown
        print(f"\n  nDCG@10 by query type:")
        for qtype in ["keyword", "paraphrase", "semantic", "cross-domain", "hard"]:
            row = f"    {qtype:<14}"
            for name in names:
                bt = strategies[name].get("by_type", {}).get(qtype, {})
                val = bt.get("ndcg@10", 0)
                row += f" {val:>12.3f}"
            print(row)

        # Winner
        print()
        best = max(names, key=lambda n: strategies[n].get("nDCG@10", {}).get("mean", 0))
        best_val = strategies[best]["nDCG@10"]["mean"]
        best_ci = strategies[best]["nDCG@10"]
        print(f"  Best: {best} — nDCG@10 = {best_val:.3f} [{best_ci['ci95_lo']:.3f}, {best_ci['ci95_hi']:.3f}]")
        print()

    def generate_report(self, output_dir=None):
        output_dir = output_dir or os.path.join(_ROOT, "evaluation", "results")
        os.makedirs(output_dir, exist_ok=True)

        json_path = os.path.join(output_dir, "bm25_eval_report.json")
        with open(json_path, "w") as f:
            json.dump(self.results, f, indent=2, default=str)

        md_path = os.path.join(output_dir, "bm25_eval_report.md")
        lines = self._build_markdown()
        with open(md_path, "w") as f:
            f.write("\n".join(lines))

        print(f"  Reports: {json_path}")
        print(f"           {md_path}")
        return {"json": json_path, "markdown": md_path}

    def _build_markdown(self):
        lines = []
        lines.append("# Retrieval Evaluation Report")
        lines.append("")
        lines.append(f"**Generated:** {self.results['timestamp']}")
        lines.append(f"**Corpus:** {self.results['corpus_size']} policy statements (8 Arctic nations)")
        lines.append(f"**Queries:** {self.results['num_queries']} ground truth queries")
        lines.append(f"**Query types:** {self.results['query_types']}")
        lines.append("")
        lines.append("## Methodology")
        lines.append("")
        lines.append("- **120 documents** with hard negatives (topically similar but irrelevant)")
        lines.append("- **25 queries** across 5 types: keyword, paraphrase, semantic, cross-domain, hard")
        lines.append("- **Graded relevance** (0-3) with strict judgments")
        lines.append("- **Bootstrap 95% confidence intervals** (1000 resamples)")
        lines.append("- **6 strategies**: BM25, SBERT, Hybrid, each +/- cross-encoder reranker")
        lines.append("")

        strategies = self.results.get("strategies", {})
        names = list(strategies.keys())
        key_metrics = ["MRR", "MAP", "P@5", "R@10", "nDCG@5", "nDCG@10"]

        lines.append("## Results")
        lines.append("")
        header = "| Metric |"
        sep = "|--------|"
        for name in names:
            short = name.replace("hybrid_bm25_", "hyb_").replace("_rerank", "+rr").replace("_only", "")
            header += f" {short} |"
            sep += "--------|"
        lines.append(header)
        lines.append(sep)
        for metric in key_metrics:
            row = f"| {metric} |"
            for name in names:
                d = strategies[name].get(metric, {})
                mean = d.get("mean", 0)
                lo = d.get("ci95_lo", 0)
                hi = d.get("ci95_hi", 0)
                row += f" {mean:.3f} [{lo:.3f}-{hi:.3f}] |"
            lines.append(row)
        lines.append("")

        lines.append("## nDCG@10 by Query Type")
        lines.append("")
        header = "| Type |"
        sep = "|------|"
        for name in names:
            short = name.replace("hybrid_bm25_", "hyb_").replace("_rerank", "+rr").replace("_only", "")
            header += f" {short} |"
            sep += "--------|"
        lines.append(header)
        lines.append(sep)
        for qtype in ["keyword", "paraphrase", "semantic", "cross-domain", "hard"]:
            row = f"| {qtype} |"
            for name in names:
                bt = strategies[name].get("by_type", {}).get(qtype, {})
                val = bt.get("ndcg@10", 0)
                row += f" {val:.3f} |"
            lines.append(row)
        lines.append("")

        lines.append("## Limitations")
        lines.append("")
        lines.append("- Corpus is synthetic (120 hand-crafted statements, not real policy documents)")
        lines.append("- Relevance judgments by system developer (potential bias)")
        lines.append("- 25 queries is below TREC standard (50+)")
        lines.append("- No cross-lingual queries")
        lines.append("")
        lines.append("---")
        lines.append("*Arctic Policy Intelligence Engine -- Retrieval Evaluation*")
        return lines


# =====================================================================
# CLI
# =====================================================================

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Retrieval Evaluation")
    parser.add_argument("--report", action="store_true", help="Save report files")
    parser.add_argument("--verbose", action="store_true", help="Per-query details")
    args = parser.parse_args()

    evaluator = BM25Evaluation(verbose=args.verbose)
    evaluator.run()
    if args.report:
        evaluator.generate_report()

if __name__ == "__main__":
    main()
