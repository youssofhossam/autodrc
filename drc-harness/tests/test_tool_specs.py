from __future__ import annotations

from app.llm.schema import build_specs, build_tool_set, sanitize_function_name
from app.mcp_client.client import MCPTool
from tests.conftest import make_tool


def test_function_names_are_sanitized_and_unique() -> None:
    tools = [
        MCPTool(
            server="one",
            name="klink.find_tools",
            description="Find tools.",
            input_schema={"type": "object", "properties": {}},
        ),
        MCPTool(
            server="two",
            name="find_tools",
            description="Also find tools.",
            input_schema={"type": "object", "properties": {}},
        ),
        MCPTool(
            server="one",
            name="9 weird-name!",
            description="Odd name.",
            input_schema={"type": "object", "properties": {}},
        ),
    ]

    tool_set = build_tool_set(tools)
    names = [spec.name for spec in tool_set.specs]

    assert names[0] == "klink_find_tools"
    assert len(set(names)) == len(names)
    assert tool_set.resolve("klink_find_tools") is tools[0]
    assert tool_set.resolve("find_tools") is tools[1]
    assert names[2].startswith("_9_weird_name")
    assert all(len(name) <= 64 for name in names)


def test_sanitize_function_name_edge_cases() -> None:
    assert sanitize_function_name("klink.find_tools") == "klink_find_tools"
    assert sanitize_function_name("") == "tool"
    assert sanitize_function_name("123") == "_123"
    assert sanitize_function_name("!!!") == "tool"
    assert len(sanitize_function_name("x" * 100)) == 64


def test_schema_is_passed_through_unchanged() -> None:
    schema = {"type": "object", "properties": {}}

    tool_set = build_tool_set([make_tool("ping", schema=schema)])

    assert tool_set.specs[0].parameters == schema


def test_tool_description_includes_server_name() -> None:
    tool_set = build_tool_set([make_tool("ping", server="my-server")])

    assert tool_set.specs[0].description.startswith("[MCP server: my-server]")


def test_build_specs_maps_names_to_the_original_tools() -> None:
    tools = [make_tool("alpha"), make_tool("beta")]
    specs, by_name = build_specs(tools)

    assert [spec.name for spec in specs] == ["alpha", "beta"]
    assert by_name == {"alpha": tools[0], "beta": tools[1]}
