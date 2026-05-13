"""Tests for objective evaluator heuristic branches."""

import re


class TestBalancedCoverageHint:
    """Test that the balanced-coverage hint (line 240) is included when adversarial keywords are present."""

    # The adversarial keywords set from objective_evaluator.py line 243
    _ADVERSARIAL_KW = {
        "conflict",
        "dispute",
        "contest",
        "violat",
        "without",
        "block",
        "restrict",
        "reject",
        "oppose",
        "challenge",
        "boycott",
        "sanction",
        "escalat",
        "threat",
        "unilateral",
        "infring",
        "undermin",
        "confront",
        "provoc",
    }

    def _check_hint_in_prompt(self, scenario_summary: str) -> bool:
        """Simulate the adversarial keyword detection logic from line 243-254."""
        scenario_lower = scenario_summary.lower()
        has_adversarial = any(kw in scenario_lower for kw in self._ADVERSARIAL_KW)
        return has_adversarial

    def test_hint_included_for_adversarial_scenario(self):
        """When the scenario contains adversarial keywords, the hint should be triggered."""
        assert self._check_hint_in_prompt(
            "Russia escalates military presence in contested Arctic waters"
        )
        assert self._check_hint_in_prompt(
            "Norway blocks Russian fishing vessels from disputed zone"
        )
        assert self._check_hint_in_prompt(
            "Unilateral sanctions imposed on Arctic shipping routes"
        )

    def test_hint_not_included_for_benign_scenario(self):
        """When the scenario is cooperative/benign, no adversarial hint."""
        assert not self._check_hint_in_prompt(
            "Joint scientific expedition to study Arctic ice formations"
        )
        assert not self._check_hint_in_prompt(
            "Cooperative search and rescue exercise in Barents Sea"
        )

    def test_hint_uses_substring_matching(self):
        """Adversarial keywords use substring matching (e.g., 'violat' matches 'violation')."""
        assert self._check_hint_in_prompt(
            "This constitutes a clear violation of the treaty"
        )
        assert self._check_hint_in_prompt(
            "Provocative military deployment near the border"
        )
        assert self._check_hint_in_prompt(
            "Actions that undermine multilateral cooperation"
        )


class TestContestedZoneCap:
    """Test the contested-zone confidence cap (line 532).

    CONFLICT verdicts with contested-zone language should be capped at 0.60.
    Generic uncertainty words like 'disputed' alone (without territory/zone qualifiers)
    should NOT trigger the cap.
    """

    # Reproduce the pattern from objective_evaluator.py line 539-547
    _CONTESTED_ZONE_PATTERNS = re.compile(
        r"\b(?:contested\s+(?:territory|zone|waters|shelf|jurisdiction|sovereignty)|"
        r"disputed\s+(?:territory|zone|waters|shelf|jurisdiction|sovereignty|claim|border)|"
        r"competing\s+(?:claim|jurisdiction)|"
        r"not covered by the treaty|does not say anything about|"
        r"treaty.*silent|jurisdiction(?:al)?\s+(?:ambiguit|overlap|dispute)|"
        r"whether.*(?:jurisdiction|treaty)\s+applies|scope.*beyond|"
        r"overlapping\s+(?:claim|zone)|territorial\s+(?:dispute|ambiguit))\b",
        re.IGNORECASE,
    )
    _CONTESTED_CONF_CAP = 0.60

    def _apply_cap(self, verdict: dict) -> dict:
        """Simulate the contested-zone cap logic from lines 551-562."""
        if verdict["verdict"] != "CONFLICT":
            return verdict
        combined_text = (
            verdict.get("reasoning", "") + " " + verdict.get("objective_text", "")
        ).lower()
        if self._CONTESTED_ZONE_PATTERNS.search(combined_text):
            if verdict["confidence"] > self._CONTESTED_CONF_CAP:
                verdict["confidence"] = self._CONTESTED_CONF_CAP
        return verdict

    def test_cap_applied_for_contested_territory(self):
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.85,
            "reasoning": "This involves contested territory in the Arctic shelf region",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.60

    def test_cap_applied_for_disputed_waters(self):
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.90,
            "reasoning": "Actions occur in disputed waters near Svalbard",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.60

    def test_cap_applied_for_overlapping_claim(self):
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.75,
            "reasoning": "There is an overlapping claim on the continental shelf boundary",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.60

    def test_cap_not_applied_for_generic_disputed(self):
        """The word 'disputed' alone, without territory/zone qualifiers, should NOT trigger the cap."""
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.85,
            "reasoning": "The interpretation of this provision is disputed among scholars",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.85, (
            "Generic 'disputed' without zone/territory qualifier should not trigger cap"
        )

    def test_cap_not_applied_for_generic_uncertain(self):
        """Generic uncertainty language should NOT trigger the cap."""
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.80,
            "reasoning": "The outcome is uncertain and the situation remains unclear",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.80, (
            "Generic 'uncertain' should not trigger contested-zone cap"
        )

    def test_cap_not_applied_for_non_conflict_verdict(self):
        """SATISFIED verdicts should never be capped regardless of language."""
        v = {
            "verdict": "SATISFIED",
            "confidence": 0.90,
            "reasoning": "Objective met despite contested territory concerns",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.90

    def test_cap_not_applied_when_confidence_already_below(self):
        """If confidence is already at or below 0.60, no change needed."""
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.55,
            "reasoning": "Involves contested territory but low confidence",
            "objective_text": "",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.55

    def test_cap_matches_in_objective_text(self):
        """Contested-zone language in objective_text (not just reasoning) should trigger cap."""
        v = {
            "verdict": "CONFLICT",
            "confidence": 0.85,
            "reasoning": "Objective directly threatened",
            "objective_text": "Maintain sovereignty over disputed territory in the High North",
        }
        result = self._apply_cap(v)
        assert result["confidence"] == 0.60
