"""Tests for objective quality filters in objectives_sqlite.py."""

from app.retrievers.objectives_sqlite import (
    _is_low_quality_objective,
    _is_contaminated_objective,
)


# ── _is_low_quality_objective ──


class TestIsLowQualityObjective:
    def test_rejects_short_text(self):
        assert _is_low_quality_objective("Arctic policy.") is True

    def test_rejects_long_text(self):
        assert _is_low_quality_objective("x " * 500) is True

    def test_rejects_url(self):
        assert _is_low_quality_objective(
            "See https://www.example.com/arctic-policy for details on the strategy"
        )

    def test_rejects_citation_fragment_abstract(self):
        assert (
            _is_low_quality_objective(
                "Abstract This paper examines the Arctic legal regime and its implications for state sovereignty."
            )
            is True
        )

    def test_rejects_citation_fragment_numbered(self):
        assert (
            _is_low_quality_objective(
                "1. Introduction to Arctic Policy Frameworks and International Legal Structures"
            )
            is True
        )

    def test_rejects_author_bio(self):
        assert (
            _is_low_quality_objective(
                "Andreas Østhagen * Research Fellow, Fridtjof Nansen Institute, Oslo, Norway; "
                "PhD-candidate, University of British Columbia, Vancouver, Canada"
            )
            is True
        )

    def test_rejects_inline_citation(self):
        assert (
            _is_low_quality_objective(
                '"Arctic Sovereignty and Maritime Law," Foreign Affairs, June 2023. pp. 34-56.'
            )
            is True
        )

    def test_rejects_analytical_prose(self):
        assert (
            _is_low_quality_objective(
                "However, the legal framework governing the Arctic continental shelf remains contested among coastal states."
            )
            is True
        )

    def test_rejects_this_suggests(self):
        assert (
            _is_low_quality_objective(
                "This suggests that the current trajectory of Arctic governance may lead to increased interstate friction."
            )
            is True
        )

    def test_rejects_article_title_with_colon(self):
        assert (
            _is_low_quality_objective(
                "Managing Conflict at Sea: The Case of Norway and Russia:"
            )
            is True
        )

    def test_rejects_trailing_page_number(self):
        assert (
            _is_low_quality_objective(
                "Arctic sovereignty and continental shelf claims remain unresolved 229."
            )
            is True
        )

    def test_rejects_no_policy_verb(self):
        assert (
            _is_low_quality_objective(
                "Does UNCLOS help or hinder maritime security? Flags of convenience. Examples of maritime security challenges."
            )
            is True
        )

    def test_rejects_ultra_vague_short(self):
        assert _is_low_quality_objective("Arctic governance dynamics today") is True

    def test_rejects_photo_credit(self):
        assert (
            _is_low_quality_objective(
                "PHOTO: AP/Getty Images — Norwegian Coast Guard vessel patrolling Svalbard waters"
            )
            is True
        )

    def test_accepts_valid_policy_objective(self):
        assert (
            _is_low_quality_objective(
                "Norway shall maintain sovereignty over Svalbard and ensure non-discriminatory access for signatory states."
            )
            is False
        )

    def test_accepts_will_strengthen(self):
        assert (
            _is_low_quality_objective(
                "China will strengthen survey on and research into the fishery resources in the high seas in the Arctic."
            )
            is False
        )

    def test_accepts_committed_to(self):
        assert (
            _is_low_quality_objective(
                "The United States is committed to protecting the Arctic environment and promoting responsible resource development."
            )
            is False
        )

    def test_accepts_has_established(self):
        assert (
            _is_low_quality_objective(
                "Russia has established a comprehensive strategy for developing the Northern Sea Route as a commercial transit corridor."
            )
            is False
        )

    def test_accepts_ensure_protect(self):
        assert (
            _is_low_quality_objective(
                "Canada must ensure effective monitoring and enforcement of its sovereignty claims in the Northwest Passage."
            )
            is False
        )


# ── _is_contaminated_objective ──


class TestIsContaminatedObjective:
    def test_rejects_china_objective_assigned_to_norway(self):
        assert (
            _is_contaminated_objective(
                "Norway",
                "China's policy emphasizes scientific cooperation and resource development under UNCLOS.",
            )
            is True
        )

    def test_rejects_rok_objective_assigned_to_us(self):
        assert (
            _is_contaminated_objective(
                "US",
                "The ROK government seeks to expand Arctic research and shipping route access.",
            )
            is True
        )

    def test_accepts_china_objective_about_china(self):
        assert (
            _is_contaminated_objective(
                "China",
                "China's policy emphasizes scientific cooperation and resource development under UNCLOS.",
            )
            is False
        )

    def test_accepts_norway_objective_about_norway(self):
        assert (
            _is_contaminated_objective(
                "Norway",
                "Norway shall maintain sovereignty over Svalbard and enforce fisheries protection zones.",
            )
            is False
        )

    def test_accepts_when_no_foreign_markers(self):
        assert (
            _is_contaminated_objective(
                "US",
                "The Coast Guard shall enforce maritime law in Arctic waters and support search and rescue operations.",
            )
            is False
        )

    def test_rejects_eu_objective_assigned_to_russia(self):
        assert (
            _is_contaminated_objective(
                "Russia",
                "The EU's Arctic policy emphasizes environmental protection and sustainable development.",
            )
            is True
        )
