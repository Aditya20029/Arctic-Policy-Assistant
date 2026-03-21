"""Tests for MVP #4: Blended BM25↔Vector Agreement.

Validates that:
1. Blended agreement = 0.5*J(chunk_ids) + 0.5*J(source_ids)
2. Source-level Jaccard rescues sibling-expansion disagreement
3. Diagnostics include chunk/source/blended breakdown
4. Gate behavior is correct under blended metric
5. No vec results → agreement not penalized (BM25-only mode)
"""

from app.retrievers.query_pipeline import _evidence_pre_gate


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _chunk_data_map(chunk_source_pairs: list[tuple[str, str]]) -> dict[str, dict]:
    """Build chunk_data dict from (chunk_id, source_id) pairs."""
    return {cid: {"source_id": sid} for cid, sid in chunk_source_pairs}


def _make_gate(
    bm25_ids: list[str],
    vec_ids: list[str],
    chunk_data: dict[str, dict] | None = None,
    top_rrf_threshold: float = 0.030,
    jaccard_threshold: float = 0.18,
) -> dict:
    """Convenience wrapper to call _evidence_pre_gate with minimal setup."""
    # Build fake rrf_scores — all chunks from both lists get a score
    all_cids = set(bm25_ids) | set(vec_ids)
    rrf_scores = {cid: 0.05 for cid in all_cids}  # above default threshold

    # Build sorted_merged with enough diversity (3 sources in top 5)
    sorted_merged = []
    for i, cid in enumerate(sorted(all_cids)):
        sid = "src_default"
        if chunk_data and cid in chunk_data:
            sid = chunk_data[cid]["source_id"]
        sorted_merged.append(
            {
                "chunk_id": cid,
                "source_id": sid,
                "hybrid_score": 0.05 - i * 0.0001,
            }
        )

    return _evidence_pre_gate(
        rrf_scores,
        bm25_ids,
        vec_ids,
        sorted_merged,
        top_rrf_threshold=top_rrf_threshold,
        jaccard_threshold=jaccard_threshold,
        chunk_data=chunk_data,
    )


# ---------------------------------------------------------------------------
# Tests: Blended Jaccard Computation
# ---------------------------------------------------------------------------


class TestBlendedJaccardComputation:
    """Test that blended agreement is computed correctly."""

    def test_perfect_chunk_and_source_agreement(self):
        """Identical chunk and source sets → blended = 1.0."""
        ids = [f"C{i}" for i in range(10)]
        cd = _chunk_data_map([(f"C{i}", f"S{i}") for i in range(10)])
        gate = _make_gate(ids, ids, chunk_data=cd)
        assert gate["signals"]["agreement_chunk"] == 1.0
        assert gate["signals"]["agreement_source"] == 1.0
        assert gate["signals"]["agreement_blended"] == 1.0

    def test_zero_overlap(self):
        """Completely disjoint chunk and source sets → blended = 0.0."""
        bm25 = [f"A{i}" for i in range(10)]
        vec = [f"B{i}" for i in range(10)]
        cd = _chunk_data_map(
            [(f"A{i}", f"SA{i}") for i in range(10)]
            + [(f"B{i}", f"SB{i}") for i in range(10)]
        )
        gate = _make_gate(bm25, vec, chunk_data=cd)
        assert gate["signals"]["agreement_chunk"] == 0.0
        assert gate["signals"]["agreement_source"] == 0.0
        assert gate["signals"]["agreement_blended"] == 0.0

    def test_partial_chunk_overlap(self):
        """50% chunk overlap, 50% source overlap → chunk_j = source_j."""
        # 5 shared + 5 unique each = 5/15 = 0.333
        shared = [f"C{i}" for i in range(5)]
        bm25 = shared + [f"A{i}" for i in range(5)]
        vec = shared + [f"B{i}" for i in range(5)]
        cd = _chunk_data_map(
            [(f"C{i}", f"SC{i}") for i in range(5)]
            + [(f"A{i}", f"SA{i}") for i in range(5)]
            + [(f"B{i}", f"SB{i}") for i in range(5)]
        )
        gate = _make_gate(bm25, vec, chunk_data=cd)
        j = gate["signals"]["agreement_chunk"]
        assert 0.3 <= j <= 0.35  # 5/15 ≈ 0.333

    def test_sibling_expansion_rescue(self):
        """Different chunks from SAME source → chunk_j low, source_j high, blended rescues."""
        # BM25 hits C0-C9 from sources S0-S4 (2 chunks each)
        # Vec hits C10-C19 from sources S0-S4 (2 chunks each, different chunks)
        # chunk overlap = 0, source overlap = 1.0
        bm25 = [f"C{i}" for i in range(10)]
        vec = [f"C{i}" for i in range(10, 20)]
        cd = _chunk_data_map(
            [(f"C{i}", f"S{i // 2}") for i in range(10)]
            + [(f"C{i}", f"S{(i - 10) // 2}") for i in range(10, 20)]
        )
        gate = _make_gate(bm25, vec, chunk_data=cd)
        assert gate["signals"]["agreement_chunk"] == 0.0  # no chunk overlap
        assert gate["signals"]["agreement_source"] == 1.0  # full source overlap
        assert gate["signals"]["agreement_blended"] == 0.5  # rescue!

    def test_blend_weights_are_equal(self):
        """Blended = exactly 0.5*chunk + 0.5*source."""
        # 3 shared chunks out of 10+10-3=17 → j_chunk = 3/17
        # All from same source → j_source = 1.0
        bm25 = [f"C{i}" for i in range(10)]
        vec = [f"C{i}" for i in range(7, 17)]  # C7-C16, overlap C7,C8,C9
        cd = _chunk_data_map([(f"C{i}", "S_SAME") for i in range(17)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        j_c = gate["signals"]["agreement_chunk"]
        j_s = gate["signals"]["agreement_source"]
        expected = 0.5 * j_c + 0.5 * j_s
        assert abs(gate["signals"]["agreement_blended"] - round(expected, 3)) < 0.002


class TestSourceLevelJaccard:
    """Test source-level Jaccard specifically."""

    def test_one_source_many_chunks(self):
        """All chunks from one source → source_j = 1.0 regardless of chunk overlap."""
        bm25 = ["C0", "C1", "C2"]
        vec = ["C3", "C4", "C5"]
        cd = _chunk_data_map([(f"C{i}", "S_ONLY") for i in range(6)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        assert gate["signals"]["agreement_source"] == 1.0
        assert gate["signals"]["agreement_chunk"] == 0.0

    def test_source_from_many_chunks_partial(self):
        """BM25 hits 3 sources, vec hits 2 of those + 1 new."""
        bm25 = ["A1", "B1", "C1"]
        vec = ["A2", "B2", "D1"]
        cd = _chunk_data_map(
            [
                ("A1", "SA"),
                ("A2", "SA"),  # same source
                ("B1", "SB"),
                ("B2", "SB"),  # same source
                ("C1", "SC"),
                ("D1", "SD"),
            ]
        )
        gate = _make_gate(bm25, vec, chunk_data=cd)
        # BM25 sources: {SA, SB, SC}, Vec sources: {SA, SB, SD}
        # Intersection: {SA, SB} = 2, Union: {SA, SB, SC, SD} = 4
        assert gate["signals"]["agreement_source"] == 0.5

    def test_no_chunk_data_falls_back(self):
        """Without chunk_data, source_j = 0.0 (can't resolve source_ids)."""
        bm25 = ["C0", "C1", "C2"]
        vec = ["C0", "C1", "C2"]
        gate = _make_gate(bm25, vec, chunk_data=None)
        assert gate["signals"]["agreement_chunk"] == 1.0
        assert gate["signals"]["agreement_source"] == 0.0  # can't resolve
        assert gate["signals"]["agreement_blended"] == 0.5  # 0.5*1 + 0.5*0

    def test_chunk_data_empty_dict_same_as_none(self):
        """Empty chunk_data dict → source_j = 0.0."""
        bm25 = ["C0", "C1"]
        vec = ["C0", "C1"]
        gate = _make_gate(bm25, vec, chunk_data={})
        assert gate["signals"]["agreement_source"] == 0.0


# ---------------------------------------------------------------------------
# Tests: Gate Behavior Under Blended Metric
# ---------------------------------------------------------------------------


class TestGateBehaviorBlended:
    """Test that the gate uses blended metric for insufficient decisions."""

    def test_sibling_expansion_no_longer_triggers_gate(self):
        """Sibling expansion (chunk_j=0, source_j=1.0) → blended=0.5 > threshold → gate open."""
        # Same setup as sibling_expansion_rescue but also make score weak
        bm25 = [f"C{i}" for i in range(10)]
        vec = [f"C{i}" for i in range(10, 20)]
        cd = _chunk_data_map(
            [(f"C{i}", f"S{i // 2}") for i in range(10)]
            + [(f"C{i}", f"S{(i - 10) // 2}") for i in range(10, 20)]
        )
        all_cids = set(bm25) | set(vec)
        rrf_scores = {cid: 0.025 for cid in all_cids}  # below threshold → score_weak
        sorted_merged = [
            {"chunk_id": cid, "source_id": cd[cid]["source_id"], "hybrid_score": 0.025}
            for cid in sorted(all_cids)
        ]

        gate = _evidence_pre_gate(
            rrf_scores,
            bm25,
            vec,
            sorted_merged,
            top_rrf_threshold=0.030,
            jaccard_threshold=0.18,
            chunk_data=cd,
        )
        # blended = 0.5 > 0.18 → agreement NOT weak → insufficient requires both
        # score_weak=True but agreement_weak=False
        # diversity: lots of sources in top 5 → diversity_weak=False
        # insufficient = True AND (False OR False) = False
        assert not gate["insufficient"]

    def test_truly_disagreeing_retrievers_triggers_gate(self):
        """Completely disjoint chunks AND sources + weak score → gate fires."""
        bm25 = [f"A{i}" for i in range(10)]
        vec = [f"B{i}" for i in range(10)]
        cd = _chunk_data_map(
            [(f"A{i}", f"SA{i}") for i in range(10)]
            + [(f"B{i}", f"SB{i}") for i in range(10)]
        )
        all_cids = set(bm25) | set(vec)
        rrf_scores = {cid: 0.025 for cid in all_cids}  # weak
        # Only 1 source in top5 to also trigger diversity_weak
        sorted_merged = [
            {"chunk_id": cid, "source_id": "SA0", "hybrid_score": 0.025 - i * 0.0001}
            for i, cid in enumerate(sorted(all_cids))
        ]

        gate = _evidence_pre_gate(
            rrf_scores,
            bm25,
            vec,
            sorted_merged,
            top_rrf_threshold=0.030,
            jaccard_threshold=0.18,
            chunk_data=cd,
        )
        assert gate["insufficient"]
        assert gate["signals"]["agreement_blended"] == 0.0
        assert gate["signals"]["agreement_weak"]

    def test_strong_score_overrides_low_agreement(self):
        """High top score → not insufficient even with zero agreement."""
        bm25 = [f"A{i}" for i in range(10)]
        vec = [f"B{i}" for i in range(10)]
        cd = _chunk_data_map(
            [(f"A{i}", f"SA{i}") for i in range(10)]
            + [(f"B{i}", f"SB{i}") for i in range(10)]
        )
        all_cids = set(bm25) | set(vec)
        rrf_scores = {cid: 0.05 for cid in all_cids}  # above threshold → NOT weak

        sorted_merged = [
            {"chunk_id": cid, "source_id": cd[cid]["source_id"], "hybrid_score": 0.05}
            for cid in sorted(all_cids)
        ]

        gate = _evidence_pre_gate(
            rrf_scores,
            bm25,
            vec,
            sorted_merged,
            top_rrf_threshold=0.030,
            jaccard_threshold=0.18,
            chunk_data=cd,
        )
        # score_weak=False → insufficient = False AND ... = False
        assert not gate["insufficient"]
        assert gate["signals"]["agreement_blended"] == 0.0  # still zero


class TestBM25OnlyMode:
    """Test that agreement doesn't penalize when vec search is absent."""

    def test_no_vec_results_agreement_not_weak(self):
        """Empty vec_ids → agreement_weak=False, agreement_available=False."""
        bm25 = [f"C{i}" for i in range(5)]
        cd = _chunk_data_map([(f"C{i}", f"S{i}") for i in range(5)])
        rrf_scores = {cid: 0.025 for cid in bm25}  # weak score
        sorted_merged = [
            {"chunk_id": cid, "source_id": cd[cid]["source_id"], "hybrid_score": 0.025}
            for cid in bm25
        ]

        gate = _evidence_pre_gate(
            rrf_scores,
            bm25,
            [],
            sorted_merged,
            top_rrf_threshold=0.030,
            jaccard_threshold=0.18,
            chunk_data=cd,
        )
        assert not gate["signals"]["agreement_available"]
        assert not gate["signals"]["agreement_weak"]
        assert gate["signals"]["agreement_blended"] == 0.0

    def test_empty_vec_ids_blended_is_zero(self):
        """Blended = 0.0 when no vec results (by definition)."""
        bm25 = ["C0", "C1", "C2"]
        gate = _make_gate(bm25, [], chunk_data=None)
        assert gate["signals"]["agreement_chunk"] == 0.0
        assert gate["signals"]["agreement_source"] == 0.0
        assert gate["signals"]["agreement_blended"] == 0.0


# ---------------------------------------------------------------------------
# Tests: Diagnostics
# ---------------------------------------------------------------------------


class TestBlendedDiagnostics:
    """Test that diagnostics include chunk/source/blended breakdown."""

    def test_all_agreement_fields_present(self):
        """Gate signals include chunk, source, blended, availability, and set sizes."""
        gate = _make_gate(["C0"], ["C0"], chunk_data=_chunk_data_map([("C0", "S0")]))
        signals = gate["signals"]
        assert "agreement_chunk" in signals
        assert "agreement_source" in signals
        assert "agreement_blended" in signals
        assert "agreement_chunk_available" in signals
        assert "agreement_source_available" in signals
        assert "agreement_available" in signals  # legacy compat
        assert "agreement_weak" in signals
        assert "agreement_chunk_set_sizes" in signals
        assert "agreement_source_set_sizes" in signals

    def test_availability_flags(self):
        """chunk_available reflects vec_set, source_available reflects chunk_data."""
        cd = _chunk_data_map([("C0", "S0")])
        # Both available
        gate = _make_gate(["C0"], ["C0"], chunk_data=cd)
        assert gate["signals"]["agreement_chunk_available"] is True
        assert gate["signals"]["agreement_source_available"] is True

        # No vec → chunk not available
        gate2 = _make_gate(["C0"], [], chunk_data=cd)
        assert gate2["signals"]["agreement_chunk_available"] is False

        # No chunk_data → source not available
        gate3 = _make_gate(["C0"], ["C0"], chunk_data=None)
        assert gate3["signals"]["agreement_source_available"] is False

    def test_set_sizes_correct(self):
        """Set sizes reflect actual number of unique IDs used (capped at 10)."""
        bm25 = [f"C{i}" for i in range(8)]
        vec = [f"C{i}" for i in range(5, 12)]  # 7 items
        cd = _chunk_data_map([(f"C{i}", f"S{i % 4}") for i in range(12)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        chunk_sizes = gate["signals"]["agreement_chunk_set_sizes"]
        assert chunk_sizes["bm25"] == 8
        assert chunk_sizes["vec"] == 7

        source_sizes = gate["signals"]["agreement_source_set_sizes"]
        # bm25 sources: S0,S1,S2,S3 (C0-C7 % 4), vec sources: S1,S2,S3,S0 (C5-C11 % 4)
        assert source_sizes["bm25"] == 4
        assert source_sizes["vec"] == 4

    def test_agreement_values_are_rounded(self):
        """All agreement values are rounded to 3 decimal places."""
        bm25 = [f"C{i}" for i in range(10)]
        vec = [f"C{i}" for i in range(7, 17)]
        cd = _chunk_data_map([(f"C{i}", f"S{i % 5}") for i in range(17)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        signals = gate["signals"]
        for key in ["agreement_chunk", "agreement_source", "agreement_blended"]:
            val_str = str(signals[key])
            if "." in val_str:
                decimals = len(val_str.split(".")[1])
                assert decimals <= 3, f"{key} has {decimals} decimals: {signals[key]}"

    def test_bm25_vec_jaccard_equals_blended(self):
        """Legacy bm25_vec_jaccard field matches agreement_blended."""
        bm25 = [f"C{i}" for i in range(5)]
        vec = [f"C{i}" for i in range(3, 8)]
        cd = _chunk_data_map([(f"C{i}", f"S{i}") for i in range(8)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        assert (
            gate["signals"]["bm25_vec_jaccard"] == gate["signals"]["agreement_blended"]
        )

    def test_only_top_10_used_for_jaccard(self):
        """Only first 10 IDs from each list are used for Jaccard."""
        # 15 IDs each, only first 10 count
        bm25 = [f"C{i}" for i in range(15)]
        vec = [f"C{i}" for i in range(15)]
        cd = _chunk_data_map([(f"C{i}", f"S{i}") for i in range(15)])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        # First 10 are identical → j_chunk = 1.0
        assert gate["signals"]["agreement_chunk"] == 1.0


class TestEdgeCases:
    """Edge cases for blended agreement."""

    def test_single_chunk_perfect_agreement(self):
        """Single chunk in both lists → perfect agreement."""
        cd = _chunk_data_map([("C0", "S0")])
        gate = _make_gate(["C0"], ["C0"], chunk_data=cd)
        assert gate["signals"]["agreement_chunk"] == 1.0
        assert gate["signals"]["agreement_source"] == 1.0
        assert gate["signals"]["agreement_blended"] == 1.0

    def test_empty_bm25_and_vec(self):
        """Empty both lists → gate fires with no_results."""
        gate = _evidence_pre_gate({}, [], [], [])
        assert gate["insufficient"]
        assert gate["reason"] == "no_results"

    def test_chunk_data_missing_some_chunks(self):
        """chunk_data doesn't have all chunks → gracefully skips missing ones."""
        bm25 = ["C0", "C1", "C2"]
        vec = ["C0", "C1", "C3"]
        # Only C0 and C1 in chunk_data
        cd = _chunk_data_map([("C0", "S0"), ("C1", "S1")])
        gate = _make_gate(bm25, vec, chunk_data=cd)
        # source sets: bm25={S0, S1}, vec={S0, S1} → j_source = 1.0
        assert gate["signals"]["agreement_source"] == 1.0
