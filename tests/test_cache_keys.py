from app.cache_keys import make_cache_key


def test_cache_key_changes_with_confirmed_summary_edits():
    base = dict(
        scenario_text="Russia announces an Arctic transit rule.",
        countries=["Russia", "Norway"],
        use_web=True,
        risk_profile="balanced",
        corpus_version=1,
        actions=[{"actor": "Russia", "action": "announces transit rule"}],
    )

    key_a = make_cache_key(**base, scenario_summary="Russia announces a transit rule.")
    key_b = make_cache_key(**base, scenario_summary="Russia announces a fee rule.")

    assert key_a != key_b


def test_cache_key_changes_with_confirmed_action_edits():
    base = dict(
        scenario_text="Russia announces an Arctic transit rule.",
        scenario_summary="Russia announces a transit rule.",
        countries=["Russia", "Norway"],
        use_web=True,
        risk_profile="balanced",
        corpus_version=1,
    )

    key_a = make_cache_key(
        **base,
        actions=[{"actor": "Russia", "action": "requires permits"}],
    )
    key_b = make_cache_key(
        **base,
        actions=[{"actor": "Russia", "action": "requires pilotage fees"}],
    )

    assert key_a != key_b


def test_cache_key_changes_with_corpus_version():
    base = dict(
        scenario_text="US conducts an Arctic FONOP.",
        scenario_summary="US conducts an Arctic FONOP.",
        countries=["US", "Russia"],
        use_web=False,
        risk_profile="balanced",
        actions=[{"actor": "US", "action": "conducts FONOP"}],
    )

    assert make_cache_key(**base, corpus_version=1) != make_cache_key(
        **base, corpus_version=2
    )
