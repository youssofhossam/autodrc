"""Minimal append-only experiment ledger; no API or KLayout calls here."""

import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path


COLUMNS = [
    "run_id",
    "case_id",
    "experiment_tag",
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
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "token_usage_complete",
    "deck_sha256",
    "candidate_file",
]


def _safe(value):
    """Avoid CSV formula injection and reduce output to one spreadsheet cell."""
    if value is None:
        return ""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def make_row(stats, result, model, experiment_tag, original_unchanged):
    """Summarize the observed run, including failures, without new tool calls."""
    counts = stats["drc_counts"]
    usage_complete = (
        stats["usage_samples"] == stats["api_requests"] and stats["api_requests"] > 0
    )
    final = result.get("final_saved_drc_violations")
    row = {
        "run_id": stats["run_id"],
        "case_id": stats["case_id"],
        "experiment_tag": experiment_tag,
        "started_utc": stats["started_utc"],
        "ended_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "elapsed_seconds": round(time.monotonic() - stats["started_monotonic"], 2),
        "model": model,
        "status": result.get("status", "RUN_FAILED"),
        "reason": result.get("reason", ""),
        "original_unchanged": original_unchanged,
        "input_sha256": stats.get("input_sha256", ""),
        "api_requests": stats["api_requests"],
        "tool_calls": stats["tool_calls"],
        "drc_requests": stats["drc_requests"],
        "geometry_edit_attempts": stats["edits"],
        "initial_drc_violations": counts[0] if counts else None,
        "last_drc_violations": counts[-1] if counts else None,
        "final_saved_drc_violations": final,
        "drc_counts": json.dumps(counts),
        "input_tokens": stats["input_tokens"] if stats["usage_samples"] else None,
        "output_tokens": stats["output_tokens"] if stats["usage_samples"] else None,
        "total_tokens": stats["total_tokens"] if stats["usage_samples"] else None,
        "token_usage_complete": str(usage_complete).lower(),
        "deck_sha256": stats.get("deck_sha256", ""),
        "candidate_file": Path(result["candidate_file"]).name
        if result.get("candidate_file")
        else "",
    }
    return {name: _safe(row[name]) for name in COLUMNS}


def append_row(path, row):
    """Append precisely one run; refuse incompatible CSV headers."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", newline="", encoding="utf-8") as stream:
        try:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        stream.seek(0)
        header = stream.readline().strip("\r\n")
        if header and next(csv.reader([header])) != COLUMNS:
            raise ValueError("Benchmark CSV schema mismatch; refusing to overwrite")
        stream.seek(0, 2)
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        if not header:
            writer.writeheader()
        writer.writerow(row)
        stream.flush()
