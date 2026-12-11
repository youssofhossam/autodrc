"""Interactive terminal UI for the AutoDRC repair agent.

The TUI is a presentation layer around :mod:`autodrc.agent`: it starts the
normal agent loop in a worker thread, renders its trace as a readable event
stream, and keeps bulky tool output collapsed until the user clicks it.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterable
from contextlib import suppress
from typing import ClassVar

from rich.syntax import Syntax
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, VerticalScroll
from textual.widget import Widget
from textual.widgets import Collapsible, Input, Markdown, Static

from autodrc import agent

LOGO = r"""               __            __
  ____ ___  __/ /_____  ____/ /_________
 / __ `/ / / / __/ __ \/ __/ / ___/ ___/
/ /_/ / /_/ / /_/ /_/ / /_/ / /  / /__
\__,_/\__,_/\__/\____/\__,_/_/   \___/
"""

LOGO_TOP_COLOR = (34, 211, 238)
LOGO_BOTTOM_COLOR = (192, 38, 211)

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SPINNER_VERBS = (
    "Thinking",
    "Working",
    "Cogitating",
    "Noodling",
    "Brewing",
    "Formulating",
)

# Longest / most specific prefixes first.
_EVENT_PREFIXES = (
    "TOOL REQUEST",
    "TOOL RESULT",
    "TOOL ERROR",
    "TOOL SKIPPED",
    "API REQUEST",
    "API RESPONSE",
    "MODEL TEXT:",
    "REMAINING BUDGET",
    "RUN METRICS",
    "RUN RESULT",
    "RUN FAILED",
    "FATAL ERROR",
    "INPUT SNAPSHOT",
    "TOOL CATALOG",
    "PDK KNOWLEDGE",
    "PDK RULES OMITTED",
    "PDK RULES",
    "GEOMETRY EDIT",
    "DRY-RUN PREVIEW",
    "NO-TOOL RECOVERY",
    "NO-TOOL DECISION",
    "RULE SCHEDULER",
    "RULE START",
    "RULE CLEARED",
    "RULE BLOCKED",
    "RULE VERIFY",
    "RULE SKIP",
    "RULE REGRESSION",
    "RULE ORDER",
    "RULE PHASE",
    "EXPERIMENT MODE",
    "CHECKPOINT MODE ENABLED",
    "CHECKPOINT MODE",
    "CHECKPOINT RESTART",
    "CHECKPOINT SAVED",
    "CONVERSATION CHECKPOINT SAVED",
    "CONVERSATION CHECKPOINT RESTORED",
    "SLIDING WINDOW ENABLED",
    "BATCHING GUIDANCE ENABLED",
    "LI REPAIR EXCLUSION ENABLED",
    "LI REPAIR SCOPE",
    "LI REPAIR EXCLUSION",
    "EXACT SHAPES MODE ENABLED",
    "LAYOUT HIERARCHY CAPTURED",
    "PARALLEL TOOL CALLS FALLBACK",
    "LAST ACCEPTED REPAIR SCOPE",
    "CONTEXT WINDOW",
    "BENCHMARK SAVED",
    "BENCHMARK WARNING",
    "BENCHMARK SKIPPED",
    "METRICS ERROR",
    "TASK",
    "START",
)

_WRITE_TOOLS = {
    "insert_box",
    "insert_boxes",
    "insert_many",
    "insert_polygon",
    "move_shapes",
    "delete_shapes",
    "undo_edit",
}

_SUCCESS_STATUSES = {
    "ALREADY_DRC_CLEAN",
    "ALREADY_TARGET_RULES_CLEAR",
    "DRC_REPAIR_SUCCESS",
    "RULE_CLEARED",
    "TARGET_RULES_CLEARED",
}
_FAILURE_STATUSES = {"RUN_FAILED", "STOPPED_NO_REPAIR", "CHECKPOINT_RESTART"}


def _gradient_color(ratio: float) -> str:
    rgb = (
        round(start + (end - start) * ratio)
        for start, end in zip(LOGO_TOP_COLOR, LOGO_BOTTOM_COLOR)
    )
    return "bold rgb({},{},{})".format(*rgb)


def _logo_text() -> Text:
    lines = [line.rstrip() for line in LOGO.splitlines() if line.strip()]
    text = Text()
    for index, line in enumerate(lines):
        text.append(line, style=_gradient_color(index / max(len(lines) - 1, 1)))
        if index < len(lines) - 1:
            text.append("\n")
    return text


def _format_elapsed(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def _shorten(value: str, limit: int = 72) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _summarize_args(arguments: str) -> str:
    """Return a compact one-line description of the model's tool arguments."""
    try:
        value = json.loads(arguments)
    except (TypeError, ValueError):
        return _shorten(arguments, 64) if arguments else ""
    if not value:
        return ""
    try:
        compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        compact = str(value)
    return _shorten(compact, 64)


def _json_renderable(payload: str, *, limit: int = 40_000):
    """Pretty-print JSON, falling back to plain text for malformed values."""
    if not payload or not payload.strip():
        return Text("(empty result)", style="#6b7280 italic")
    try:
        value = json.loads(payload)
    except (TypeError, ValueError):
        text = payload
        if len(text) > limit:
            text = text[:limit] + "\n… output truncated"
        return Text(text, style="#d1d5db")
    if isinstance(value, str):
        return Text(value, style="#d1d5db")
    pretty = json.dumps(value, indent=2, ensure_ascii=False)
    if len(pretty) > limit:
        pretty = pretty[:limit] + "\n… output truncated"
    return Syntax(pretty, "json", theme="ansi_dark", word_wrap=True)


def _split_event(line: str) -> tuple[str | None, str]:
    text = line.lstrip("\n")
    for prefix in _EVENT_PREFIXES:
        if prefix.endswith(":"):
            if text.startswith(prefix):
                return prefix[:-1], text[len(prefix) :].lstrip()
            continue
        if text == prefix:
            return prefix, ""
        if text.startswith(prefix + " "):
            return prefix, text[len(prefix) + 1 :]
    if text.startswith("===== START"):
        return "START", text
    return None, text


def _split_tool_event(rest: str) -> tuple[str, str]:
    name, _, tail = rest.partition(" ")
    return name, tail


def _tool_verb(name: str) -> str:
    if name == "run_full_drc":
        return "Running full DRC"
    if name in _WRITE_TOOLS:
        return f"Editing ({name})"
    if name.startswith(("inspect_", "list_", "compare_")):
        return f"Inspecting ({name})"
    return f"Running {name}"


class BusyStatus(Static):
    """Animated status line shown while the model or a tool is working."""

    def __init__(self, **kwargs) -> None:
        super().__init__("", **kwargs)
        self._label = ""
        self._started: float | None = None
        self._frame = 0

    def on_mount(self) -> None:
        self.set_interval(0.1, self._tick)

    def start(self, label: str) -> None:
        self._label = label
        self._started = time.monotonic()
        self._tick()

    def stop(self) -> None:
        self._started = None
        self._label = ""
        self.update(Text(""))

    def _tick(self) -> None:
        if self._started is None:
            return
        elapsed = time.monotonic() - self._started
        frame = SPINNER_FRAMES[self._frame % len(SPINNER_FRAMES)]
        self._frame += 1
        verb = self._label
        if verb == "Thinking":
            verb = SPINNER_VERBS[int(elapsed // 3) % len(SPINNER_VERBS)]
        self.update(
            Text.assemble(
                (f"{frame} ", "bold #22d3ee"),
                (f"{verb}…", "#e5e7eb italic"),
                (f"  ({_format_elapsed(elapsed)})", "#6b7280"),
            )
        )


class ToolCall(Collapsible):
    """A tool call header with its arguments and output hidden until clicked."""

    def __init__(self, name: str, arguments: str) -> None:
        self.tool_name = name
        self.arguments = arguments
        self._started = time.monotonic()
        self._finished = False
        arguments_view = Static(
            _json_renderable(arguments)
            if arguments
            else Text("(no arguments)", style="#6b7280 italic"),
            classes="tool-arguments",
        )
        self._output_view = Static(
            Text("Waiting for the tool result…", style="#6b7280 italic"),
            classes="tool-output",
        )
        super().__init__(
            Static(Text("Arguments", style="bold #93c5fd"), classes="tool-label"),
            arguments_view,
            Static(Text("Output", style="bold #93c5fd"), classes="tool-label"),
            self._output_view,
            title=self._make_title("●"),
            collapsed=True,
            classes="tool-call running",
        )

    def _make_title(self, symbol: str) -> str:
        summary = _summarize_args(self.arguments)
        if summary:
            summary = "  " + summary
        if self._finished:
            elapsed = time.monotonic() - self._started
            return f"{symbol} {self.tool_name}{summary}  ·  {elapsed:.2f}s"
        return f"{symbol} {self.tool_name}{summary}"

    def finish(
        self, payload: str, *, error: bool = False, skipped: bool = False
    ) -> None:
        if self._finished:
            return
        self._finished = True
        symbol = "✗" if error else "⏭" if skipped else "✓"
        self.title = self._make_title(symbol)
        self.remove_class("running")
        self.add_class("error" if error else "skipped" if skipped else "success")
        self._output_view.update(_json_renderable(payload))


class AutoDRCApp(App):
    """AutoDRC's Textual front-end."""

    TITLE = "AutoDRC"
    SUB_TITLE = "autonomous DRC repair"

    CSS = """
    Screen {
        background: #0b0f19;
        color: #e5e7eb;
    }

    #banner {
        height: auto;
        margin: 1 1 0 1;
        padding: 0 1;
        background: #111827;
        border: round #c026d3;
    }

    #banner-row {
        height: auto;
    }

    #logo {
        width: auto;
        height: auto;
        padding: 1 1 0 1;
    }

    #welcome {
        width: 1fr;
        height: auto;
        padding: 1 1;
        content-align: left middle;
    }

    #events {
        height: 1fr;
        margin: 0 1;
        padding: 0 1;
        scrollbar-size-vertical: 1;
    }

    #task-box {
        height: auto;
        margin: 0 1;
        padding: 0 1;
    }

    #task-input {
        border: round #22d3ee;
        background: #0f172a;
    }

    #task-input:focus {
        border: round #c026d3;
    }

    #footer {
        height: 1;
        margin: 0 1;
        padding: 0 1;
    }

    #hint {
        width: 1fr;
        height: 1;
        color: #6b7280;
    }

    #budget {
        width: auto;
        height: 1;
        margin-left: 2;
        color: #6b7280;
    }

    #status {
        height: 1;
        margin: 0 1;
        padding: 0 1;
    }

    .task-card {
        margin: 1 0 1 0;
        padding: 0 1;
        background: #0f172a;
        border-left: thick #22d3ee;
    }

    .section-line {
        margin: 1 0 0 0;
        color: #6b7280;
    }

    .status-line {
        margin: 0 0 0 0;
        color: #9ca3af;
    }

    .event-success {
        color: #34d399;
    }

    .event-warning {
        color: #fbbf24;
    }

    .event-error {
        color: #f87171;
    }

    .model-text {
        margin: 0 0 1 0;
        padding: 0 1;
        background: transparent;
    }

    .tool-call {
        height: auto;
        margin: 0 0 0 0;
        padding-left: 1;
        background: #0f172a;
        border-top: solid #1f2937;
    }

    .tool-call > CollapsibleTitle {
        color: #cbd5e1;
    }

    .tool-call.success > CollapsibleTitle {
        color: #34d399;
    }

    .tool-call.error > CollapsibleTitle {
        color: #f87171;
    }

    .tool-call.skipped > CollapsibleTitle {
        color: #fbbf24;
    }

    .tool-call.running > CollapsibleTitle {
        color: #22d3ee;
    }

    .tool-label {
        margin: 0 0 0 0;
    }

    .tool-arguments, .tool-output {
        height: auto;
        margin: 0 0 1 0;
        padding: 0 1;
    }

    .final-card {
        margin: 1 0 1 0;
        padding: 0 1;
        background: #0f172a;
        border: round #34d399;
    }

    .final-card.failed {
        border: round #f87171;
    }
    """

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("ctrl+q", "request_quit", "Quit", priority=True),
        Binding("ctrl+e", "toggle_all_tools", "Expand/collapse tools"),
    ]

    def __init__(self, args=None, initial_prompt: str | None = None) -> None:
        super().__init__()
        self.args = args
        self.initial_prompt = initial_prompt
        self.running = False
        self._pending_tools: dict[str, deque[ToolCall]] = defaultdict(deque)
        self._pending_results: dict[str, deque[str]] = defaultdict(deque)
        self._final_shown = False

    def compose(self) -> ComposeResult:
        yield Container(
            Container(
                Horizontal(
                    Static(_logo_text(), id="logo"),
                    Static(self._welcome_text(), id="welcome"),
                    id="banner-row",
                ),
                id="banner",
            ),
            VerticalScroll(id="events"),
            Container(
                Input(
                    placeholder="Describe the layout repair task, then press Enter…",
                    id="task-input",
                ),
                id="task-box",
            ),
            BusyStatus(id="status"),
            Horizontal(
                Static(
                    Text("ctrl+q quit · ctrl+e expand", style="#6b7280"),
                    id="hint",
                ),
                Static("", id="budget"),
                id="footer",
            ),
        )

    def _welcome_text(self) -> Text:
        return Text.assemble(
            ("autodrc\n", "bold #f8fafc"),
            ("autonomous DRC repair\n", "#94a3b8"),
            ("model: ", "#6b7280"),
            (agent.MODEL, "bold #e879f9"),
            ("\n\nctrl+q", "bold #22d3ee"),
            (" to quit  ·  click a tool call to expand", "#6b7280"),
        )

    def on_mount(self) -> None:
        if self.initial_prompt:
            self.query_one("#task-box", Container).display = False
            self._start_run(self.initial_prompt)
        else:
            self.query_one("#task-input", Input).focus()

    @on(Input.Submitted, "#task-input")
    def submit_task(self, event: Input.Submitted) -> None:
        prompt = event.value.strip()
        if not prompt:
            self.notify("Enter a task first", severity="warning")
            return
        if prompt.lower() in {"/exit", "exit", "quit"}:
            self.exit()
            return
        self.query_one("#task-box", Container).display = False
        self._start_run(prompt)

    def action_request_quit(self) -> None:
        if self.running:
            self.notify(
                "AutoDRC is still running. Wait for the run to finish.",
                severity="warning",
            )
            return
        self.exit()

    def action_toggle_all_tools(self) -> None:
        calls = list(self.query(ToolCall))
        if not calls:
            return
        expand = any(call.collapsed for call in calls)
        for call in calls:
            call.collapsed = not expand

    # ------------------------------------------------------------------
    # Agent thread bridge
    # ------------------------------------------------------------------
    def _start_run(self, prompt: str) -> None:
        if self.args is None:
            self.notify("No agent configuration was supplied", severity="error")
            return
        self.running = True
        self._final_shown = False
        self._add_task(prompt)
        self.query_one("#task-box", Container).display = False
        self.query_one(BusyStatus).start("Starting AutoDRC")
        agent.set_log_sink(self._on_agent_log)
        agent.set_tool_result_hook(self._on_agent_tool_result)
        worker = threading.Thread(
            target=self._run_agent,
            args=(prompt,),
            name="autodrc-agent",
            daemon=True,
        )
        worker.start()

    def _run_agent(self, prompt: str) -> None:
        result = {"status": "RUN_FAILED", "reason": "Agent stopped without a result"}
        try:
            result = asyncio.run(agent.main(args=self.args, prompt=prompt))
        except BaseException as error:  # noqa: BLE001 - keep the worker boundary alive
            result = {
                "status": "RUN_FAILED",
                "reason": f"{type(error).__name__}: {error}",
            }
        finally:
            agent.set_log_sink(None)
            agent.set_tool_result_hook(None)
            with suppress(Exception):
                self.call_from_thread(self._on_run_finished, result)

    def _on_agent_log(self, line: str) -> None:
        with suppress(Exception):
            self.call_from_thread(self._handle_log, line)

    def _on_agent_tool_result(self, name: str, payload: str) -> None:
        with suppress(Exception):
            self.call_from_thread(self._store_tool_result, name, payload)

    def _store_tool_result(self, name: str, payload: str) -> None:
        self._pending_results[name].append(payload)

    def _on_run_finished(self, result: dict) -> None:
        if not isinstance(result, dict):
            result = {"status": "RUN_FAILED", "reason": str(result)}
        self.running = False
        self.query_one(BusyStatus).stop()
        self.query_one("#hint", Static).update(
            Text("Run finished  ·  ctrl+q quit", style="#6b7280")
        )
        # A crash can end the run while a tool call is still in flight.
        for calls in self._pending_tools.values():
            while calls:
                calls.popleft().finish(
                    '{"status": "INCOMPLETE", "reason": "Run ended before the tool returned"}',
                    error=True,
                )
        self._pending_results.clear()
        if not self._final_shown:
            self._add_final(result)

    # ------------------------------------------------------------------
    # Log rendering
    # ------------------------------------------------------------------
    def _handle_log(self, line: str) -> None:
        try:
            self._dispatch_log(line)
        except Exception:  # noqa: BLE001 - malformed events must not kill the UI
            self._add_status(line, classes="event-error")

    def _dispatch_log(self, line: str) -> None:
        kind, rest = _split_event(line)
        if kind is None:
            if line.lstrip("\n").startswith("Traceback (most recent call last):"):
                self._add_raw_collapsible("Traceback", line, error=True)
                return
            text = line.strip()
            if text:
                self._add_status(text)
            return

        if kind == "START":
            return
        if kind == "TASK":
            return
        if kind == "API REQUEST":
            match = re.match(r"#(\d+) messages (\d+)", rest)
            label = f"API #{match.group(1)}" if match else "API request"
            self._add_section(label)
            self.query_one(BusyStatus).start("Thinking")
            return
        if kind == "API RESPONSE":
            self.query_one(BusyStatus).stop()
            match = re.match(
                r"(\d+) finish_reason (\S+) tokens_in/out/total \(([^)]*)\) tool_calls (\d+)",
                rest,
            )
            if match:
                api_id, finish, tokens, calls = match.groups()
                token_text = tokens
                parts = [part.strip() for part in tokens.split(",")]
                if len(parts) == 3 and all(part.isdigit() for part in parts):
                    token_text = f"{int(parts[0]):,} in / {int(parts[1]):,} out"
                if finish == "tool_calls":
                    summary = f"API #{api_id} · {calls} tool call(s) · {token_text}"
                else:
                    summary = (
                        f"API #{api_id} · {finish.replace('_', ' ')} · {token_text}"
                    )
                self._add_status(summary)
            else:
                self._add_status(f"API response · {_shorten(rest, 120)}")
            return
        if kind == "MODEL TEXT":
            if rest and not rest.startswith("<none"):
                self._add_markdown(rest)
            return
        if kind == "TOOL REQUEST":
            name, tail = _split_tool_event(rest)
            arguments = tail.removeprefix("args ").strip()
            self._add_tool_call(name, arguments)
            self.query_one(BusyStatus).start(_tool_verb(name))
            return
        if kind in {"TOOL RESULT", "TOOL ERROR", "TOOL SKIPPED"}:
            name, tail = _split_tool_event(rest)
            payload = self._take_tool_result(name) or tail
            self._finish_tool_call(
                name,
                payload,
                error=kind == "TOOL ERROR",
                skipped=kind == "TOOL SKIPPED",
            )
            self.query_one(BusyStatus).stop()
            return
        if kind == "REMAINING BUDGET":
            self._update_budget(rest)
            return
        if kind == "RUN RESULT":
            self._finish_run(rest)
            return
        if kind == "RUN METRICS":
            return
        if kind == "RUN FAILED":
            self.query_one(BusyStatus).stop()
            self._add_status(f"Run failed · {rest}", classes="event-error")
            return
        if kind == "FATAL ERROR":
            self.query_one(BusyStatus).stop()
            self._add_raw_collapsible("Fatal error", rest, error=True)
            return
        if kind == "GEOMETRY EDIT":
            self._add_status(f"✎ {kind} · {rest}", classes="event-success")
            return
        if kind == "DRY-RUN PREVIEW":
            self._add_status(f"◇ {kind} · {rest}", classes="event-warning")
            return
        if kind in {
            "RULE START",
            "RULE CLEARED",
            "RULE BLOCKED",
            "RULE VERIFY",
            "RULE SKIP",
            "RULE REGRESSION",
        }:
            level = {
                "RULE CLEARED": "event-success",
                "RULE BLOCKED": "event-error",
                "RULE REGRESSION": "event-error",
                "RULE SKIP": "event-warning",
            }.get(kind)
            self._add_status(f"{kind} · {rest}", classes=level)
            return
        if kind == "NO-TOOL RECOVERY" or kind == "PARALLEL TOOL CALLS FALLBACK":
            self._add_status(f"{kind} · {rest}", classes="event-warning")
            return
        if kind in {"INPUT SNAPSHOT", "TOOL CATALOG", "PDK KNOWLEDGE"}:
            self._add_status(f"{kind} · {rest}")
            return
        self._add_status(f"{kind} · {_shorten(rest, 240)}")

    def _add_task(self, prompt: str) -> None:
        body = Text.assemble(("TASK\n", "bold #22d3ee"), (prompt, "#e5e7eb"))
        self._mount_event(Static(body, classes="task-card"))

    def _add_section(self, label: str) -> None:
        body = Text.assemble(("── ", "#374151"), (label, "bold #6b7280"))
        self._mount_event(Static(body, classes="section-line"))

    def _add_status(self, text: str, *, classes: str | None = None) -> None:
        widget = Static(Text(text), classes=f"status-line {classes or ''}".strip())
        self._mount_event(widget)

    def _add_markdown(self, content: str) -> None:
        self._mount_event(Markdown(content, open_links=False, classes="model-text"))

    def _add_tool_call(self, name: str, arguments: str) -> None:
        call = ToolCall(name, arguments)
        self._pending_tools[name].append(call)
        self._mount_event(call)

    def _take_tool_result(self, name: str) -> str | None:
        results = self._pending_results.get(name)
        if results:
            return results.popleft()
        return None

    def _finish_tool_call(
        self, name: str, payload: str, *, error: bool, skipped: bool
    ) -> None:
        calls = self._pending_tools.get(name)
        call = calls.popleft() if calls else None
        if call is None:
            # A skipped call may never have produced a TOOL REQUEST log.
            call = ToolCall(name, "")
            self._mount_event(call)
        call.finish(payload, error=error, skipped=skipped)

    def _update_budget(self, raw: str) -> None:
        try:
            budget = json.loads(raw)
        except (TypeError, ValueError):
            return
        text = "  ·  ".join(
            (
                f"api {budget.get('api_requests', '?')}",
                f"tools {budget.get('tool_calls', '?')}",
                f"drc {budget.get('drc_runs', '?')}",
                f"edits {budget.get('geometry_edits', '?')}",
            )
        )
        self.query_one("#budget", Static).update(Text(text, style="#6b7280"))

    def _finish_run(self, raw: str) -> None:
        try:
            result = json.loads(raw)
        except (TypeError, ValueError):
            self._add_final({"status": "RUN RESULT", "reason": raw})
            return
        self._add_final(result)

    def _add_final(self, result: dict) -> None:
        self._final_shown = True
        status = str(result.get("status", "UNKNOWN"))
        reason = str(result.get("reason", ""))
        success = status in _SUCCESS_STATUSES
        failure = status in _FAILURE_STATUSES or "FAIL" in status or "STOPPED" in status
        symbol = "✓" if success else "✗" if failure else "•"
        style = "#34d399" if success else "#f87171" if failure else "#fbbf24"
        body = Text.assemble(
            (f"{symbol} {status.replace('_', ' ')}\n", f"bold {style}"),
            (reason, "#cbd5e1"),
        )
        metrics = result.get("metrics")
        if isinstance(metrics, dict):
            details = []
            for key, label in (
                ("api_requests", "api"),
                ("tool_calls", "tools"),
                ("drc_runs", "drc"),
                ("edit_attempts", "edits"),
                ("total_tokens", "tokens"),
                ("wall_seconds", "wall"),
            ):
                value = metrics.get(key)
                if value is None:
                    continue
                try:
                    if key == "total_tokens":
                        value = f"{int(value):,}"
                    elif key == "wall_seconds":
                        value = f"{float(value):.1f}s"
                except (TypeError, ValueError):
                    continue
                details.append(f"{label} {value}")
            if details:
                body.append("\n" + "  ·  ".join(details), style="#6b7280")
        card = Static(body, classes=f"final-card {'failed' if failure else ''}".strip())
        self._mount_event(card)

    def _add_raw_collapsible(
        self, title: str, payload: str, *, error: bool = False
    ) -> None:
        widget = Collapsible(
            Static(_json_renderable(payload), classes="tool-output"),
            title=title,
            collapsed=True,
            classes="tool-call error" if error else "tool-call",
        )
        self._mount_event(widget)

    def _mount_event(self, widget: Widget) -> None:
        events = self.query_one("#events", VerticalScroll)
        was_at_end = events.is_vertical_scroll_end
        events.mount(widget)
        if was_at_end:
            self.call_after_refresh(self._scroll_to_end)

    def _scroll_to_end(self) -> None:
        self.query_one("#events", VerticalScroll).scroll_end(animate=False)


def main(argv: Iterable[str] | None = None) -> None:
    """Launch the interactive UI (the ``autodrc`` console script)."""
    arguments = list(argv) if argv is not None else list(sys.argv[1:])
    if "--no-tui" in arguments:
        arguments.remove("--no-tui")
        asyncio.run(agent.main(arguments))
        return
    args = agent.command_line(arguments)
    prompt = (args.prompt or "").strip() or None
    AutoDRCApp(args=args, initial_prompt=prompt).run()


if __name__ == "__main__":
    main()
