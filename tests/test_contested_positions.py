"""Tests for the contested_positions overlay (trigger + sanitization)."""

from __future__ import annotations

from app.llm.contested_positions import (
    needs_contested_overlay,
    sanitize_contested_positions,
)


# ── Trigger detection ─────────────────────────────────────────────────────────


def test_trigger_fires_on_article_234_keyword():
    summary = "Russian authorities cite UNCLOS Article 234 to require icebreaker escort."
    assert needs_contested_overlay(summary, [], None) is True


def test_trigger_fires_on_nsr_keyword():
    summary = "A US-flagged tanker plans transit of the Northern Sea Route."
    assert needs_contested_overlay(summary, [], None) is True


def test_trigger_fires_on_freedom_of_navigation():
    summary = "The Navy is considering a freedom of navigation operation."
    assert needs_contested_overlay(summary, [], None) is True


def test_trigger_fires_on_baseline_dispute():
    summary = "The dispute centers on whether the straight baseline is lawful."
    assert needs_contested_overlay(summary, [], None) is True


def test_trigger_fires_on_action_text():
    actions = [
        {"actor": "Norway", "action": "Issue protest re innocent passage", "domain": "maritime"}
    ]
    assert needs_contested_overlay("scenario about the Arctic", actions, None) is True


def test_trigger_fires_on_contested_authority_status():
    report = {
        "bluf": "Standard maritime question.",
        "authorities_and_constraints": [
            {"authority": "UNCLOS Art. 234", "status": "contested", "applies_because": "...", "constraint": "..."},
        ],
    }
    # Even without keywords in scenario, contested-status authority triggers it.
    assert needs_contested_overlay("a routine vessel transit", [], report) is True


def test_trigger_fires_on_emerging_authority_status():
    report = {
        "authorities_and_constraints": [
            {"authority": "Customary law on cyber sovereignty", "status": "emerging",
             "applies_because": "...", "constraint": "..."},
        ],
    }
    assert needs_contested_overlay("a benign scenario", [], report) is True


def test_trigger_does_not_fire_on_routine_factual_scenario():
    summary = "A research vessel requests a port call in Tromsø for refueling."
    actions = [{"actor": "USA", "action": "Request port call", "domain": "logistics"}]
    report = {
        "bluf": "Port-state authority is settled.",
        "authorities_and_constraints": [
            {"authority": "Norwegian Ports Act", "status": "established",
             "applies_because": "...", "constraint": "..."},
        ],
    }
    assert needs_contested_overlay(summary, actions, report) is False


def test_trigger_does_not_fire_on_empty_inputs():
    assert needs_contested_overlay("", [], {}) is False
    assert needs_contested_overlay("", None, None) is False


def test_trigger_picks_up_keywords_in_bluf():
    summary = "Routine domain awareness."
    report = {"bluf": "The case turns on Art. 234 scope.", "executive_summary": ""}
    assert needs_contested_overlay(summary, [], report) is True


# ── Sanitization ──────────────────────────────────────────────────────────────


def test_sanitize_strips_urls_and_internal_ids():
    raw = [
        {
            "issue": "Authority over NSR transit https://example.gov/page",
            "actor_positions": [
                {
                    "actor": "Russia",
                    "position": "Russia may argue domestic NSR law applies. ea_5 supports this.",
                    "legal_basis": ["UNCLOS Art. 234"],
                    "weakness": "Art. 234 is limited to ice-covered areas.",
                    "evidence_ids": ["C001"],
                },
                {
                    "actor": "U.S.",
                    "position": "The U.S. may argue freedom of navigation. http://nav.mil/x",
                    "legal_basis": ["UNCLOS Art. 87"],
                    "weakness": "Depends on coordinates.",
                    "evidence_ids": ["C002"],
                },
            ],
            "decision_triggers": ["route coordinates"],
            "operational_effect": "Avoid conceding Russia's broad theory.",
        }
    ]
    out = sanitize_contested_positions(raw, ["C001", "C002"])
    assert len(out) == 1
    cp = out[0]
    assert "https://" not in cp["issue"]
    assert "ea_5" not in cp["actor_positions"][0]["position"]
    assert "http://" not in cp["actor_positions"][1]["position"]


def test_sanitize_filters_phantom_evidence_ids():
    raw = [
        {
            "issue": "Test",
            "actor_positions": [
                {"actor": "A", "position": "A says X.", "legal_basis": [],
                 "weakness": "weak", "evidence_ids": ["C001", "PHANTOM_99"]},
                {"actor": "B", "position": "B says Y.", "legal_basis": [],
                 "weakness": "weak", "evidence_ids": ["PHANTOM_42"]},
            ],
            "decision_triggers": ["t1", "t2"],
            "operational_effect": "...",
        }
    ]
    out = sanitize_contested_positions(raw, ["C001"])
    assert out[0]["actor_positions"][0]["evidence_ids"] == ["C001"]
    assert out[0]["actor_positions"][1]["evidence_ids"] == []


def test_sanitize_drops_single_actor_entries():
    raw = [
        {
            "issue": "Bogus single-actor 'contested' entry",
            "actor_positions": [
                {"actor": "Only-One", "position": "P", "legal_basis": [],
                 "weakness": "w", "evidence_ids": []}
            ],
            "decision_triggers": ["x"],
            "operational_effect": "...",
        }
    ]
    out = sanitize_contested_positions(raw, [])
    assert out == []


def test_sanitize_drops_empty_actor_or_position():
    raw = [
        {
            "issue": "Real issue",
            "actor_positions": [
                {"actor": "Russia", "position": "Russia may argue ...",
                 "legal_basis": ["UNCLOS Art. 234"],
                 "weakness": "scope-limited", "evidence_ids": []},
                {"actor": "", "position": "no actor name",
                 "legal_basis": [], "weakness": "", "evidence_ids": []},
                {"actor": "U.S.", "position": "",
                 "legal_basis": [], "weakness": "", "evidence_ids": []},
            ],
            "decision_triggers": ["a", "b"],
            "operational_effect": "...",
        }
    ]
    out = sanitize_contested_positions(raw, [])
    # Only Russia survives → less than 2 actors → entry dropped entirely.
    assert out == []


def test_sanitize_handles_none_and_empty():
    assert sanitize_contested_positions(None, []) == []
    assert sanitize_contested_positions([], []) == []
    assert sanitize_contested_positions([{}], []) == []


def test_sanitize_keeps_valid_two_actor_entry():
    raw = [
        {
            "issue": "Authority to regulate NSR transit",
            "actor_positions": [
                {"actor": "Russia", "position": "Russia may argue Art. 234 permits permits.",
                 "legal_basis": ["UNCLOS Art. 234", "Russian NSR domestic law"],
                 "weakness": "Limited to pollution-prevention.",
                 "evidence_ids": ["C001"]},
                {"actor": "U.S./NATO",
                 "position": "NATO may argue requirements exceed coastal-state authority.",
                 "legal_basis": ["UNCLOS Art. 87"],
                 "weakness": "Depends on baseline status.",
                 "evidence_ids": ["C002"]},
            ],
            "decision_triggers": ["route", "ice", "baseline"],
            "operational_effect": "Avoid conceding Russia's broad theory.",
        }
    ]
    out = sanitize_contested_positions(raw, ["C001", "C002"])
    assert len(out) == 1
    assert len(out[0]["actor_positions"]) == 2
    assert out[0]["actor_positions"][0]["evidence_ids"] == ["C001"]
    assert out[0]["decision_triggers"] == ["route", "ice", "baseline"]
