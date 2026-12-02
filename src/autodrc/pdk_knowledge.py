"""Load external PDK reference data and select rules for DRC observations.

This module does not execute DRC, modify geometry or contact the LLM.
Rule descriptions are engineering guidance, not an alternative DRC engine.
"""

import hashlib
import json
import re
from pathlib import Path


def load_knowledge(path):
    """Load and validate a JSON file once per run; retain its fingerprint."""
    path = Path(path).expanduser().resolve()
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Unsupported PDK knowledge schema (expected version 1)")

    # Validate the minimal contract shared by all PDK knowledge files.
    for field in ("pdk", "scope", "reference_status"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ValueError(f"Missing PDK field: {field}")
    layers = data.get("layers")
    rules = data.get("rules")
    if (
        not isinstance(layers, dict)
        or not layers
        or not isinstance(rules, dict)
        or not rules
    ):
        raise ValueError("PDK knowledge requires nonempty layers and rules objects")
    for layer, spec in layers.items():
        if not isinstance(spec, str) or not re.fullmatch(r"\d+/\d+", spec):
            raise ValueError(f"Invalid GDS layer mapping: {layer}")
    for rule_id, rule in rules.items():
        if not isinstance(rule, dict) or not isinstance(rule.get("description"), str):
            raise ValueError(f"Invalid description for rule {rule_id}")
        names = rule.get("layers")
        if (
            not isinstance(names, list)
            or not names
            or any(name not in layers for name in names)
        ):
            raise ValueError(f"Unknown or missing layers for rule {rule_id}")
        if not isinstance(rule.get("constraints"), list) or not rule["constraints"]:
            raise ValueError(f"Missing constraints for rule {rule_id}")
    expected = data.get("verified_deck_sha256")
    if expected is not None and (
        not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected)
    ):
        raise ValueError(
            "verified_deck_sha256 must be null or a lowercase SHA-256 digest"
        )
    data["knowledge_sha256"] = hashlib.sha256(raw).hexdigest()
    return data


def startup_context(knowledge):
    """Return only the compact layer map and guidance, not all rule definitions."""
    context = {
        "pdk": knowledge["pdk"],
        "layers": knowledge["layers"],
        "scope": knowledge["scope"],
        "reference_status": knowledge["reference_status"],
    }
    return (
        "\nPDK reference data: "
        + json.dumps(context, separators=(",", ":"))
        + "\nUse these named GDS layers instead of guessing. Python attaches selected "
        "rule definitions to DRC observations; previously supplied rules remain in history. "
        "Respect units, conditions and applicability. Missing entries are unknown, not permission "
        "to invent a threshold. This is a partial engineering reference, not a DRC engine. "
        "The configured executable deck is authoritative. Do not assume that satisfying these "
        "reference constraints guarantees a valid repair."
    )


def normalize_rule_id(value):
    """Remove one pair of surrounding KLayout category quotes; no fuzzy matching."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def select_rules(knowledge, observation, provided_rules):
    """Select exact violated IDs and rules sharing their physical layer names.

    Use all nonzero summary categories, not just the capped marker list.
    Return newly selected definitions and IDs already in conversation history.
    Do not mutate the supplied set: the caller commits IDs only after delivery.
    Relationships are metadata for future expansion, not recursive retrieval.
    """
    # The operator can pin a digest only AFTER checking the actual installed deck.
    expected = knowledge.get("verified_deck_sha256")
    actual = observation.get("deck_sha256")
    if expected is None:
        status = "installed_deck_unverified"
    elif expected == actual:
        status = "operator_verified_deck_digest_matches"
    else:
        # Preserve the DRC observation but withhold mismatched reference rules.
        return {
            "deck_status": "digest_mismatch_or_missing",
            "new_rules": {},
            "warning": "Configured deck differs from the verified knowledge file; do not rely on previously supplied rule values.",
        }

    violated = set()
    for category in observation.get("rdb_summary", {}).get("categories", []):
        name = category.get("name")
        if isinstance(name, str) and category.get("count", 0) > 0:
            violated.add(normalize_rule_id(name))
    for marker in observation.get("rdb_markers", {}).get("markers", []):
        name = marker.get("category")
        if isinstance(name, str):
            violated.add(normalize_rule_id(name))

    # Exact lookup gives the seed layers. Unknown IDs are explicitly reported.
    rules = knowledge["rules"]
    known = violated.intersection(rules)
    layers = {layer for rule_id in known for layer in rules[rule_id]["layers"]}
    selected = {
        rule_id
        for rule_id, rule in rules.items()
        if layers.intersection(rule["layers"])
    }

    # Keep violated definitions first, then related ones in deterministic order.
    ordered = sorted(known) + sorted(selected - known)
    new_rules = {
        rule_id: rules[rule_id] for rule_id in ordered if rule_id not in provided_rules
    }
    return {
        "deck_status": status,
        "violated_rule_ids": sorted(known),
        "unknown_rule_ids": sorted(violated - known),
        "involved_layers": sorted(layers),
        "previously_provided_rule_ids": sorted(selected.intersection(provided_rules)),
        "new_rules": new_rules,
    }
