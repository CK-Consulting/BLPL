"""Ground and supply planes on the inner layers, and getting pads onto them."""

from __future__ import annotations

import pytest

from blpl.core import autoroute, plane_fanout, planes
from blpl.emitter import pcb, sexpr

OUTLINE = [[0, 0], [40, 0], [40, 30], [0, 30]]


def _nets(**counts):
    return {n: {"pads": [["U1", str(i)] for i in range(c)]} for n, c in counts.items()}


def _cfg(layers, zones=None):
    cfg = {"project": {"name": "t", "dimensions": [40, 30], "stackup": {"layers": layers}}}
    if zones is not None:
        cfg["boundaries"] = {"copper_zones": zones}
    return cfg


def test_a_four_layer_board_gets_ground_and_its_busiest_rail_by_default():
    nets = _nets(GND=20, VDD_3V3=9, VBAT_PROT=12, VBAT_RAW=30, SDA=2)
    got = planes.resolve(_cfg(4, []), nets, OUTLINE)
    # VBAT_RAW has the most pads but is the unprotected cell side: never a plane.
    assert [(p["net"], p["layer"]) for p in got] == [("GND", "In1.Cu"), ("VBAT_PROT", "In2.Cu")]
    assert all(p["polygon"] == OUTLINE and p["source"] == "default" for p in got)


def test_two_layers_or_none_means_no_planes():
    nets = _nets(GND=4, VDD_3V3=4)
    assert planes.resolve(_cfg(2), nets, OUTLINE) == []
    assert planes.resolve(_cfg(4, "none"), nets, OUTLINE) == []


def test_declared_planes_are_exactly_those_and_checked():
    nets = _nets(GND=4, VDD_3V3=4)
    got = planes.resolve(_cfg(4, [{"net": "VDD_3V3", "layer": "In1.Cu"}]), nets, OUTLINE)
    assert [(p["net"], p["layer"], p["source"]) for p in got] == [("VDD_3V3", "In1.Cu", "project.yaml")]
    with pytest.raises(planes.PlaneConfigError, match="not on this board"):
        planes.resolve(_cfg(4, [{"net": "AVDD", "layer": "In1.Cu"}]), nets, OUTLINE)
    with pytest.raises(planes.PlaneConfigError, match="In3.Cu"):
        planes.resolve(_cfg(4, [{"net": "GND", "layer": "In3.Cu"}]), nets, OUTLINE)


def test_a_pour_is_told_from_a_plane_and_refused_on_a_layer_a_plane_fills():
    """A pour is kept out of the emitted board (a plane on B.Cu closed it to
    signals and left ten connections open on the pouch-cell ear tag), so what
    resolve returns has to say which is which."""
    nets = _nets(GND=4, VDD_3V3=4)
    got = planes.resolve(_cfg(4, [{"net": "GND", "layer": "In1.Cu"},
                                  {"net": "GND", "layer": "B.Cu", "pour": True}]), nets, OUTLINE)
    plane_list, pour_list = planes.split(got)
    assert [(p["net"], p["layer"]) for p in plane_list] == [("GND", "In1.Cu")]
    assert [(p["net"], p["layer"], p["polygon"]) for p in pour_list] == [("GND", "B.Cu", OUTLINE)]
    assert "pour" not in plane_list[0]
    with pytest.raises(planes.PlaneConfigError, match=r"copper_zones\[1\].*VDD_3V3 is a plane"):
        planes.resolve(_cfg(4, [{"net": "VDD_3V3", "layer": "In2.Cu"},
                                {"net": "GND", "layer": "In2.Cu", "pour": True}]), nets, OUTLINE)


def test_a_zones_own_gap_and_thinnest_copper_reach_the_board_it_is_drawn_on():
    """0.3 mm round every via was written into the emitter. Under a module
    with a via in each inner pad the holes joined, and 25 of them left one
    7.2 mm gap in both ground planes, under its crystal and clock tracks."""
    nets = _nets(GND=4)
    zone = {"net": "GND", "layer": "In1.Cu", "clearance": 0.15, "min_thickness": 0.12}
    (plane,) = planes.resolve(_cfg(4, [zone]), nets, OUTLINE)
    node = pcb._plane_zone(plane, {"GND": 1}, {"In1.Cu"})
    assert sexpr.find(sexpr.find(node, "connect_pads"), "clearance")[1] == "0.15"
    assert sexpr.find(node, "min_thickness")[1] == "0.12"
    # Left out, a zone is what it was.
    (plain,) = planes.resolve(_cfg(4, [{"net": "GND", "layer": "In1.Cu"}]), nets, OUTLINE)
    assert "clearance" not in plain and "min_thickness" not in plain
    node = pcb._plane_zone(plain, {"GND": 1}, {"In1.Cu"})
    assert sexpr.find(sexpr.find(node, "connect_pads"), "clearance")[1] == "0.3"
    assert sexpr.find(node, "min_thickness")[1] == "0.25"


def test_a_zone_can_join_its_pads_solidly():
    """A radio module's maker asked for solid ground copper at the module's
    ground pads; every zone met its pads through thermal spokes."""
    nets = _nets(GND=4)
    (plane,) = planes.resolve(_cfg(4, [{"net": "GND", "layer": "In1.Cu", "pads": "solid"}]), nets, OUTLINE)
    assert sexpr.find(pcb._plane_zone(plane, {"GND": 1}, {"In1.Cu"}), "connect_pads")[1] == "yes"
    for zone in ({}, {"pads": "thermal"}):
        (plane,) = planes.resolve(_cfg(4, [{"net": "GND", "layer": "In1.Cu", **zone}]), nets, OUTLINE)
        assert sexpr.find(pcb._plane_zone(plane, {"GND": 1}, {"In1.Cu"}), "connect_pads")[1][0] == "clearance"


def test_only_a_ground_pour_can_ask_for_vias_of_its_own():
    """They are placed with the other ground vias, after the pours: on a
    plane, or on a supply, the setting would do nothing and say nothing."""
    nets = _nets(GND=4, VDD_3V3=4)
    (pour,) = planes.resolve(_cfg(4, [{"net": "GND", "layer": "F.Cu", "pour": True, "via_mm": 1.5}]), nets, OUTLINE)
    assert pour["via_mm"] == 1.5
    for zone in ({"net": "GND", "layer": "In1.Cu", "via_mm": 1.5},
                 {"net": "VDD_3V3", "layer": "F.Cu", "pour": True, "via_mm": 1.5}):
        with pytest.raises(planes.PlaneConfigError, match=r"copper_zones\[0\].*via_mm"):
            planes.resolve(_cfg(4, [zone]), nets, OUTLINE)


def test_a_plane_is_a_zone_on_its_net_and_its_layer_is_a_power_layer(tmp_path):
    hdm = {
        "project": {"name": "t", "dimensions": [40, 30], "stackup": {"layers": 4}},
        "components": {},
        "nets": {"GND": {"class": "Default", "pads": []}},
        "board_geometry": {
            "outline": {"segments": [{"kind": "line", "points": [OUTLINE[i], OUTLINE[(i + 1) % 4]]}
                                     for i in range(4)], "polygon": OUTLINE},
            "features": [],
            "planes": [{"net": "GND", "layer": "In1.Cu", "polygon": OUTLINE, "source": "default"}],
            # Not emitted: a pour is the route step's to add, after the tracks.
            "pours": [{"net": "GND", "layer": "B.Cu", "polygon": OUTLINE, "source": "project.yaml", "pour": True}],
        },
    }
    node = pcb.build(hdm, footprints_root=tmp_path)
    zones = [z for z in sexpr.find_all(node, "zone") if sexpr.find(z, "keepout") is None]
    assert len(zones) == 1 and sexpr.unquote(sexpr.find(zones[0], "net_name")[1]) == "GND"
    layers = sexpr.find(node, "layers")
    kinds = {sexpr.unquote(str(row[1])): row[2] for row in layers[1:] if len(row) > 2}
    # Marked power, Freerouting is told it is a plane and keeps signals off it.
    assert kinds["In1.Cu"] == "power" and kinds["In2.Cu"] == "signal" and kinds["B.Cu"] == "signal"
    out = tmp_path / "b.kicad_pcb"
    out.write_text(sexpr.dump_top(node))
    assert autoroute.plane_nets(out) == ["GND"]


def test_the_fanout_answer_is_read_back_and_a_silent_script_is_an_error():
    out = 'noise\nFANOUT {"placed": [["C1", "2", "GND"]], "failed": [["U1", "4", "GND"]]}\n'
    assert plane_fanout.parse(out) == {"placed": [["C1", "2", "GND"]], "failed": [["U1", "4", "GND"]]}
    assert "error" in plane_fanout.parse("")
    assert "GND" in plane_fanout.script("/x.kicad_pcb", ["GND"])


def test_an_outer_layer_plane_is_found_and_scripted_with_its_layer(tmp_path):
    board = tmp_path / "b.kicad_pcb"
    board.write_text('(kicad_pcb (zone (net 1) (net_name "GND") (layer "B.Cu")'
                     ' (polygon (pts (xy 0 0) (xy 1 0) (xy 1 1)))))')
    assert autoroute.plane_layers(board) == {"GND": ["B.Cu"]}
    script = plane_fanout.script(str(board), autoroute.plane_layers(board))
    # Front-side pads still get a via to a B.Cu plane; pads on B.Cu do not.
    assert "'GND': ['B.Cu']" in script and "IsOnLayer" in script


def test_a_skipped_drc_leaves_no_stale_open_connections(tmp_path):
    from blpl.core import stage7_validate

    pipe = tmp_path / ".pipeline"
    pipe.mkdir()
    (pipe / "open_connections.json").write_text('{"count": 9}')
    stage7_validate.run(tmp_path)  # no board: DRC is skipped
    assert not (pipe / "open_connections.json").exists()


def test_the_fanout_script_is_valid_python():
    # A str.format template: an unescaped brace in it (a dict literal) broke
    # the whole autoroute with KeyError before pcbnew ever ran.
    import ast

    ast.parse(plane_fanout.script("/x.kicad_pcb", {"GND": ["In1.Cu"], "VDD": ["B.Cu"]}))
