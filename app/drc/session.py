"""V1 working-copy, budget, tab-guard and final-verification helpers."""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.autodrc import drc

MAX_API_REQUESTS = 150
MAX_TOOL_CALLS = 200
MAX_DRC_RUNS = 35
MAX_EDIT_ATTEMPTS = 100
MAX_WALL_SECONDS = 40 * 60
MAX_OBSERVATION_CHARS = 30_000
MAX_DRC_OBSERVATION_CHARS = 60_000

Invoke = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def new_stats(case_id: str = "active_layout") -> dict[str, Any]:
    """Create the per-run counters and evidence used by the DRC policy."""

    return {
        "run_id": datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + uuid4().hex[:8],
        "case_id": case_id,
        "started_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "started_monotonic": time.monotonic(),
        "api_requests": 0,
        "tool_calls": 0,
        "drc_requests": 0,
        "max_drc": MAX_DRC_RUNS,
        "edits": 0,
        "drc_counts": [],
        "last_drc_count": None,
        "edits_at_last_drc": -1,
        "input_sha256": None,
        "original_unchanged": None,
        "deck_sha256": None,
        "text_only_retries": 0,
        "prepared": False,
    }


def remaining_budget(
    stats: dict[str, Any],
    max_api_requests: int = MAX_API_REQUESTS,
) -> dict[str, int]:
    """Report remaining shared limits after a tool attempt."""

    return {
        "api_requests": max(0, max_api_requests - stats["api_requests"]),
        "tool_calls": max(0, MAX_TOOL_CALLS - stats["tool_calls"]),
        "drc_runs": max(
            0, min(MAX_DRC_RUNS, stats["max_drc"]) - stats["drc_requests"]
        ),
        "geometry_edits": max(0, MAX_EDIT_ATTEMPTS - stats["edits"]),
    }


def sha256(path: Path) -> str:
    """Fingerprint a file to prove the snapshot's bytes were not changed."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


async def snapshot_active_layout(
    invoke: Invoke,
    directory: Path,
) -> tuple[Path, str, float]:
    """Save the active KLayout layout, including unsaved modifications."""

    active = await invoke("layout.info", {"verbosity": "summary"})
    top = active.get("cell")
    tops = active.get("top_cells")
    dbu = active.get("dbu")
    if active.get("auto_created_layout") is True:
        raise RuntimeError("KLink created an empty layout; open a real layout first")
    if not isinstance(top, str) or not isinstance(tops, list) or top not in tops:
        raise RuntimeError("Select your design's top cell in the active KLayout tab")
    if type(dbu) not in (int, float) or dbu <= 0:
        raise RuntimeError("Active layout DBU is invalid")

    suffix = Path(active.get("file") or "").suffix.lower()
    if suffix not in (".gds", ".gds2", ".oas", ".oasis"):
        suffix = ".gds"
    original_snapshot = Path(directory) / ("input_snapshot" + suffix)
    await invoke("layout.save_file", {"path": str(original_snapshot)})
    if not original_snapshot.is_file() or original_snapshot.stat().st_size <= 0:
        raise RuntimeError("KLayout did not save a non-empty snapshot")
    info = await invoke("layout.file_info", {"path": str(original_snapshot)})
    if (
        info.get("top_cells") != tops
        or abs(float(info.get("dbu", -1)) - float(dbu)) > 1e-12
    ):
        raise RuntimeError("Active layout and saved snapshot do not agree")
    return original_snapshot, top, dbu


async def assert_working_tab(invoke: Invoke, working: Path, top: str) -> None:
    """Ensure a GUI tab switch cannot redirect writes/DRC to the original GDS."""

    active = await invoke("layout.info", {"verbosity": "summary"})
    if Path(active.get("file") or "").resolve() != Path(working).resolve():
        raise RuntimeError(
            "Working GDS tab is no longer active; refusing modification/DRC"
        )
    if active.get("cell") != top:
        raise RuntimeError(
            "Top cell changed while agent was running; select the working top cell"
        )


async def final_verification(
    invoke: Invoke,
    working: Path,
    top: str,
    directory: Path,
    stats: dict[str, Any],
) -> dict[str, Any]:
    """Save, reload, and run the same full deck before claiming repaired status."""

    if stats["drc_requests"] >= stats["max_drc"]:
        return {
            "status": "STOPPED_NO_REPAIR",
            "reason": "No DRC budget left for saved-file verification",
        }

    await assert_working_tab(invoke, working, top)
    candidate = Path(directory) / ("repaired_candidate" + Path(working).suffix)
    await invoke("layout.save_file", {"path": str(candidate)})
    if not candidate.is_file() or candidate.stat().st_size == 0:
        raise RuntimeError("Candidate GDS was not saved")

    await invoke("layout.show_file", {"path": str(candidate), "mode": "new"})
    await assert_working_tab(invoke, candidate, top)
    result = await drc.run_full_drc(invoke, directory, stats)
    count = result["rdb_summary"]["total_items"]
    if count != 0:
        return {
            "status": "STOPPED_NO_REPAIR",
            "reason": f"Saved candidate still has {count} DRC violations",
            "candidate_file": str(candidate),
            "final_saved_drc_violations": count,
        }
    return {
        "status": "DRC_REPAIR_SUCCESS",
        "reason": "Saved candidate reopened and passed full configured SKY130 DRC",
        "candidate_file": str(candidate),
        "final_saved_drc_violations": 0,
    }
