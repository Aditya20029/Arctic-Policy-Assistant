"""Tests for role-based evidence selection."""

from app.llm.evidence_selector import classify_evidence_role, select_evidence


def _chunk(sid, text="test", perspective="unknown", pub_type="", pub_country="", **kw):
    return {
        "source_id": sid,
        "text": text,
        "source_perspective": perspective,
        "publisher_type": pub_type,
        "publisher_country": pub_country,
        **kw,
    }


class TestClassifyRole:
    def test_legal_authority_tier_1a(self):
        c = _chunk("s1", "UNCLOS Article 87", perspective="official_primary", pub_type="international_org")
        assert classify_evidence_role(c, {"s1": 1}, {"s1": "1A"}) == "legal_authority"

    def test_legal_authority_official_primary_gov(self):
        c = _chunk("s2", "Federal statute", perspective="official_primary", pub_type="parliament")
        assert classify_evidence_role(c, {"s2": 2}, {"s2": "2"}) == "legal_authority"

    def test_contradiction_with_dispute_keyword(self):
        c = _chunk("s3", "Russia rejects Norwegian claims", pub_country="Russia")
        role = classify_evidence_role(c, {"s3": 3}, {"s3": "3"}, conflict_countries={"russia"})
        assert role == "contradiction"

    def test_policy_position_official_adjacent(self):
        c = _chunk("s4", "National Arctic Strategy", perspective="official_adjacent")
        assert classify_evidence_role(c, {"s4": 2}, {"s4": "1B"}) == "policy_position"

    def test_operational_fact_keywords(self):
        c = _chunk("s5", "Coast Guard deployed patrol vessels near Svalbard")
        assert classify_evidence_role(c, {"s5": 3}, {"s5": "3"}) == "operational_fact"

    def test_default_operational_fact(self):
        c = _chunk("s6", "General analysis of Arctic region trends")
        assert classify_evidence_role(c, {"s6": 3}, {"s6": "3"}) == "operational_fact"

    def test_legal_authority_takes_priority_over_contradiction(self):
        """A tier-1 source from a conflict country is legal_authority, not contradiction."""
        c = _chunk("s7", "Norway rejects claims in official dispatch",
                   perspective="official_primary", pub_type="government_ministry",
                   pub_country="Norway")
        role = classify_evidence_role(c, {"s7": 1}, {"s7": "1A"}, conflict_countries={"norway"})
        assert role == "legal_authority"


class TestSelectEvidence:
    def _make_chunks(self, n):
        """Create n varied chunks for testing."""
        chunks = []
        for i in range(n):
            if i < 5:
                chunks.append(_chunk(f"legal_{i}", f"Treaty article {i}",
                                     perspective="official_primary",
                                     pub_type="international_org",
                                     pub_country="international"))
            elif i < 10:
                chunks.append(_chunk(f"policy_{i}", f"National strategy {i}",
                                     perspective="official_adjacent",
                                     pub_country="Russia" if i % 2 == 0 else "Norway"))
            elif i < 15:
                chunks.append(_chunk(f"fact_{i}", f"Vessel deployed near route {i}",
                                     pub_country="US"))
            else:
                chunks.append(_chunk(f"other_{i}", f"Analysis of situation {i}"))
        return chunks

    def test_returns_all_when_under_budget(self):
        chunks = self._make_chunks(10)
        result = select_evidence(chunks, max_evidence=25)
        assert len(result) == 10

    def test_caps_at_max_evidence(self):
        chunks = self._make_chunks(40)
        tiers = {c["source_id"]: 1 if "legal" in c["source_id"] else 3 for c in chunks}
        sub_tiers = {c["source_id"]: "1A" if "legal" in c["source_id"] else "3" for c in chunks}
        result = select_evidence(chunks, max_evidence=25,
                                 authority_tiers=tiers, authority_sub_tiers=sub_tiers)
        assert len(result) == 25

    def test_legal_authority_prioritized(self):
        chunks = self._make_chunks(40)
        tiers = {c["source_id"]: 1 if "legal" in c["source_id"] else 3 for c in chunks}
        sub_tiers = {c["source_id"]: "1A" if "legal" in c["source_id"] else "3" for c in chunks}
        result = select_evidence(chunks, max_evidence=25,
                                 authority_tiers=tiers, authority_sub_tiers=sub_tiers)
        roles = [c.get("evidence_role") for c in result]
        # All legal authority chunks should be included (there are only 5)
        assert roles.count("legal_authority") >= 5

    def test_country_balanced(self):
        chunks = self._make_chunks(40)
        tiers = {c["source_id"]: 2 for c in chunks}
        sub_tiers = {c["source_id"]: "2" for c in chunks}
        result = select_evidence(chunks, max_evidence=10,
                                 countries=["Russia", "Norway"],
                                 authority_tiers=tiers, authority_sub_tiers=sub_tiers)
        assert len(result) == 10

    def test_evidence_role_tag_added(self):
        chunks = self._make_chunks(30)
        tiers = {c["source_id"]: 1 if "legal" in c["source_id"] else 3 for c in chunks}
        sub_tiers = {c["source_id"]: "1A" if "legal" in c["source_id"] else "3" for c in chunks}
        result = select_evidence(chunks, max_evidence=15,
                                 authority_tiers=tiers, authority_sub_tiers=sub_tiers)
        for c in result:
            assert "evidence_role" in c
            assert c["evidence_role"] in (
                "legal_authority", "policy_position", "contradiction",
                "operational_fact", "gap_indicator",
            )
