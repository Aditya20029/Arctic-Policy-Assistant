"""Tests for scenario_parser.validate_parse_output().

Validates deterministic post-LLM normalization and structured warnings.
"""

from app.llm.scenario_parser import (
    DEFAULT_COUNTRIES,
    VALID_DOMAINS,
    ParseWarning,
    validate_parse_output,
)


# ── Helpers ─────────────────────────────────────────────────────────────────


def _codes(warnings: list[ParseWarning]) -> list[str]:
    """Extract warning codes for easy assertion."""
    return [w.code for w in warnings]


_SENTINEL = object()


def _make_parsed(
    summary="Russia deploys naval forces to the Northern Sea Route.",
    actions=_SENTINEL,
    countries=_SENTINEL,
):
    """Build a minimal valid parse dict."""
    if actions is _SENTINEL:
        actions = [
            {
                "actor": "Russia",
                "action": "deploys naval forces",
                "target": "",
                "domain": "military",
                "location": "Northern Sea Route",
                "instrument": "",
                "timeframe": "",
            }
        ]
    if countries is _SENTINEL:
        countries = ["Russia", "US"]
    return {
        "scenario_summary": summary,
        "actions": actions,
        "countries_involved": countries,
    }


SCENARIO_TEXT = "Russia deploys naval forces to the Northern Sea Route near Norway."


# ── Country validation ──────────────────────────────────────────────────────


class TestCountryValidation:
    def test_valid_countries_pass_through(self):
        parsed = _make_parsed(countries=["Russia", "Norway", "US"])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == ["Russia", "Norway", "US"]
        assert not warnings

    def test_normalization(self):
        """'United States' → 'US', 'Russian Federation' → 'Russia'."""
        parsed = _make_parsed(countries=["United States", "Russian Federation"])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == ["US", "Russia"]
        assert not warnings  # normalization is silent

    def test_unrecognized_country_dropped_with_warning(self):
        parsed = _make_parsed(countries=["Russia", "Atlantis"])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == ["Russia"]
        assert "country_unrecognized_dropped" in _codes(warnings)

    def test_deduplication(self):
        parsed = _make_parsed(countries=["Russia", "Russian Federation", "Russia"])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == ["Russia"]

    def test_empty_countries_default(self):
        parsed = _make_parsed(countries=[])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == DEFAULT_COUNTRIES
        assert "countries_defaulted" in _codes(warnings)

    def test_all_invalid_countries_default(self):
        parsed = _make_parsed(countries=["Atlantis", "Narnia"])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == DEFAULT_COUNTRIES
        assert "countries_defaulted" in _codes(warnings)
        assert "country_unrecognized_dropped" in _codes(warnings)

    def test_long_string_extraction(self):
        long_country = (
            "Russia (including Northern Sea Route administration and Arctic forces)"
        )
        parsed = _make_parsed(countries=[long_country])
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert "Russia" in result["countries_involved"]
        assert "country_long_string_extracted" in _codes(warnings)

    def test_countries_not_list_fallback(self):
        parsed = _make_parsed()
        parsed["countries_involved"] = "Russia"  # string instead of list
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["countries_involved"] == DEFAULT_COUNTRIES
        assert "countries_not_list" in _codes(warnings)


# ── Action validation ───────────────────────────────────────────────────────


class TestActionValidation:
    def test_valid_action_passes(self):
        parsed = _make_parsed()
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert len(result["actions"]) == 1
        assert not warnings

    def test_empty_actor_drops_action(self):
        parsed = _make_parsed(
            actions=[
                {
                    "actor": "",
                    "action": "deploys",
                    "target": "",
                    "domain": "military",
                    "location": "",
                    "instrument": "",
                    "timeframe": "",
                },
            ]
        )
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert len(result["actions"]) == 0
        assert "action_empty_actor_dropped" in _codes(warnings)

    def test_empty_action_field_drops(self):
        parsed = _make_parsed(
            actions=[
                {
                    "actor": "Russia",
                    "action": "",
                    "target": "",
                    "domain": "military",
                    "location": "",
                    "instrument": "",
                    "timeframe": "",
                },
            ]
        )
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert len(result["actions"]) == 0
        assert "action_empty_action_dropped" in _codes(warnings)

    def test_unknown_domain_defaults_to_military(self):
        parsed = _make_parsed(
            actions=[
                {
                    "actor": "Russia",
                    "action": "deploys",
                    "target": "",
                    "domain": "naval",
                    "location": "",
                    "instrument": "",
                    "timeframe": "",
                },
            ]
        )
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["actions"][0]["domain"] == "military"
        assert "action_unknown_domain_defaulted" in _codes(warnings)

    def test_valid_domains_accepted(self):
        for domain in VALID_DOMAINS:
            parsed = _make_parsed(
                actions=[
                    {
                        "actor": "Russia",
                        "action": "acts",
                        "target": "",
                        "domain": domain,
                        "location": "",
                        "instrument": "",
                        "timeframe": "",
                    },
                ]
            )
            result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
            assert result["actions"][0]["domain"] == domain
            assert "action_unknown_domain_defaulted" not in _codes(warnings)

    def test_none_optional_fields_become_empty_string(self):
        parsed = _make_parsed(
            actions=[
                {
                    "actor": "Russia",
                    "action": "deploys",
                    "target": None,
                    "domain": "military",
                    "location": None,
                    "instrument": None,
                    "timeframe": None,
                },
            ]
        )
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        action = result["actions"][0]
        assert action["target"] == ""
        assert action["location"] == ""
        assert action["instrument"] == ""
        assert action["timeframe"] == ""

    def test_actions_not_list_fallback(self):
        parsed = _make_parsed()
        parsed["actions"] = "not a list"
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["actions"] == []
        assert "actions_not_list" in _codes(warnings)


# ── Summary validation ──────────────────────────────────────────────────────


class TestSummaryValidation:
    def test_valid_summary_passes(self):
        parsed = _make_parsed(summary="Russia deploys naval forces to the NSR.")
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert result["scenario_summary"] == "Russia deploys naval forces to the NSR."
        assert not warnings

    def test_short_summary_uses_fallback(self):
        parsed = _make_parsed(summary="Hi")
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert len(result["scenario_summary"]) >= 10
        assert "summary_too_short_fallback" in _codes(warnings)

    def test_long_summary_truncated(self):
        parsed = _make_parsed(summary="A" * 600)
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        assert len(result["scenario_summary"]) == 500
        assert "summary_truncated" in _codes(warnings)


# ── Top-level shape validation ──────────────────────────────────────────────


class TestTopLevelValidation:
    def test_non_dict_returns_fallback(self):
        result, warnings = validate_parse_output("not a dict", SCENARIO_TEXT)  # type: ignore
        assert isinstance(result, dict)
        assert result["countries_involved"] == DEFAULT_COUNTRIES
        assert result["actions"] == []
        assert "top_level_shape_invalid" in _codes(warnings)

    def test_none_returns_fallback(self):
        result, warnings = validate_parse_output(None, SCENARIO_TEXT)  # type: ignore
        assert isinstance(result, dict)
        assert "top_level_shape_invalid" in _codes(warnings)


# ── Integration: multiple warnings ─────────────────────────────────────────


class TestMultipleWarnings:
    def test_multiple_issues_all_reported(self):
        parsed = {
            "scenario_summary": "X",
            "actions": [
                {
                    "actor": "",
                    "action": "x",
                    "target": "",
                    "domain": "military",
                    "location": "",
                    "instrument": "",
                    "timeframe": "",
                },
                {
                    "actor": "Norway",
                    "action": "patrols",
                    "target": "",
                    "domain": "navl",
                    "location": "",
                    "instrument": "",
                    "timeframe": "",
                },
            ],
            "countries_involved": ["Atlantis"],
        }
        result, warnings = validate_parse_output(parsed, SCENARIO_TEXT)
        codes = _codes(warnings)
        assert "country_unrecognized_dropped" in codes
        assert "countries_defaulted" in codes
        assert "action_empty_actor_dropped" in codes
        assert "action_unknown_domain_defaulted" in codes
        assert "summary_too_short_fallback" in codes
        # Only the valid action survives
        assert len(result["actions"]) == 1
        assert result["actions"][0]["actor"] == "Norway"
