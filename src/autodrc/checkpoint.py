"""Controller-owned, count-accepted layout checkpoints. No LLM or undo dependency.

A checkpoint is a saved physical layout, not an LVS or signoff certificate.
The immutable archive is never opened for editing. Restore uses a copied file
and the existing working-tab reload contract. The recovery DRC uses one reserved
slot from the shared DRC budget, even when model tool/API budgets are exhausted.
"""

import hashlib
import json
import os
import shutil
import time
from uuid import uuid4
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from autodrc import drc, tools


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def report_signature(result, directory):
    """Validate all native marker categories; compare an order-independent multiset.

    Used for restoring the same layout, NOT to infer marker identity across repairs.
    Exact raw marker values may conservatively reject equivalent reordered geometry.
    """
    counts = drc.rule_counts(result["rdb_summary"])
    name = result["report_file"]
    if (
        not isinstance(name, str)
        or Path(name).name != name
        or not name.endswith(".lyrdb")
    ):
        raise RuntimeError("Invalid checkpoint report filename")
    root = ET.parse(Path(directory) / "drc_reports" / name).getroot()
    if root.tag != "report-database" or root.find("items") is None:
        raise RuntimeError("Invalid checkpoint marker database")
    records = []
    native = Counter()
    for item in root.find("items").findall("item"):
        category = drc._category_lookup_key(item.findtext("category") or "")
        native[category] += 1
        records.append(
            (
                category,
                item.findtext("cell") or "",
                item.findtext("multiplicity") or "",
                tuple(
                    sorted((v.text or "").strip() for v in item.findall("values/value"))
                ),
            )
        )
    if dict(native) != counts:
        raise RuntimeError("Checkpoint native report and counts disagree")
    signature = hashlib.sha256(
        json.dumps(sorted(records), ensure_ascii=False).encode()
    ).hexdigest()
    return counts, signature


class Checkpoints:
    def __init__(self, session, working, top, directory, stats, assert_tab, log, dbu):
        self.session, self.working, self.top = session, Path(working), top
        self.directory, self.stats = Path(directory), stats
        self.assert_tab, self.log, self.dbu = assert_tab, log, dbu
        self.latest = None
        self.dirty = False
        self.recovery_failed = False
        self.last_result = None
        self.last_rejection = None
        self.attempts = []
        self.attempt_count = 0
        self.stats["checkpoint_metrics"] = {
            "saved": 0,
            "restores": 0,
            "rejected": 0,
            "seconds": 0.0,
        }

    def available(self):
        return self.stats["max_drc"] - self.stats["drc_requests"]

    async def save(self, result, active_rule=None):
        if self.stats["edits_at_last_drc"] != self.stats["edits"]:
            raise RuntimeError("Cannot checkpoint stale DRC evidence")
        counts, signature = report_signature(result, self.directory)
        started = time.monotonic()
        try:
            await self.assert_tab(self.session, self.working, self.top)
            root = self.directory / "checkpoints"
            root.mkdir(parents=True, exist_ok=True)
            folder = root / f"CP_{self.stats['checkpoint_metrics']['saved']:03d}"
            # An incomplete save stays in a staging folder; a later successful
            # attempt can still publish the same next checkpoint number.
            staging = root / (".pending-" + uuid4().hex)
            staging.mkdir()
            layout = staging / ("layout" + self.working.suffix)
            await tools.call(self.session, "layout.save_file", {"path": str(layout)})
            if not layout.is_file() or not layout.stat().st_size:
                raise RuntimeError("Checkpoint save produced no layout")
            # Never promote an archive that KLayout has made the active edit target.
            await self.assert_tab(self.session, self.working, self.top)
            info = await tools.call(
                self.session, "layout.file_info", {"path": str(layout)}
            )
            if (
                self.top not in info.get("top_cells", [])
                or abs(float(info.get("dbu", -1)) - self.dbu) > 1e-12
            ):
                raise RuntimeError("Checkpoint file top cell or DBU mismatch")
            meta = {
                "checkpoint_id": folder.name,
                "layout": str(folder / layout.name),
                "layout_sha256": digest(layout),
                "deck_sha256": result["deck_sha256"],
                "report_file": result["report_file"],
                "marker_signature": signature,
                "rule_counts": counts,
                "active_rule": active_rule,
                "edits_at_save": self.stats["edits"],
                "acceptance": "per-rule counts; not electrical verification",
            }
            (staging / "metadata.json").write_text(
                json.dumps(meta, indent=2), encoding="utf-8"
            )
            if folder.exists():
                raise RuntimeError(
                    "Checkpoint archive already exists; refusing overwrite"
                )
            os.replace(staging, folder)
            self.latest, self.last_result, self.dirty = meta, result, False
            self.attempts, self.attempt_count = [], 0
            self.stats["checkpoint_metrics"]["saved"] += 1
            self.log(
                "CHECKPOINT SAVED", folder.name, "violations", sum(counts.values())
            )
        finally:
            self.stats["checkpoint_metrics"]["seconds"] += time.monotonic() - started

    def before_edit(self, name, arguments):
        if self.latest is None or self.recovery_failed:
            raise RuntimeError("No usable checkpoint for edit")
        # One ordinary verification plus one controller recovery/final slot.
        if self.available() < 2:
            raise RuntimeError("Checkpoint recovery DRC slot reserved; no edit allowed")
        self.dirty = True  # before RPC, including ambiguous failed writes
        self.attempt_count += 1
        # Bounded historical descriptions, not current geometry observations.
        self.attempts.append(
            {
                "tool": name,
                "arguments_excerpt": json.dumps(arguments, ensure_ascii=False)[:600],
            }
        )
        self.attempts = self.attempts[-4:]

    async def evaluate(self, result, active_rule):
        counts, signature = report_signature(result, self.directory)
        old = self.latest
        if old is None:
            await self.save(result, active_rule)
            return None
        if result["deck_sha256"] != old["deck_sha256"]:
            raise RuntimeError("DRC deck changed since checkpoint")
        before = old["rule_counts"]
        if not self.dirty:
            if counts != before or signature != old["marker_signature"]:
                raise RuntimeError("Layout/report changed without a tracked mutation")
            self.last_result = result
            return None
        increases = {
            rule: count - before.get(rule, 0)
            for rule, count in counts.items()
            if count > before.get(rule, 0)
        }
        progress = (
            counts.get(active_rule, 0) < before.get(active_rule, 0)
            if active_rule is not None
            else sum(counts.values()) < sum(before.values())
        )
        if progress and not increases:
            await self.save(result, active_rule)
            return None
        self.stats["checkpoint_metrics"]["rejected"] += 1
        # Do not expose other rules' violation details in a sequential phase.
        reason = {
            "reason": "Per-rule count regression"
            if increases
            else "No target-rule progress",
            "before_total": sum(before.values()),
            "rejected_total": sum(counts.values()),
            "active_rule_before": before.get(active_rule) if active_rule else None,
            "active_rule_after": counts.get(active_rule, 0) if active_rule else None,
            "regression_count": sum(increases.values()),
        }
        self.log(
            "CHECKPOINT REJECTED",
            json.dumps(reason),
            "regressions",
            json.dumps(increases),
        )
        return reason

    async def restore(self, reason):
        """Reload an archive copy and verify full native report; fail closed on error."""
        if self.latest is None or self.recovery_failed:
            raise RuntimeError("No recoverable checkpoint")
        started = time.monotonic()
        self.recovery_failed = (
            True  # prevent retrying an ambiguous recovery automatically
        )
        self.stats["edits_at_last_drc"] = -1
        try:
            cp = self.latest
            source = Path(cp["layout"])
            if digest(source) != cp["layout_sha256"]:
                raise RuntimeError("Checkpoint archive hash mismatch")
            await self.assert_tab(self.session, self.working, self.top)
            if self.available() < 1:
                raise RuntimeError("Reserved recovery DRC slot unavailable")
            temp = self.working.with_name(self.working.name + ".restore.tmp")
            shutil.copyfile(source, temp)
            if digest(temp) != cp["layout_sha256"]:
                raise RuntimeError("Restored copy hash mismatch")
            os.replace(temp, self.working)
            await tools.call(
                self.session,
                "layout.show_file",
                {"path": str(self.working), "mode": "replace"},
            )
            await self.assert_tab(self.session, self.working, self.top)
            if digest(self.working) != cp["layout_sha256"]:
                raise RuntimeError("Working copy changed during reload")
            result = await drc.run_full_drc(self.session, self.directory, self.stats)
            counts, signature = report_signature(result, self.directory)
            if (
                result["deck_sha256"] != cp["deck_sha256"]
                or counts != cp["rule_counts"]
                or signature != cp["marker_signature"]
            ):
                raise RuntimeError(
                    "Restored layout DRC does not match checkpoint evidence"
                )
            self.last_result = result
            self.last_rejection = {
                **reason,
                "attempted_edits": self.attempt_count,
                "last_edit_requests_historical_only": self.attempts,
            }
            self.attempts, self.attempt_count = [], 0
            self.dirty, self.recovery_failed = False, False
            self.stats["checkpoint_metrics"]["restores"] += 1
            self.log(
                "CHECKPOINT RESTORED",
                cp["checkpoint_id"],
                "violations",
                sum(counts.values()),
            )
            return result
        except BaseException:
            self.stats["edits_at_last_drc"] = -1
            raise
        finally:
            self.stats["checkpoint_metrics"]["seconds"] += time.monotonic() - started
