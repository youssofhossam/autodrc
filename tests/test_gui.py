from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from autodrc.app.agent.events import (
    AgentEvent,
    AssistantEvent,
    StatusEvent,
    ToolCallEvent,
    ToolResultEvent,
    UsageEvent,
)
from autodrc.app.gui.models import AppInfo
from autodrc.app.gui.theme import apply_theme
from autodrc.app.gui.window import ChatWindow


class FakeAgent:
    model = "sovereign-test"
    tool_count = 2

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.provider = "sovereign"
        self.history: list[str] = []
        self.calls: list[str] = []
        self.started = 0
        self.shutdowns = 0
        self.confirmation_callback: Callable[[str, dict[str, Any]], bool] | None = None
        self.continue_callback: Callable[[int], bool] | None = None

    async def start(self) -> None:
        await asyncio.sleep(0.01)
        self.started += 1

    async def send_message(
        self,
        text: str,
        on_event: Callable[[AgentEvent], None] | None = None,
    ) -> str:
        self.calls.append(text)
        emit = on_event or (lambda _event: None)
        emit(StatusEvent("Thinking (step 1/2)..."))
        await asyncio.sleep(0.02)
        if self.fail:
            raise RuntimeError("simulated model failure")
        emit(AssistantEvent("Let me check the files."))
        emit(
            ToolCallEvent(
                "filesystem.list_directory",
                "filesystem",
                {"path": "."},
            )
        )
        await asyncio.sleep(0.02)
        emit(
            ToolResultEvent(
                "filesystem.list_directory", "a.txt\nb.txt\nc.txt", False
            )
        )
        emit(StatusEvent("Thinking (step 2/2)..."))
        await asyncio.sleep(0.02)
        emit(AssistantEvent("There are three files."))
        emit(UsageEvent(input_tokens=120, output_tokens=30, model_calls=2))
        answer = "There are three files."
        self.history = [text, answer]
        return answer

    async def shutdown(self) -> None:
        self.shutdowns += 1

    def clear(self) -> None:
        self.history.clear()

    def set_confirmation_callback(
        self, callback: Callable[[str, dict[str, Any]], bool] | None
    ) -> None:
        self.confirmation_callback = callback

    def set_continue_callback(
        self, callback: Callable[[int], bool] | None
    ) -> None:
        self.continue_callback = callback

    def snapshot_history(self) -> tuple[str, ...]:
        return tuple(self.history)

    def restore_history(self, contents: Any | None) -> None:
        self.history = list(contents or ())

    def set_model(self, model: str) -> None:
        self.model = model


def _info() -> AppInfo:
    return AppInfo(
        provider="sovereign",
        model="sovereign-test",
        api_key_configured=True,
        mcp_servers=("filesystem",),
        mcp_config_path="/tmp/servers.json",
        max_iterations=1000,
        max_result_chars=20_000,
        temperature=None,
        log_file="/tmp/autodrc-test/app.log",
    )


@pytest.fixture(scope="session")
def qapp(tmp_path_factory: pytest.TempPathFactory) -> QApplication:
    settings_dir = tmp_path_factory.mktemp("qt-settings")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(settings_dir)
    )
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    yield app


@pytest.fixture
def window(qapp: QApplication):
    QSettings("autodrc", "autodrc").clear()
    agent = FakeAgent()
    win = ChatWindow(agent, _info(), confirm_tool_calls=False)
    win.resize(1100, 760)
    win.show()
    qapp.processEvents()
    try:
        yield win, agent
    finally:
        if not win._closing:
            win.close()
        qapp.processEvents()


def _wait_for(
    app: QApplication,
    predicate: Callable[[], bool],
    timeout: float = 8.0,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        QTest.qWait(15)
    return predicate()


def test_window_connects_and_runs_a_turn_with_tool_activity(
    qapp: QApplication, window
) -> None:
    win, agent = window
    assert _wait_for(qapp, lambda: agent.started >= 1)
    assert _wait_for(qapp, lambda: win._mcp_connected is True)

    win.composer.set_text("How many files are here?")
    win._send_message(win.composer.text())
    assert win._busy is True
    assert win.composer.send_button.isEnabled() is False
    assert win._sidebar.list.isEnabled() is False

    assert _wait_for(qapp, lambda: not win._busy)
    assert agent.calls == ["How many files are here?"]
    assert win._status_pill.text.text() == "Ready"
    assert win.composer.send_button.isEnabled() is False  # input is empty
    assert win._sidebar.list.isEnabled() is True

    conversation = win._active_conversation()
    assert conversation is not None
    assert conversation.title == "How many files are here?"
    kinds = [
        (type(item).__name__, getattr(item, "kind", getattr(item, "status", "")))
        for item in conversation.items
    ]
    assert kinds == [
        ("MessageItem", "user"),
        ("MessageItem", "assistant"),
        ("ToolItem", "completed"),
        ("MessageItem", "assistant"),
    ]
    assert conversation.snapshot == (
        "How many files are here?",
        "There are three files.",
    )
    tool_item = conversation.items[2]
    assert tool_item.result.startswith("a.txt")
    assert tool_item.server == "filesystem"
