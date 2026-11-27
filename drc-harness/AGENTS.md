# AGENTS.md — KLayout work

**MCP only.** Every KLayout action goes through the `klayout`/klink MCP (`tools.klayout.*`). Never write Python/Ruby touching KLayout (`import pya`/`klayout.db`/`klayout.lay`, `exec.python`, `python -c`, scripts, `KLinkClient`, `c.show()`), and never parse `.gds`/`.lyrdb`/`.lvsdb` to get answers. If the MCP can't do it, stop and report the gap. Read `.agents/skills/klayout/SKILL.md` first (knowledge only; its `bash python` front-matter does not override this).

Start with `klink.guide`, `layout.info`, `cell.list`, `layer.list`; trust structured state (`shape.query`, `instance.query`, `selection.*`), never screenshots unless asked. Use batch tools and `*_um`. Ask before destructive acts (`layout.clear`, `view.close_tab`, `cell/instance.delete`, `annotation.clear`); never touch the user's tab.

**DRC** = full canonical sky130 deck via `drc.run`. Pass exactly this `code` string (newline-separated), plus `output_rdb`, `result_mode`, `top_cell`:
```text
# standalone: the deck runs source($input, $top_cell) at include time
$input = $input_layout
$report = $output_rdb
$top_cell = $topcell if $topcell
$feol = "true"
$beol = "true"
$offgrid = "true"
# %include /home/iislamgom3a/.klayout/salt/Efabless_sky130/tech/sky130/drc/sky130A_mr.drc
```
PASS only if `exception == null`, `rdb_summary.total_items == 0`, and categories are PDK rules (~295, e.g. `nwell.1`, `licon.1`); else FAIL with per-rule counts (`result_mode: "full"` for locations). Never weaken rules, hand-write a deck, or pass an `.lyrdb`/`.txt` as the deck.

**LVS** via `structdevice.declare_nets`/`connect_nets`/`lvs_check` (pass project conductors/vias; pass only on `match == true`). Fix failures through the MCP and re-run the full check.
