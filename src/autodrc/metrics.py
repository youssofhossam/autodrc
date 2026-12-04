"""Per-run benchmark metrics.

The CSV under ``runs/metrics.csv`` is the aggregate table for experiments.  A
complete JSON snapshot is written into each run directory so a row can still be
recovered if the aggregate file is lost or a parallel writer misbehaves.

This module performs local file I/O only.  Langfuse mirroring is handled by
:mod:`autodrc.observability` so a remote failure can never prevent a local row
from being written.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - non-Unix fallback
    fcntl = None

COLUMNS = [
    "run_id",
    "case_id",
    "experiment_tag",
    "gds_file",
    "started_utc",
    "ended_utc",
    "elapsed_seconds",
    "model",
    "status",
    "reason",
    "original_unchanged",
    "input_sha256",
    "api_requests",
    "tool_calls",
    "drc_requests",
    "geometry_edit_attempts",
    "initial_drc_violations",
    "last_drc_violations",
    "final_saved_drc_violations",
    "drc_counts",
    "drc_last_categories",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "token_usage_complete",
    "candidate_file",
    "drc_check_count",
    "drc_failed_attempts",
    "drc_best_violations",
    "drc_deltas",
    "drc_reduction_pct",
    "final_drc_reduction_pct",
    "drc_closed",
    "closure_status",
    "context_tokens",
    "peak_context_tokens",
    "context_chars",
    "peak_context_chars",
]

NUMERIC_SCORE_FIELDS = (
    "elapsed_seconds",
    "api_requests",
    "tool_calls",
    "drc_requests",
    "geometry_edit_attempts",
    "initial_drc_violations",
    "last_drc_violations",
    "final_saved_drc_violations",
    "drc_check_count",
    "drc_failed_attempts",
    "drc_best_violations",
    "drc_reduction_pct",
    "final_drc_reduction_pct",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "peak_context_tokens",
    "peak_context_chars",
)

BOOLEAN_SCORE_FIELDS = (
    "original_unchanged",
    "token_usage_complete",
    "drc_closed",
)

CATEGORICAL_SCORE_FIELDS = (
    "status",
    "closure_status",
)

_CLOSURE_BY_STATUS = {
    "DRC_REPAIR_SUCCESS": "closed",
    "ALREADY_DRC_CLEAN": "already_clean",
    "STOPPED_NO_REPAIR": "not_closed",
    "RUN_FAILED": "failed",
}


def _as_list(value):
    return value if isinstance(value, list) else []


def _as_int(value, default=0):
    return value if type(value) is int else default


def _reduction_pct(initial, final):
    """Return a signed percentage, or None when it is undefined."""
    if type(initial) is not int or type(final) is not int or initial <= 0:
        return None
    return round((initial - final) / initial * 100.0, 2)


def closure_status(status):
    """Map the run status to the normalized closure status."""
    if not isinstance(status, str):
        return "unknown"
    return _CLOSURE_BY_STATUS.get(status, "unknown")


def build_row(
    *,
    stats,
    result,
    model,
    experiment_tag,
    ended_utc,
    elapsed_seconds,
):
    """Build one row containing both CSV fields and JSON-only detail.

    ``drc_checks`` is deliberately JSON-only: it can contain per-rule category
    counts for every DRC check and would make the aggregate CSV unwieldy.
    """
    result = result if isinstance(result, dict) else {}
    counts = _as_list(stats.get("drc_counts"))
    checks = _as_list(stats.get("drc_checks"))
    context_tokens = _as_list(stats.get("context_tokens"))
    context_chars = _as_list(stats.get("context_chars"))

    initial = counts[0] if counts else None
    last = counts[-1] if counts else None
    final_saved = result.get("final_saved_drc_violations")
    closure = closure_status(result.get("status"))
    input_sha256 = stats.get("input_sha256")
    case_id = stats.get("case_id")
    if not case_id and isinstance(input_sha256, str) and input_sha256:
        case_id = input_sha256[:12]

    last_categories = None
    if checks and isinstance(checks[-1], dict):
        categories = checks[-1].get("categories")
        if isinstance(categories, list):
            last_categories = categories

    api_requests = _as_int(stats.get("api_requests"))
    usage_samples = _as_int(stats.get("usage_samples"))
    drc_requests = _as_int(stats.get("drc_requests"))

    peak_tokens = [value for value in context_tokens if type(value) is int]
    peak_chars = [value for value in context_chars if type(value) is int]

    return {
        "run_id": stats.get("run_id"),
        "case_id": case_id,
        "experiment_tag": experiment_tag,
        "gds_file": stats.get("gds_file"),
        "started_utc": stats.get("started_utc"),
        "ended_utc": ended_utc,
        "elapsed_seconds": (
            round(float(elapsed_seconds), 3)
            if isinstance(elapsed_seconds, (int, float))
            else None
        ),
        "model": model,
        "status": result.get("status"),
        "reason": result.get("reason"),
        "original_unchanged": stats.get("original_unchanged"),
        "input_sha256": input_sha256,
        "api_requests": api_requests,
        "tool_calls": _as_int(stats.get("tool_calls")),
        "drc_requests": drc_requests,
        "geometry_edit_attempts": _as_int(stats.get("edits")),
        "initial_drc_violations": initial,
        "last_drc_violations": (
            stats.get("last_drc_count")
            if stats.get("last_drc_count") is not None
            else last
        ),
        "final_saved_drc_violations": final_saved,
        "drc_counts": counts,
        "drc_last_categories": last_categories,
        "input_tokens": _as_int(stats.get("input_tokens")),
        "output_tokens": _as_int(stats.get("output_tokens")),
        "total_tokens": _as_int(stats.get("total_tokens")),
        "token_usage_complete": api_requests > 0 and usage_samples == api_requests,
        "candidate_file": result.get("candidate_file"),
        "drc_check_count": len(counts),
        "drc_failed_attempts": max(0, drc_requests - len(counts)),
        "drc_best_violations": min(counts) if counts else None,
        "drc_deltas": [
            current - previous for previous, current in zip(counts, counts[1:])
        ],
        "drc_reduction_pct": _reduction_pct(initial, last),
        "final_drc_reduction_pct": _reduction_pct(initial, final_saved),
        "drc_closed": closure in ("closed", "already_clean"),
        "closure_status": closure,
        "context_tokens": context_tokens,
        "peak_context_tokens": max(peak_tokens) if peak_tokens else None,
        "context_chars": context_chars,
        "peak_context_chars": max(peak_chars) if peak_chars else None,
        # JSON-only detail, intentionally excluded from COLUMNS.
        "drc_checks": checks,
    }


def _csv_value(value):
    """Serialize one Python value into a CSV cell."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def _write_json(path: Path, row) -> None:
    """Write the complete row atomically."""
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(row, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _append_csv(path: Path, row) -> None:
    """Append one row, creating the header once and locking concurrent writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8", newline="") as stream:
        if fcntl is not None:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            stream.seek(0)
            first_line = stream.readline()
            writer = csv.DictWriter(
                stream,
                fieldnames=COLUMNS,
                extrasaction="ignore",
            )
            if not first_line.strip():
                writer.writeheader()
            else:
                header = next(csv.reader([first_line]))
                if header != COLUMNS:
                    raise RuntimeError(
                        "Existing metrics CSV header does not match COLUMNS; "
                        f"refusing to append to {path}"
                    )
            writer.writerow({name: _csv_value(row.get(name)) for name in COLUMNS})
            stream.flush()
            os.fsync(stream.fileno())
        finally:
            if fcntl is not None:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def write_local(row, *, run_dir, csv_path):
    """Write the per-run JSON snapshot and append the aggregate CSV row.

    Returns ``(json_path, csv_path)`` for logging or tests.
    """
    run_dir = Path(run_dir)
    csv_path = Path(csv_path)
    run_dir.mkdir(parents=True, exist_ok=True)

    json_path = run_dir / "metrics.json"
    _write_json(json_path, row)
    _append_csv(csv_path, row)
    return json_path, csv_path
