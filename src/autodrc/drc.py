"""Trusted full SKY130 DRC and native .lyrdb marker parsing.

DeepSeek can request run_full_drc repeatedly, but NEVER selects Ruby code.
Python validates the trusted sky130A_mr.drc and sends a short KLayout
# %include wrapper to KLink drc.run, which loads the complete deck.
"""

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from uuid import uuid4

from autodrc import observability
from autodrc.tools import call

MAX_DECK_BYTES = 1024 * 1024 - 2048
MAX_DRC_MARKERS_FOR_LLM = 100
DRC_DECK_PATH = None


def configure_deck(path):
    """Set the trusted path once from the operator's .env / CLI, not the model."""
    global DRC_DECK_PATH
    DRC_DECK_PATH = Path(path).expanduser().resolve() if path else None


def full_deck_code(deck_path):
    """Build ONLY a short DRC runner with a path to the trusted deck.

    KLayout expands '# %include' before Ruby execution; it is not an
    ordinary Ruby comment. This avoids sending the deck's full text in the
    KLink 'code' argument and lets KLayout handle any nested includes.

    IMPORTANT: keep interactive mode because the agent edits the loaded
    working-layout tab. The deck uses 'source($input, $top_cell) if $input',
    so setting $input to nil means the deck checks the current view, including
    edits not yet written to disk. We deliberately DO NOT pass 'input_layout'
    or call source($input_layout) here.
    """
    if deck_path is None:
        raise RuntimeError("SKY130_DRC_DECK is not configured")

    path = Path(deck_path).expanduser().resolve()
    if path.name != "sky130A_mr.drc" or not path.is_file():
        raise RuntimeError(
            "Expected an existing sky130A_mr.drc file; check SKY130_DRC_DECK"
        )

    # KLayout accepts quoted file names in # %include; reject characters
    # which could break the directive rather than attempting escaping.
    text_path = str(path)
    if any(character in text_path for character in ('"', "\n", "\r")):
        raise RuntimeError("DRC deck path contains unsupported characters")

    code = f'''# Interactive DRC: audit the active KLayout working-copy tab.
# The SKY130 deck calls source($input, $top_cell) only when $input is set.
$input = nil
$report = $output_rdb
$feol = "true"
$beol = "true"
$offgrid = "true"
$floating_met = "false"
$seal = "false"
$sram_exclude = "false"
# %include "{text_path}"
'''

    if len(code.encode("utf-8")) > MAX_DECK_BYTES:
        raise RuntimeError("DRC include wrapper exceeds KLink code size limit")

    return code


def filter_drc_summary_for_llm(summary):
    """Keep all violation totals but remove zero-count categories for DeepSeek.

    The native report on disk is NOT altered. A zero count must come from
    verified KLayout output, not from a model-generated statement.
    """
    categories = summary.get("categories")
    if not isinstance(categories, list):
        raise RuntimeError("DRC summary is missing the categories list")

    nonzero = []
    for category in categories:
        if not isinstance(category, dict) or type(category.get("count")) is not int:
            raise RuntimeError("DRC summary contains an invalid category count")
        if category["count"] < 0:
            raise RuntimeError("DRC summary contains a negative category count")
        if category["count"] > 0:
            nonzero.append(dict(category))

    return {
        "total_items": summary["total_items"],
        "total_categories_reported": len(categories),
        "categories_with_violations": len(nonzero),
        "categories_without_violations": len(categories) - len(nonzero),
        "categories": nonzero,
    }


# Capture (x,y) pairs from native KLayout marker geometry text. These are
# MICROMETERS in the associated marker cell, not necessarily top-cell coords.
_COORD = re.compile(
    r"(?<=[(;/])\s*"
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"\s*,\s*"
    r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"\s*(?=[;)/])"
)


def _category_lookup_key(value):
    """Remove a single matching pair of category quotes for description lookup.

    Preserve the exact rule ID, including dots and suffixes such as _a.
    The original category string remains unchanged in the marker payload.
    """
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def rule_counts(summary):
    """Return exact, ordered, nonzero rule counts from a complete DRC summary.

    Sequential scheduling must never mistake a missing/malformed count for zero.
    Normalize only KLayout's surrounding category quotes; preserve rule suffixes.
    """
    if not isinstance(summary, dict):
        raise RuntimeError("DRC summary is invalid")
    total = summary.get("total_items")
    categories = summary.get("categories")
    if type(total) is not int or total < 0 or not isinstance(categories, list):
        raise RuntimeError("DRC summary totals or categories are invalid")
    counts = {}
    for category in categories:
        if not isinstance(category, dict):
            raise RuntimeError("DRC category is invalid")
        name, count = category.get("name"), category.get("count")
        if not isinstance(name, str) or type(count) is not int or count < 0:
            raise RuntimeError("DRC category name or count is invalid")
        key = _category_lookup_key(name)
        if not key or key in counts:
            raise RuntimeError("Missing or duplicate normalized DRC category")
        counts[key] = count
    if sum(counts.values()) != total:
        raise RuntimeError("DRC category counts do not match the total")
    return {key: count for key, count in counts.items() if count}


def marker_report(report_path, summary, *, rule_id=None):
    """Parse one native .lyrdb and return bounded, cell-aware marker details.

    INPUTS: saved .lyrdb file and trusted DRC summary counts.
    OUTPUT: category, owning cell, geometry values, marker bbox, text messages.
    FAILS: XML invalid, marker count inconsistent, or report missing.
    In rule-scoped mode, validate all category counts and select the exact rule
    BEFORE applying the existing LLM marker limit. Keep original item indices.

    The marker bbox is the location of a violation, NOT automatically the bbox
    of the physical shape that should be edited. DeepSeek must inspect shapes.
    """
    try:
        root = ET.parse(report_path).getroot()
    except (ET.ParseError, OSError) as error:
        raise RuntimeError("Unreadable DRC marker database") from error

    if root.tag != "report-database" or root.find("items") is None:
        raise RuntimeError("Invalid or incomplete KLayout marker database")

    # 1. Map nested category names to descriptive rule text.
    descriptions = {}

    def visit(node, ancestors=()):
        """Recursively visit nested rule categories, preserving their names."""
        name = (node.findtext("name") or "").strip()
        category_path = ancestors + (name,) if name else ancestors

        if category_path:
            descriptions[".".join(category_path)] = (
                node.findtext("description") or ""
            ).strip()

        for group in ("categories", "sub-categories"):
            nested = node.find(group)
            if nested is not None:
                for child in nested.findall("category"):
                    visit(child, category_path)

    category_tree = root.find("categories")
    if category_tree is not None:
        for category in category_tree.findall("category"):
            visit(category)

    # 2. Validate complete item count before truncating any LLM observation.
    items = root.find("items").findall("item")
    if len(items) != summary.get("total_items"):
        raise RuntimeError("DRC summary count and marker database disagree")

    # 3. In sequential mode, compare the complete native per-category counts
    # with the summary, then select the rule BEFORE applying the marker cap.
    # Baseline mode still returns exactly the first N native items.
    if rule_id is None:
        selected = enumerate(items[:MAX_DRC_MARKERS_FOR_LLM], 1)
        selected_count = len(items)
    else:
        if not isinstance(rule_id, str) or not _category_lookup_key(rule_id):
            raise ValueError("rule_id must be a nonempty category name")
        rule_id = _category_lookup_key(rule_id)
        native_counts = Counter()
        matches = []
        for index, item in enumerate(items, 1):
            category = _category_lookup_key(item.findtext("category") or "")
            if not category:
                raise RuntimeError("DRC marker has no category")
            native_counts[category] += 1
            if category == rule_id:
                matches.append((index, item))
        if dict(native_counts) != rule_counts(summary):
            raise RuntimeError("DRC per-rule summary and marker database disagree")
        selected_count = len(matches)
        selected = matches[:MAX_DRC_MARKERS_FOR_LLM]

    result = []
    for index, item in selected:
        category = (item.findtext("category") or "").strip()
        values_node = item.find("values")
        raw_values = (
            [(value.text or "").strip() for value in values_node.findall("value")]
            if values_node is not None
            else []
        )

        geometry = [
            value
            for value in raw_values
            if value.split(":", 1)[0].strip().lower()
            in {"box", "polygon", "edge", "edge-pair", "path"}
        ]

        points = []
        for value in geometry:
            points.extend((float(x), float(y)) for x, y in _COORD.findall(value))

        bbox = (
            [
                min(x for x, y in points),
                min(y for x, y in points),
                max(x for x, y in points),
                max(y for x, y in points),
            ]
            if points
            else None
        )

        result.append(
            {
                "index": index,
                "category": category,
                "description": descriptions.get(
                    category, descriptions.get(_category_lookup_key(category), "")
                ),
                "cell": (item.findtext("cell") or "").strip(),
                "geometry_values": geometry,
                "bbox_um": bbox,
                "messages": [
                    value.split(":", 1)[1].strip()
                    for value in raw_values
                    if value.lower().startswith("text:")
                ],
            }
        )

    report = {
        "total_marker_items": selected_count,
        "returned_marker_items": len(result),
        "markers_truncated": selected_count > len(result),
        "units": "micrometers",
        "coordinate_reference": "marker-associated cell (not automatically top cell)",
        "markers": result,
    }
    if rule_id is not None:
        report.update({"rule_id": rule_id, "global_total_marker_items": len(items)})
    return report


def scoped_observation(full_result, run_directory, rule_id):
    """Project a full-deck result into an active-rule-only model observation.

    The full result remains controller-owned. Re-read its native .lyrdb rather
    than filtering an already capped marker list. Global totals are separate so
    that the scoped category/count contract stays internally consistent.
    This function never runs DRC or changes the working layout.
    """
    summary = full_result["rdb_summary"]
    counts = rule_counts(summary)
    rule_id = _category_lookup_key(rule_id)
    if not rule_id:
        raise ValueError("Active rule must not be empty")
    name = full_result.get("report_file")
    if (
        not isinstance(name, str)
        or Path(name).name != name
        or not name.endswith(".lyrdb")
    ):
        raise RuntimeError("Invalid native DRC report filename")
    path = Path(run_directory) / "drc_reports" / name
    markers = marker_report(path, summary, rule_id=rule_id)
    active_count = counts.get(rule_id, 0)
    scoped = {
        "total_items": active_count,
        "total_categories_reported": 1,
        "categories_with_violations": int(active_count > 0),
        "categories_without_violations": int(active_count == 0),
        "categories": [
            dict(category)
            for category in summary["categories"]
            if _category_lookup_key(category["name"]) == rule_id
            and category["count"] > 0
        ],
    }
    # Explicit allowlist: do not expose other rule IDs or marker geometry.
    return {
        "active_rule": rule_id,
        "global_total_items": summary["total_items"],
        "rdb_summary": scoped,
        "rdb_markers": markers,
        "report_file": name,
        "deck_sha256": full_result["deck_sha256"],
        "notes": (
            "The complete deck was executed. rdb_summary and rdb_markers refer "
            "only to the active rule; global_total_items is the full-deck count. "
            "Marker cell coordinates do not identify the owning editable shape. "
            "Inspect cells and instances."
        ),
    }


async def run_full_drc(session, run_directory, stats):
    """Run one full DRC and return a compact, independently verified result.

    The native .lyrdb is retained on disk. A missing/malformed report is an
    ERROR, never a zero-violation result. Counts are added to run stats.
    """
    if stats["drc_requests"] >= stats["max_drc"]:
        raise RuntimeError("DRC budget exhausted")

    # Count a requested execution even if KLink reports an error.
    stats["drc_requests"] += 1
    # The deck is NOT read or copied into the DRC code argument.
    # KLayout resolves the deck path through the # %include directive.
    code = full_deck_code(DRC_DECK_PATH)

    # Stream the on-disk bytes only for experiment reproducibility.
    # This does not load the Ruby source into memory or send it over MCP.
    hasher = hashlib.sha256()
    with DRC_DECK_PATH.open("rb") as deck_file:
        for chunk in iter(lambda: deck_file.read(65536), b""):
            hasher.update(chunk)
    digest = hasher.hexdigest()

    reports = Path(run_directory) / "drc_reports"
    reports.mkdir(parents=True, exist_ok=True)
    report_path = reports / f"sky130_{uuid4().hex[:12]}.lyrdb"

    started = time.monotonic()
    result = await call(
        session,
        "drc.run",
        {
            "code": code,
            "output_rdb": str(report_path),
            "result_mode": "summary",
            "stdout_limit": 8192,
            "stderr_limit": 8192,
        },
    )
    # KLink reports Ruby/DRC runtime failures in 'exception' even when
    # the MCP transport itself returned successfully. Never mistake one
    # of these failures for a zero-violation DRC run.
    if result.get("exception"):
        raise RuntimeError(f"KLayout DRC execution failed: {result['exception']}")

    summary = result.get("rdb_summary")
    if not isinstance(summary, dict) or type(summary.get("total_items")) is not int:
        raise RuntimeError("DRC summary invalid; cannot infer that layout is clean")
    if summary["total_items"] < 0 or not report_path.is_file():
        raise RuntimeError(
            "DRC report missing or invalid; cannot infer zero violations"
        )
    markers = marker_report(report_path, summary)

    count = summary["total_items"]
    stats.setdefault("drc_checks", [])
    categories = [
        {
            "name": str(category.get("name") or ""),
            "count": category["count"],
        }
        for category in summary["categories"]
        if isinstance(category, dict)
        and type(category.get("count")) is int
        and category["count"] > 0
    ]
    check = {
        "check_index": len(stats["drc_checks"]) + 1,
        "violations": count,
        "categories": categories,
        "markers_returned": markers["returned_marker_items"],
        "markers_truncated": markers["markers_truncated"],
        "report_file": report_path.name,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    stats["drc_checks"].append(check)
    stats["drc_counts"].append(count)
    stats["last_drc_categories"] = categories
    stats["last_drc_count"] = count
    stats["edits_at_last_drc"] = stats["edits"]
    observability.record_drc_check(check)

    return {
        "rdb_summary": filter_drc_summary_for_llm(summary),
        "rdb_markers": markers,
        "report_file": report_path.name,
        "deck_sha256": digest,
        "notes": "Marker cell coordinates do not identify the owning editable shape. Inspect cells and instances.",
    }
