from __future__ import annotations

import asyncio

import pytest

from autodrc.app.agent.controller import AgentController
from autodrc.app.agent.events import (
    AssistantEvent,
    StatusEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from autodrc.app.llm.messages import Content, FunctionResponse
from tests.conftest import (
    FakeMCP,
    ScriptedLLM,
    function_call,
    make_tool,
    text_response,
    tool_call_response,
)


def _function_responses(contents: list[Content]) -> list[FunctionResponse]:
    responses: list[FunctionResponse] = []
    for content in contents:
        for part in content.parts or []:
            if part.function_response is not None:
                responses.append(part.function_response)
    return responses


@pytest.mark.asyncio
async def test_single_tool_invocation() -> None:
    llm = ScriptedLLM(
        [
            text_response("Hello there."),
            tool_call_response(
                function_call("echo", {"text": "hello"}, call_id="call-1")
            ),
            text_response("The tool said hello."),
        ]
    )
    mcp = FakeMCP(tools=[make_tool("echo"), make_tool("other")])
    agent = AgentController(llm, mcp)
    events = []

    # A plain conversation turn needs no tool call.
    assert await agent.send_message("Hi", events.append) == "Hello there."
    assert mcp.connect_count == 1
    assert mcp.calls == []
    assert any(isinstance(event, AssistantEvent) for event in events)
    assert any(isinstance(event, StatusEvent) for event in events)

    answer = await agent.send_message("Use the echo tool", events.append)

    assert answer == "The tool said hello."
    assert len(mcp.calls) == 1
    assert mcp.calls[0][0].name == "echo"
    assert mcp.calls[0][1] == {"text": "hello"}

    # user, model, then user, model(function call), user(response), model.
    assert [content.role for content in agent.history] == [
        "user",
        "model",
        "user",
        "model",
        "user",
        "model",
    ]
    responses = _function_responses(list(agent.history))
    assert len(responses) == 1
    assert responses[0].name == "echo"
    assert "echo result" in responses[0].response["result"]
    assert responses[0].id == "call-1"

    assert any(
        isinstance(event, ToolCallEvent) and event.name == "echo" for event in events
    )
    assert any(
        isinstance(event, ToolResultEvent)
        and event.name == "echo"
        and not event.is_error
        for event in events
    )

    # Only tools discovered from the MCP server are exposed to the model.
    tool_set = llm.tool_sets[-1]
    assert {tool.name for tool in tool_set.mcp_tools} == {"echo", "other"}
    assert len(tool_set.specs) == 2


@pytest.mark.asyncio
async def test_multiple_function_calls_in_one_response() -> None:
    llm = ScriptedLLM(
        [
            tool_call_response(
                function_call("echo", {"text": "first"}, call_id="a"),
                function_call("echo", {"text": "second"}, call_id="b"),
            ),
            text_response("Both were executed."),
        ]
    )
    mcp = FakeMCP()
    agent = AgentController(llm, mcp)

    answer = await agent.send_message("Do two things at once")

    assert answer == "Both were executed."
    assert [args["text"] for _, args in mcp.calls] == ["first", "second"]

    function_turn = agent.history[2]
    assert function_turn.role == "user"
    assert len(function_turn.parts) == 2
    assert function_turn.parts[0].function_response.id == "a"
    assert function_turn.parts[1].function_response.id == "b"


@pytest.mark.asyncio
async def test_tool_execution_failure_is_returned_to_the_model() -> None:
    llm = ScriptedLLM(
        [
            tool_call_response(function_call("echo", {"text": "boom"})),
            text_response("The tool failed; here is why."),
        ]
    )
    mcp = FakeMCP(failures={"echo": RuntimeError("server exploded")})
    agent = AgentController(llm, mcp)
    events = []

    answer = await agent.send_message("Try it", events.append)

    assert answer == "The tool failed; here is why."
    response = _function_responses(list(agent.history))[0]
    assert "server exploded" in response.response["error"]
    assert any(
        isinstance(event, ToolResultEvent) and event.is_error for event in events
    )


@pytest.mark.parametrize(
    ("tool_name", "arguments", "approve", "expected_error"),
    [
        ("made_up_tool", {"x": 1}, None, "Unknown tool"),
        ("echo", {"text": 123}, None, "Invalid arguments"),
        ("echo", {"text": "danger"}, False, "denied"),
    ],
)
@pytest.mark.asyncio
async def test_calls_are_blocked_when_invalid_or_denied(
    tool_name: str,
    arguments: dict,
    approve: bool | None,
    expected_error: str,
) -> None:
    llm = ScriptedLLM(
        [
            tool_call_response(function_call(tool_name, arguments)),
            text_response("I did not run it."),
        ]
    )
    mcp = FakeMCP()
    confirm_tool = None if approve is None else lambda _name, _args: approve
    agent = AgentController(llm, mcp, confirm_tool=confirm_tool)
    events = []

    await agent.send_message("Try it", events.append)

    assert mcp.calls == []
    response = _function_responses(list(agent.history))[0]
    assert expected_error in response.response["error"]
    assert any(
        isinstance(event, ToolResultEvent) and event.is_error for event in events
    )


@pytest.mark.asyncio
async def test_iteration_limit_is_enforced() -> None:
    llm = ScriptedLLM(
        [
            tool_call_response(function_call("echo", {"text": "1"})),
            tool_call_response(function_call("echo", {"text": "2"})),
            tool_call_response(function_call("echo", {"text": "3"})),
        ]
    )
    mcp = FakeMCP()
    agent = AgentController(llm, mcp, max_iterations=2)

    with pytest.raises(Exception, match="Stopped after 2"):
        await agent.send_message("Loop forever")

    assert len(mcp.calls) == 2
    assert len(llm.requests) == 2


class _BlockingMCP(FakeMCP):
    """A tool server whose call never returns until it is cancelled."""

    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def call_tool(self, tool, arguments):
        self.started.set()
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_interrupting_a_tool_call_leaves_a_valid_history() -> None:
    llm = ScriptedLLM(
        [
            tool_call_response(
                function_call("echo", {"text": "x"}, call_id="call-7")
            ),
            text_response("Recovered."),
        ]
    )
    mcp = _BlockingMCP()
    agent = AgentController(llm, mcp)

    turn = asyncio.create_task(agent.send_message("Run the tool"))
    await asyncio.wait_for(mcp.started.wait(), timeout=2)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn

    # The unanswered function call is closed off so the next turn is accepted.
    assert [content.role for content in agent.history] == ["user", "model", "user"]
    responses = _function_responses(list(agent.history))
    assert len(responses) == 1
    assert responses[0].name == "echo"
    assert responses[0].id == "call-7"
    assert "interrupted" in responses[0].response["error"]

    assert await agent.send_message("Try again") == "Recovered."
