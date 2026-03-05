"""
Organization name normalization for display in legal briefs and reports.

Per Tony Thacker's feedback (March 2026): organization labeling should be
standardized and consistently displayed across the tool.
"""

# Canonical organization name mappings
# Key: lowercased variant → Value: canonical display name
ORG_NORMALIZATION: dict[str, str] = {
    # United States
    "uscg": "U.S. Coast Guard",
    "us coast guard": "U.S. Coast Guard",
    "united states coast guard": "U.S. Coast Guard",
    "usn": "U.S. Navy",
    "us navy": "U.S. Navy",
    "united states navy": "U.S. Navy",
    "dod": "U.S. Department of Defense",
    "department of defense": "U.S. Department of Defense",
    "dos": "U.S. Department of State",
    "department of state": "U.S. Department of State",
    "state department": "U.S. Department of State",
    "noaa": "NOAA",
    "national oceanic and atmospheric administration": "NOAA",
    "nsc": "U.S. National Security Council",
    # Russia
    "fsb": "FSB (Federal Security Service)",
    "northern fleet": "Russian Northern Fleet",
    "rosatom": "Rosatom State Atomic Energy Corporation",
    "rosmorrechflot": "Russian Federal Agency for Maritime and River Transport",
    "ministry of defense": "Russian Ministry of Defense",
    "russian mod": "Russian Ministry of Defense",
    "russian navy": "Russian Navy",
    # China / PLA
    "pla": "People's Liberation Army (PLA)",
    "people's liberation army": "People's Liberation Army (PLA)",
    "plan": "PLA Navy (PLAN)",
    "pla navy": "PLA Navy (PLAN)",
    "people's liberation army navy": "PLA Navy (PLAN)",
    "ndu": "National Defense University (NDU)",
    "national defense university": "National Defense University (NDU)",
    "ams": "Academy of Military Science (AMS)",
    "academy of military science": "Academy of Military Science (AMS)",
    "mfa": "Ministry of Foreign Affairs (China)",
    "mnd": "Ministry of National Defense (China)",
    # NATO / International
    "nato": "NATO",
    "north atlantic treaty organization": "NATO",
    "imo": "International Maritime Organization (IMO)",
    "international maritime organization": "International Maritime Organization (IMO)",
    "arctic council": "Arctic Council",
    "un": "United Nations",
    "united nations": "United Nations",
    "clcs": "Commission on the Limits of the Continental Shelf (CLCS)",
    "isa": "International Seabed Authority (ISA)",
    # Nordic / Canada
    "rcn": "Royal Canadian Navy",
    "royal canadian navy": "Royal Canadian Navy",
    "ccg": "Canadian Coast Guard",
    "canadian coast guard": "Canadian Coast Guard",
    "dfo": "Fisheries and Oceans Canada (DFO)",
    "samediggi": "Sámi Parliament (Samediggi)",
    "sami parliament": "Sámi Parliament (Samediggi)",
    "forsvaret": "Norwegian Armed Forces (Forsvaret)",
    "kystvakten": "Norwegian Coast Guard (Kystvakten)",
    "norwegian coast guard": "Norwegian Coast Guard (Kystvakten)",
}


def normalize_org(name: str) -> str:
    """Normalize an organization name to its canonical display form."""
    if not name:
        return name
    key = name.strip().lower()
    return ORG_NORMALIZATION.get(key, name.strip())


def normalize_agency_in_assessment(assessment: dict) -> dict:
    """Normalize the agency field in an assessment dict (in-place)."""
    raw = assessment.get("agency", "")
    if raw:
        assessment["agency"] = normalize_org(raw)
    return assessment


def normalize_agencies_batch(assessments: list[dict]) -> list[dict]:
    """Normalize agency names in all assessments (in-place)."""
    for a in assessments:
        normalize_agency_in_assessment(a)
    return assessments
