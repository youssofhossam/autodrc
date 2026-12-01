"""The GUI-facing DRC agent: one controller loop plus V1 finalization."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from autodrc.app.agent.controller import AgentController, IterationLimitError
from autodrc.app.drc.policy import DrcBudgetError, DrcPolicy
from autodrc.app.drc.provider import DrcToolProvider

logger = logging.getLogger(__name__)


class DrcAgent:
    """Implement the GUI's ChatAgent protocol without a second agent loop."""

    def __init__(
        self,
        controller: AgentController,
        provider: DrcToolProvider,
    ) -> None:
        self._controller = controller
        self._provider = provider
        self._policy: DrcPolicy = provider.policy

    @property
    def model(self) -> str:
        return self._controller.model

    @property
    def tool_count(self) -> int:
        return self._controller.tool_count

    async def start(self) -> None:
        await self._controller.start()

    async def send_message(
        self,
        text: str,
        on_event: Callable[[Any], None] | None = None,
    ) -> str:
        self._policy.set_prompt(text)
        try:
            answer = await self._controller.send_message(text, on_event)
            result = await self._policy.finalize(answer)
            if result.reminder is not None:
                answer = await self._controller.send_message(
                    result.reminder, on_event
                )
                result = await self._policy.finalize(answer)
        except (IterationLimitError, DrcBudgetError) as exc:
            # V1 reported STOPPED_NO_REPAIR when its request budget ran out.
            # Do not try to send a reminder that cannot be answered.
            result = await self._policy.finalize(
                str(exc), allow_reminder=False
            )
            logger.info("DRC turn stopped by budget: %s", result.status)
            return result.text
        logger.info("DRC turn finished: %s", result.status or "TEXT_ONLY")
        return result.text

    async def shutdown(self) -> None:
        await self._controller.shutdown()

    def clear(self) -> None:
        self._controller.clear()
        self._policy.reset()

    def set_confirmation_callback(
        self, callback: Callable[[str, dict[str, Any]], bool] | None
    ) -> None:
        self._controller.set_confirmation_callback(callback)

    def set_continue_callback(
        self, callback: Callable[[int], bool] | None
    ) -> None:
        self._controller.set_continue_callback(callback)

    def snapshot_history(self) -> Any:
        return (
            self._controller.snapshot_history(),
            self._policy.snapshot_state(),
        )

    def restore_history(self, contents: Any | None) -> None:
        if contents is None:
            self._controller.restore_history(None)
            self._policy.reset()
            return
        if not isinstance(contents, tuple) or len(contents) != 2:
            raise RuntimeError("The conversation snapshot is invalid.")
        history, state = contents
        self._controller.restore_history(history)
        self._policy.restore_state(state)

    def set_model(self, model: str) -> None:
        self._controller.set_model(model)
