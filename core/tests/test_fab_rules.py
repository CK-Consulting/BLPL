"""A fab's limits as KiCad custom rules, and the route that holds them.

The property that matters: a fab's rule is written only where it asks for
more than the board does. A custom rule replaces the class's figure for what
it matches, so the fab's 0.09 mm between tracks written as published would
stop KiCad checking the 0.25 mm an RF class asked for, and the check would
pass a board the project does not allow.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from blpl.core import autoroute, fab_rules, krt_route

CLASSES = {"Default": {"clearance": 0.15}, "RF": {"clearance": 0.25}}
BOARD = {"min_hole_clearance": 0.25, "min_hole_to_hole": 0.25, "min_copper_edge_clearance": 0.5,
         "min_track_width": 0.1}


def _by_name(rules):
    return {name: (layer, cond, dict(cons)) for name, layer, cond, cons in rules}


def test_the_file_follows_the_copper_first_and_then_the_layers():
    assert fab_rules.variant(2, None) == "2L-1oz" and fab_rules.variant(4, 1) == "4L-1oz"
    assert fab_rules.variant(8, 1) == "6L-1oz"
    # 2 oz is what sets the limits, and upstream has it for 4 layers only.
    assert fab_rules.variant(2, 2) == "4L-2oz" and fab_rules.variant(6, 2) == "4L-2oz"


@pytest.mark.parametrize("fab", sorted(fab_rules.FABS))
@pytest.mark.parametrize("which", ["2L-1oz", "4L-1oz", "4L-2oz", "6L-1oz"])
def test_every_file_reads_and_writes_back_balanced(fab, which):
    rules = fab_rules.parse(fab_rules.source_text(fab, which))
    assert len(rules) > 20 and all(name and cons for name, _l, _c, cons in rules)
    lines = fab_rules.text(rules)
    text = "\n".join(lines)
    assert text.count("(rule ") == len(rules) and text.count("(") == text.count(")")
    assert text.count('"') % 2 == 0


def test_a_rule_is_read_with_its_layer_condition_and_sizes():
    rules = _by_name(fab_rules.parse(fab_rules.source_text("jlcpcb", "4L-1oz")))
    assert rules["JLCPCB: Drill Hole Size"] == (None, None, {"hole_size": {"min": 0.15, "max": 6.3}})
    layer, cond, cons = rules["JLCPCB: PTH to Trace (inner layer)"]
    assert layer == "inner" and "A.isPlated()" in cond and cons == {"hole_clearance": {"min": 0.3}}
    assert rules["JLCPCB: Minimum Text Height"][0] == ('"', "?.SilkS")
    assert rules["JLCPCB: 50R Single-Ended"][2] == {"track_width": {"opt": 0.2}}
    assert "isBlindBuriedVia" in rules["JLCPCB: Only Throughhole VIAs are supported"][2]["assertion"]["assert"]


def test_a_fabs_rule_is_kept_only_where_it_asks_for_more_than_the_board():
    asked = fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=1, classes=CLASSES, board_rules=BOARD)
    assert asked["variant"] == "4L-1oz"
    rules = _by_name(asked["rules"])
    # 0.09 between tracks and 0.127 between pads: under every class. Gone,
    # or KiCad would check the RF class's 0.25 at 0.09.
    assert "JLCPCB: Trace Spacing" not in rules and "JLCPCB: Via/Pad to Via/Pad Clearance (Different Nets)" not in rules
    assert "JLCPCB: Trace Width" not in rules       # 0.09 is under the board's own 0.1
    # 0.2 from a through-hole pad: more than Default's 0.15, less than RF's
    # 0.25, so for every pair with no RF net in it.
    _layer, cond, cons = rules["JLCPCB: Pad to Trace"]
    assert cons == {"clearance": {"min": 0.2}}
    assert cond.endswith("&& A.NetClass != 'RF' && B.NetClass != 'RF'") and "Default" not in cond
    # A hole clearance under the board's 0.25 goes; one over it stays.
    assert "JLCPCB: Via to Trace" not in rules
    assert rules["JLCPCB: PTH to Trace"][2] == {"hole_clearance": {"min": 0.28}}
    # Silk the fab clips itself, and that KiCad's own 0402 fails by 0.01 mm.
    assert "JLCPCB: Pad to Silkscreen" not in rules and "JLCPCB: Minimum Text Height" in rules
    # A preferred value is not a limit.
    assert not any("Single-Ended" in n or "Differential" in n for n in rules)
    # The upper end of a range stays when the lower end goes.
    kept = _by_name(fab_rules.floors(fab_rules.parse(fab_rules.source_text("jlcpcb", "4L-1oz")), CLASSES,
                                     {**BOARD, "min_through_hole_diameter": 0.3}))
    assert kept["JLCPCB: Drill Hole Size"][2] == {"hole_size": {"max": 6.3}}
    assert fab_rules.limit(asked["rules"], "Pad to Trace", "clearance") == 0.2
    text = "\n".join(asked["lines"])
    assert text.count("(") == text.count(")") and "(opt " not in text


def test_a_class_a_condition_cannot_name_takes_the_rule_out_and_is_said():
    """A class with more clearance than the fab asks is stepped round by
    name. One with a quote in its name cannot be named without ending the
    string, and the rule without the exception would lower its clearance:
    so the rule goes, and the report says which."""
    classes = {"Default": {"clearance": 0.15}, 'RF "feed"': {"clearance": 0.25}, "it's": {"clearance": 0.3}}
    asked = fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=1, classes=classes, board_rules=BOARD)
    assert "JLCPCB: Pad to Trace" not in _by_name(asked["rules"])
    assert asked["left_out"] == [{"rule": "JLCPCB: Pad to Trace", "classes": ['RF "feed"', "it's"]}]
    # Such a class with less than the fab asks is not named at all.
    low = fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=1, board_rules=BOARD,
                              classes={"Default": {"clearance": 0.15}, 'odd "one"': {"clearance": 0.1}})
    assert "JLCPCB: Pad to Trace" in _by_name(low["rules"]) and low["left_out"] == []
    assert not any('odd' in line for line in low["lines"])


def test_a_rule_file_with_an_escaped_quote_in_a_string_is_read_whole():
    rules = fab_rules.parse('(version 1)\n# a comment (with a paren\n'
                            '(rule "say \\"hi\\""\n  # another\n'
                            '  (condition "A.Name == \\"x\\" && A.Type == \'Pad\'")\n'
                            '  (constraint clearance (min 0.2mm)))\n')
    assert rules == [('say "hi"', None, 'A.Name == "x" && A.Type == \'Pad\'', [("clearance", {"min": 0.2})])]
    # And written back, it reads the same.
    assert fab_rules.parse("\n".join(fab_rules.text(rules))) == rules


def test_strings_are_written_by_the_s_expression_writer():
    from blpl.emitter import sexpr

    lines = fab_rules.text([('a "quoted" rule', ('"', "?.SilkS"), 'A.Type == \'Pad\' && A.Name == "x"',
                             [("assertion", {"assert": 'A.Layer == "F.Cu"'}), ("clearance", {"min": 0.2})])])
    parsed = sexpr.parse("\n".join(lines))
    assert parsed[1] == sexpr.quote('a "quoted" rule') or sexpr.unquote(parsed[1]) == 'a "quoted" rule'
    flat = "\n".join(lines)
    assert '(rule "a \\"quoted\\" rule"' in flat and '(layer "?.SilkS")' in flat
    assert '(condition "A.Type == \'Pad\' && A.Name == \\"x\\"")' in flat
    assert '(constraint assertion "A.Layer == \\"F.Cu\\"")' in flat and "(constraint clearance (min 0.2mm)))" in flat


def test_a_size_that_only_costs_more_is_a_warning():
    asked = fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=1, classes=CLASSES, board_rules=BOARD)
    lines = asked["lines"]
    at = lines.index('(rule "JLCPCB: Avoid 4-Wire Kelvin Test"')
    assert lines[at + 1] == "  (severity warning)"
    at = lines.index('(rule "JLCPCB: PTH Annular Ring"')
    assert "severity" not in lines[at + 1]
    # And before every limit: KiCad applies the last rule that matches, and
    # upstream's order let a 0.125 mm ring on a plated pad past the 0.15 limit.
    names = [n for n, *_ in asked["rules"]]
    costs = [i for i, n in enumerate(names) if "Avoid" in n or "extra cost" in n]
    assert costs == [0, 1] and names.index("JLCPCB: PTH Annular Ring") > 1
    upstream = [n for n, *_ in fab_rules.parse(fab_rules.source_text("jlcpcb", "4L-1oz"))]
    assert upstream.index("JLCPCB: Avoid 4-Wire Kelvin Test") > upstream.index("JLCPCB: PTH Annular Ring")


def test_jlcpcbs_own_guides_ask_more_than_its_table_in_two_places():
    """The rule files follow the capabilities table. JLCPCB's castellated-hole
    guide says 0.6 mm where the table's rule says 0.5, and its copper-weight
    guide 0.16 mm trace and space at 2 oz where the rule says 0.15. The later
    rule is the one KiCad applies."""
    names = [n for n, *_ in fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=2, classes={},
                                                board_rules={})["rules"]]
    for upstream, guide in (("JLCPCB: Castellated Hole Size", "JLCPCB: Castellated Hole Size (design guide)"),
                            ("JLCPCB: Trace Width", "JLCPCB: Trace Width (2 oz, design guide)"),
                            ("JLCPCB: Trace Spacing", "JLCPCB: Trace Spacing (2 oz, design guide)")):
        assert names.index(upstream) < names.index(guide)
    one_oz = [n for n, *_ in fab_rules.for_board("jlcpcb", layers=4, copper_outer_oz=1, classes={},
                                                 board_rules={})["rules"]]
    assert "JLCPCB: Castellated Hole Size (design guide)" in one_oz and not any("2 oz" in n for n in one_oz)
    other = [n for n, *_ in fab_rules.for_board("pcbway", layers=4, copper_outer_oz=2, classes={},
                                                board_rules={})["rules"]]
    assert not any("design guide" in n for n in other)
    with pytest.raises(ValueError, match="no rules for 'acme'"):
        fab_rules.for_board("acme", layers=2, copper_outer_oz=1, classes={}, board_rules={})


# -- beside the board ----------------------------------------------------------


def _board(tmp_path: Path, layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    rows = "".join(f'\n    ({i} "{name}" signal)' for i, name in enumerate(layers))
    pcb.write_text(f"(kicad_pcb (version 20240108)\n  (layers{rows}\n  )\n)\n", encoding="utf-8")
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {"min_clearance": 0.1, "min_track_width": 0.1}}},
        "net_settings": {"classes": [
            {"name": "Default", "clearance": 0.15, "track_width": 0.2, "via_diameter": 0.5, "via_drill": 0.3},
            {"name": "RF", "clearance": 0.25, "track_width": 0.35, "via_diameter": 0.6, "via_drill": 0.3}]},
    }), encoding="utf-8")
    return pcb


FAB = {"rules": "jlcpcb", "copper_outer_oz": 1}
FINE = {"ref": "U1", "escape": "inpad", "clearance": 0.1, "track_width": 0.1, "via_dia": 0.35, "via_drill": 0.2}


def test_the_fabs_rules_are_written_before_the_parts_own_which_kicad_then_applies(tmp_path):
    pcb = _board(tmp_path)
    assert krt_route.copper_layers(pcb) == 4
    said = krt_route.write_part_rules(pcb, [FINE], FAB)
    text = pcb.with_suffix(".kicad_dru").read_text()
    assert said["written"] and said["fab"]["fab"] == "jlcpcb" and said["fab"]["variant"] == "4L-1oz"
    assert "JLCPCB: Pad to Trace" in said["fab"]["rules"] and "JLCPCB: Trace Spacing" not in said["fab"]["rules"]
    assert text.startswith("(version 1)\n" + krt_route.RULES_MARK) and text.count("(version 1)") == 1
    assert "kicad-druid" in text
    assert 0 < text.index('(rule "JLCPCB: Pad to Trace"') < text.index('(rule "U1 pads: clearance to tracks and vias"')
    assert text.count("(") == text.count(")")
    # The board's own hole clearance, 0.25 where its project file names none.
    assert "JLCPCB: Via to Trace" not in text and "JLCPCB: PTH to Trace" in text

    # The fab alone; then neither, and the file BLPL wrote goes.
    said = krt_route.write_part_rules(pcb, None, FAB)
    text = pcb.with_suffix(".kicad_dru").read_text()
    assert said["written"] and "JLCPCB: Pad to Trace" in text and "U1 pads" not in text
    assert krt_route.write_part_rules(pcb, None, None) is None and not pcb.with_suffix(".kicad_dru").exists()


def test_a_two_layer_board_gets_the_two_layer_table(tmp_path):
    pcb = _board(tmp_path, layers=("F.Cu", "B.Cu"))
    said = krt_route.write_part_rules(pcb, None, FAB)
    assert said["fab"]["variant"] == "2L-1oz"
    assert "(constraint annular_width (min 0.18mm))" in pcb.with_suffix(".kicad_dru").read_text()


def test_rules_someone_else_wrote_are_not_replaced_by_the_fabs(tmp_path):
    pcb = _board(tmp_path)
    theirs = '(version 1)\n(rule "mine" (constraint clearance (min 0.3mm)))\n'
    pcb.with_suffix(".kicad_dru").write_text(theirs)
    said = krt_route.write_part_rules(pcb, None, FAB)
    assert said["written"] is False and "the fab's rules" in said["reason"]
    assert pcb.with_suffix(".kicad_dru").read_text() == theirs


def test_the_pads_with_holes_carry_the_fabs_clearance_while_the_board_is_routed(tmp_path, monkeypatch):
    """On before the route and off after it, whatever the route did; and a
    route that raised still has it taken off."""
    pcb = _board(tmp_path)
    calls = []
    monkeypatch.setattr(krt_route, "available", lambda: (True, ""))
    monkeypatch.setattr(autoroute, "find_pcbnew_python", lambda: sys.executable)

    def pads(python, board, mm, *, on):
        calls.append(("pads", mm, on))
        Path(board).with_suffix(".kicad_pro").write_text("{}")      # as a pcbnew save does
        return subprocess.CompletedProcess([], 0, "12\n", "")

    def routed(board, **kw):
        calls.append("route")
        return autoroute.RouteResult(True, "", pcb=str(board), extra={})

    monkeypatch.setattr(krt_route, "_holed_pad_clearance", pads)
    monkeypatch.setattr(krt_route, "_route", routed)
    before = pcb.with_suffix(".kicad_pro").read_text()
    result = krt_route.route(pcb, work_dir=tmp_path / "w", fab=FAB)
    assert result.ok and calls == [("pads", 0.2, True), "route", ("pads", 0.2, False)]
    assert pcb.with_suffix(".kicad_pro").read_text() == before
    assert result.extra["rules_file"]["fab"]["variant"] == "4L-1oz"

    # No fab: nothing touches the pads.
    calls.clear()
    krt_route.route(pcb, work_dir=tmp_path / "w")
    assert calls == ["route"]

    def died(board, **kw):
        raise RuntimeError("router fell over")

    calls.clear()
    monkeypatch.setattr(krt_route, "_route", died)
    with pytest.raises(RuntimeError):
        krt_route.route(pcb, work_dir=tmp_path / "w", fab=FAB)
    assert calls == [("pads", 0.2, True), ("pads", 0.2, False)]

    # Left on the pads, the route did not finish clean.
    def stuck(python, board, mm, *, on):
        return subprocess.CompletedProcess([], 0 if on else 1, "", "no board")

    monkeypatch.setattr(krt_route, "_holed_pad_clearance", stuck)
    monkeypatch.setattr(krt_route, "_route", routed)
    result = krt_route.route(pcb, work_dir=tmp_path / "w", fab=FAB)
    assert not result.ok and "take from the through-hole pads" in result.reason


def test_a_figure_left_on_the_pads_by_a_route_that_died_comes_off_whatever_the_project_says_now(tmp_path, monkeypatch):
    pcb = _board(tmp_path)
    pcb.with_suffix(krt_route.FAB_PADS_SUFFIX).write_text('{"clearance": 200000, "pads": ["J1|1|0|0"]}')
    calls = []
    monkeypatch.setattr(krt_route, "available", lambda: (True, ""))
    monkeypatch.setattr(autoroute, "find_pcbnew_python", lambda: sys.executable)

    def pads(python, board, mm, *, on):
        calls.append(("pads", mm, on))
        if not on:
            Path(board).with_suffix(krt_route.FAB_PADS_SUFFIX).unlink(missing_ok=True)
        return subprocess.CompletedProcess([], 0, "1\n", "")

    monkeypatch.setattr(krt_route, "_holed_pad_clearance", pads)
    monkeypatch.setattr(krt_route, "_route", lambda board, **kw: calls.append("route") or autoroute.RouteResult(
        True, "", pcb=str(board), extra={}))
    # The project names no fab any more.
    assert krt_route.route(pcb, work_dir=tmp_path / "w").ok
    assert calls == [("pads", None, False), "route"]
    # And with one: off first, then on for this run, and off after it.
    pcb.with_suffix(krt_route.FAB_PADS_SUFFIX).write_text('{"clearance": 200000, "pads": []}')
    calls.clear()
    krt_route.route(pcb, work_dir=tmp_path / "w", fab=FAB)
    assert calls == [("pads", 0.2, False), ("pads", 0.2, True), "route", ("pads", 0.2, False)]


def test_a_fab_there_are_no_rules_for_stops_the_route_before_it_starts(tmp_path, monkeypatch):
    pcb = _board(tmp_path)
    monkeypatch.setattr(krt_route, "_route", lambda *a, **k: pytest.fail("routed"))
    result = krt_route.route(pcb, work_dir=tmp_path / "w", fab={"rules": "acme"})
    assert not result.ok and "no rules for 'acme'" in result.reason


def test_a_track_is_not_widened_into_a_holed_pads_own_clearance_in_real_pcbnew(tmp_path):
    """A 0.1 mm track whose edge would be 0.17 mm from a through-hole pad at
    0.2 mm wide: inside the class's 0.15, short of the fab's 0.2. With the
    fab's figure on the pad it stays narrow there, and the figure comes off
    again, from that pad alone."""
    pcbnew = pytest.importorskip("pcbnew")
    mm = pcbnew.FromMM
    board = pcbnew.BOARD()
    nets = {}
    for i, name in enumerate(("A", "P"), 1):
        nets[name] = pcbnew.NETINFO_ITEM(board, name, i)
        board.Add(nets[name])
    t = pcbnew.PCB_TRACK(board)
    board.Add(t)
    t.SetStart(pcbnew.VECTOR2I(mm(0), mm(25)))
    t.SetEnd(pcbnew.VECTOR2I(mm(10), mm(25)))
    t.SetWidth(mm(0.1))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(nets["A"])
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference("J1")
    board.Add(fp)

    def pad(number, attrib, x, y, own=None):
        p = pcbnew.PAD(fp)
        p.SetNumber(number)
        p.SetAttribute(attrib)
        p.SetShape(pcbnew.F_Cu, pcbnew.PAD_SHAPE_CIRCLE)
        p.SetSize(pcbnew.F_Cu, pcbnew.VECTOR2I(mm(1.0), mm(1.0)))
        if attrib == pcbnew.PAD_ATTRIB_PTH:
            p.SetLayerSet(p.PTHMask())
            p.SetDrillSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
        else:
            p.SetLayerSet(p.SMDMask())
        p.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        p.SetNet(nets["P"])
        if own is not None:
            p.SetLocalClearance(mm(own))
        fp.Add(p)

    pad("1", pcbnew.PAD_ATTRIB_PTH, 5, 25.77)          # its edge at 25.27
    # A pour on another net that asks 0.3 mm of everything.
    gnd = pcbnew.NETINFO_ITEM(board, "GND", 3)
    board.Add(gnd)
    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.B_Cu)
    zone.SetNet(gnd)
    zone.SetLocalClearance(mm(0.3))
    for x, y in ((-5, 15), (15, 15), (15, 35), (-5, 35)):
        zone.AppendCorner(pcbnew.VECTOR2I(mm(x), mm(y)), -1)
    board.Add(zone)
    pad("2", pcbnew.PAD_ATTRIB_SMD, 30, 40)
    pad("3", pcbnew.PAD_ATTRIB_PTH, 30, 50, own=0.3)   # the library's own figure
    pad("4", pcbnew.PAD_ATTRIB_PTH, 30, 60, own=0.2)   # the library's own, and the fab's figure exactly
    pcb = tmp_path / "b.kicad_pcb"
    pcbnew.SaveBoard(str(pcb), board)

    def own():
        loaded = pcbnew.LoadBoard(str(pcb))
        return {p.GetNumber(): (None if p.GetLocalClearance() is None else pcbnew.ToMM(p.GetLocalClearance()))
                for p in loaded.GetFootprints()[0].Pads()}, loaded

    on = krt_route._holed_pad_clearance(sys.executable, pcb, 0.2, on=True)
    assert on.returncode == 0, on.stderr
    assert own()[0] == {"1": 0.2, "2": None, "3": 0.3, "4": 0.2} and on.stdout.strip() == "1"
    # Which pads were given it is kept beside the board until it comes off.
    assert json.loads(pcb.with_suffix(krt_route.FAB_PADS_SUFFIX).read_text()) == {
        "clearance": 200000, "pads": ["J1|1|5000000|25770000"]}

    proc = krt_route._widen(sys.executable, pcb, ["A"], width_mm=0.2, clearances={},
                            clearance_mm=0.15, hole_mm=0.25, edge_mm=0.5)
    assert proc.returncode == 0, proc.stderr
    _own, after = own()
    segs = sorted((pcbnew.ToMM(s.GetStart().x), pcbnew.ToMM(s.GetEnd().x), pcbnew.ToMM(s.GetWidth()))
                  for s in after.GetTracks())
    beside = [s for s in segs if s[0] <= 5 <= s[1]]
    assert beside and all(s[2] == 0.1 for s in beside) and any(s[2] == 0.2 for s in segs)

    def pour_gap():
        """How far the filled pour on B.Cu stays from pad 1's copper."""
        loaded = pcbnew.LoadBoard(str(pcb))
        fill = loaded.Zones()[0].GetFilledPolysList(pcbnew.B_Cu)
        p1 = next(p for p in loaded.GetFootprints()[0].Pads() if p.GetNumber() == "1")
        probe = pcbnew.SHAPE_CIRCLE(p1.GetPosition(), mm(0.5))
        return next(g for g in (0.35, 0.3, 0.25, 0.2, 0.15) if not fill.Collide(probe, mm(g) - 2000))

    # Filled while the figure is on the pad, as the route fills it: KiCad
    # takes the pad's 0.2 in place of the zone's 0.3.
    assert krt_route._fill(sys.executable, pcb).returncode == 0
    assert pour_gap() == 0.2

    # Off by the figure the file kept, not the one asked for now.
    off = krt_route._holed_pad_clearance(sys.executable, pcb, None, on=False)
    assert off.returncode == 0, off.stderr
    # Off pad 1 alone: pad 4 had 0.2 before the route and still has.
    assert own()[0] == {"1": None, "2": None, "3": 0.3, "4": 0.2} and off.stdout.strip() == "1"
    assert not pcb.with_suffix(krt_route.FAB_PADS_SUFFIX).exists()
    # And the pour is filled again to what the zone asks.
    assert pour_gap() == 0.3
