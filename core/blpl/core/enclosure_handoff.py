"""What an enclosure has to respect about a board, as one small file.

The board's STEP file (board_models) is its shape. It does not say which of
its bodies is a connector that needs an opening, which holes are for screws,
where metal must stay away from an antenna, or which way is up. The hardware
description already knows all of that; this writes it out in the terms a
mechanical designer, or an agent driving mechanical CAD, works in:
millimetres, one coordinate system, and each thing named for what it is.

``mech.json`` and the STEP share an origin: the corner the design measures
from (project.yaml's 0, 0), with z = 0 at the bottom face of the board. The
one difference is stated in the file and repeated here because it is the
mistake waiting to be made: the design's y runs down the board, a STEP's y
runs up, so a point at (x, y) on the board is at (x, -y) in the STEP.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from ..emitter import sexpr

SCHEMA_VERSION = 1

_MOUNT = re.compile(r"mounting\s*hole|^H\d+$|standoff|\bboss\b", re.IGNORECASE)
_CONNECTOR = re.compile(r"^(J|P|CN|USB|SW|BT|BAT)[_\d]", re.IGNORECASE)
_ANTENNA = re.compile(r"^ANT", re.IGNORECASE)
_TEST = re.compile(r"^TP[_\d]", re.IGNORECASE)


def _kind(ref: str, comp: dict) -> str:
    text = f"{comp.get('footprint', '')} {comp.get('value', '')}"
    if _MOUNT.search(ref) or _MOUNT.search(text):
        return "mounting_hole"
    if _ANTENNA.match(ref):
        return "antenna"
    if _TEST.match(ref):
        return "test_point"
    if re.match(r"^SW[_\d]", ref, re.IGNORECASE):
        return "switch"
    if re.match(r"^(BT|BAT)[_\d]", ref, re.IGNORECASE):
        return "battery_contact"
    if _CONNECTOR.match(ref):
        return "connector"
    if re.match(r"^(D|LED)[_\d]", ref, re.IGNORECASE) and "led" in text.lower():
        return "led"
    return "part"


def _drills(pcb_path: Path | None) -> dict[str, float]:
    """The largest unplated or plated hole in each footprint, by reference:
    the screw size of a mounting hole, read from the board itself."""
    if pcb_path is None or not Path(pcb_path).is_file():
        return {}
    out: dict[str, float] = {}
    for fp in sexpr.parse(Path(pcb_path).read_text(encoding="utf-8")):
        if not (isinstance(fp, list) and fp and fp[0] == "footprint"):
            continue
        ref = next((sexpr.unquote(c[2]) for c in fp if isinstance(c, list) and len(c) > 2
                    and c[0] == "property" and sexpr.unquote(c[1]) == "Reference"), "")
        best = 0.0
        for pad in fp:
            if not (isinstance(pad, list) and pad and pad[0] == "pad"):
                continue
            drill = sexpr.find(pad, "drill")
            if drill is None:
                continue
            for v in drill[1:]:
                try:
                    best = max(best, float(v))
                except (TypeError, ValueError):
                    continue
        if ref and best:
            out[ref] = best
    return out


def build(hdm: dict, *, board: str | None = None, pcb_path: Path | None = None,
          models: dict | None = None) -> dict:
    """The mechanical description of one board, from its hardware description.

    ``models`` is board_models' report, to say which parts have a body in the
    STEP: an enclosure cleared around a part that is not in the file is
    cleared around nothing.
    """
    project = hdm.get("project") or {}
    geometry = hdm.get("board_geometry") or {}
    outline = (geometry.get("outline") or {}).get("polygon") or []
    thickness = float((project.get("stackup") or {}).get("thickness", 1.6))
    drills = _drills(pcb_path)
    state = {p["ref"]: p["state"] for p in (models or {}).get("parts") or []}

    groups: dict[str, list[dict]] = {k: [] for k in (
        "mounting_holes", "connectors", "switches", "battery_contacts", "antennas", "leds",
        "test_points")}
    plural = {"mounting_hole": "mounting_holes", "connector": "connectors", "switch": "switches",
              "battery_contact": "battery_contacts", "antenna": "antennas", "led": "leds",
              "test_point": "test_points"}
    parts: list[dict] = []
    for ref in sorted(hdm.get("components") or {}):
        comp = hdm["components"][ref]
        place = comp.get("placement") or {}
        if place.get("x") is None or place.get("y") is None:
            continue
        kind = _kind(ref, comp)
        rot, side = float(place.get("rot", 0)), str(place.get("side", "top"))
        row = {
            "ref": ref, "kind": kind, "value": str(comp.get("value", "")),
            "x": float(place["x"]), "y": float(place["y"]),
            # As the design gives it, and as the board has it. They differ on
            # the bottom side, where the part is flipped: the emitter places
            # it at 180 - rot (pcb._orient_footprint). An asymmetric
            # connector's opening is cut from the second.
            "rotation": rot,
            "rotation_on_board": (180.0 - rot) % 360.0 if side.lower() == "bottom" else rot % 360.0,
            "side": side,
            "footprint": comp.get("footprint", ""),
        }
        if comp.get("mpn"):
            row["mpn"] = comp["mpn"]
        if comp.get("assembly"):
            row["assembly"] = comp["assembly"]
        if ref in drills:
            row["hole_diameter"] = drills[ref]
        if ref in state:
            row["in_step"] = state[ref] == "ok"
        parts.append(row)
        if kind in plural:
            groups[plural[kind]].append(row)

    keepouts, cutouts = [], []
    for f in geometry.get("features") or []:
        entry = {"name": f.get("name", ""), "polygon": f.get("polygon") or []}
        if f.get("anchor"):
            entry["around"] = f["anchor"]
        if f.get("kind") == "keepout":
            entry["forbids"] = f.get("forbid") or []
            entry["layers"] = f.get("layers") or []
            keepouts.append(entry)
        elif f.get("kind") in ("cutout", "slot", "hole"):
            cutouts.append(entry)

    xs = [p[0] for p in outline] or [0.0, float((project.get("dimensions") or [0, 0])[0])]
    ys = [p[1] for p in outline] or [0.0, float((project.get("dimensions") or [0, 0])[1])]
    return {
        "schema_version": SCHEMA_VERSION,
        "project": project.get("name", ""),
        "board": board,
        "units": "mm",
        "coordinates": {
            "origin": "The corner the design measures from: project.yaml's 0, 0, at the "
                      "top-left of the board's bounding box.",
            "here": "x to the right, y DOWN the board, as the design documents and KiCad have it.",
            "in_the_step_file": "Same origin. A point (x, y) here is at (x, -y) in the STEP, "
                                "because a STEP's y runs up. z = 0 is the bottom face of the "
                                "board and z = thickness is the top face.",
            "rotation": "'rotation' is what the design gives, in degrees. 'rotation_on_board' is "
                        "the footprint's orientation in the KiCad board, counter-clockwise seen "
                        "from the top: the same for a top-side part, and 180 - rotation for a "
                        "bottom-side one, which is flipped. Orient openings from rotation_on_board.",
        },
        "board": {
            "thickness": thickness,
            "outline": outline,
            "bounding_box": {"x": [min(xs), max(xs)], "y": [min(ys), max(ys)]},
            "cutouts": cutouts,
        },
        **groups,
        "keepouts": keepouts,
        "parts": parts,
        "not_known_here": [
            "Part heights. They are in the STEP for every part that has a model; a part "
            "with 'in_step': false has no body there and its height must come from its datasheet.",
            "Cables, the battery or cell, and anything else that is not a part on this board.",
            "What the enclosure is made of and how it closes.",
        ],
    }


_README = """\
Enclosure handoff for {name}
============================

{step_line}
mech.json     What the enclosure has to respect: the board outline and
              thickness, mounting holes with their hole size, connectors,
              switches, battery contacts, antennas and their keep-outs, LEDs
              and test points, each with its position, side and rotation.

Units are millimetres.

The STEP and mech.json share an origin: the corner the design measures from.
In mech.json y runs DOWN the board; in the STEP y runs up. A point at (x, y)
in mech.json is at (x, -y) in the STEP. z = 0 is the bottom face of the board.

Keep metal (screws, standoffs, shields, the enclosure wall if it is metal or
metallised) out of every keep-out that names an antenna.

{missing}
"""


def bundle(mech: dict, step_path: Path | None, out_zip: Path) -> Path:
    """One zip to hand to whoever designs the enclosure: the STEP, mech.json
    and a page saying how the two line up."""
    name = mech.get("project") or "board"
    if mech.get("board"):
        name = f"{name} ({mech['board']})"
    absent = [p["ref"] for p in mech.get("parts") or [] if p.get("in_step") is False]
    has_step = step_path is not None and Path(step_path).is_file()
    readme = _README.format(
        name=name,
        step_line=("board.step    The populated board, every part where the layout put it."
                   if has_step else
                   "(No STEP file: the 3D export did not run. mech.json stands alone.)"),
        missing=("These parts have no 3D model, so they are NOT in the STEP. Allow for them "
                 "from their datasheets: " + ", ".join(absent) + "."
                 if absent else "Every part with a body is in the STEP."),
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("READ-ME.txt", readme)
        z.writestr("mech.json", json.dumps(mech, indent=2) + "\n")
        if has_step:
            z.write(step_path, "board.step")
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    out_zip.write_bytes(buf.getvalue())
    return out_zip
