"""The V1 DRC policy is preserved around the one controller loop."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import PROJECT_ROOT
from app.config import Settings
from app.drc import deck, pdk_knowledge
from app.drc import policy as policy_module
from app.drc.policy import DrcPolicy


class FakeKLayout:
    """A small in-memory KLayout/klink stand-in; it never opens a GUI."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.top = "TOP"
        self.dbu = 0.001
        self.active = root / "original.gds"
        self.active.write_bytes(b"original layout")
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.drc_runs = 0

    async def __call__(
        self, method: str, arguments: dict[str, object]
    ) -> dict[str, object]:
        self.calls.append((method, dict(arguments)))

        if method == "layout.info":
            return {
                "cell": self.top,
                "top_cells": [self.top],
                "dbu": self.dbu,
                "file": str(self.active),
                "layers": {"met1": "68/20"},
                "auto_created_layout": False,
            }
        if method == "layout.save_file":
            target = Path(str(arguments["path"]))
            target.write_bytes(self.active.read_bytes())
            self.active = target
            return {"path": str(target)}
        if method == "layout.file_info":
            return {"top_cells": [self.top], "dbu": self.dbu}
        if method == "layout.show_file":
            self.active = Path(str(arguments["path"]))
            return {"path": str(self.active)}
        if method == "shape.query":
            return {"truncated": False, "shapes": []}
        if method == "shape.insert_box":
            return {"changed": 1}
        if method == "drc.run":
            self.drc_runs += 1
            report = Path(str(arguments["output_rdb"]))
            report.write_text(
                "<report-database><categories/><items/></report-database>",
                encoding="utf-8",
            )
            return {
                "rdb_summary": {"total_items": 0, "categories": []},
                "exception": None,
            }
        return {"method": method}


@pytest.fixture
def policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[DrcPolicy, FakeKLayout]:
    deck_path = tmp_path / "sky130A_mr.drc"
    deck_path.write_text("# trusted deck\n", encoding="utf-8")
    settings = Settings.from_env(
        {
            "SOVEREIGN_API_KEY": "test-key",
            "SOVEREIGN_MODEL": "test-model",
            "MCP_CONFIG_PATH": str(tmp_path / "servers.json"),
            "SKY130_DRC_DECK": str(deck_path),
        }
    )
    knowledge = pdk_knowledge.load_knowledge(PROJECT_ROOT / "pdk" / "sky130.json")
    fake = FakeKLayout(tmp_path)
    monkeypatch.setattr(policy_module, "PROJECT_ROOT", tmp_path)
    instance = DrcPolicy(settings, knowledge, fake)
    try:
        yield instance, fake
    finally:
        deck.configure_deck(None)


@pytest.mark.asyncio
async def test_preparation_creates_an_isolated_working_copy(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, fake = policy

    state = await instance.ensure_prepared()

    assert state.prepared is True
    assert state.working_path.is_file()
    assert state.working_path != state.snapshot_path
    assert fake.active == state.working_path
    assert instance.stats["input_sha256"] == state.input_sha256
    assert instance.stats["original_unchanged"] is True
    assert state.run_dir.parent.name == "runs"


@pytest.mark.asyncio
async def test_read_tools_are_transformed_and_paths_redacted(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy

    result = await instance.execute("inspect_layout", {})

    assert result == {
        "cell": "TOP",
        "dbu_um": 0.001,
        "top_cells": ["TOP"],
        "layers": {"met1": "68/20"},
    }
    assert "file" not in result


@pytest.mark.asyncio
async def test_edits_are_counted_before_the_rpc_but_dry_runs_are_not(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy

    await instance.execute(
        "insert_box",
        {
            "cell": "TOP",
            "layer": 68,
            "datatype": 20,
            "bbox_dbu": [0, 0, 10, 10],
            "_reason": "test repair",
        },
    )
    assert instance.stats["edits"] == 1

    await instance.execute(
        "delete_shapes",
        {
            "cell": "TOP",
            "layers": ["68/20"],
            "bbox_dbu": [0, 0, 10, 10],
            "dry_run": True,
            "_reason": "preview",
        },
    )
    assert instance.stats["edits"] == 1


@pytest.mark.asyncio
async def test_full_drc_requires_an_explicit_user_drc_task(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy
    instance.set_prompt("Please fix this layout")

    with pytest.raises(ValueError, match="explicit user DRC task"):
        await instance.execute("run_full_drc", {})


@pytest.mark.asyncio
async def test_full_drc_attaches_pdk_rules_and_verifies_the_saved_candidate(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, fake = policy
    instance.set_prompt("Fix the DRC violations")

    await instance.execute(
        "insert_box",
        {
            "cell": "TOP",
            "layer": 68,
            "datatype": 20,
            "bbox_dbu": [0, 0, 10, 10],
            "_reason": "test repair",
        },
    )
    observation = await instance.execute("run_full_drc", {})

    assert observation["rdb_summary"]["total_items"] == 0
    assert "pdk_knowledge" in observation
    assert observation["pdk_knowledge"]["deck_status"] == (
        "installed_deck_unverified"
    )

    result = await instance.finalize("FINAL: repaired")

    assert result.status == "DRC_REPAIR_SUCCESS"
    assert "DRC_REPAIR_SUCCESS" in result.text
    assert result.reminder is None
    assert fake.drc_runs == 2
    assert (instance.state.run_dir / "repaired_candidate.gds").is_file()
    assert fake.active == instance.state.working_path


@pytest.mark.asyncio
async def test_finalize_reminds_once_then_reports_no_repair(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy
    instance.set_prompt("Run DRC")

    first = await instance.finalize("I am still thinking")

    assert first.status == "NEEDS_TOOL"
    assert first.reminder is not None

    second = await instance.finalize("I am still thinking")

    assert second.status == "STOPPED_NO_REPAIR"
    assert second.reminder is None
    assert "STOPPED_NO_REPAIR" in second.text


@pytest.mark.asyncio
async def test_budget_exhaustion_reports_no_repair_without_a_reminder(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy
    instance.set_prompt("Run DRC")

    result = await instance.finalize(
        "API request budget exhausted", allow_reminder=False
    )

    assert result.status == "STOPPED_NO_REPAIR"
    assert result.reminder is None
    assert "STOPPED_NO_REPAIR" in result.text


@pytest.mark.asyncio
async def test_changed_original_snapshot_is_reported_as_a_failed_run(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy
    instance.set_prompt("Run DRC")
    state = await instance.ensure_prepared()
    state.snapshot_path.write_bytes(b"changed behind the agent")

    result = await instance.finalize("FINAL: done")

    assert result.status == "RUN_FAILED"
    assert "RUN_FAILED" in result.text
    assert instance.stats["original_unchanged"] is False


@pytest.mark.asyncio
async def test_policy_state_snapshot_is_deep_copied(
    policy: tuple[DrcPolicy, FakeKLayout],
) -> None:
    instance, _ = policy
    state = await instance.ensure_prepared()
    state.stats["edits"] = 4

    snapshot = instance.snapshot_state()
    assert snapshot is not None
    snapshot.stats["edits"] = 99

    assert instance.state is not None
    assert instance.state.stats["edits"] == 4
    assert json.dumps(instance.stats)
