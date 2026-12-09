"""Deterministic API context selection for checkpointed, rule-sequential repair.

The controller's conversation and checkpoint snapshots remain authoritative.
No LLM calls, geometry mutations, or DRC runs are performed here.
"""

from copy import deepcopy
import json
from pathlib import Path

from autodrc import drc


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _revision(stats):
    return (stats["edits"], stats.get("checkpoint_metrics", {}).get("restores", 0))


def _groups(messages):
    """One assistant response + ALL tool responses + any following reminders."""
    groups = []
    for index, message in enumerate(messages[2:], 2):
        if message["role"] == "assistant":
            groups.append((index, [message]))
        elif message["role"] == "user" and message.get("content", "").startswith(
            "Controller restored a verified checkpoint "
        ):
            continue  # superseded by authoritative state and persistent failure history
        elif groups:
            groups[-1][1].append(message)
        elif message["role"] == "tool":
            raise RuntimeError("Orphan tool result before first interaction")
        # Initial baseline / rollback-only user messages are replaced by state.
    return groups


class ContextManager:
    def __init__(
        self,
        directory,
        active_rule,
        window_size,
        stats,
        checkpoints,
        permanent,
        initial_observation,
        validate_boundary,
    ):
        if type(window_size) is not int or window_size < 1:
            raise ValueError("window_size must be a positive integer")
        self.directory = Path(directory)
        self.rule = active_rule
        self.window = window_size
        self.stats = stats
        self.checkpoints = checkpoints
        self.permanent = deepcopy(permanent[:2])
        self.validate_boundary = validate_boundary
        self.failures = []
        self.pending = []
        self.read_revisions = {}
        self.targets = {}
        self.target_revision = _revision(stats)
        self.pdk = {}
        self.pdk_status = None
        self._cached_report = None
        self._cached_observation = None
        self.remember_pdk(initial_observation)
        self.trace(
            "phase_start",
            messages=deepcopy(permanent),
            checkpoint=checkpoints.latest["checkpoint_id"],
        )

    def trace(self, event, **fields):
        record = dict(
            event=event,
            active_rule=self.rule,
            api_request=self.stats["api_requests"],
            **fields,
        )
        with (self.directory / "context_trace.jsonl").open(
            "a", encoding="utf-8"
        ) as stream:
            stream.write(_json(record) + "\n")

    def remember_pdk(self, observation):
        context = observation.get("pdk_knowledge", {})
        status = context.get("deck_status")
        if status == "digest_mismatch_or_missing":
            self.pdk.clear()
        self.pdk_status = status or self.pdk_status
        self.pdk.update(deepcopy(context.get("new_rules", {})))

    def _fresh_targets(self):
        revision = _revision(self.stats)
        if revision != self.target_revision:
            self.targets.clear()
            self.target_revision = revision
        return revision

    def note_read(self, name, batch_start, call_id, observation):
        # Only successful read observations, never errors, skipped calls or writes.
        if (
            not (name.startswith("inspect_") or name in ("list_cells", "compare_cells"))
            or "error" in observation
            or observation.get("status") in ("ERROR", "REJECTED", "SKIPPED")
        ):
            return
        revision = self._fresh_targets()
        self.read_revisions[(batch_start, call_id)] = revision
        if name == "inspect_shapes":
            for shape in observation.get("shapes", []):
                sid = shape.get("shape_id")
                if isinstance(sid, str):
                    self.targets[sid] = deepcopy(shape)

    def prepare_edit(self, name, arguments):
        self._fresh_targets()
        ids = arguments.get("shape_ids", []) if isinstance(arguments, dict) else []
        rows = (
            [
                deepcopy(self.targets[sid])
                for sid in ids
                if isinstance(sid, str) and sid in self.targets
            ]
            if isinstance(ids, list)
            else []
        )
        return dict(
            tool=name,
            arguments=deepcopy(arguments),
            inspected_target_geometry=rows,
            revision_before=list(_revision(self.stats)),
            api_request=self.stats["api_requests"],
        )

    def finish_edit(self, record, edits_before, outcome):
        if self.stats["edits"] != edits_before:
            record = {
                **record,
                "outcome": deepcopy(outcome),
                "revision_after": list(_revision(self.stats)),
            }
            self.pending.append(record)
            self.trace("edit_attempt", edit=record)
        self._fresh_targets()

    def _report(self, result, rule):
        """Native report, with existing per-rule marker cap and explicit truncation."""
        if result is None:
            return None
        if rule is not None:
            scoped = drc.scoped_observation(result, self.directory, rule)
        else:
            scoped = result
        return {
            k: deepcopy(scoped[k])
            for k in (
                "report_file",
                "deck_sha256",
                "rdb_summary",
                "rdb_markers",
                "global_total_items",
            )
            if k in scoped
        }

    def record_failure(self, reason, rejected_result=None, failed_call=None):
        """Capture *before* restore removes evidence; never infer a root cause.

        For a tool error/termination there may be no rejected DRC report. Record
        that absence explicitly rather than reusing the accepted report.
        """
        cp = self.checkpoints
        record = {
            "attempt_id": len(self.failures) + 1,
            "checkpoint_id": cp.latest["checkpoint_id"],
            "active_rule": self.rule,
            "historical_only": True,
            "reason": deepcopy(reason),
            "attempted_edits": deepcopy(self.pending),
            "failed_call": deepcopy(failed_call),
            "accepted_before": self._report(cp.last_result, self.rule),
            "rejected_after": self._report(rejected_result, self.rule),
            "regressions": {},
        }
        if rejected_result is not None:
            after = drc.rule_counts(rejected_result["rdb_summary"])
            before = cp.latest["rule_counts"]
            for rule, count in sorted(after.items()):
                if rule != self.rule and count > before.get(rule, 0):
                    record["regressions"][rule] = {
                        "before": before.get(rule, 0),
                        "after": count,
                        "rejected_marker_evidence": self._report(rejected_result, rule),
                    }
        # Separate append-only file survives rule handoff and rollback.
        with (self.directory / "failed_attempts.jsonl").open(
            "a", encoding="utf-8"
        ) as stream:
            stream.write(_json(record) + "\n")
        self.failures.append(record)
        self.stats["context_metrics"]["failed_attempts_recorded"] += 1
        self.trace(
            "failure_recorded",
            attempt_id=record["attempt_id"],
            checkpoint_id=record["checkpoint_id"],
        )

    async def recover(self, reason, rejected_result=None, failed_call=None):
        """Always recover layout even if evidence recording fails; report separately."""
        history_error = None
        try:
            self.record_failure(reason, rejected_result, failed_call)
        except Exception as error:
            history_error = type(error).__name__ + ": " + str(error)
        restored = await self.checkpoints.restore(reason)
        return restored, history_error

    def restored(self, notice):
        self.pending.clear()
        self.read_revisions.clear()
        self.targets.clear()
        self.target_revision = _revision(self.stats)
        content = notice.get("content", "")
        if "\nFresh verified DRC: " in content:
            self.remember_pdk(json.loads(content.split("\nFresh verified DRC: ", 1)[1]))
        self.trace(
            "checkpoint_restored",
            notice=deepcopy(notice),
            checkpoint=self.checkpoints.latest["checkpoint_id"],
        )

    def accepted(self):
        self.pending.clear()
        self.trace(
            "checkpoint_accepted", checkpoint=self.checkpoints.latest["checkpoint_id"]
        )

    @staticmethod
    def _compact_report(report):
        if report is None:
            return None
        markers = report.get("rdb_markers", {})
        return {
            "report_file": report["report_file"],
            "total_items": report["rdb_summary"]["total_items"],
            "global_total_items": report.get("global_total_items"),
            "units": markers.get("units"),
            "coordinate_reference": markers.get("coordinate_reference"),
            "markers_truncated": markers.get("markers_truncated"),
            "markers": [
                {
                    k: m[k]
                    for k in ("category", "cell", "bbox_um", "geometry_values")
                    if k in m
                }
                for m in markers.get("markers", [])
            ],
        }

    @classmethod
    def _compact_failure(cls, record):
        value = {
            **record,
            "accepted_before": cls._compact_report(record["accepted_before"]),
            "rejected_after": cls._compact_report(record["rejected_after"]),
        }
        value["regressions"] = {
            rule: {
                **entry,
                "rejected_marker_evidence": cls._compact_report(
                    entry["rejected_marker_evidence"]
                ),
            }
            for rule, entry in record["regressions"].items()
        }
        return value

    def build(self, messages, remaining_budget):
        self.validate_boundary(messages)
        cp = self.checkpoints
        revision = self._fresh_targets()
        groups = _groups(messages)
        current_reads = {
            key for key, rev in self.read_revisions.items() if rev == revision
        }
        cutoff = max(0, len(groups) - self.window)
        selected = []
        pinned = 0
        current_read_ids = []
        for i, (start, group) in enumerate(groups):
            # Preserve complete batches containing observations/IDs from the
            # current revision, even if outside the nominal window. No partial
            # tool-call batches. Index + call ID handles providers reusing IDs.
            pin = any((start, m.get("tool_call_id")) in current_reads for m in group)
            if i >= cutoff or pin:
                names = {
                    c["id"]: c["function"]["name"]
                    for c in group[0].get("tool_calls", [])
                }
                for original in group:
                    message = deepcopy(original)
                    cid = message.get("tool_call_id")
                    name = names.get(cid, "")
                    if message["role"] == "tool" and (
                        name.startswith("inspect_")
                        or name in ("list_cells", "compare_cells")
                    ):
                        value = json.loads(message["content"])
                        is_current = (start, cid) in current_reads
                        if isinstance(value, dict):
                            value["_controller_context"] = (
                                "current_revision"
                                if is_current
                                else "historical_or_unsuccessful; re-inspect before use"
                            )
                            message["content"] = _json(value)
                        if is_current:
                            current_read_ids.append(cid)
                    selected.append(message)
                pinned += int(i < cutoff and pin)
        verified = cp.last_result
        key = (cp.latest["checkpoint_id"], verified["report_file"])
        if key != self._cached_report:
            self._cached_observation = self._report(verified, self.rule)
            self._cached_report = key
        state = {
            "active_rule": self.rule,
            "checkpoint_id": cp.latest["checkpoint_id"],
            "revision": list(revision),
            "unverified_edits": cp.dirty,
            "latest_verified_drc": self._cached_observation,
            "drc_is_current_geometry": not cp.dirty
            and self.stats["edits_at_last_drc"] == self.stats["edits"],
            "remaining_budget": remaining_budget,
            "pdk_deck_status": self.pdk_status,
            "retained_pdk_rules": self.pdk,
            "current_revision_read_tool_call_ids": current_read_ids,
            "pending_edits_since_checkpoint_historical_geometry": self.pending,
            "failed_attempt_history_historical_only": [
                self._compact_failure(f) for f in self.failures
            ],
        }
        # Append after the window so fresh facts override stale budgets/markers.
        # Keep original messages and snapshots unmodified.
        notice = {
            "role": "user",
            "content": (
                "CONTROLLER CURRENT ENGINEERING STATE (authoritative; overrides older observations). "
                "The latest verified DRC describes the accepted checkpoint; if unverified_edits is true, "
                "it is NOT a DRC result for the modified layout. Only read tool results marked "
                "_controller_context=current_revision are current-revision observations. Other inspection "
                "results, pending-edit target geometry and failed-attempt records are historical; "
                "re-inspect before using them as current geometry. Historical shape IDs are not valid "
                "references. Do not repeat rejected repairs without new evidence. Regressions in the "
                "failure history are constraints to preserve, not new repair targets. "
                "A missing rejected report means no verified rejected-state DRC is available. "
                "The nominal window may retain extra complete batches for current observations.\n"
                + _json(state)
            ),
        }
        selected_messages = deepcopy(self.permanent + selected + [notice])
        self.validate_boundary(selected_messages)
        full_chars = len(_json(messages))
        selected_chars = len(_json(selected_messages))
        metrics = self.stats["context_metrics"]
        metrics["requests_built"] += 1
        metrics["full_history_message_chars"] += full_chars
        metrics["selected_message_chars"] += selected_chars
        metrics["max_selected_message_chars"] = max(
            metrics["max_selected_message_chars"], selected_chars
        )
        metrics["max_pinned_interactions"] = max(
            metrics["max_pinned_interactions"], pinned
        )
        self.trace(
            "request_context",
            full_messages=len(messages),
            selected_messages=len(selected_messages),
            full_history_chars=full_chars,
            selected_chars=selected_chars,
            pinned_interactions=pinned,
            retained_assistant_call_ids=[
                c["id"] for m in selected for c in m.get("tool_calls", [])
            ],
            state=notice,
        )
        return selected_messages
