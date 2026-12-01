"""The reviewed V1 tool surface is preserved unchanged."""

from __future__ import annotations

import pytest

from app.autodrc import tools


def test_allowlist_shape_is_the_reviewed_v1_surface() -> None:
    assert len(tools.TOOL_MAP) == 28
    assert len(tools.READ_TOOLS) == 20
    assert len(tools.WRITE_TOOLS) == 7
    assert tools.VIRTUAL_TOOLS == frozenset({"run_full_drc"})
    assert set(tools.TOOL_PARAMETERS) == set(tools.TOOL_MAP)


def test_full_drc_is_virtual_and_has_no_code_parameter() -> None:
    schema = tools.TOOL_PARAMETERS["run_full_drc"]

    assert schema == {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }
    assert "code" not in schema["properties"]


def test_validation_rejects_unknown_tools_and_extra_arguments() -> None:
    with pytest.raises(ValueError, match="Unknown tool"):
        tools.validate_arguments("drc.run", {})

    with pytest.raises(ValueError, match="inspect_layout"):
        tools.validate_arguments("inspect_layout", {"code": "anything"})


def test_validation_enforces_bounded_edit_selectors() -> None:
    with pytest.raises(ValueError, match="exactly one of"):
        tools.validate_arguments(
            "insert_box",
            {
                "cell": "TOP",
                "layer": 68,
                "datatype": 20,
                "bbox_um": [0, 0, 1, 1],
                "bbox_dbu": [0, 0, 100, 100],
            },
        )

    with pytest.raises(ValueError, match="positive area"):
        tools.validate_arguments(
            "insert_box",
            {
                "cell": "TOP",
                "layer": 68,
                "datatype": 20,
                "bbox_dbu": [10, 10, 0, 0],
            },
        )

    validated = tools.validate_arguments(
        "delete_shapes",
        {"cell": "TOP", "layers": ["68/20"], "bbox_dbu": [0, 0, 10, 10]},
    )
    assert validated["limit"] == 5


def test_redaction_removes_path_keys_without_changing_geometry() -> None:
    value = {
        "file": "/home/person/design.gds",
        "nested": {"path": "/tmp/report.lyrdb", "layer": "68/20"},
        "bbox": [0, 0, 10, 10],
    }

    redacted = tools.redact_paths(value)

    assert "file" not in redacted
    assert "path" not in redacted["nested"]
    assert redacted["nested"]["layer"] == "68/20"
    assert redacted["bbox"] == [0, 0, 10, 10]
