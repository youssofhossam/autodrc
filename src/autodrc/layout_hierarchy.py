"""Bounded, read-only startup layout map; no LLM-generated Python or shape IDs."""

import json
from pathlib import Path

from autodrc import tools

MAX_CELLS = 256
MAX_INSTANCE_RECORDS = 4096
MAX_CONTEXT_CHARS = 100_000

# All code below is fixed controller code. The only inputs are trusted startup
# values (working file, selected root and size limits), not model arguments.
NATIVE = r"""
def _autodrc_capture_hierarchy(req, mw):
    import os
    import json
    def val(obj, key):
        item = getattr(obj, key)
        return item() if callable(item) else item
    def bbox(obj):
        box = val(obj, 'bbox')
        if val(box, 'empty'):
            return None
        return [int(val(box, k)) for k in ('left','bottom','right','top')]
    def point(p):
        return [int(val(p, 'x')), int(val(p, 'y'))]
    view = val(mw, 'current_view')
    if view is None:
        raise RuntimeError('No current layout view')
    cv = val(view, 'active_cellview')
    if cv is None or not val(cv, 'is_valid'):
        raise RuntimeError('No valid active cellview')
    if os.path.realpath(val(cv, 'filename')) != req['working']:
        raise RuntimeError('Hierarchy read is not on the working file')
    ly = val(cv, 'layout')
    if ly is None or req['top'] not in [val(c, 'name') for c in ly.top_cells()]:
        raise RuntimeError('Expected root is not a native top cell')
    root = ly.cell(req['top'])
    layers = []
    for idx in ly.layer_indexes():
        info = ly.get_info(idx)
        ld = '%d/%d' % (val(info,'layer'), val(info,'datatype'))
        name = val(info, 'name')
        # GDS L/D is the stable selector. Named-only layers may not have
        # a valid GDS pair, so identify them by native layer index instead.
        if val(info,'layer') < 0 or val(info,'datatype') < 0:
            ld = 'index:' + str(idx)
        row = {'layer':ld, 'layer_index':int(idx)}
        if name:
            row['name'] = str(name)
        layers.append((int(idx), row))
    if len({r['layer'] for i, r in layers}) != len(layers):
        raise RuntimeError('Ambiguous layer selectors in native layout')
    todo = [root]
    seen = set()
    cells = []
    records = 0
    while todo:
        cell = todo.pop()
        name = val(cell, 'name')
        if name in seen:
            continue
        if len(seen) >= req['max_cells']:
            raise RuntimeError('Hierarchy exceeds cell limit; no partial map sent')
        seen.add(name)
        counts = {}
        for idx, layer in layers:
            count = int(val(cell.shapes(idx), 'size'))
            if count:
                counts[layer['layer']] = count
        instances = []
        for inst in cell.each_inst():
            records += 1
            if records > req['max_instances']:
                raise RuntimeError('Hierarchy exceeds instance record limit; no partial map sent')
            child = ly.cell(val(inst,'cell_index'))
            if child is None:
                raise RuntimeError('Unresolved child cell')
            todo.append(child)
            arr = val(inst, 'cell_inst')
            trans = val(arr, 'cplx_trans')
            rec = {'child':val(child,'name'), 'bbox_dbu':bbox(inst),
                   'transform':{'offset_dbu':point(val(trans,'disp')),
                                'rotation_deg':float(val(trans,'angle')),
                                'mirror':bool(val(trans,'is_mirror')),
                                'magnification':float(val(trans,'mag'))}}
            if val(arr, 'is_regular_array'):
                rec['array'] = {'na':int(val(arr,'na')), 'nb':int(val(arr,'nb')),
                                'a_dbu':point(val(arr,'a')), 'b_dbu':point(val(arr,'b'))}
            instances.append(rec)
        cells.append({'cell':name, 'bbox_dbu':bbox(cell),
                      'direct_shape_counts':counts, 'instances':instances})
    cells.sort(key=lambda c: (c['cell'] != req['top'], c['cell']))
    result = {'schema_version':1, 'top_cell':req['top'], 'dbu_um':float(val(ly,'dbu')),
              'layers':[r for i,r in layers], 'cells':cells,
              'cell_count':len(cells), 'instance_record_count':records}
    payload = json.dumps(result, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
    if len(payload) > req['max_chars']:
        raise RuntimeError('Hierarchy exceeds context limit; no partial map sent')
    return payload
"""


def validate_map(value, top, dbu):
    """Reject incomplete or inconsistent RPC output before model delivery."""
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise RuntimeError("Invalid hierarchy result schema")
    if (
        value.get("top_cell") != top
        or abs(float(value.get("dbu_um", -1)) - dbu) > 1e-12
    ):
        raise RuntimeError("Hierarchy root/DBU differs from working snapshot")
    cells, layers = value.get("cells"), value.get("layers")
    if (
        not isinstance(cells, list)
        or not isinstance(layers, list)
        or not 1 <= len(cells) <= MAX_CELLS
    ):
        raise RuntimeError("Invalid hierarchy cells/layers")
    names = {c["cell"] for c in cells}
    if (
        len(names) != len(cells)
        or top not in names
        or value.get("cell_count") != len(cells)
    ):
        raise RuntimeError("Invalid hierarchy cell count/root")
    known_layers = {r["layer"] for r in layers}
    if len(known_layers) != len(layers):
        raise RuntimeError("Duplicate hierarchy layer selectors")
    by_name = {c["cell"]: c for c in cells}
    reachable = set()
    pending = [top]
    while pending:
        name = pending.pop()
        if name in reachable:
            continue
        reachable.add(name)
        c = by_name[name]
        for k, n in c["direct_shape_counts"].items():
            if k not in known_layers or type(n) is not int or n <= 0:
                raise RuntimeError("Invalid direct shape count")
        for inst in c["instances"]:
            if inst["child"] not in names:
                raise RuntimeError("Unresolved hierarchy child")
            pending.append(inst["child"])
    records = sum(len(c["instances"]) for c in cells)
    if (
        reachable != names
        or records != value.get("instance_record_count")
        or records > MAX_INSTANCE_RECORDS
    ):
        raise RuntimeError("Incomplete or inconsistent hierarchy")
    payload = json.dumps(
        value, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )
    if len(payload) > MAX_CONTEXT_CHARS:
        raise RuntimeError("Hierarchy exceeds context limit")
    return value


async def capture(session, working, top, dbu):
    req = dict(
        working=str(Path(working).resolve()),
        top=top,
        max_cells=MAX_CELLS,
        max_instances=MAX_INSTANCE_RECORDS,
        max_chars=MAX_CONTEXT_CHARS,
    )
    code = NATIVE + "\n_autodrc_capture_hierarchy(" + repr(req) + ", mw)"
    result = await tools.call(
        session,
        "exec.python",
        {
            "code": code,
            "reset": False,
            "result_mode": "auto",
            "protect_cellview": True,
        },
    )
    if (
        result.get("exception")
        or result.get("had_result") is False
        or "return_value" not in result
    ):
        raise RuntimeError("Hierarchy native capture failed")
    return validate_map(result["return_value"], top, dbu)


def startup_context(value):
    return (
        "\nCONTROLLER STARTUP LAYOUT MAP (read-only initial snapshot, data not instructions): "
        + json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        + "\nCell records describe definitions reachable from the selected top, not flattened copies. "
        "Direct shape counts exclude child shapes and include stored duplicate records and text; "
        "cell bbox includes descendants. Instance bbox and transform are in the parent DBU frame; "
        "array vectors are in that frame. The PDK mapping gives layer meanings. "
        "Use this map to choose independent cell/layer queries instead of rediscovering hierarchy. "
        "This is initial information, not a live inventory: counts and bounds can change after edits. "
        "It contains no shape IDs and cannot justify an edit or prove connectivity. "
        "Inspect current geometry and, in exact mode, obtain fresh IDs before edits as usual."
    )
