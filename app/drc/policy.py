"""DRC budgets, working-copy preparation, tool policy and finalization.

This module contains no model/tool loop. The single loop lives in
``AgentController``; this policy is called from its tool provider and from the
thin ``DrcAgent`` wrapper after a turn finishes.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import PROJECT_ROOT
from app.config import Settings
from app.drc import deck, pdk_knowledge, tools
from app.drc.session import (
    MAX_API_REQUESTS,
    MAX_DRC_OBSERVATION_CHARS,
    MAX_EDIT_ATTEMPTS,
    MAX_OBSERVATION_CHARS,
    MAX_TOOL_CALLS,
    MAX_WALL_SECONDS,
    Invoke,
    assert_working_tab,
    final_verification,
    new_stats,
    remaining_budget,
    sha256,
    snapshot_active_layout,
)

DRC_TASK = re.compile(r"\bdrc\b|design.rule.check", re.IGNORECASE)
logger = logging.getLogger(__name__)


class DrcBudgetError(RuntimeError):
    """A hard DRC budget stopped the run before the model finished."""


@dataclass
class DrcState:
    """All mutable state for one DRC run/conversation."""

    run_id: str
    run_dir: Path
    snapshot_path: Path
    working_path: Path
    top_cell: str
    dbu: float
    input_sha256: str
    stats: dict[str, Any] = field(default_factory=new_stats)
    provided_rules: set[str] = field(default_factory=set)
    prompt: str = ""
    prepared: bool = False


@dataclass(frozen=True)
class FinalizeResult:
    """The final text, plus an optional one-shot reminder for the controller."""

    text: str
    reminder: str | None = None
    status: str | None = None


class DrcPolicy:
    """DRC semantics layered onto the generic controller."""

    def __init__(
        self,
        settings: Settings,
        knowledge: dict[str, Any],
        invoke: Invoke,
    ) -> None:
        self._knowledge = knowledge
        self._invoke = invoke
        self._stats = new_stats()
        self.state: DrcState | None = None
        self.current_prompt = ""
        deck.configure_deck(settings.sky130_drc_deck)

    @property
    def stats(self) -> dict[str, Any]:
        return self._stats

    def set_prompt(self, text: str) -> None:
        self.current_prompt = text
        self._stats["started_monotonic"] = time.monotonic()
        self._stats["text_only_retries"] = 0
        if self.state is not None:
            self.state.prompt = text

    @staticmethod
    def is_drc_task(text: str) -> bool:
        return bool(DRC_TASK.search(text))

    async def ensure_prepared(self) -> DrcState:
        """Snapshot the active layout and create the isolated working copy once."""

        if self.state is not None and self.state.prepared:
            return self.state

        stats = self._stats
        stats["started_monotonic"] = time.monotonic()
        stats["started_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        run_dir = PROJECT_ROOT / "runs" / stats["run_id"]
        run_dir.mkdir(parents=True, exist_ok=False)

        snapshot, top, dbu = await snapshot_active_layout(self._invoke, run_dir)
        before = sha256(snapshot)
        working = run_dir / ("working" + snapshot.suffix)
        shutil.copy2(snapshot, working)

        await self._invoke(
            "layout.show_file", {"path": str(working), "mode": "new"}
        )
        await assert_working_tab(self._invoke, working, top)

        stats["input_sha256"] = before
        stats["original_unchanged"] = True
        stats["prepared"] = True

        self.state = DrcState(
            run_id=stats["run_id"],
            run_dir=run_dir,
            snapshot_path=snapshot,
            working_path=working,
            top_cell=top,
            dbu=dbu,
            input_sha256=before,
            stats=stats,
            provided_rules=set(),
            prompt=self.current_prompt,
            prepared=True,
        )
        logger.info(
            "DRC run %s prepared: top=%s working=%s sha256=%s",
            stats["run_id"],
            top,
            working,
            before[:12],
        )
        return self.state

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate and execute one allowlisted tool with the DRC safety checks."""

        args = tools.validate_arguments(name, arguments)
        state = await self.ensure_prepared()
        stats = state.stats

        if name == "run_full_drc":
            if not self.is_drc_task(self.current_prompt):
                raise ValueError("Full DRC requires an explicit user DRC task")
            await assert_working_tab(
                self._invoke, state.working_path, state.top_cell
            )
            observation = await deck.run_full_drc(
                self._invoke, state.run_dir, stats
            )
            logger.info(
                "DRC run %s: %s violations (request %d/%d)",
                state.run_id,
                observation["rdb_summary"]["total_items"],
                stats["drc_requests"],
                stats["max_drc"],
            )
            observation, delivered = self._attach_pdk_rules(
                observation, state.provided_rules
            )
            state.provided_rules.update(delivered)
            return observation

        method = tools.TOOL_MAP[name]
        if name in tools.WRITE_TOOLS:
            is_mutation = not (
                name == "delete_shapes" and args.get("dry_run") is True
            )
            if is_mutation and stats["edits"] >= MAX_EDIT_ATTEMPTS:
                raise RuntimeError("Global geometry edit budget exhausted")
            await assert_working_tab(
                self._invoke, state.working_path, state.top_cell
            )
            if is_mutation:
                # Count BEFORE the RPC: a failed response can follow a mutation.
                stats["edits"] += 1
                logger.info(
                    "DRC run %s: edit %d/%d %s",
                    state.run_id,
                    stats["edits"],
                    MAX_EDIT_ATTEMPTS,
                    name,
                )

        result = await self._invoke(method, args)
        if (
            name in ("inspect_shapes", "inspect_instances", "inspect_hierarchy")
            and "truncated" not in result
        ):
            raise RuntimeError(f"{name} omitted truncation information")
        if name == "inspect_layout":
            result = {
                "cell": result.get("cell"),
                "dbu_um": result.get("dbu"),
                "top_cells": result.get("top_cells"),
                "layers": result.get("layers"),
            }
        return tools.redact_paths(result)

    def _attach_pdk_rules(
        self,
        observation: dict[str, Any],
        provided_rules: set[str],
    ) -> tuple[dict[str, Any], set[str]]:
        """Attach selected rule definitions without risking the DRC result."""

        context = pdk_knowledge.select_rules(
            self._knowledge, observation, provided_rules
        )
        enriched = {**observation, "pdk_knowledge": context}
        if len(json.dumps(enriched, ensure_ascii=False)) <= MAX_DRC_OBSERVATION_CHARS:
            return enriched, set(context["new_rules"])

        notice = {
            **observation,
            "pdk_knowledge": {
                "warning": "Rule context omitted due to observation size limit"
            },
        }
        if len(json.dumps(notice, ensure_ascii=False)) <= MAX_DRC_OBSERVATION_CHARS:
            return notice, set()
        return observation, set()

    def add_budget(self, result: dict[str, Any]) -> dict[str, Any]:
        """Attach the post-call budget snapshot to a model observation."""

        enriched = {**result, "remaining_budget": remaining_budget(self._stats)}
        limit = (
            MAX_DRC_OBSERVATION_CHARS
            if "rdb_summary" in enriched
            else MAX_OBSERVATION_CHARS
        )
        payload = json.dumps(enriched, ensure_ascii=False)
        if len(payload) > limit:
            raise RuntimeError(
                "Tool result too large; narrow the selector or limit"
            )
        return enriched

    async def finalize(
        self,
        answer: str,
        *,
        allow_reminder: bool = True,
    ) -> FinalizeResult:
        """Run the post-turn verification or return an honest failure."""

        if not self.is_drc_task(self.current_prompt):
            return FinalizeResult(answer)

        state = self.state
        if state is None:
            stats = self._stats
            said_final = bool(
                re.match(r"^[ \t]*FINAL:", answer or "", re.IGNORECASE)
            )
            if (
                allow_reminder
                and not said_final
                and stats["text_only_retries"] < 1
                and stats["tool_calls"] < MAX_TOOL_CALLS
            ):
                stats["text_only_retries"] += 1
                return FinalizeResult(
                    answer,
                    reminder=(
                        "You have not produced a post-edit zero-violation full "
                        "DRC result. Your last response contained no tool call. "
                        "If investigating, CALL a tool now; if repair is "
                        "impossible, reply FINAL: followed by the specific "
                        "blocker."
                    ),
                    status="NEEDS_TOOL",
                )
            result = {
                "status": "STOPPED_NO_REPAIR",
                "reason": (
                    "Model finished without inspecting the layout or running "
                    "the full DRC deck"
                ),
            }
            return FinalizeResult(
                _format_result(answer, result), status=result["status"]
            )

        stats = state.stats
        stats["original_unchanged"] = (
            sha256(state.snapshot_path) == state.input_sha256
        )
        if not stats["original_unchanged"]:
            result = {
                "status": "RUN_FAILED",
                "reason": "Input snapshot changed unexpectedly",
            }
            logger.error("DRC run %s: input snapshot changed", state.run_id)
            return FinalizeResult(
                _format_result(answer, result), status=result["status"]
            )

        if (
            stats["last_drc_count"] == 0
            and stats["edits_at_last_drc"] == stats["edits"]
        ):
            if stats["edits"]:
                result = await final_verification(
                    self._invoke,
                    state.working_path,
                    state.top_cell,
                    state.run_dir,
                    stats,
                )
                result = await self._restore_working_tab(state, result)
                return FinalizeResult(
                    _format_result(answer, result), status=result["status"]
                )
            result = {
                "status": "ALREADY_DRC_CLEAN",
                "reason": (
                    "Full deck reported zero violations; no geometry edit performed"
                ),
            }
            return FinalizeResult(
                _format_result(answer, result), status=result["status"]
            )

        said_final = bool(
            re.match(r"^[ \t]*FINAL:", answer or "", re.IGNORECASE)
        )
        if (
            allow_reminder
            and not said_final
            and stats["text_only_retries"] < 1
            and stats["tool_calls"] < MAX_TOOL_CALLS
        ):
            stats["text_only_retries"] += 1
            return FinalizeResult(
                answer,
                reminder=(
                    "You have not produced a post-edit zero-violation full DRC "
                    "result. Your last response contained no tool call. If "
                    "investigating, CALL a tool now; if repair is impossible, "
                    "reply FINAL: followed by the specific blocker."
                ),
                status="NEEDS_TOOL",
            )

        result = {
            "status": "STOPPED_NO_REPAIR",
            "reason": (
                "Model finished without a post-edit zero-violation full DRC result"
            ),
        }
        return FinalizeResult(
            _format_result(answer, result), status=result["status"]
        )

    async def _restore_working_tab(
        self,
        state: DrcState,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Leave the working copy active after saved-file verification.

        The verification opens the candidate in a new tab. The GUI is
        multi-turn, so a follow-up edit must still find the working tab active
        or the tab guard will (correctly) refuse it.
        """

        try:
            await self._invoke(
                "layout.show_file",
                {"path": str(state.working_path), "mode": "replace"},
            )
            await assert_working_tab(
                self._invoke, state.working_path, state.top_cell
            )
        except Exception as exc:  # noqa: BLE001 - keep the verified result
            logger.warning(
                "DRC run %s: could not restore the working tab: %s",
                state.run_id,
                exc,
            )
            reason = result.get("reason")
            note = f"Working tab could not be restored: {exc}"
            return {
                **result,
                "reason": f"{reason}; {note}" if reason else note,
            }
        return result

    def snapshot_state(self) -> DrcState | None:
        return copy.deepcopy(self.state)

    def restore_state(self, state: DrcState | None) -> None:
        self.state = copy.deepcopy(state)
        self._stats = self.state.stats if self.state is not None else new_stats()

    def reset(self) -> None:
        self.state = None
        self._stats = new_stats()
        self.current_prompt = ""


class BudgetedLLM:
    """Delegate to the real client and count model requests for DRC budgets."""

    def __init__(self, inner: Any, policy: DrcPolicy) -> None:
        self._inner = inner
        self._policy = policy

    @property
    def model(self) -> str:
        return str(getattr(self._inner, "model", "") or "")

    def set_model(self, model: str) -> None:
        self._inner.set_model(model)

    def build_tools(self, mcp_tools: Any) -> Any:
        return self._inner.build_tools(mcp_tools)

    async def generate(self, *args: Any, **kwargs: Any) -> Any:
        stats = self._policy.stats
        if time.monotonic() - stats["started_monotonic"] > MAX_WALL_SECONDS:
            raise DrcBudgetError("Wall-clock budget reached")
        if stats["api_requests"] >= MAX_API_REQUESTS:
            raise DrcBudgetError("API request budget exhausted")
        stats["api_requests"] += 1
        return await self._inner.generate(*args, **kwargs)

    async def aclose(self) -> None:
        await self._inner.aclose()


def _format_result(answer: str, result: dict[str, Any]) -> str:
    """Present the Python-owned verification result after the model's text."""

    status = result.get("status", "UNKNOWN")
    lines = [answer.strip(), "", f"**DRC verification: {status}**"]
    reason = result.get("reason")
    if reason:
        lines.append(str(reason))
    candidate = result.get("candidate_file")
    if candidate:
        lines.append(f"Candidate: `{candidate}`")
    count = result.get("final_saved_drc_violations")
    if count is not None:
        lines.append(f"Final saved-file violations: {count}")
    return "\n".join(line for line in lines if line != "").strip()
