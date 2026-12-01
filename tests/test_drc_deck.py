"""Trusted deck wrapper and marker parsing preserve the documented behavior."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.drc import deck


def _deck(tmp_path: Path) -> Path:
    path = tmp_path / "sky130A_mr.drc"
    path.write_text("# trusted deck\n", encoding="utf-8")
    return path


def test_full_deck_code_includes_the_trusted_deck(tmp_path: Path) -> None:
    path = _deck(tmp_path)
    try:
        deck.configure_deck(path)
        code = deck.full_deck_code(path)
    finally:
        deck.configure_deck(None)

    assert "# %include" in code
    assert str(path) in code
    assert "$input = nil" in code
    assert "$report = $output_rdb" in code


def test_full_deck_code_rejects_an_unconfigured_deck() -> None:
    with pytest.raises(RuntimeError, match="SKY130_DRC_DECK"):
        deck.full_deck_code(None)


def test_marker_report_parses_categories_cells_and_geometry(
    tmp_path: Path,
) -> None:
    report = tmp_path / "report.lyrdb"
    report.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<report-database>
  <categories>
    <category>
      <name>m1.1</name>
      <description>M1 minimum width</description>
    </category>
  </categories>
  <items>
    <item>
      <category>m1.1</category>
      <cell>TOP</cell>
      <values>
        <value>box: (0,0;1.5,2.5)</value>
        <value>text: width 0.1 &lt; 0.14</value>
      </values>
    </item>
  </items>
</report-database>
""",
        encoding="utf-8",
    )
    summary = {"total_items": 1, "categories": [{"name": "m1.1", "count": 1}]}

    markers = deck.marker_report(report, summary)

    assert markers["total_marker_items"] == 1
    assert markers["returned_marker_items"] == 1
    assert markers["markers_truncated"] is False
    marker = markers["markers"][0]
    assert marker["category"] == "m1.1"
    assert marker["description"] == "M1 minimum width"
    assert marker["cell"] == "TOP"
    assert marker["bbox_um"] == [0.0, 0.0, 1.5, 2.5]
    assert marker["messages"] == ["width 0.1 < 0.14"]


def test_marker_report_rejects_a_count_mismatch(tmp_path: Path) -> None:
    report = tmp_path / "report.lyrdb"
    report.write_text(
        "<report-database><categories/><items/></report-database>",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="disagree"):
        deck.marker_report(report, {"total_items": 1})


def test_filter_drc_summary_keeps_totals_and_nonzero_categories() -> None:
    summary = {
        "total_items": 3,
        "categories": [
            {"name": "m1.1", "count": 3, "description": "M1 width"},
            {"name": "m2.1", "count": 0, "description": "M2 width"},
        ],
    }

    filtered = deck.filter_drc_summary_for_llm(summary)

    assert filtered["total_items"] == 3
    assert [item["name"] for item in filtered["categories"]] == ["m1.1"]
