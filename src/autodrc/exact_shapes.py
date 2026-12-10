"""Opt-in exact shape IDs for AutoDRC, using KLink's existing exec.python.

No model-authored Python. IDs are scoped to a run and edit/recovery epoch.
This file is a candidate until the included live KLayout tests pass.
"""

from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4
from jsonschema import Draft7Validator
from autodrc import tools

# Fixed developer-owned program; all model input is JSON data, not source.
# Runs in KLayout. Namespace is retained by exec.python on one connection.
NATIVE = r"""
import json as _es_json
import os as _es_os
from collections import Counter as _es_Counter

def _es_val(obj, name):
    v = getattr(obj, name)
    return v() if callable(v) else v

def _es_bbox(b):
    return [int(_es_val(b,k)) for k in ('left','bottom','right','top')]

def _es_geometry(s):
    if s.is_box(): return 'box', s.box
    if s.is_simple_polygon() or s.is_polygon(): return 'polygon', s.polygon
    if s.is_path(): return 'path', s.path
    if s.is_text(): return 'text', s.text
    raise ValueError('Unsupported native shape kind')

def _es_signature(s):
    k, g = _es_geometry(s)
    return (k, str(g), int(_es_val(s, 'prop_id')))

def _es_inventory(shapes):
    return _es_Counter(_es_signature(s) for s in shapes.each())

def _es_record(s, i, layer, sid, cell):
    r = {'shape_id': sid, 'cell': cell, 'layer_index': i, 'layer': layer,
         'bbox_dbu': _es_bbox(s.bbox())}
    try: k,g = _es_geometry(s)
    except ValueError:
        r.update(type='unsupported', shape_id=None, editable=False)
        return r
    r['type'] = k
    r['editable'] = k in ('box','polygon','path')
    if k in ('polygon','path'):
        p = g if k == 'polygon' else g.polygon()
        r['points_dbu'] = [[int(q.x),int(q.y)] for q in p.each_point_hull()]
        r['holes_dbu'] = [[[int(q.x),int(q.y)] for q in p.each_point_hole(j)]
                          for j in range(int(_es_val(p,'holes')))]
        if k == 'path':
            r['path_points_dbu'] = [[int(q.x),int(q.y)] for q in g.each_point()]
            r['width_dbu'] = int(_es_val(g,'width'))
    elif k == 'text':
        r['text'] = str(_es_val(g,'string'))
    return r

def _es_run(req, view):
    # Resolve the current view at the call site, never reuse a previous tab.
    if view is None:
        raise RuntimeError('No current KLayout view')
    cv = _es_val(view,'active_cellview')
    if cv is None or not _es_val(cv,'is_valid'):
        raise RuntimeError('No valid active cellview')
    active_file = _es_val(cv,'filename')
    if _es_os.path.realpath(active_file) != _es_os.path.realpath(req['working']):
        raise RuntimeError('Wrong active working file')
    ly = _es_val(cv,'layout')
    # The GUI selected-cell identity was checked with layout.info immediately
    # before this RPC. In exec.python, cv.cell can be None and cell_index can
    # default to 0 (a child cell in a hierarchical GDS). Neither is an
    # authoritative top-cell identifier here. Verify the actual root set of
    # the native layout instead. Edits still resolve explicit owning cells.
    if ly is None:
        raise RuntimeError('No native layout in active working file')
    top_names = [_es_val(c,'name') for c in ly.top_cells()]
    if req['top'] not in top_names:
        raise RuntimeError('Wrong native layout top cell: expected=%r, '
                           'actual_top_cells=%r, active_file=%r' %
                           (req['top'],top_names,active_file))
    # Do not reuse IDs from a previous edit, restore, or run. No GDS properties
    # are added or changed by inspection. The native handles remain in memory.
    state = globals().get('_autodrc_exact_state')
    if state is None or state['epoch'] != req['epoch']:
        state = {'epoch': req['epoch'], 'refs': {}, 'next': 1}
        globals()['_autodrc_exact_state'] = state
    refs = state['refs']
    args = req['args']
    op = req['op']
    if op == 'probe':
        return {'status':'ok', 'dbu_um':float(_es_val(ly,'dbu'))}
    if op == 'inspect_shapes':
        cell = ly.cell(args['cell'])
        if cell is None: raise ValueError('Unknown cell')
        # Read direct shapes only; no implicit hierarchy flattening.
        layers = [(int(i), '%d/%d' % (ly.get_info(i).layer, ly.get_info(i).datatype))
                  for i in ly.layer_indexes()]
        wanted = args.get('layers')
        if wanted is not None:
            if set(wanted) - {l for i,l in layers}: raise ValueError('Unknown GDS layer')
            layers = [(i,l) for i,l in layers if l in wanted]
        b = args.get('bbox_dbu')
        limit = args.get('limit',20)
        records = []
        truncated = False
        for i,l in layers:
            shapes = cell.shapes(i)
            iterator = shapes.each() if b is None else shapes.each_touching(pya.Box(*b))
            for s in iterator:
                if len(records) >= limit:
                    truncated = True
                    break
                try: sig = _es_signature(s)
                except ValueError: sig = None
                sid = None
                if sig is not None and sig[0] in ('box','polygon','path'):
                    # Shape equality compares the native pointer, not geometry.
                    for old_id, entry in refs.items():
                        if entry[0] == args['cell'] and entry[1] == i and shapes.is_valid(entry[2]) and entry[2] == s:
                            if entry[3] != sig: raise RuntimeError('Unexpected external geometry change; restart run')
                            sid = old_id
                            break
                    if sid is None:
                        sid = req['epoch'] + '_' + str(state['next'])
                        state['next'] += 1
                        # Copy reference wrapper, not the geometry.
                        handle = pya.Shape(); handle.assign(s)
                        refs[sid] = (args['cell'], i, handle, sig)
                records.append(_es_record(s,i,l,sid,args['cell']))
            if truncated: break
        return {'cell':args['cell'],'returned':len(records),'truncated':truncated,'shapes':records,
                'coordinate_frame':'cell-local DBU'}
    if op not in ('move_shapes','delete_shapes'): raise ValueError('Unknown exact operation')
    ids = args['shape_ids']
    targets = []
    groups = {}
    # Resolve and validate EVERY target before changing ANY geometry.
    for sid in ids:
        if sid not in refs: raise ValueError('Unknown or stale shape ID; re-inspect')
        name,i,s,sig = refs[sid]
        if name != args['cell']: raise ValueError('Shape ID belongs to a different cell')
        cell = ly.cell(name)
        if cell is None: raise ValueError('Owner cell no longer exists')
        shapes = cell.shapes(i)
        if not shapes.is_valid(s) or _es_signature(s) != sig:
            raise ValueError('Shape reference changed; re-inspect')
        if any(i == old_i and s == old_s for old_i,old_s,_ in targets):
            raise ValueError('Multiple IDs refer to the same shape')
        targets.append((i,s,sig))
        if i not in groups: groups[i] = (shapes, _es_inventory(shapes))
    if op == 'delete_shapes' and args.get('dry_run',False):
        return {'matched':len(targets),'deleted':0,'truncated':False,'dry_run':True,'shape_ids':ids}
    trans = pya.Trans(*args['move_dbu']) if op == 'move_shapes' else None
    expected = {i:c.copy() for i,(shapes,c) in groups.items()}
    predicted = []
    for i,s,sig in targets:
        expected[i][sig] -= 1
        if not expected[i][sig]: del expected[i][sig]
        new_sig = None
        if trans is not None:
            k,g = _es_geometry(s)
            new_sig = (k,str(g.transformed(trans)),sig[2])
            expected[i][new_sig] += 1
        predicted.append(new_sig)
    # The controller owns checkpoints; transaction commit is not DRC acceptance.
    # Even on failure KLayout requires commit to close the transaction. The
    # agent's existing exception path restores the last accepted checkpoint.
    view.transaction('AutoDRC exact ' + op)
    try:
        for (i,s,sig),new_sig in zip(targets,predicted):
            shapes = groups[i][0]
            if not shapes.is_valid(s) or _es_signature(s) != sig:
                raise RuntimeError('Native reference invalidated during edit batch')
            if trans is None: shapes.erase(s)
            else:
                changed = shapes.transform(s,trans)
                if not shapes.is_valid(changed) or _es_signature(changed) != new_sig:
                    raise RuntimeError('Native transformed geometry differs from prediction')
        for i,(shapes,before) in groups.items():
            if _es_inventory(shapes) != expected[i]:
                raise RuntimeError('Unexpected changes in edited cell/layer')
    finally:
        view.commit()
        globals().pop('_autodrc_exact_state',None)
    return {'status':'ok','matched':len(targets),
            'transformed' if trans is not None else 'deleted':len(targets),
            'shape_ids':ids,'truncated':False,'affected_layer_inventory_verified':True,
            'ids_expired':True,'hint':'Re-inspect before the next edit; all prior IDs expired.'}
"""

IDS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 50,
    "uniqueItems": True,
    "items": {"type": "string", "minLength": 1, "maxLength": 120},
}
CELL = {"type": "string", "minLength": 1, "maxLength": 256}
POINT = {
    "type": "array",
    "minItems": 2,
    "maxItems": 2,
    "items": {"type": "integer", "minimum": -2147483647, "maximum": 2147483647},
}
REASON = {"type": "string", "maxLength": 240}
SCHEMAS = {
    "move_shapes": {
        "type": "object",
        "properties": {
            "cell": CELL,
            "shape_ids": IDS,
            "move_dbu": POINT,
            "_reason": REASON,
        },
        "required": ["cell", "shape_ids", "move_dbu"],
        "additionalProperties": False,
    },
    "delete_shapes": {
        "type": "object",
        "properties": {
            "cell": CELL,
            "shape_ids": IDS,
            "dry_run": {"type": "boolean"},
            "_reason": REASON,
        },
        "required": ["cell", "shape_ids"],
        "additionalProperties": False,
    },
}
DESCRIPTIONS = {
    "move_shapes": "Translate ONLY explicit shape_ids from the latest inspect_shapes results, in one owning cell, by integer DBU. No bbox selector. All IDs expire after any geometry edit or checkpoint restoration; re-inspect. Group intended moves with the same displacement in one call. Child-cell edits affect all its instances.",
    "delete_shapes": "Erase ONLY explicit shape_ids from current inspect_shapes results in one owning cell. dry_run=true previews without mutation. All IDs expire after any geometry edit or checkpoint restoration. Child-cell edits affect all its instances.",
}


def catalog(functions):
    """Keep original tool names; never advertise exec.python or code input."""
    out = deepcopy(functions)
    for item in out:
        f = item["function"]
        name = f["name"]
        if name in SCHEMAS:
            f["parameters"] = deepcopy(SCHEMAS[name])
            f["description"] = DESCRIPTIONS[name]
        elif name == "inspect_shapes":
            f["description"] += (
                " Returns native shape_ids for editable direct shapes. IDs are scoped to the current layout revision. "
                "Coincident shapes may have distinct IDs. Re-inspect after every geometry edit or checkpoint restoration."
            )
    return out


def validate(name, args):
    if name not in SCHEMAS:
        return tools.validate_arguments(name, args)
    Draft7Validator(SCHEMAS[name]).validate(args)
    if name == "move_shapes" and args["move_dbu"] == [0, 0]:
        raise ValueError("Nonzero displacement required")
    return dict(args)


class ExactShapes:
    def __init__(self, session, working, top):
        self.session = session
        self.working = str(Path(working).resolve())
        self.top = top
        self.run_token = uuid4().hex[:16]
        self.epoch = None
        self.ids = {}

    def refresh(self, stats):
        """Existing monotonic attempt/restore counters invalidate even failed edits."""
        epoch = (
            "S"
            + self.run_token
            + "_"
            + str(stats["edits"])
            + "_"
            + str(stats.get("checkpoint_metrics", {}).get("restores", 0))
        )
        if epoch != self.epoch:
            self.epoch = epoch
            self.ids.clear()

    def check_ids(self, args):
        return all(self.ids.get(sid) == args["cell"] for sid in args["shape_ids"])

    async def execute(self, name, args):
        if self.epoch is None:
            raise RuntimeError("Refresh exact-shape epoch first")
        # Preserve the selected-top safety contract for both controller calls
        # and standalone use. The native file/root check also runs in the
        # mutation RPC itself. No model-generated paths or Python are used.
        active = await tools.call(self.session, "layout.info", {"verbosity": "summary"})
        if Path(active.get("file") or "").resolve() != Path(self.working):
            raise RuntimeError("Wrong active working file")
        if active.get("cell") != self.top:
            raise RuntimeError(
                "Wrong active top cell: expected=%r, actual=%r"
                % (self.top, active.get("cell"))
            )
        req = {
            "op": name,
            "args": args,
            "working": self.working,
            "top": self.top,
            "epoch": self.epoch,
        }
        # repr of a JSON string is a safe Python literal; model strings are data.
        code = (
            NATIVE
            + "\n_es_request = _es_json.loads("
            + repr(json.dumps(req, allow_nan=False))
            + ")\n_es_json.dumps(_es_run(_es_request, _es_val(mw,'current_view')),allow_nan=False)"
        )
        result = await tools.call(
            self.session,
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
            raise RuntimeError("KLink Python failed or did not return a result")
        value = result["return_value"]
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict):
            raise RuntimeError("Invalid exact-shape response")
        if name == "probe" and (
            value.get("status") != "ok"
            or not isinstance(value.get("dbu_um"), (float, int))
            or value["dbu_um"] <= 0
        ):
            raise RuntimeError("Native access probe failed")
        if name == "inspect_shapes":
            rows = value.get("shapes")
            if (
                not isinstance(rows, list)
                or value.get("returned") != len(rows)
                or type(value.get("truncated")) is not bool
            ):
                raise RuntimeError("Invalid inspection result")
            for row in rows:
                sid = row.get("shape_id")
                if sid is not None:
                    if (
                        not isinstance(sid, str)
                        or not sid.startswith(self.epoch + "_")
                        or row.get("cell") != args["cell"]
                    ):
                        raise RuntimeError("Invalid shape identity in response")
                    self.ids[sid] = args["cell"]
        elif name in SCHEMAS:
            n = len(args["shape_ids"])
            if value.get("matched") != n or value.get("shape_ids") != args["shape_ids"]:
                raise RuntimeError("Unexpected exact edit match result")
            key = "transformed" if name == "move_shapes" else "deleted"
            dry = name == "delete_shapes" and args.get("dry_run", False)
            if value.get(key) != (0 if dry else n) or (
                not dry and value.get("affected_layer_inventory_verified") is not True
            ):
                raise RuntimeError("Exact mutation verification failed")
            if not dry:
                self.ids.clear()
        return value
