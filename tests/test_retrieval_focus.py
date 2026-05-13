from app.analysis.query_intent import classify_query_intent
from app.evidence import Chunk, EvidencePack, Source
from app.pipeline.helpers import (
    build_search_query,
    prepare_objectives_by_country,
    rank_evidence_for_country,
)
from app.retrievers.objectives_sqlite import Objective
from app.retrievers.objectives_sqlite import (
    _condense_objective_query,
    _score_objective_against_query,
)


def _pack() -> EvidencePack:
    return EvidencePack(
        sources=[
            Source(
                source_id="S1",
                title="Norway source",
                canonical_url="https://example.com/norway",
                tier="curated",
                publisher_country="Norway",
                source_perspective="official_primary",
            )
        ],
        chunks=[
            Chunk(
                source_id="S1",
                chunk_id="S1:C1",
                text="Norway applies fisheries rules in the Svalbard fisheries protection zone.",
                location={"type": "html"},
                heading="Fisheries enforcement",
            )
        ],
        diagnostics={},
    )


def test_build_search_query_includes_target_location_and_instrument():
    result = build_search_query(
        "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone.",
        [
            {
                "actor": "Norway",
                "action": "detains and boards",
                "target": "Spanish fishing vessel",
                "location": "Svalbard fisheries protection zone",
                "instrument": "Svalbard Treaty / fisheries regulations",
            },
            {"action": "ignored second action details"},
            {"action": "ignored third action details"},
            {"action": "must not appear"},
        ],
    )

    assert "Spanish fishing vessel" in result
    assert "Svalbard fisheries protection zone" in result
    assert "Svalbard Treaty / fisheries regulations" in result
    assert "must not appear" not in result


def test_condense_objective_query_keeps_high_signal_enforcement_terms():
    focused = _condense_objective_query(
        "Norwegian authorities detain a Spanish-flagged fishing vessel inside the "
        "Svalbard fisheries protection zone on suspicion of exceeding catch quotas "
        "and Spain may initiate a consular response."
    )

    assert "fisheries protection zone" in focused
    assert "svalbard" in focused
    assert "detention boarding inspection" in focused
    assert "consular diplomatic flag state" in focused
    assert "spain spanish" in focused


def test_score_objective_against_query_penalizes_sami_and_rewards_fisheries():
    focused = _condense_objective_query(
        "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone."
    )

    fisheries_score = _score_objective_against_query(
        "Norway shall enforce fisheries quotas and boarding authorities in the Svalbard fisheries protection zone.",
        "Norwegian Coast Guard",
        focused,
    )
    sami_score = _score_objective_against_query(
        "Consultations shall be conducted with the Sami Parliament and affected indigenous user interests.",
        "Sámediggi",
        focused,
    )

    assert fisheries_score > sami_score


def test_rank_evidence_for_country_prefers_scenario_specific_enforcement_chunk():
    evidence = [
        {
            "source_id": "C1",
            "text": "Norway's Arctic policy emphasizes Barents cooperation and regional development.",
            "publisher_country": "Norway",
            "heading": "Arctic policy",
        },
        {
            "source_id": "C2",
            "text": "Norwegian authorities detained a trawler in the Svalbard fisheries protection zone for quota violations.",
            "publisher_country": "Norway",
            "heading": "Fisheries enforcement",
        },
    ]

    ranked = rank_evidence_for_country(
        "Norway",
        evidence,
        scenario_summary=(
            "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone "
            "for violating catch quotas."
        ),
        actions=[
            {
                "actor": "Norway",
                "action": "detains and boards",
                "target": "Spanish fishing vessel",
                "location": "Svalbard fisheries protection zone",
            }
        ],
    )

    assert ranked[0]["source_id"] == "C2"


def test_prepare_objectives_by_country_prefers_scenario_local_objectives():
    objectives = [
        Objective(
            objective_id="obj_generic",
            country="Norway",
            agency="Ministry of Foreign Affairs",
            objective_text="Norway will strengthen Barents cooperation and regional environmental dialogue.",
            source_id="S1",
            chunk_id="S1:C1",
            location="Norway",
        ),
        Objective(
            objective_id="obj_sami",
            country="Norway",
            agency="Sámediggi",
            objective_text="Consultations shall be conducted with the Sami Parliament and affected indigenous user interests.",
            source_id="S1",
            chunk_id="S1:C1",
            location="Norway",
        ),
        Objective(
            objective_id="obj_fisheries",
            country="Norway",
            agency="Norwegian Coast Guard",
            objective_text="Norway shall enforce fisheries quotas and boarding authorities in the Svalbard fisheries protection zone.",
            source_id="S1",
            chunk_id="S1:C1",
            location="Svalbard fisheries protection zone",
        ),
    ]

    _, _, by_country = prepare_objectives_by_country(
        objectives,
        _pack(),
        scenario_summary=(
            "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone "
            "for violating catch quotas."
        ),
        actions=[
            {
                "actor": "Norway",
                "action": "detains and boards",
                "target": "Spanish fishing vessel",
                "location": "Svalbard fisheries protection zone",
            }
        ],
    )

    assert by_country["Norway"][0]["objective_id"] == "obj_fisheries"


def test_prepare_objectives_by_country_adds_clean_objective_labels():
    objectives = [
        Objective(
            objective_id="obj_article",
            country="Norway",
            agency="Norwegian Coast Guard",
            objective_text=(
                "Managing Conflict at Sea: The Case of Norway and Russia in the Svalbard Zone "
                "Andreas Osthagen * Research Fellow, Fridtjof Nansen Institute, Oslo, Norway; "
                "PhD-candidate, University of British Columbia. Abstract In 1977, Norway "
                "established a maritime Fisheries Protection Zone (FPZ) around Svalbard, yet "
                "avoided claiming an outright Exclusive Economic Zone (EEZ)."
            ),
            source_id="S1",
            chunk_id="S1:C1",
            location="Svalbard",
        )
    ]

    _, _, by_country = prepare_objectives_by_country(
        objectives,
        _pack(),
        scenario_summary=(
            "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone."
        ),
        actions=[
            {
                "actor": "Norway",
                "action": "detains and boards",
                "target": "Spanish fishing vessel",
                "location": "Svalbard fisheries protection zone",
            }
        ],
    )

    objective = next(o for o in by_country["Norway"] if o["objective_id"] == "obj_article")
    assert "objective_label" in objective
    assert "Research Fellow" not in objective["objective_label"]
    assert "PhD" not in objective["objective_label"]
    assert "Fisheries Protection Zone" in objective["objective_label"]
    assert objective["objective_text_raw"] == objectives[0].objective_text


def test_query_intent_detects_country_in_action_target():
    result = classify_query_intent(
        "Norway detains a foreign fishing vessel near Svalbard.",
        actions=[
            {
                "actor": "Norway",
                "action": "detains",
                "target": "Spanish fishing vessel",
                "location": "Svalbard fisheries protection zone",
            }
        ],
    )

    assert "Norway" in result.detected_countries
    assert "Spain" in result.detected_countries
