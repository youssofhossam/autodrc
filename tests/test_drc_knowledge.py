"""PDK knowledge loading and rule selection stay on the documented contract."""

from __future__ import annotations

from app import PROJECT_ROOT
from app.drc import pdk_knowledge


def test_repository_knowledge_file_loads() -> None:
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")

    assert knowledge["schema_version"] == 1
    assert knowledge["pdk"] == "sky130"
    assert len(knowledge["rules"]) == 77
    assert len(knowledge["layers"]) == 12
    assert len(knowledge["knowledge_sha256"]) == 64


def test_startup_context_is_compact_and_names_layers() -> None:
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")

    context = pdk_knowledge.startup_context(knowledge)

    assert "PDK reference data" in context
    assert '"met1":"68/20"' in context
    assert "m1.1" not in context


def test_rule_selection_returns_violated_and_related_rules() -> None:
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")
    observation = {
        "deck_sha256": "a" * 64,
        "rdb_summary": {
            "categories": [{"name": "m1.1", "count": 2}],
        },
        "rdb_markers": {"markers": []},
    }

    selected = pdk_knowledge.select_rules(knowledge, observation, set())

    assert selected["deck_status"] == "installed_deck_unverified"
    assert selected["violated_rule_ids"] == ["m1.1"]
    assert "m1.1" in selected["new_rules"]
    assert "met1" in selected["involved_layers"]

    again = pdk_knowledge.select_rules(knowledge, observation, {"m1.1"})
    assert "m1.1" not in again["new_rules"]
    assert "m1.1" in again["previously_provided_rule_ids"]


def test_digest_mismatch_withholds_reference_rules() -> None:
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")
    knowledge["verified_deck_sha256"] = "b" * 64
    observation = {
        "deck_sha256": "a" * 64,
        "rdb_summary": {"categories": [{"name": "m1.1", "count": 1}]},
        "rdb_markers": {"markers": []},
    }

    selected = pdk_knowledge.select_rules(knowledge, observation, set())

    assert selected["deck_status"] == "digest_mismatch_or_missing"
    assert selected["new_rules"] == {}
    assert "warning" in selected
