"""Adapter for OpenAI-compatible chat completions endpoints.

Sovereign EG exposes the OpenAI ``/chat/completions`` API and accepts MCP JSON
Schema directly, so this module owns the translation between the agent's
provider-neutral history and OpenAI messages.

Conversation history is stored as :mod:`app.llm.messages` dataclasses, which
keeps the agent loop free of any provider SDK.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    OpenAIError,
)

from app.llm.messages import Content, FunctionCall, Part, TokenUsage
from app.llm.schema import ToolSet, build_tool_set
from app.mcp_client.client import MCPTool

logger = logging.getLogger(__name__)

_API_KEY_PATTERN = re.compile(r"sk-(?:or-v1-)?[0-9A-Za-z_\-]{16,}")


class OpenAICompatError(RuntimeError):
    """An OpenAI-compatible request failed. Messages never contain the API key."""


class OpenAICompatClient:
    """Base client for an OpenAI-compatible chat completions endpoint.

    Subclasses set :attr:`provider_name` (for messages), :attr:`api_key_env`
    and :attr:`model_env` (for error hints), and :attr:`error_class`.
    """

    provider_name = "OpenAI-compatible provider"
    api_key_env = "API_KEY"
    model_env = "MODEL"
    error_class: type[OpenAICompatError] = OpenAICompatError

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        base_url: str,
        system_instruction: str | None = None,
        temperature: float | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        if not api_key:
            raise self.error_class(f"{self.api_key_env} is not set.")
        if not model:
            raise self.error_class(f"{self.model_env} is not set.")

        self._api_key = api_key
        self._model = model
        self._system_instruction = system_instruction
        self._temperature = temperature

        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            default_headers=dict(headers) if headers else None,
        )

    @property
    def model(self) -> str:
        return self._model

    def set_model(self, model: str) -> None:
        """Use another model for subsequent requests."""

        name = model.strip()
        if not name:
            raise self.error_class(f"{self.model_env} is not set.")
        self._model = name

    def build_tools(self, mcp_tools: Sequence[MCPTool]) -> ToolSet:
        """Expose MCP tools with the original JSON Schema."""

        return build_tool_set(mcp_tools)

    async def generate(
        self,
        contents: Sequence[Content],
        tool_set: ToolSet,
        system_instruction: str | None = None,
    ) -> Content:
        """Send the complete conversation to the endpoint and return its turn.

        ``system_instruction`` overrides the client's default for this request,
        which lets the controller re-read ``AGENTS.md`` on every turn.
        """

        instruction = (
            self._system_instruction
            if system_instruction is None
            else system_instruction
        )
        request: dict[str, Any] = {
            "model": self._model,
            "messages": _to_openai_messages(instruction, contents),
        }
        if tool_set.specs:
            request["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": _tool_parameters(spec.parameters),
                    },
                }
                for spec in tool_set.specs
            ]
            request["tool_choice"] = "auto"
        if self._temperature is not None:
            request["temperature"] = self._temperature

        provider = self.provider_name
        try:
            completion = await self._client.chat.completions.create(**request)
        except APIStatusError as exc:
            code = getattr(exc, "status_code", "?")
            detail = self._redact(getattr(exc, "message", None) or str(exc))
            if len(detail) > 4_000:
                detail = f"{detail[:4_000]}... [truncated]"
            raise self.error_class(
                f"{provider} API error ({code}):{self._status_hint(code)} {detail}"
            ) from None
        except APIConnectionError as exc:
            detail = self._redact(str(exc)) or type(exc).__name__
            raise self.error_class(
                f"Could not reach {provider} ({type(exc).__name__}): {detail}"
            ) from None
        except OpenAIError as exc:
            detail = self._redact(str(exc)) or type(exc).__name__
            raise self.error_class(
                f"{provider} request failed ({type(exc).__name__}): {detail}"
            ) from None
        except Exception as exc:  # noqa: BLE001 - network/transport errors
            detail = self._redact(str(exc)) or type(exc).__name__
            raise self.error_class(
                f"{provider} request failed ({type(exc).__name__}): {detail}"
            ) from None

        return self._to_content(completion)

    def _redact(self, text: str) -> str:
        text = text.replace(self._api_key, "[redacted]")
        return _API_KEY_PATTERN.sub("[redacted]", text)

    def _status_hint(self, code: Any) -> str:
        if code in (401, 403):
            return f" Check {self.api_key_env}."
        if code == 404:
            return f" Check {self.model_env}."
        if code == 429:
            return " Rate limit reached; wait and retry."
        if code == 400:
            return (
                f" Check {self.model_env} and the request; the model may not "
                "support tool calling."
            )
        return ""

    def _to_content(self, completion: Any) -> Content:
        """Convert an OpenAI completion into one model turn."""

        choices = getattr(completion, "choices", None) or []
        if not choices:
            raise self.error_class(f"{self.provider_name} returned no choices.")

        choice = choices[0]
        message = choice.message
        parts: list[Part] = []

        text = _message_text(getattr(message, "content", None))
        if text:
            parts.append(Part(text=text))

        for call in getattr(message, "tool_calls", None) or []:
            function = getattr(call, "function", None)
            if function is None:
                continue
            parts.append(
                Part(
                    function_call=FunctionCall(
                        name=getattr(function, "name", None) or "",
                        arguments=_parse_arguments(
                            getattr(function, "arguments", None)
                        ),
                        id=getattr(call, "id", None),
                    )
                )
            )

        finish_name = getattr(choice, "finish_reason", None)
        if not parts:
            suffix = f" (finish reason: {finish_name})" if finish_name else ""
            raise self.error_class(
                f"{self.provider_name} returned an empty response{suffix}."
            )

        return Content(
            role="model",
            parts=parts,
            usage=_usage_from_completion(completion),
        )

    async def aclose(self) -> None:
        await self._client.close()


def _usage_from_completion(completion: Any) -> TokenUsage | None:
    """Read token usage from an OpenAI-compatible completion.

    Chat completions report ``prompt_tokens``/``completion_tokens``; some
    compatible endpoints use the Responses-style ``input_tokens``/
    ``output_tokens`` names. Accept either and ignore missing counts.
    """

    usage = getattr(completion, "usage", None)
    if usage is None:
        return None

    input_tokens = _token_count(
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "input_tokens", None),
    )
    output_tokens = _token_count(
        getattr(usage, "completion_tokens", None),
        getattr(usage, "output_tokens", None),
    )
    if input_tokens == 0 and output_tokens == 0:
        return None
    return TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens)


def _token_count(*values: Any) -> int:
    for value in values:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return 0


def _tool_parameters(schema: Mapping[str, Any]) -> dict[str, Any]:
    if not schema:
        return {"type": "object", "properties": {}}
    return dict(schema)


def _to_openai_messages(
    system_instruction: str | None,
    contents: Sequence[Content],
) -> list[dict[str, Any]]:
    """Translate the agent's neutral history into OpenAI messages."""

    messages: list[dict[str, Any]] = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})

    # Tool calls from the most recent assistant turn that still need a result.
    pending_calls: list[tuple[str, str]] = []
    synthetic_counter = 0

    for content in contents:
        parts = list(content.parts or [])
        if content.role == "model":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            pending_calls = []
            for part in parts:
                call = part.function_call
                if call is not None:
                    synthetic_counter += 1
                    call_id = call.id or f"call_{synthetic_counter}"
                    name = call.name or ""
                    pending_calls.append((name, call_id))
                    tool_calls.append(
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": _arguments_json(call.arguments),
                            },
                        }
                    )
                elif part.text and not part.thought:
                    text_parts.append(part.text)

            message: dict[str, Any] = {
                "role": "assistant",
                "content": "\n".join(text_parts) if text_parts else None,
            }
            if tool_calls:
                message["tool_calls"] = tool_calls
            if message["content"] or tool_calls:
                messages.append(message)
            continue

        # User-role turns carry plain text and/or function responses.
        text_buffer: list[str] = []
        for part in parts:
            response = part.function_response
            if response is not None:
                if text_buffer:
                    messages.append(
                        {"role": "user", "content": "\n".join(text_buffer)}
                    )
                    text_buffer.clear()
                call_id = _take_pending_call(response.id, pending_calls)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": _tool_response_text(response.response),
                    }
                )
            elif part.text and not part.thought:
                text_buffer.append(part.text)
        if text_buffer:
            messages.append({"role": "user", "content": "\n".join(text_buffer)})

    return messages


def _take_pending_call(call_id: str | None, pending: list[tuple[str, str]]) -> str:
    if call_id:
        for index, (_, pending_id) in enumerate(pending):
            if pending_id == call_id:
                pending.pop(index)
                return call_id
        return call_id
    if pending:
        return pending.pop(0)[1]
    return "call_unknown"


def _arguments_json(arguments: Any) -> str:
    if arguments is None:
        return "{}"
    if isinstance(arguments, str):
        try:
            json.loads(arguments)
        except json.JSONDecodeError:
            return "{}"
        return arguments
    try:
        return json.dumps(arguments, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return "{}"


def _tool_response_text(payload: Any) -> str:
    if isinstance(payload, Mapping):
        if "error" in payload:
            return f"Tool error: {payload['error']}"
        if "result" in payload:
            return str(payload["result"])
        try:
            return json.dumps(dict(payload), ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return str(payload)
    return str(payload)


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        pieces: list[str] = []
        for item in content:
            if isinstance(item, str):
                pieces.append(item)
            elif isinstance(item, Mapping):
                text = item.get("text")
                if isinstance(text, str):
                    pieces.append(text)
        return "\n".join(piece for piece in pieces if piece)
    return ""


def _parse_arguments(raw: Any) -> Any:
    if raw is None:
        return {}
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            # Keep the malformed string so the controller can report it back
            # to the model through its normal argument-error path.
            return raw
    return raw
