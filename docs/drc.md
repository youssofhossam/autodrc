# DRC workflow

The DRC layer preserves the V1 agent's behavior while using the unified
controller loop. It is implemented in `app/drc/`, alongside the pure deck,
PDK, and tool modules `app/drc/deck.py`, `app/drc/pdk_knowledge.py`, and
`app/drc/tools.py`.

## Working copy

The original layout is never edited. On the first tool call of a DRC turn:

1. `layout.info` reads the active top cell and database unit.
2. `layout.save_file` writes `runs/<run_id>/input_snapshot.<ext>`.
3. The snapshot is copied to `runs/<run_id>/working.<ext>`.
4. `layout.show_file` opens the working copy in a new KLayout tab.
5. The working tab and top cell are checked before any write or DRC call.

The original snapshot's SHA-256 is recorded. `DrcPolicy.finalize()` recomputes
it and reports `RUN_FAILED` if it changed.

Every write and DRC call re-checks that the active KLayout tab is still the
working copy and that the top cell is unchanged. A manual tab switch stops the
run rather than redirecting a write to the original layout.

## Tool allowlist

The model sees exactly the 28 V1 tool names:

- 20 read/DRC tools, including the virtual `run_full_drc`;
- 7 edit tools: `move_shapes`, `delete_shapes`, `insert_box`,
  `insert_polygon`, `undo_edit`, `insert_boxes`, `insert_many`;
- `inspect_undo_status`.

`run_full_drc` is virtual. Its schema is an empty object; the model cannot pass
Ruby, a deck path, or an output path. Python builds the wrapper:

```ruby
# %include "/configured/path/sky130A_mr.drc"
```

and calls `drc.run` with the configured output `.lyrdb`.

The provider also needs three controller-owned klink methods:
`layout.save_file`, `layout.file_info`, and `layout.show_file`. They are never
advertised to the model.

## PDK knowledge

`pdk/sky130.json` is loaded once. It contains the named GDS layer map, rule
definitions, constraints, and a knowledge digest. The system prompt receives
only the compact layer map and guidance. Selected rule definitions are attached
to `run_full_drc` observations, and a rule is delivered only once per
conversation.

If `verified_deck_sha256` is set and does not match the configured deck, the DRC
observation is preserved but the reference rules are withheld with a warning.
The deck remains authoritative.

## Budgets

| Budget | Limit |
| --- | ---: |
| API requests | 150 |
| Tool calls | 200 |
| Full DRC runs | 35 |
| Geometry edits + undo | 100 |
| Wall clock | 40 minutes |

The edit and undo operations share one budget; undo does not refund spent edits.
A failed RPC still counts as an edit because it may have mutated the layout.

## Final verification

The model's text is not accepted as proof. After the controller returns,
`DrcPolicy.finalize()` chooses one of:

- `ALREADY_DRC_CLEAN` — the last full deck was clean and no edit happened since;
- `DRC_REPAIR_SUCCESS` — the last full deck was clean after edits, and a saved
  candidate was reopened and passed the same full deck again;
- `STOPPED_NO_REPAIR` — no clean post-edit full-deck result, exhausted budget, or
  a candidate that still has violations;
- `RUN_FAILED` — the original snapshot changed or the run could not be trusted.

The saved-file verification consumes one DRC slot. It saves
`runs/<run_id>/repaired_candidate.<ext>`, opens it in a new tab, and runs the
same deck. Afterwards autodrc reloads the working copy into that view, so a
follow-up turn still finds the working tab active. The candidate remains on
disk for inspection.

If the model stops without a tool call, autodrc sends one reminder and does not
keep looping. A model that wants to stop must begin its final text with
`FINAL:` and describe the blocker.

## Run artifacts

```text
runs/<run_id>/
├── input_snapshot.gds      # saved active layout, never edited
├── working.gds             # isolated working copy
├── repaired_candidate.gds  # only after a clean post-edit DRC
└── drc_reports/
    └── sky130_<id>.lyrdb   # native marker database
```

The `.lyrdb` is parsed by Python. A missing, malformed, or count-mismatched
report is an error, never a zero-violation result.

## Scope

- SKY130 only.
- DRC only; the agent is instructed not to request LVS.
- The configured deck is authoritative.
- The automated tests use fakes; live DRC requires a running KLayout/klink
  session. See [Development](development.md) for the smoke procedure.

---

See also: [Architecture](architecture.md) · [Agent loop](agent-loop.md) ·
[Security](security.md)
