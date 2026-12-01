"""End-to-end wiring: GUI protocol -> one controller loop -> DRC policy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from autodrc import PROJECT_ROOT, drc, pdk_knowledge, tools
from autodrc.app.agent.controller import AgentController
from autodrc.app.config import Settings
from autodrc.app.drc import policy as policy_module
from autodrc.app.drc.agent import DrcAgent
from autodrc.app.drc.policy import BudgetedLLM
from autodrc.app.drc.provider import INTERNAL_METHODS, DrcToolProvider, build_catalog
from autodrc.app.mcp_client.client import MCPTool, ToolResult
from tests.conftest import ScriptedLLM, function_call, text_response, tool_call_response


class FakeMCP:
    """In-memory klink server exposing the live contract for the V1 allowlist."""

    def __init__(self, invoke: Any) -> None:
        self._invoke = invoke
        self.connected = False
        self.tools = _live_tools()

    async def connect(self) -> None:
        self.connected = True

    async def list_tools(self) -> list[MCPTool]:
        return list(self.tools)

    async def call_tool(
        self, tool: MCPTool, arguments: dict[str, Any]
    ) -> ToolResult:
        payload = await self._invoke(tool.name, arguments)
        return ToolResult(json.dumps({"ok": True, "result": payload}))

    async def close(self) -> None:
        self.connected = False


class FakeKLayout:
    def __init__(self, root: Path) -> None:
        self.top = "TOP"
        self.dbu = 0.001
        self.active = root / "original.gds"
        self.active.write_bytes(b"original layout")
        self.drc_runs = 0

    async def __call__(
        self, method: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if method == "layout.info":
            return {
                "cell": self.top,
                "top_cells": [self.top],
                "dbu": self.dbu,
                "file": str(self.active),
                "layers": {"met1": "68/20"},
                "auto_created_layout": False,
            }
        if method == "layout.save_file":
            target = Path(arguments["path"])
            target.write_bytes(self.active.read_bytes())
            self.active = target
            return {"path": str(target)}
        if method == "layout.file_info":
            return {"top_cells": [self.top], "dbu": self.dbu}
        if method == "layout.show_file":
            self.active = Path(arguments["path"])
            return {"path": str(self.active)}
        if method == "drc.run":
            self.drc_runs += 1
            report = Path(arguments["output_rdb"])
            report.write_text(
                "<report-database><categories/><items/></report-database>",
                encoding="utf-8",
            )
            return {
                "rdb_summary": {"total_items": 0, "categories": []},
                "exception": None,
            }
        return {"method": method}


def _live_tools() -> list[MCPTool]:
    live: list[MCPTool] = []
    for name, method in tools.TOOL_MAP.items():
        schema = (
            {
                "type": "object",
                "properties": {"code": {"type": "string"}},
                "required": ["code"],
            }
            if name == "run_full_drc"
            else tools.TOOL_PARAMETERS[name]
        )
        live.append(
            MCPTool(
                server="klink",
                name=method,
                description=f"live {method}",
                input_schema=schema,
            )
        )
    for method in ("layout.save_file", "layout.file_info", "layout.show_file"):
        live.append(
            MCPTool(
                server="klink",
                name=method,
                description=f"live {method}",
                input_schema={"type": "object", "properties": {}},
            )
        )
    return live


def test_catalog_exposes_only_the_v1_allowlist() -> None:
    catalog = build_catalog(_live_tools())

    advertised = {tool.name for tool in catalog.synthetic}
    assert advertised == set(tools.TOOL_MAP)
    assert "drc.run" not in advertised
    assert "layout.save_file" not in advertised
    assert catalog.real["drc.run"].name == "drc.run"
    for method in INTERNAL_METHODS:
        assert method in catalog.real


def test_catalog_rejects_a_missing_klink_tool() -> None:
    live = [tool for tool in _live_tools() if tool.name != "shape.delete"]

    with pytest.raises(RuntimeError, match="shape.delete"):
        build_catalog(live)


def test_catalog_rejects_a_changed_required_argument() -> None:
    live = _live_tools()
    changed = [
        MCPTool(
            server=tool.server,
            name=tool.name,
            description=tool.description,
            input_schema=(
                {
                    **tool.input_schema,
                    "required": [*tool.input_schema.get("required", []), "unexpected"],
                }
                if tool.name == "shape.query"
                else tool.input_schema
            ),
        )
        for tool in live
    ]

    with pytest.raises(RuntimeError, match="shape.query"):
        build_catalog(changed)


@pytest.mark.asyncio
async def test_drc_agent_runs_through_one_controller_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deck = tmp_path / "sky130A_mr.drc"
    deck.write_text("# trusted deck\n", encoding="utf-8")
    settings = Settings.from_env(
        {
            "SOVEREIGN_API_KEY": "test-key",
            "SOVEREIGN_MODEL": "test-model",
            "MCP_CONFIG_PATH": str(tmp_path / "servers.json"),
            "SKY130_DRC_DECK": str(deck),
        }
    )
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")
    klayout = FakeKLayout(tmp_path)
    mcp = FakeMCP(klayout)
    monkeypatch.setattr(policy_module, "PROJECT_ROOT", tmp_path)

    provider = DrcToolProvider(mcp, settings, knowledge)
    llm = ScriptedLLM(
        [
            tool_call_response(function_call("run_full_drc", {})),
            text_response("FINAL: no violations found"),
        ]
    )
    controller = AgentController(
        BudgetedLLM(llm, provider.policy),
        provider,
        max_iterations=10,
        max_tool_result_chars=60_000,
        system_instruction="DRC system instruction",
    )
    agent = DrcAgent(controller, provider)

    answer = await agent.send_message("Fix the DRC violations")

    assert "ALREADY_DRC_CLEAN" in answer
    assert agent.tool_count == 28
    assert len(llm.tool_sets[0].specs) == 28
    assert klayout.drc_runs == 1
    assert provider.policy.state is not None

    snapshot = agent.snapshot_history()
    agent.clear()
    assert provider.policy.state is None
    assert controller.history == ()

    agent.restore_history(snapshot)
    assert provider.policy.state is not None
    assert len(controller.history) > 0


@pytest.mark.asyncio
async def test_drc_agent_sends_at_most_one_reminder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deck = tmp_path / "sky130A_mr.drc"
    deck.write_text("# trusted deck\n", encoding="utf-8")
    settings = Settings.from_env(
        {
            "SOVEREIGN_API_KEY": "test-key",
            "SOVEREIGN_MODEL": "test-model",
            "MCP_CONFIG_PATH": str(tmp_path / "servers.json"),
            "SKY130_DRC_DECK": str(deck),
        }
    )
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")
    klayout = FakeKLayout(tmp_path)
    mcp = FakeMCP(klayout)
    monkeypatch.setattr(policy_module, "PROJECT_ROOT", tmp_path)

    provider = DrcToolProvider(mcp, settings, knowledge)
    llm = ScriptedLLM(
        [
            text_response("I am still investigating."),
            tool_call_response(function_call("run_full_drc", {})),
            text_response("FINAL: no violations found"),
        ]
    )
    controller = AgentController(
        BudgetedLLM(llm, provider.policy),
        provider,
        max_iterations=10,
        max_tool_result_chars=60_000,
        system_instruction="DRC system instruction",
    )
    agent = DrcAgent(controller, provider)

    answer = await agent.send_message("Fix the DRC violations")

    assert "ALREADY_DRC_CLEAN" in answer
    assert len(llm.requests) == 3
    assert any(
        "Your last response contained no tool call" in part.text
        for content in controller.history
        for part in content.parts or []
        if part.text
    )
