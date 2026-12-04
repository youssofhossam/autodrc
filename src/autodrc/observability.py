"""Optional Langfuse remote logging.

The local ``logs.txt`` writer in :mod:`autodrc.agent` is authoritative.  This
module mirrors the application's ``log()`` calls to Langfuse without changing
the local format, without blocking agent execution on network I/O, and without
letting remote failures interrupt AutoDRC.

Langfuse is imported lazily so that a missing SDK, missing credentials, or a
configuration problem can never prevent local logging from working.
"""

import os
import re
import sys
import threading
import tomllib
import traceback
from datetime import datetime, timezone
from pathlib import Path

from autodrc.metrics import (
    BOOLEAN_SCORE_FIELDS,
    CATEGORICAL_SCORE_FIELDS,
    NUMERIC_SCORE_FIELDS,
)

_MAX_FAILURES = 3
_SHUTDOWN_TIMEOUT_SECONDS = 10.0

_ERROR_PREFIXES = ("TOOL ERROR", "RUN FAILED", "FATAL ERROR", "METRICS ERROR")
_WARNING_PREFIXES = ("NO-TOOL RECOVERY", "PDK RULES OMITTED")

_KNOWN_KINDS = (
    "PDK RULES OMITTED",
    "API REQUEST",
    "API RESPONSE",
    "MODEL TEXT",
    "TOOL REQUEST",
    "TOOL RESULT",
    "TOOL ERROR",
    "REMAINING BUDGET",
    "INPUT SNAPSHOT",
    "TOOL CATALOG",
    "PDK KNOWLEDGE",
    "PDK RULES",
    "GEOMETRY EDIT",
    "DRY-RUN PREVIEW",
    "NO-TOOL RECOVERY",
    "RUN RESULT",
    "RUN FAILED",
    "FATAL ERROR",
    "METRICS ERROR",
    "TASK",
)

# Every event kind has its own stable name.  LLM and tool request/result pairs
# are still merged into their named call observation.
_EVENT_NAMES = {
    "START": "run.start",
    "TASK": "run.task",
    "PDK KNOWLEDGE": "pdk.knowledge",
    "INPUT SNAPSHOT": "input.snapshot",
    "TOOL CATALOG": "tool.catalog",
    "REMAINING BUDGET": "budget.remaining",
    "RUN RESULT": "run.result",
    "GEOMETRY EDIT": "geometry.edit",
    "DRY-RUN PREVIEW": "geometry.preview",
    "PDK RULES": "pdk.rules",
    "PDK RULES OMITTED": "pdk.rules.omitted",
    "NO-TOOL RECOVERY": "agent.no_tool_recovery",
    "TOOL ERROR": "tool.error",
    "RUN FAILED": "run.failed",
    "FATAL ERROR": "run.fatal",
    "TRACEBACK": "run.traceback",
    "METRICS ERROR": "metrics.error",
    # Orphan fallbacks; normal request/result pairs merge into llm.call/tool.call.
    "API RESPONSE": "llm.response",
    "MODEL TEXT": "agent.text",
    "TOOL REQUEST": "tool.request",
    "TOOL RESULT": "tool.result",
}
_DEFAULT_EVENT_NAME = "run.log"


def _score_value(field, value):
    """Return ``(data_type, value)`` for one score, or None to skip it."""
    if value is None:
        return None
    if field in BOOLEAN_SCORE_FIELDS:
        if not isinstance(value, bool):
            return None
        return "BOOLEAN", 1.0 if value else 0.0
    if field in CATEGORICAL_SCORE_FIELDS:
        if not isinstance(value, str) or not value:
            return None
        return "CATEGORICAL", value[:200]
    if type(value) not in (int, float):
        return None
    return "NUMERIC", float(value)


class MissingDeveloperNameError(RuntimeError):
    """Raised when Langfuse is enabled but ``DEVELOPER_NAME`` is not set."""


def _project_version(project_root: Path) -> str:
    """Read ``[project].version`` from pyproject.toml, with a safe fallback."""
    try:
        with (Path(project_root) / "pyproject.toml").open("rb") as stream:
            data = tomllib.load(stream)
        version = data.get("project", {}).get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    except Exception:
        pass

    try:
        from importlib.metadata import version as package_version

        return package_version("autodrc")
    except Exception:
        return "unknown"


def _langfuse_host() -> str:
    """Return the configured host, accepting the older LANGFUSE_BASE_URL name."""
    host = (
        os.environ.get("LANGFUSE_HOST")
        or os.environ.get("LANGFUSE_BASE_URL")
        or "https://cloud.langfuse.com"
    )
    return host.strip().rstrip("/")


def _ascii_identifier(value: str, limit: int = 200) -> str | None:
    """Make a Langfuse-safe identifier without losing the original metadata."""
    value = value.strip()
    if not value:
        return None
    if not value.isascii():
        value = value.encode("ascii", "ignore").decode("ascii").strip()
    return value[:limit] or None


def _level_for(line: str) -> str:
    """Map the existing free-form log line to a Langfuse level."""
    stripped = line.lstrip()
    if stripped.startswith(_ERROR_PREFIXES):
        return "ERROR"
    if stripped.startswith("Traceback (most recent call last)"):
        return "ERROR"
    if stripped.startswith(_WARNING_PREFIXES):
        return "WARNING"
    return "DEFAULT"


def _kind_for(line: str) -> str:
    """Return a stable, low-cardinality event kind for the trace tree."""
    stripped = line.lstrip()
    if not stripped:
        return "blank"
    if "===== START =====" in stripped:
        return "START"
    if stripped.startswith("Traceback (most recent call last)"):
        return "TRACEBACK"
    for kind in _KNOWN_KINDS:
        if stripped.startswith(kind):
            return kind
    return "line"


_API_RESPONSE_TOKENS = re.compile(
    r"tokens_in/out/total\s*\((\d+),\s*(\d+),\s*(\d+)\)"
)
_API_RESPONSE_ID = re.compile(r"^\s*API RESPONSE\s+(\d+)\b")
_TOOL_REQUEST_NAME = re.compile(r"^\s*TOOL REQUEST\s+(\S+)")


def _tokens_from_api_response(line: str) -> dict | None:
    """Read provider-reported token counts from the existing response log line."""
    match = _API_RESPONSE_TOKENS.search(line)
    if match is None:
        return None
    return {
        "input": int(match.group(1)),
        "output": int(match.group(2)),
        "total": int(match.group(3)),
    }


def _api_response_id(line: str) -> int | None:
    match = _API_RESPONSE_ID.search(line)
    return int(match.group(1)) if match else None


def _tool_name(line: str) -> str | None:
    match = _TOOL_REQUEST_NAME.search(line)
    return match.group(1)[:200] if match else None


def _exception_metadata(line: str, level: str) -> dict | None:
    """Capture the active exception without re-logging it anywhere."""
    if level != "ERROR":
        return None
    if "Traceback (most recent call last)" in line:
        # The log line already contains the full traceback.
        return None

    exc_type, exc_value, exc_tb = sys.exc_info()
    if exc_type is None:
        return None

    try:
        formatted = "".join(
            traceback.format_exception(exc_type, exc_value, exc_tb)
        )[:8000]
    except Exception:
        formatted = ""

    return {
        "type": exc_type.__name__,
        "message": str(exc_value)[:2000],
        "traceback": formatted,
    }


def _shutdown_client(client) -> None:
    """Flush and stop the SDK without allowing a network hang to block exit."""

    def shutdown() -> None:
        try:
            client.shutdown()
        except Exception:
            pass

    try:
        thread = threading.Thread(
            target=shutdown,
            name="langfuse-shutdown",
            daemon=True,
        )
        thread.start()
        thread.join(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
    except Exception:
        pass


class _RemoteLogging:
    """One Langfuse root observation per AutoDRC run, with log events under it."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._disabled = False
        self._closed = False
        self._active = False
        self._emitting = False
        self._failure_count = 0
        self._client = None
        self._root = None
        self._root_cm = None
        self._propagation_cm = None
        self._root_trace_id = None
        self._run_id = ""
        self._developer = ""
        self._version = "unknown"
        self._model = ""
        self._experiment_tag = ""
        self._sequence = 0
        self._root_metadata = {}
        self._last_api_request = None
        self._usage = {"input": 0, "output": 0, "total": 0}
        self._usage_samples = 0
        self._llm_cm = None
        self._llm_observation = None
        self._llm_response = None
        self._tool_cm = None
        self._tool_observation = None

    def _close_llm(self, text: str | None = None) -> None:
        """Finish the pending generation, optionally adding the model text."""
        observation = self._llm_observation
        context_manager = self._llm_cm
        if observation is not None:
            output = {}
            if self._llm_response:
                output["response"] = self._llm_response
            if text is not None:
                output["text"] = text
            if output:
                try:
                    observation.update(output=output)
                except Exception:
                    pass
        if context_manager is not None:
            try:
                context_manager.__exit__(None, None, None)
            except Exception:
                pass
        self._llm_cm = None
        self._llm_observation = None
        self._llm_response = None

    def _close_tool(
        self,
        output: str | None = None,
        *,
        key: str = "result",
        level: str = "DEFAULT",
        status_message: str | None = None,
    ) -> None:
        """Finish the pending tool call, optionally adding its result/error."""
        observation = self._tool_observation
        context_manager = self._tool_cm
        if observation is not None and output is not None:
            try:
                observation.update(
                    output={key: output},
                    level=level,
                    status_message=status_message,
                )
            except Exception:
                pass
        if context_manager is not None:
            try:
                context_manager.__exit__(None, None, None)
            except Exception:
                pass
        self._tool_cm = None
        self._tool_observation = None

    def start_run(
        self,
        *,
        run_id: str,
        prompt: str,
        model: str,
        project_root: Path,
        experiment_tag: str | None = None,
    ) -> bool:
        """Start one remote trace.  Configuration errors are raised explicitly."""
        with self._lock:
            if self._active:
                return True
            if self._disabled:
                return False
            if self._closed:
                # A later run in the same process gets a fresh client.
                self._closed = False

            experiment_tag = (experiment_tag or "").strip()

            public_key = (os.environ.get("LANGFUSE_PUBLIC_KEY") or "").strip()
            secret_key = (os.environ.get("LANGFUSE_SECRET_KEY") or "").strip()
            if not public_key or not secret_key:
                self._disabled = True
                return False

            tracing_enabled = (
                os.environ.get("LANGFUSE_TRACING_ENABLED", "true").strip().lower()
            )
            if tracing_enabled == "false":
                self._disabled = True
                return False

            developer = (os.environ.get("DEVELOPER_NAME") or "").strip()
            if not developer:
                raise MissingDeveloperNameError(
                    "DEVELOPER_NAME is required when Langfuse remote logging is "
                    "enabled. Set DEVELOPER_NAME in .env or the environment, or "
                    "remove LANGFUSE_PUBLIC_KEY/LANGFUSE_SECRET_KEY to disable "
                    "remote logging."
                )

            version = _project_version(project_root)
            host = _langfuse_host()

            try:
                from langfuse import Langfuse, propagate_attributes
            except Exception:
                self._disabled = True
                return False

            client = None
            try:
                client = Langfuse(
                    public_key=public_key,
                    secret_key=secret_key,
                    base_url=host,
                    timeout=5,
                    flush_at=64,
                    flush_interval=2.0,
                    release=version,
                )
                self._client = client

                started_utc = datetime.now(timezone.utc).isoformat(
                    timespec="seconds"
                )
                root_metadata = {
                    "run_id": run_id,
                    "developer": developer,
                    "version": version,
                    "model": model,
                    "experiment_tag": experiment_tag or None,
                    "log_file": str(Path(project_root) / "logs.txt"),
                    "started_utc": started_utc,
                }
                self._root_metadata = root_metadata
                root_cm = client.start_as_current_observation(
                    as_type="agent",
                    name="autodrc.run",
                    input={"task": prompt},
                    metadata=root_metadata,
                )
                self._root_cm = root_cm
                root = root_cm.__enter__()
                self._root = root
                self._root_trace_id = getattr(root, "trace_id", None)

                user_id = _ascii_identifier(developer)
                tags = ["autodrc", "drc", f"v{version}"]
                if experiment_tag:
                    tags.append(experiment_tag)
                trace_name = (
                    f"AutoDRC {experiment_tag}"
                    if experiment_tag
                    else "AutoDRC DRC run"
                )
                propagation_cm = propagate_attributes(
                    user_id=user_id,
                    session_id=run_id,
                    metadata={
                        "run_id": run_id,
                        "developer": developer[:180],
                        "version": version[:180],
                        "model": model[:180],
                        "experiment_tag": experiment_tag[:180] or None,
                    },
                    version=version,
                    tags=tags,
                    trace_name=trace_name,
                )
                self._propagation_cm = propagation_cm
                propagation_cm.__enter__()
            except Exception:
                # Undo any partially-entered observation contexts so a later
                # shutdown cannot leave an open span attached to the caller.
                self._close_tool()
                self._close_llm()
                for context_manager in (
                    self._propagation_cm,
                    self._root_cm,
                ):
                    try:
                        if context_manager is not None:
                            context_manager.__exit__(None, None, None)
                    except Exception:
                        pass
                self._disabled = True
                self._active = False
                self._root = None
                self._root_cm = None
                self._propagation_cm = None
                self._root_trace_id = None
                self._client = None
                self._root_metadata = {}
                self._experiment_tag = ""
                self._last_api_request = None
                self._usage = {"input": 0, "output": 0, "total": 0}
                self._usage_samples = 0
                if client is not None:
                    _shutdown_client(client)
                return False

            self._run_id = run_id
            self._developer = developer
            self._version = version
            self._model = model
            self._experiment_tag = experiment_tag
            self._sequence = 0
            self._root_metadata = root_metadata
            self._last_api_request = None
            self._usage = {"input": 0, "output": 0, "total": 0}
            self._usage_samples = 0
            self._llm_cm = None
            self._llm_observation = None
            self._llm_response = None
            self._tool_cm = None
            self._tool_observation = None
            self._failure_count = 0
            self._active = True
            return True

    def emit(self, line: str) -> None:
        """Send one log line as one event under the current run's trace."""
        with self._lock:
            if (
                not self._active
                or self._emitting
                or self._client is None
                or self._root is None
                or not self._root_trace_id
            ):
                return

            self._emitting = True
            try:
                # Never let an out-of-context log line create a separate trace.
                if self._client.get_current_trace_id() != self._root_trace_id:
                    return

                kind = _kind_for(line)
                if kind == "blank":
                    return
                level = _level_for(line)
                self._sequence += 1
                metadata = {
                    "timestamp": datetime.now(timezone.utc).isoformat(
                        timespec="milliseconds"
                    ),
                    "developer": self._developer,
                    "run_id": self._run_id,
                    "version": self._version,
                    "sequence": self._sequence,
                    "kind": kind,
                }

                # MODEL TEXT belongs to the open generation. Any other line
                # closes it so unrelated events cannot nest under the LLM call.
                if kind not in ("API RESPONSE", "MODEL TEXT"):
                    self._close_llm()

                if kind == "API REQUEST":
                    # The request becomes the input of the llm.call observation.
                    self._last_api_request = line
                    self._failure_count = 0
                    return

                if kind == "API RESPONSE":
                    self._close_llm()
                    api_id = _api_response_id(line)
                    if api_id is not None:
                        metadata["api_id"] = api_id
                    tokens = _tokens_from_api_response(line)
                    if tokens is not None:
                        metadata["tokens"] = dict(tokens)
                        self._usage["input"] += tokens["input"]
                        self._usage["output"] += tokens["output"]
                        self._usage["total"] += tokens["total"]
                        self._usage_samples += 1

                    # Langfuse tracks usage only on generation observations.
                    # Keep it open until MODEL TEXT so both halves are one row.
                    llm_cm = None
                    try:
                        llm_cm = self._client.start_as_current_observation(
                            as_type="generation",
                            name="llm.call",
                            model=self._model or None,
                            input={"request": self._last_api_request}
                            if self._last_api_request
                            else None,
                            output={"response": line},
                            metadata=metadata,
                            level=level,
                            usage_details=tokens,
                        )
                        self._llm_cm = llm_cm
                        self._llm_observation = llm_cm.__enter__()
                        self._llm_response = line
                    except Exception:
                        self._llm_cm = None
                        self._llm_observation = None
                        self._llm_response = None
                        if llm_cm is not None:
                            try:
                                llm_cm.__exit__(None, None, None)
                            except Exception:
                                pass
                        raise
                    self._last_api_request = None
                    self._failure_count = 0
                    return

                if kind == "MODEL TEXT" and self._llm_observation is not None:
                    self._close_llm(text=line)
                    self._failure_count = 0
                    return

                if kind == "TOOL REQUEST":
                    self._close_tool()
                    tool = _tool_name(line)
                    if tool is not None:
                        metadata["tool"] = tool
                    tool_cm = None
                    try:
                        tool_cm = self._client.start_as_current_observation(
                            as_type="tool",
                            name="tool.call",
                            input={"request": line},
                            metadata=metadata,
                            level=level,
                        )
                        self._tool_cm = tool_cm
                        self._tool_observation = tool_cm.__enter__()
                    except Exception:
                        self._tool_cm = None
                        self._tool_observation = None
                        if tool_cm is not None:
                            try:
                                tool_cm.__exit__(None, None, None)
                            except Exception:
                                pass
                        raise
                    self._failure_count = 0
                    return

                if kind == "TOOL RESULT" and self._tool_observation is not None:
                    self._close_tool(output=line, key="result", level=level)
                    self._failure_count = 0
                    return

                if kind == "TOOL ERROR" and self._tool_observation is not None:
                    self._close_tool(
                        output=line,
                        key="error",
                        level=level,
                        status_message=line[:500],
                    )
                    self._failure_count = 0
                    return

                exception = _exception_metadata(line, level)
                if exception is not None:
                    metadata["exception"] = exception

                self._client.create_event(
                    name=_EVENT_NAMES.get(kind, _DEFAULT_EVENT_NAME),
                    input={"message": line},
                    metadata=metadata,
                    level=level,
                    status_message=line[:500] if level == "ERROR" else None,
                )
                self._failure_count = 0
            except Exception:
                self._failure_count += 1
                if self._failure_count >= _MAX_FAILURES:
                    self._active = False
            finally:
                self._emitting = False

    def record_drc_check(self, check) -> None:
        """Send one structured DRC check as a named numerical observation."""
        with self._lock:
            if (
                not self._active
                or self._emitting
                or self._client is None
                or self._root is None
                or not self._root_trace_id
            ):
                return

            self._emitting = True
            try:
                # Never let an out-of-context check create a separate trace.
                if self._client.get_current_trace_id() != self._root_trace_id:
                    return

                self._close_llm()
                check = check if isinstance(check, dict) else {}
                metadata = {
                    "timestamp": datetime.now(timezone.utc).isoformat(
                        timespec="milliseconds"
                    ),
                    "developer": self._developer,
                    "run_id": self._run_id,
                    "version": self._version,
                    "experiment_tag": self._experiment_tag or None,
                    "kind": "drc.check",
                    "check_index": check.get("check_index"),
                    "report_file": check.get("report_file"),
                    "elapsed_seconds": check.get("elapsed_seconds"),
                    "markers_returned": check.get("markers_returned"),
                    "markers_truncated": check.get("markers_truncated"),
                }
                self._client.create_event(
                    name="drc.check",
                    input={"check_index": check.get("check_index")},
                    output={
                        "violations": check.get("violations"),
                        "categories": check.get("categories"),
                    },
                    metadata=metadata,
                    level="DEFAULT",
                )
                self._failure_count = 0
            except Exception:
                self._failure_count += 1
                if self._failure_count >= _MAX_FAILURES:
                    self._active = False
            finally:
                self._emitting = False

    def _record_scores(self, metrics_row) -> None:
        """Emit chartable scores on the run session; never fail the run."""
        client = self._client
        if client is None or not self._run_id or not isinstance(metrics_row, dict):
            return

        fields = (
            NUMERIC_SCORE_FIELDS
            + BOOLEAN_SCORE_FIELDS
            + CATEGORICAL_SCORE_FIELDS
        )
        for field in fields:
            resolved = _score_value(field, metrics_row.get(field))
            if resolved is None:
                continue
            data_type, value = resolved
            try:
                client.create_score(
                    name=field,
                    value=value,
                    session_id=self._run_id,
                    data_type=data_type,
                )
            except Exception:
                # One rejected score must not prevent the remaining scores.
                pass

    def finish_run(self, result, metrics=None) -> None:
        """Set the root output/status and close the run's observations."""
        with self._lock:
            if self._root is None:
                return

            self._active = False
            self._close_tool()
            self._close_llm()
            root = self._root
            status = result.get("status") if isinstance(result, dict) else None
            level = "DEFAULT"
            if status == "RUN_FAILED":
                level = "ERROR"
            elif status == "STOPPED_NO_REPAIR":
                level = "WARNING"
            if isinstance(metrics, dict) and metrics.get("original_unchanged") is False:
                level = "ERROR"

            status_message = None
            if isinstance(result, dict):
                status_message = str(
                    result.get("reason") or result.get("status") or ""
                )[:500]

            root_metadata = dict(self._root_metadata)
            if self._usage_samples:
                root_metadata["tokens"] = dict(self._usage)
                root_metadata["usage_samples"] = self._usage_samples
            if isinstance(metrics, dict) and metrics:
                root_metadata["metrics"] = metrics

            try:
                root.update(
                    output=result,
                    level=level,
                    status_message=status_message,
                    metadata=root_metadata,
                )
            except Exception:
                pass

            if isinstance(metrics, dict) and metrics:
                self._record_scores(metrics)

            for context_manager in (self._propagation_cm, self._root_cm):
                try:
                    if context_manager is not None:
                        context_manager.__exit__(None, None, None)
                except Exception:
                    pass

            self._propagation_cm = None
            self._root_cm = None
            self._root = None
            self._root_trace_id = None
            self._root_metadata = {}
            self._experiment_tag = ""
            self._last_api_request = None
            self._usage = {"input": 0, "output": 0, "total": 0}
            self._usage_samples = 0

    def close(self) -> None:
        """Flush and shut down Langfuse once, with a bounded wait."""
        self.finish_run(None)

        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._active = False
            client = self._client
            self._client = None

        if client is not None:
            _shutdown_client(client)


_remote = _RemoteLogging()


def start_run(
    *,
    run_id: str,
    prompt: str,
    model: str,
    project_root: Path,
    experiment_tag: str | None = None,
) -> bool:
    """Start remote logging for one AutoDRC run."""
    return _remote.start_run(
        run_id=run_id,
        prompt=prompt,
        model=model,
        project_root=project_root,
        experiment_tag=experiment_tag,
    )


def emit(line: str) -> None:
    """Mirror one already-written local log line to Langfuse."""
    _remote.emit(line)


def record_drc_check(check) -> None:
    """Mirror one structured DRC check to Langfuse."""
    _remote.record_drc_check(check)


def finish_run(result, metrics=None) -> None:
    """Finish the remote trace with the run result and metrics."""
    _remote.finish_run(result, metrics)


def close() -> None:
    """Flush and close remote logging."""
    _remote.close()
