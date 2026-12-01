"""Build provider tool specs from MCP tools.

MCP tools describe their arguments with JSON Schema. The OpenAI-compatible
APIs used by the application accept that schema directly, so this module only
sanitizes and de-duplicates function names and prefixes descriptions with the
server name.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from autodrc.app.mcp_client.client import MCPTool

_MAX_FUNCTION_NAME = 64
_NAME_INVALID = re.compile(r"[^A-Za-z0-9_]")


@dataclass(frozen=True)
class ToolSpec:
    """A provider-neutral function declaration for one MCP tool.

    Names are already sanitized and unique. `parameters` is the original MCP
    JSON Schema, passed to the endpoint unchanged.
    """

    name: str
    description: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True)
class ToolSet:
    """Function specs plus the mapping back to the original MCP tools."""

    mcp_tools: tuple[MCPTool, ...]
    specs: tuple[ToolSpec, ...]
    by_function_name: Mapping[str, MCPTool]

    def resolve(self, function_name: str) -> MCPTool | None:
        """Find the MCP tool the model referred to, or None if it was invented."""

        return self.by_function_name.get(function_name)


def build_specs(
    mcp_tools: Sequence[MCPTool],
) -> tuple[tuple[ToolSpec, ...], dict[str, MCPTool]]:
    """Create unique, provider-neutral specs for every discovered MCP tool."""

    used_names: set[str] = set()
    specs: list[ToolSpec] = []
    by_name: dict[str, MCPTool] = {}

    for tool in mcp_tools:
        function_name = _unique_function_name(tool, used_names)
        used_names.add(function_name)
        specs.append(
            ToolSpec(
                name=function_name,
                description=_tool_description(tool),
                parameters=tool.input_schema,
            )
        )
        by_name[function_name] = tool

    return tuple(specs), by_name


def build_tool_set(mcp_tools: Sequence[MCPTool]) -> ToolSet:
    """Create a tool set for every discovered MCP tool."""

    specs, by_name = build_specs(mcp_tools)
    return ToolSet(
        mcp_tools=tuple(mcp_tools),
        specs=specs,
        by_function_name=MappingProxyType(by_name),
    )


def sanitize_function_name(name: str) -> str:
    """Make a name acceptable to the function-calling API."""

    cleaned = _NAME_INVALID.sub("_", name).strip()
    if not cleaned or not any(character.isalnum() for character in cleaned):
        cleaned = "tool"
    if not (cleaned[0].isalpha() or cleaned[0] == "_"):
        cleaned = f"_{cleaned}"
    return cleaned[:_MAX_FUNCTION_NAME]


def _unique_function_name(tool: MCPTool, used: set[str]) -> str:
    base = sanitize_function_name(tool.name)
    if base not in used:
        return base

    # A readable, deterministic fallback when two servers expose the same
    # tool name (or names that differ only by punctuation).
    server_prefix = sanitize_function_name(f"{tool.server}__{tool.name}")
    if server_prefix not in used:
        return server_prefix

    counter = 2
    while True:
        suffix = f"_{counter}"
        candidate = f"{server_prefix[: _MAX_FUNCTION_NAME - len(suffix)]}{suffix}"
        if candidate not in used:
            return candidate
        counter += 1


def _tool_description(tool: MCPTool) -> str:
    description = tool.description.strip() or f"MCP tool '{tool.name}'."
    return f"[MCP server: {tool.server}] {description}"
