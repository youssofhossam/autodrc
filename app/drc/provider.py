"""MCP tool provider for the reviewed DRC allowlist."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.drc import tools
from app.drc.policy import DrcPolicy
from app.drc.session import MAX_TOOL_CALLS, remaining_budget
from app.mcp_client.client import MCPClient, MCPTool, ToolResult

logger = logging.getLogger(__name__)

INTERNAL_METHODS = (
    "layout.save_file",
    "layout.file_info",
    "layout.show_file",
)


@dataclass(frozen=True)
class Catalog:
    """Synthetic reviewed tool declarations plus the real MCP tools behind them."""

    server: str
    synthetic: tuple[MCPTool, ...]
    real: Mapping[str, MCPTool]


def build_catalog(mcp_tools: Sequence[MCPTool]) -> Catalog:
    """Verify the live KLink contract and expose only the reviewed allowlist."""

    by_server: dict[str, dict[str, MCPTool]] = {}
    for tool in mcp_tools:
        by_server.setdefault(tool.server, {})[tool.name] = tool

    selected: tuple[str, dict[str, MCPTool]] | None = None
    for server, live in by_server.items():
        if "layout.info" in live and "drc.run" in live:
            selected = (server, live)
            break
    if selected is None:
        raise RuntimeError(
            "No klink MCP server found: expected layout.info and drc.run. "
            "Check mcp_servers.json and the klink --profile."
        )

    server, live = selected
    synthetic: list[MCPTool] = []
    real: dict[str, MCPTool] = {}

    for name, method in tools.TOOL_MAP.items():
        if method not in live:
            raise RuntimeError(f"KLink tool missing: {method}")
        schema = live[method].input_schema
        if name == "run_full_drc":
            if "code" not in schema.get("required", []):
                raise RuntimeError("drc.run requires a different interface")
        else:
            spec = tools.TOOL_PARAMETERS[name]
            absent = set(schema.get("required", [])) - set(
                spec.get("required", [])
            )
            if absent:
                raise RuntimeError(
                    f"Tool contract changed: {method}: required {sorted(absent)}"
                )
            unsupported = set(spec["properties"]) - set(
                schema.get("properties", {})
            )
            if unsupported:
                raise RuntimeError(
                    f"Tool contract changed: {method}: {sorted(unsupported)}"
                )

        synthetic.append(
            MCPTool(
                server=server,
                name=name,
                description=tools.TOOL_DESCRIPTIONS[name],
                input_schema=tools.TOOL_PARAMETERS[name],
            )
        )
        real[method] = live[method]

    # Controller-owned working-copy operations are never advertised to the
    # model, but the DRC policy needs them to snapshot and verify files.
    for method in INTERNAL_METHODS:
        if method not in live:
            raise RuntimeError(f"KLink tool missing: {method}")
        real[method] = live[method]

    return Catalog(server=server, synthetic=tuple(synthetic), real=real)


class DrcToolProvider:
    """The controller's ToolProvider, backed by MCPClient and DrcPolicy."""

    def __init__(
        self,
        mcp: MCPClient,
        settings: Settings,
        knowledge: Mapping[str, Any],
    ) -> None:
        self._mcp = mcp
        self._policy = DrcPolicy(settings, knowledge, self._invoke)
        self._catalog: Catalog | None = None

    @property
    def policy(self) -> DrcPolicy:
        return self._policy

    @property
    def connected(self) -> bool | None:
        return getattr(self._mcp, "connected", None)

    async def connect(self) -> None:
        await self._mcp.connect()

    async def list_tools(self) -> list[MCPTool]:
        raw = await self._mcp.list_tools()
        self._catalog = build_catalog(raw)
        return list(self._catalog.synthetic)

    async def call_tool(
        self,
        tool: MCPTool,
        arguments: dict[str, Any],
    ) -> ToolResult:
        if self._catalog is None:
            await self.list_tools()
        stats = self._policy.stats
        stats["tool_calls"] += 1
        try:
            if stats["tool_calls"] > MAX_TOOL_CALLS:
                raise RuntimeError("Tool budget exhausted")
            result = await self._policy.execute(tool.name, arguments)
            payload = json.dumps(
                self._policy.add_budget(result), ensure_ascii=False
            )
            return ToolResult(payload)
        except Exception as exc:  # noqa: BLE001 - returned to the model as feedback
            logger.warning("Tool '%s' failed: %s", tool.name, exc)
            payload = json.dumps(
                {
                    "error": type(exc).__name__,
                    "message": str(exc)[:500],
                    "hint": (
                        "Review arguments and tool contracts; try a different "
                        "inspection or edit"
                    ),
                    "remaining_budget": remaining_budget(stats),
                },
                ensure_ascii=False,
            )
            return ToolResult(payload, is_error=True)

    async def _invoke(
        self, method: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Call one real MCP tool and unwrap the KLink JSON contract."""

        if self._catalog is None:
            raise RuntimeError("MCP tool catalog is not available")
        real = self._catalog.real.get(method)
        if real is None:
            raise RuntimeError(f"KLink tool missing: {method}")

        result = await self._mcp.call_tool(real, arguments)
        if result.is_error:
            raise RuntimeError(
                f"MCP tool failed: {method}: {result.text[:500]}"
            )
        try:
            data = json.loads(result.text)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Tool {method} did not return JSON: {result.text[:500]}"
            ) from exc
        if not isinstance(data, dict) or data.get("ok") is False:
            raise RuntimeError(f"KLink tool error: {method}: {str(data)[:500]}")
        payload = data.get("result", data)
        if not isinstance(payload, dict):
            # Malformed MCP response, not a caller type error.
            raise RuntimeError(  # noqa: TRY004
                f"KLink tool {method} returned non-object"
            )
        if payload.get("exception"):
            raise RuntimeError(
                f"KLink tool {method} reported: {str(payload['exception'])[:500]}"
            )
        return payload

    async def close(self) -> None:
        await self._mcp.close()
