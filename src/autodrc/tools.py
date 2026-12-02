"""Approved LLM tools and argument validation.

The 20 ORIGINAL read/DRC names and their restricted schemas come directly
from agent_loop_20tools_drc.py, then we add bounded editing interfaces.

No geometry matching/coordinate transformation is performed here. KLink is
responsible for reporting what its selector actually matched or changed.
"""

import json
import math
import re

from jsonschema import Draft7Validator

TOOL_MAP = {
    # The original five read-only tools (unchanged).
    "inspect_layout": "layout.info",
    "inspect_layers": "layer.list",
    "inspect_shapes": "shape.query",
    "inspect_hierarchy": "cell.tree",
    "inspect_instances": "instance.query",
    # Additional read-only inspection and geometry-analysis tools.
    "list_cells": "cell.list",
    "inspect_density": "geometry.density",
    "compare_cells": "geometry.cell_xor",
    "inspect_display_layers": "layer.display_list",
    "inspect_selection": "selection.get",
    "inspect_viewport": "view.viewport",
    "inspect_tabs": "view.list_tabs",
    "inspect_display_depth": "view.hier_levels",
    "list_pcell_libraries": "pcell.libraries",
    "list_pcells": "pcell.list",
    "inspect_pcell": "pcell.info",
    "inspect_annotations": "annotation.list",
    "inspect_ports": "port.list",
    "inspect_anchors": "anchor.list",
    # Restricted full-SKY130 interface: the LLM never supplies executable Ruby.
    "run_full_drc": "drc.run",
}

# Unlike the other 19 tools, this is a VIRTUAL interface. The MCP server
# requires arbitrary Ruby `code`; the model must NEVER see or set that field.
# Python prepares the entire configured, previously reviewed SKY130 deck.
VIRTUAL_TOOLS = {"run_full_drc"}

# 20 advertised choices do NOT mean 20 calls must be made. The agent
# should request only the tools needed to answer the particular prompt.


# Deliberately small LLM-facing argument schemas: limit what the model may
# request even when KLink exposes additional optional arguments.
# DBU coordinates are integers; obtain dbu_um from inspect_layout first.
TOOL_PARAMETERS = {
    "inspect_layout": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "inspect_layers": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "inspect_shapes": {
        "type": "object",
        "properties": {
            "cell": {
                "type": "string",
                "description": "Cell name obtained from layout or hierarchy inspection.",
            },
            "layers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional GDS layer/datatype strings, e.g. ['68/20'].",
            },
            "bbox_dbu": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 4,
                "maxItems": 4,
                "description": "Optional [xmin,ymin,xmax,ymax] in integer database units.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "description": "Maximum number of shapes to return (1-50).",
            },
        },
        "required": ["cell"],
        "additionalProperties": False,
    },
    "inspect_hierarchy": {
        "type": "object",
        "properties": {
            "root": {"type": "string", "description": "Optional root cell name."},
            "max_depth": {"type": "integer", "minimum": 0, "maximum": 8},
            "max_nodes": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "additionalProperties": False,
    },
    "inspect_instances": {
        "type": "object",
        "properties": {
            "parent": {"type": "string", "description": "Parent cell name."},
            "child": {
                "type": "string",
                "description": "Optional child cell name filter.",
            },
            "bbox_dbu": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 4,
                "maxItems": 4,
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
        "required": ["parent"],
        "additionalProperties": False,
    },
}

# New LLM-facing schemas are intentionally smaller than the live KLink
# schemas. Keep DRC code, paths, writes, and visualization edits private.
LAYER_STRING = {"type": "string", "pattern": r"^[0-9]+/[0-9]+$"}
CELL_STRING = {"type": "string", "minLength": 1, "maxLength": 256}
LIMIT_50 = {"type": "integer", "minimum": 1, "maximum": 50}


def obj(properties=None, required=None):
    """Build an LLM-facing JSON object schema with no unknown keys allowed."""
    schema = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


TOOL_PARAMETERS.update(
    {
        "list_cells": obj(
            {
                "name_prefix": {"type": "string", "maxLength": 128},
                "top_only": {"type": "boolean"},
                "with_bbox": {"type": "boolean"},
                "offset": {"type": "integer", "minimum": 0, "maximum": 100000},
                "limit": LIMIT_50,
            }
        ),
        "inspect_density": obj(
            {
                "cell": CELL_STRING,
                "layer": LAYER_STRING,
                "window_um": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                },
            },
            ["cell", "layer"],
        ),
        "compare_cells": obj(
            {
                "cell_a": CELL_STRING,
                "cell_b": CELL_STRING,
                "layers": {
                    "type": "array",
                    "items": LAYER_STRING,
                    "minItems": 1,
                    "maxItems": 16,
                },
                "only_differing": {"type": "boolean"},
            },
            ["cell_a", "cell_b"],
        ),
        "inspect_display_layers": obj(),
        "inspect_selection": obj({"limit": LIMIT_50}),
        "inspect_viewport": obj(),
        "inspect_tabs": obj(),
        "inspect_display_depth": obj(),  # No 'min'/'max': read only, never set display depth.
        "list_pcell_libraries": obj(),
        "list_pcells": obj({"library": CELL_STRING}),
        "inspect_pcell": obj({"library": CELL_STRING, "pcell": CELL_STRING}, ["pcell"]),
        "inspect_annotations": obj(
            {
                "selected_only": {"type": "boolean"},
                "category": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": LIMIT_50,
            }
        ),
        "inspect_ports": obj(
            {
                "cell": CELL_STRING,
                "layer": LAYER_STRING,
                "sort": {"type": "string", "enum": ["none", "clockwise", "name"]},
            },
            ["cell"],
        ),
        "inspect_anchors": obj(
            {
                "cell": CELL_STRING,
                "layer": LAYER_STRING,
                "sort": {"type": "string", "enum": ["none", "id"]},
            },
            ["cell"],
        ),
        # One-click FULL DECK: no model parameters. The controller supplies code,
        # output path and verification-group configuration to KLink.
        "run_full_drc": obj(),
    }
)


# More precise descriptions than raw RPC docs, explaining the critical
# nonrecursive shape-query contract and the controller-owned full DRC scope.
TOOL_DESCRIPTIONS = {
    "inspect_layout": "Read active layout top cell, top cells, database unit in microns, and registered layers.",
    "inspect_layers": "List registered GDS layer numbers, datatypes, and database-layer names, if any.",
    "inspect_shapes": (
        "Read shapes DIRECTLY belonging to one cell (NOT child instances). "
        "Filter by layers and a narrow bbox_dbu in the queried cell's local "
        "coordinates. Results are in that cell's integer DBU, NOT microns. "
        "Identical returned boxes are direct shapes, not evidence of child instances. "
        "If truncated=true, narrow the query; do not claim to have seen every matching shape."
    ),
    "inspect_hierarchy": (
        "Read the hierarchy of cells rooted at a cell; supports max_depth/max_nodes. "
        "Check truncated before claiming the hierarchy is complete."
    ),
    "inspect_instances": (
        "Read DIRECT child-cell placements of a parent cell. Instance bbox_dbu "
        "is in parent-cell coordinates; bbox_dbu filters in that same frame. "
        "For child-local points, apply KLayout's transform: magnification, "
        "mirror about the X-axis (flip Y) if mirror=true, counterclockwise "
        "rotation_deg, then translation by dx_dbu/dy_dbu. Account for array "
        "placements if present and compose transforms for nested instances. "
        "Does NOT flatten shapes into the top-cell coordinates."
    ),
}


TOOL_DESCRIPTIONS.update(
    {
        "list_cells": "Paginated flat list of cell names and total count; does NOT show hierarchy. Use offset when needed.",
        "inspect_density": "Read hierarchical area coverage density on a specified L/D layer within a cell; optional measurement window in microns.",
        "compare_cells": "Read-only geometric XOR diff between two cells; report which layers differ. Not LVS.",
        "inspect_display_layers": "Read GUI display-layer entries, visibility, colors, and user-friendly labels; distinct from GDS data-layer listing.",
        "inspect_selection": "Read currently selected layout objects; selection may be empty. Do not alter selection.",
        "inspect_viewport": "Read active KLayout viewport bounding box in microns and DBU.",
        "inspect_tabs": "List open KLayout view tabs and active cell. May include local path metadata filtered by controller.",
        "inspect_display_depth": "Read the GUI displayed hierarchy depth; does not change it.",
        "list_pcell_libraries": "List installed KLayout PCell libraries; not necessarily PCells in this layout.",
        "list_pcells": "List PCell names in one library; defaults to Basic. Does not change layout.",
        "inspect_pcell": "Read parameter definitions and defaults of a named PCell in a library; does not place anything.",
        "inspect_annotations": "Read current GUI ruler/annotation data, including multi-segment rulers; they are not saved GDS shapes.",
        "inspect_ports": "Read klink_Port marker PCells in the specified cell. Not an extracted electrical netlist.",
        "inspect_anchors": "Read klink_Anchor marker PCells in the specified cell. Not ordinary layout geometry.",
        "run_full_drc": (
            "Run the complete locally configured sky130A_mr.drc SKY130 KLayout DRC "
            "deck using KLink drc.run. Takes NO parameters: Python supplies "
            "the reviewed deck, verification-group settings, and report path. "
            "Only request when the user explicitly asks for a DRC run. "
            "Returns nonzero rule categories with marker counts and a saved .lyrdb "
            "report name. This is not a foundry signoff certificate."
        ),
    }
)
assert len(TOOL_MAP) == 20

# New edit interfaces. All 20 original names and schemas above are unchanged.
EDIT_TOOLS = {
    "move_shapes": "shape.transform",
    "delete_shapes": "shape.delete",
    "insert_box": "shape.insert_box",
    "insert_polygon": "shape.insert_polygon",
    "undo_edit": "edit.undo",
    "insert_boxes": "shape.insert_boxes",
    "insert_many": "shape.insert_many",
}
TOOL_MAP.update(EDIT_TOOLS)
TOOL_MAP["inspect_undo_status"] = "edit.status"

_BBOX_UM = {
    "type": "array",
    "items": {"type": "number"},
    "minItems": 4,
    "maxItems": 4,
}
_BBOX_DBU = {
    "type": "array",
    "items": {"type": "integer"},
    "minItems": 4,
    "maxItems": 4,
}
_POINT_UM = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2}
_POINT_DBU = {
    "type": "array",
    "items": {"type": "integer"},
    "minItems": 2,
    "maxItems": 2,
}
_LAYERS = {"type": "array", "items": LAYER_STRING, "minItems": 1, "maxItems": 16}
_REASON = {"type": "string", "minLength": 1, "maxLength": 240}
_LAYER = {
    "layer_index": {"type": "integer", "minimum": 0},
    "layer": {"type": "integer", "minimum": 0},
    "datatype": {"type": "integer", "minimum": 0},
}

TOOL_PARAMETERS.update(
    {
        "move_shapes": obj(
            {
                "cell": CELL_STRING,
                "layers": _LAYERS,
                "bbox_um": _BBOX_UM,
                "move_um": _POINT_UM,
                "rotation": {"type": "number"},
                "mirror": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "_reason": _REASON,
            },
            ["cell"],
        ),
        "delete_shapes": obj(
            {
                "cell": CELL_STRING,
                "layers": _LAYERS,
                "bbox_um": _BBOX_UM,
                "bbox_dbu": _BBOX_DBU,
                "kinds": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["boxes", "polygons", "paths", "texts"],
                    },
                    "minItems": 1,
                    "maxItems": 4,
                },
                "dry_run": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "_reason": _REASON,
            },
            ["cell", "layers"],
        ),
        "insert_box": obj(
            {
                "cell": CELL_STRING,
                **_LAYER,
                "bbox_um": _BBOX_UM,
                "bbox_dbu": _BBOX_DBU,
                "_reason": _REASON,
            },
            ["cell"],
        ),
        "insert_polygon": obj(
            {
                "cell": CELL_STRING,
                **_LAYER,
                "points_um": {
                    "type": "array",
                    "items": _POINT_UM,
                    "minItems": 3,
                    "maxItems": 64,
                },
                "points_dbu": {
                    "type": "array",
                    "items": _POINT_DBU,
                    "minItems": 3,
                    "maxItems": 64,
                },
                "_reason": _REASON,
            },
            ["cell"],
        ),
        "undo_edit": obj({"_reason": _REASON}),
        "inspect_undo_status": obj(),
    }
)

# Bounded batch inserts. No dry_run field is exposed: the archived controller
# recognizes dry-run only for delete_shapes. Each batch is one write RPC.
# Mixed insertion deliberately allows only boxes and polygons, not text/code.
_BATCH_ITEM = {
    "oneOf": [
        obj(
            {
                "kind": {"const": "box"},
                **_LAYER,
                "bbox_um": _BBOX_UM,
                "bbox_dbu": _BBOX_DBU,
            },
            ["kind"],
        ),
        obj(
            {
                "kind": {"const": "polygon"},
                **_LAYER,
                "points_um": {
                    "type": "array",
                    "items": _POINT_UM,
                    "minItems": 3,
                    "maxItems": 64,
                },
                "points_dbu": {
                    "type": "array",
                    "items": _POINT_DBU,
                    "minItems": 3,
                    "maxItems": 64,
                },
            },
            ["kind"],
        ),
    ]
}
TOOL_PARAMETERS.update(
    {
        "insert_boxes": obj(
            {
                "cell": CELL_STRING,
                **_LAYER,
                "boxes_um": {
                    "type": "array",
                    "items": _BBOX_UM,
                    "minItems": 1,
                    "maxItems": 50,
                },
                "boxes_dbu": {
                    "type": "array",
                    "items": _BBOX_DBU,
                    "minItems": 1,
                    "maxItems": 50,
                },
                "_reason": _REASON,
            },
            ["cell"],
        ),
        "insert_many": obj(
            {
                "cell": CELL_STRING,
                "items": {
                    "type": "array",
                    "items": _BATCH_ITEM,
                    "minItems": 1,
                    "maxItems": 50,
                },
                "_reason": _REASON,
            },
            ["cell", "items"],
        ),
    }
)

TOOL_DESCRIPTIONS.update(
    {
        "insert_boxes": (
            "Insert 1-50 rectangles on ONE existing layer in ONE cell, one RPC/undo transaction. "
            "Use boxes_um OR boxes_dbu and layer_index OR layer (+datatype). "
            "For a safe metal extension or notch fill, an overlapping patch can avoid deleting the original. "
            "Never bridge disconnected conductors without connectivity evidence. "
            "Inspect surroundings and validate a coherent batch with DRC."
        ),
        "insert_many": (
            "Insert 1-50 boxes/polygons into ONE cell, potentially on different existing layers, "
            "one RPC/undo transaction. Each item supplies kind, its own layer selector and geometry. "
            "Group only related changes; inspect connectivity and surroundings first. "
            "Does not delete, resize or replace existing shapes."
        ),
        "move_shapes": (
            "Move existing shapes in ANY cell, including child cells. Supply layers and/or bbox_um "
            "(touching selector, NOT exact bbox equality); KLink may match multiple shapes. "
            "Default limit=5; explicit limit up to 50 only for inspected matches. "
            "Use a narrow selector, verify matches and returned geometry; never use zero move as inspection. "
            "Shared child cells affect EVERY instance. KLink reports actual changes."
        ),
        "delete_shapes": (
            "Delete selected shapes in ANY cell; default limit=5, explicit maximum=50. "
            "Requires layers plus bbox_um or bbox_dbu (touching, NOT exact equality). "
            "Preview with dry_run=true; check matches and truncation before deletion. "
            "Do not delete unless the complete repair can be executed and recovered. Child edits affect all instances."
        ),
        "insert_box": "Insert one rectangle in a cell on an existing layer; give layer_index OR layer (+datatype), and bbox_um OR bbox_dbu. A checked overlapping patch can extend metal without deleting the original; never bridge disconnected conductors without evidence.",
        "insert_polygon": "Insert a 3-64 point polygon in a cell on an existing layer; provide points_um OR points_dbu.",
        "undo_edit": "Undo the most recent KLayout undoable operation on the working layout.",
        "inspect_undo_status": "Inspect current undo availability without modifying layout.",
    }
)

WRITE_TOOLS = frozenset(EDIT_TOOLS)
VIRTUAL_TOOLS = frozenset({"run_full_drc"})
READ_TOOLS = frozenset(TOOL_MAP) - WRITE_TOOLS - VIRTUAL_TOOLS


def validate_arguments(name, arguments):
    """Check the LLM's requested tool and JSON arguments before execution.

    JSON Schema checks types/ranges/unknown keys; short contract checks below
    enforce bounded selectors. It does NOT try to identify actual GDS shapes.
    """
    if name not in TOOL_MAP:
        raise ValueError(f"Unknown tool: {name}")
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")

    errors = list(Draft7Validator(TOOL_PARAMETERS[name]).iter_errors(arguments))
    if errors:
        raise ValueError(f"{name}: {errors[0].message}")

    # Preserve the baseline 20-tool runtime checks even where its public
    # schema is intentionally looser than these engineering constraints.
    for field in ("cell", "root", "parent", "child"):
        if field in arguments:
            text = arguments[field]
            if not isinstance(text, str) or not text.strip() or len(text) > 256:
                raise ValueError(
                    f"{name}: {field} must be a nonempty cell name <=256 chars"
                )

    if "layers" in arguments:
        layers = arguments["layers"]
        if (
            not isinstance(layers, list)
            or not 1 <= len(layers) <= 16
            or any(
                not isinstance(layer, str) or not re.fullmatch(r"\d+/\d+", layer)
                for layer in layers
            )
        ):
            raise ValueError(f"{name}: layers must contain 1-16 L/D strings")

    if "window_um" in arguments:
        x1, y1, x2, y2 = arguments["window_um"]
        if not (x1 < x2 and y1 < y2):
            raise ValueError(f"{name}: window_um must have positive area")

    def exactly_one(*keys):
        """Enforce mutually exclusive coordinate/layer selector alternatives."""
        count = sum(key in arguments for key in keys)
        if count != 1:
            raise ValueError(f"{name}: exactly one of {keys} is required")

    for key in ("bbox_um", "bbox_dbu"):
        if key in arguments:
            x1, y1, x2, y2 = arguments[key]
            if not (x1 < x2 and y1 < y2):
                raise ValueError(f"{name}: {key} must have positive area")

    if name == "move_shapes":
        if "layers" not in arguments and "bbox_um" not in arguments:
            raise ValueError("move_shapes requires layers and/or bbox_um")
        if not any(key in arguments for key in ("move_um", "rotation", "mirror")):
            raise ValueError("move_shapes requires a transformation")
        if (
            arguments.get("move_um", [0, 0]) == [0, 0]
            and arguments.get("rotation", 0) == 0
            and not arguments.get("mirror", False)
        ):
            raise ValueError(
                "move_shapes requires a nonzero transformation; use inspect_shapes for inspection"
            )
        arguments = {**arguments, "limit": arguments.get("limit", 5)}

    if name == "delete_shapes":
        exactly_one("bbox_um", "bbox_dbu")
        arguments = {**arguments, "limit": arguments.get("limit", 5)}

    if name in ("insert_box", "insert_polygon"):
        exactly_one("layer_index", "layer")
        if "datatype" in arguments and "layer" not in arguments:
            raise ValueError("datatype requires GDS layer")
        if name == "insert_box":
            exactly_one("bbox_um", "bbox_dbu")
        else:
            exactly_one("points_um", "points_dbu")

    if name == "insert_boxes":
        exactly_one("layer_index", "layer")
        if "datatype" in arguments and "layer" not in arguments:
            raise ValueError("datatype requires GDS layer")
        exactly_one("boxes_um", "boxes_dbu")
        for box in arguments.get("boxes_um", arguments.get("boxes_dbu", [])):
            if not (box[0] < box[2] and box[1] < box[3]):
                raise ValueError("insert_boxes: each box must have positive area")
    if name == "insert_many":
        for item in arguments["items"]:
            # Reuse the single-shape validation contract for each item.
            method = "insert_box" if item["kind"] == "box" else "insert_polygon"
            validate_arguments(
                method,
                {
                    "cell": arguments["cell"],
                    **{k: v for k, v in item.items() if k != "kind"},
                },
            )

    # Validate finite numeric values throughout, including nested polygon points.
    def finite(value):
        """Reject NaN/inf in any nested list of edit coordinates."""
        if isinstance(value, dict):
            return all(finite(v) for v in value.values())
        if isinstance(value, list):
            return all(finite(v) for v in value)
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return math.isfinite(value)
        return True

    if not finite(arguments):
        raise ValueError(f"{name}: coordinates must be finite")

    if name in (
        "inspect_shapes",
        "inspect_instances",
        "list_cells",
        "inspect_selection",
        "inspect_annotations",
    ):
        arguments = {**arguments, "limit": arguments.get("limit", 20)}
    if name == "inspect_hierarchy":
        arguments = {
            **arguments,
            "max_depth": arguments.get("max_depth", 4),
            "max_nodes": arguments.get("max_nodes", 60),
        }
    return dict(arguments)


async def discover_tools(session):
    """Compare our advertised function arguments with live KLink tool contracts."""
    catalog = await session.list_tools()
    live = {tool.name: tool.input_schema for tool in catalog.tools}
    functions = []
    for name, method in TOOL_MAP.items():
        if method not in live:
            raise RuntimeError(f"KLink tool missing: {method}")
        if name == "run_full_drc":
            if "code" not in live[method].get("required", []):
                raise RuntimeError("drc.run requires a different interface")
        else:
            spec = TOOL_PARAMETERS[name]
            absent = set(live[method].get("required", [])) - set(
                spec.get("required", [])
            )
            if absent:
                raise RuntimeError(
                    f"Tool contract changed: {method}: required {sorted(absent)}"
                )
            unsupported = set(spec["properties"]) - set(
                live[method].get("properties", {})
            )
            if unsupported:
                raise RuntimeError(
                    f"Tool contract changed: {method}: {sorted(unsupported)}"
                )
        functions.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": TOOL_DESCRIPTIONS[name],
                    "parameters": TOOL_PARAMETERS[name],
                },
            }
        )
    return functions


def redact_paths(value):
    """Remove local path metadata, NOT geometry data, from model observations."""
    forbidden = {
        "file",
        "filename",
        "filepath",
        "file_path",
        "path",
        "gds_path",
        "directory",
    }
    if isinstance(value, dict):
        return {
            k: redact_paths(v)
            for k, v in value.items()
            if str(k).lower() not in forbidden
        }
    if isinstance(value, list):
        return [redact_paths(v) for v in value]
    return value


async def call(session, method, arguments):
    """Execute one local MCP request and unwrap the KLink JSON response."""
    response = await session.call_tool(method, arguments=arguments)
    if response.is_error:
        raise RuntimeError(f"MCP tool failed: {method}: {str(response.content)[:500]}")
    parts = [p.text for p in response.content if getattr(p, "type", "") == "text"]
    if len(parts) != 1:
        raise RuntimeError(
            f"Tool {method} returned {len(parts)} text parts; expected one JSON object"
        )
    data = json.loads(parts[0])
    if not isinstance(data, dict) or data.get("ok") is False:
        raise RuntimeError(f"KLink tool error: {method}: {str(data)[:500]}")
    result = data.get("result", data)
    if not isinstance(result, dict):
        raise RuntimeError(f"KLink tool {method} returned non-object")
    if result.get("exception"):
        raise RuntimeError(
            f"KLink tool {method} reported: {str(result['exception'])[:500]}"
        )
    return result
