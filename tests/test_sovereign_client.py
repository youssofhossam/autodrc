from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from openai import APIStatusError, OpenAIError

from autodrc.app.llm.messages import Content, FunctionCall, FunctionResponse, Part
from autodrc.app.llm.sovereign import SovereignClient, SovereignError
from tests.conftest import make_tool


class _FakeCompletions:
    def __init__(
        self, result: Any = None, error: BaseException | None = None
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


class _FakeClient:
    def __init__(self, completions: _FakeCompletions) -> None:
        self.chat = SimpleNamespace(completions=completions)
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _make_client(
    result: Any = None, error: BaseException | None = None
) -> tuple[SovereignClient, _FakeCompletions]:
    client = SovereignClient(
        api_key="sovereign-test-key",
        model="sovereign-model",
        system_instruction="Be helpful.",
    )
    completions = _FakeCompletions(result, error)
    client._client = _FakeClient(completions)  # type: ignore[assignment]
    return client, completions


def _completion(
    *,
    content: str | None = None,
    tool_calls: list[Any] | None = None,
    finish_reason: str = "stop",
) -> Any:
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)]
    )


def _tool_call(
    name: str = "echo", arguments: str = '{"text": "hi"}', call_id: str = "call_1"
) -> Any:
    return SimpleNamespace(
        id=call_id, function=SimpleNamespace(name=name, arguments=arguments)
    )


def _user(text: str) -> Content:
    return Content(role="user", parts=[Part(text=text)])


@pytest.mark.asyncio
async def test_completion_is_translated() -> None:
    completion = _completion(content="hello")
    completion.usage = SimpleNamespace(
        prompt_tokens=12, completion_tokens=3, total_tokens=15
    )
    client, completions = _make_client(completion)

    response = await client.generate([_user("hi")], client.build_tools([]))

    assert response.role == "model"
    assert response.parts[0].text == "hello"
    assert response.usage is not None
    assert response.usage.input_tokens == 12
    assert response.usage.output_tokens == 3
    request = completions.calls[0]
    assert request["model"] == "sovereign-model"
    assert request["messages"][0] == {"role": "system", "content": "Be helpful."}
    assert request["messages"][1] == {"role": "user", "content": "hi"}
    assert "tools" not in request

    tool_client, _ = _make_client(
        _completion(tool_calls=[_tool_call()], finish_reason="tool_calls")
    )
    tool_response = await tool_client.generate(
        [_user("hi")], tool_client.build_tools([])
    )
    call = tool_response.parts[0].function_call
    assert isinstance(call, FunctionCall)
    assert call.name == "echo"
    assert call.id == "call_1"
    assert call.arguments == {"text": "hi"}


@pytest.mark.asyncio
async def test_history_is_translated_to_openai_messages() -> None:
    client, completions = _make_client(_completion(content="done"))
    history: list[Content] = [
        _user("run echo"),
        Content(
            role="model",
            parts=[
                Part(text="Calling the tool."),
                Part(
                    function_call=FunctionCall(
                        name="echo", arguments={"text": "hi"}, id="call_1"
                    )
                ),
            ],
        ),
        Content(
            role="user",
            parts=[
                Part(
                    function_response=FunctionResponse(
                        name="echo",
                        response={"result": "echo result"},
                        id="call_1",
                    )
                )
            ],
        ),
    ]

    await client.generate(history, client.build_tools([]))

    messages = completions.calls[0]["messages"]
    assert messages[1] == {"role": "user", "content": "run echo"}
    assert messages[2]["role"] == "assistant"
    assert messages[2]["content"] == "Calling the tool."
    assert messages[2]["tool_calls"][0]["id"] == "call_1"
    assert messages[2]["tool_calls"][0]["function"]["name"] == "echo"
    assert messages[2]["tool_calls"][0]["function"]["arguments"] == '{"text": "hi"}'
    assert messages[3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": "echo result",
    }


@pytest.mark.asyncio
async def test_errors_are_redacted() -> None:
    secret = "sovereign-test-key"
    request = httpx.Request(
        "POST", "https://backend.sovereigneg.com/v1/chat/completions"
    )
    status_error = APIStatusError(
        f"Unauthorized for {secret}",
        response=httpx.Response(401, request=request),
        body=None,
    )
    client, _ = _make_client(error=status_error)

    with pytest.raises(SovereignError) as raised:
        await client.generate([], client.build_tools([]))

    message = str(raised.value)
    assert secret not in message
    assert "[redacted]" in message
    assert "SOVEREIGN_API_KEY" in message

    generic_secret = "sk-" + "c" * 32
    generic_client, _ = _make_client(
        error=OpenAIError(f"failed for {generic_secret}")
    )

    with pytest.raises(SovereignError) as raised:
        await generic_client.generate([], generic_client.build_tools([]))

    assert generic_secret not in str(raised.value)
    assert "[redacted]" in str(raised.value)


@pytest.mark.asyncio
async def test_tool_declarations_are_valid() -> None:
    schema = {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    }
    tools = [
        make_tool("klink.find_tools", schema=schema),
        make_tool("find_tools", server="two"),
        make_tool("9 weird-name!", server="one"),
    ]
    client, completions = _make_client(_completion(content="ok"))

    tool_set = client.build_tools(tools)
    names = [spec.name for spec in tool_set.specs]

    assert names[0] == "klink_find_tools"
    assert names[1] == "find_tools"
    assert names[2].startswith("_9_weird_name")
    assert len(set(names)) == len(names)
    assert all(len(name) <= 64 for name in names)
    assert tool_set.resolve("klink_find_tools") is tools[0]

    await client.generate([], tool_set)

    definition = completions.calls[0]["tools"][0]
    assert definition["type"] == "function"
    assert definition["function"]["name"] == "klink_find_tools"
    assert definition["function"]["description"].startswith(
        "[MCP server: test-server]"
    )
    # The endpoint accepts the MCP JSON Schema unchanged.
    assert definition["function"]["parameters"] == schema
    assert completions.calls[0]["tool_choice"] == "auto"
