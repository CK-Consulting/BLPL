"""Copper planes: which nets get a whole inner layer, and where.

A four-layer board with no planes routes its ground and its supply rails as
traces like any signal. On verdacor-ear-tag that was 23 of the 35 connections
Freerouting left open: GND, VBAT_PROT, VDD_3V3 and the other rails, each pad
needing a trace of its own across a board whose two inner layers sat empty.
The conventional answer is the one this module gives by default: ground fills
the first inner layer, the busiest supply rail the second, and a pad reaches
its plane through a via.

``boundaries.copper_zones`` in project.yaml decides:

- a list of ``{net, layer}`` (optionally ``polygon``) — exactly those planes;
- ``none`` — no planes at all;
- ``auto``, or an empty list (what ``blpl init`` writes) — the default above,
  on a board of four or more copper layers; nothing on one or two, where the
  outer layers carry the parts and a plane would be a pour, not a plane.

An entry with ``pour: true`` is a pour, not a plane: copper on its net filling
what the routing left on its layer. A plane closes its layer to signals, and a
board with ground on In1.Cu alone has nothing for a stitching via to join: on
the pouch-cell ear tag about 110 of 125 were taken out again as dangling, and
declaring ground on B.Cu as well, to give them a second layer, left ten
connections open because the signals lost B.Cu. So a pour is kept out of the
emitted board, the router never sees it, and the route step adds it once the
tracks are down (``krt_route._pour``). ``split`` tells the two apart.

``clearance`` and ``min_thickness`` on an entry are that zone's gap to other
nets' copper and the narrowest copper it may leave. The gap is also what each
via of another net cuts out of a plane: at the default 0.3 mm the holes of 25
vias in the ear tag module's pads joined into one 7.2 mm gap in both ground
planes; at 0.15 mm the largest was 2.9 mm. ``pads: solid`` joins the zone to
its pads without thermal spokes. ``via_mm``, on a ground pour, fills its area
with ground vias at that spacing (``krt_route._stitch``).

A plane covers the board outline. KiCad keeps the copper back from the edge by
the board's own edge clearance when it fills the zone, so the outline is the
right polygon to give it.
"""

from __future__ import annotations

import re
from typing import Any

GROUND = re.compile(r"^(A|D|P|S|CHASSIS_)?GND\w*$|^VSS\w*$|^0V$", re.IGNORECASE)
# Supply rails, as the schematic emitter recognises them (sch_layout.RAIL),
# less the raw battery side of a protection diode: a plane on VBAT_RAW would
# put the unprotected cell under the whole board.
RAIL = re.compile(
    r"^(\+?\d+V\d*\w*|V(DD|CC|BAT|BUS|IN|SYS|IO|REF|CORE|DDIO|CCIO|_)\w*|AVDD\w*|DVDD\w*|VBATT?\w*|VPP\w*|VLED\w*)$",
    re.IGNORECASE,
)
_NOT_A_PLANE = re.compile(r"RAW|BUS|BACKUP", re.IGNORECASE)


class PlaneConfigError(ValueError):
    """project.yaml asks for a plane the board cannot have."""


def _pad_count(net: dict) -> int:
    return len(net.get("pads") or [])


def _inner_layers(layers: int) -> list[str]:
    return [f"In{i}.Cu" for i in range(1, layers - 1)]


def resolve(project_config: dict, nets: dict, outline: list[list[float]]) -> list[dict[str, Any]]:
    """The planes this board gets, each ``{net, layer, polygon, source}``."""
    boundaries = project_config.get("boundaries") or {}
    declared = boundaries.get("copper_zones")
    layers = int(((project_config.get("project") or {}).get("stackup") or {}).get("layers") or 2)
    copper = {"F.Cu", "B.Cu", *_inner_layers(layers)}

    if declared == "none":
        return []
    if isinstance(declared, list) and declared:
        out = []
        for i, zone in enumerate(declared):
            where = f"boundaries.copper_zones[{i}]"
            net, layer = zone.get("net"), zone.get("layer")
            if net not in nets:
                raise PlaneConfigError(f"{where}: net {net!r} is not on this board")
            if layer not in copper:
                raise PlaneConfigError(
                    f"{where}: layer {layer!r} is not one this {layers}-layer board has "
                    f"({', '.join(sorted(copper))})")
            if zone.get("via_mm") and not (zone.get("pour") and GROUND.match(net)):
                raise PlaneConfigError(
                    f"{where}: via_mm is for a ground pour (pour: true on a ground net); "
                    f"{net} on {layer} is {'a pour on another net' if zone.get('pour') else 'a plane'}")
            out.append({"net": net, "layer": layer,
                        "polygon": zone.get("polygon") or outline, "source": "project.yaml",
                        **({"pour": True} if zone.get("pour") else {}),
                        **{k: zone[k] for k in ("clearance", "min_thickness", "pads", "via_mm")
                           if zone.get(k) is not None}})
        # A pour fills what the tracks left; a plane leaves its layer nothing
        # to fill, and the two zones would fight over the same copper.
        filled = {z["layer"]: z["net"] for z in out if not z.get("pour")}
        for i, zone in enumerate(out):
            if zone.get("pour") and zone["layer"] in filled:
                raise PlaneConfigError(
                    f"boundaries.copper_zones[{i}]: a pour on {zone['layer']} has nothing to fill, "
                    f"{filled[zone['layer']]} is a plane on that layer")
        return out
    if declared not in (None, "auto") and declared != []:
        raise PlaneConfigError(
            f"boundaries.copper_zones must be a list of {{net, layer}}, 'auto' or 'none', not {declared!r}")
    inner = _inner_layers(layers)
    if not inner:
        return []
    out = []
    grounds = sorted((n for n in nets if GROUND.match(n)), key=lambda n: (-_pad_count(nets[n]), n))
    if grounds:
        out.append({"net": grounds[0], "layer": inner[0], "polygon": outline, "source": "default"})
    rails = sorted((n for n in nets if RAIL.match(n) and not _NOT_A_PLANE.search(n)),
                   key=lambda n: (-_pad_count(nets[n]), n))
    if rails and len(inner) > 1:
        out.append({"net": rails[0], "layer": inner[1], "polygon": outline, "source": "default"})
    return out


def split(resolved: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``resolve``'s answer as (planes, pours): what the board is emitted
    with, and what is poured once it is routed."""
    return ([z for z in resolved if not z.get("pour")], [z for z in resolved if z.get("pour")])
