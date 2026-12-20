"""A fab's published limits, as KiCad custom rules that can only ask for more.

The rule files are kicad-druid's (github.com/Cimos/kicad-druid, MIT; see
fab_rules_data/kicad-druid), one per fab, layer count and copper weight,
each generated from the fab's capabilities page and checked against a test
board there. They are not written beside a board as they are. A KiCad custom
rule replaces the net class's or the board's own figure for whatever it
matches, larger or smaller: JLCPCB's 0.09 mm between tracks, written as it
stands, stops KiCad checking the 0.25 mm an RF class asked for. So each
constraint is kept only where it asks for more than the board already does:

- a clearance, for the nets whose class has less, and not at all when every
  class has as much;
- anything the board's own rules (.kicad_pro) give a minimum for, when the
  fab's is the larger;
- everything else as it is. A preferred value ((opt ...), the impedance
  presets) is dropped: it is not a limit. So is the silk-to-pad clearance
  (LEFT_OUT).

What is left is a list of the places where the fab is stricter than the
project, which is also what a review wants to see.
"""

from __future__ import annotations

import re
from pathlib import Path

DATA = Path(__file__).parent / "fab_rules_data" / "kicad-druid"
SOURCE = "kicad-druid 8af046d (github.com/Cimos/kicad-druid, MIT)"

# project.yaml's fabrication.design_rules -> the folder and file prefix.
FABS = {"jlcpcb": "JLCPCB", "pcbway": "PCBWay", "generic": "Generic"}

# The board rule (.kicad_pro, board.design_settings.rules) each constraint
# is a custom-rule form of. A clearance is the net classes' instead.
BOARD_RULE = {
    "track_width": "min_track_width",
    "hole_clearance": "min_hole_clearance",
    "hole_to_hole": "min_hole_to_hole",
    "edge_clearance": "min_copper_edge_clearance",
    "hole_size": "min_through_hole_diameter",
    "annular_width": "min_via_annular_width",
    "via_diameter": "min_via_diameter",
    "text_height": "min_text_height",
    "text_thickness": "min_text_thickness",
    "silk_clearance": "min_silk_clearance",
}

# Where JLCPCB's own ordering and design guides ask for more than its
# capabilities table, which is all the rule files follow. Written after the
# file's rules, so these are the ones KiCad applies.
#   castellated holes: "the hole size and space need to be 0.6 mm at least"
#   2 oz copper, any layer: 0.16 mm (6.5 mil) trace and space
_JLCPCB_MORE = {
    "*": [("JLCPCB: Castellated Hole Size (design guide)", None,
           "A.Type == 'Pad' && A.Fabrication_Property == 'Castellated pad'",
           [("hole_size", {"min": 0.6})])],
    "4L-2oz": [("JLCPCB: Trace Width (2 oz, design guide)", None, "A.Type == 'Track'",
                [("track_width", {"min": 0.16})]),
               ("JLCPCB: Trace Spacing (2 oz, design guide)", None, "A.Type == 'Track' && B.Type == 'Track'",
                [("clearance", {"min": 0.16})])],
}

# Left out whatever the board asks. Silk closer to a pad's opening than the
# fab prints is not a board the fab cannot make: it clips the silk there
# itself. And KiCad's own library draws it at 0.14 mm on every 0402, where
# JLCPCB's figure is 0.15, so the rule fails a board for its stock parts
# (77 warnings on verdacor-ear-tag-arad, none of them the project's doing).
LEFT_OUT = ("silk_clearance",)

# Not limits: a size the fab makes and charges more for. A warning, so the
# board that chose it still passes and the choice is still said.
_COST = ("extra cost", "Avoid ")


def variant(layers: int, copper_outer_oz: float | None) -> str:
    """Which of the four files a board is: by copper first, since 2 oz is
    what sets the limits there and the files have it for 4 layers only."""
    if (copper_outer_oz or 1) >= 2:
        return "4L-2oz"
    if layers <= 2:
        return "2L-1oz"
    return "4L-1oz" if layers <= 4 else "6L-1oz"


def source_text(fab: str, which: str) -> str:
    """The rule file for ``fab`` (a FABS key) and ``which`` (variant)."""
    prefix = FABS[fab]
    # Upstream gives its default, 4 layers at 1 oz, the plain name.
    name = f"{prefix}.kicad_dru" if which == "4L-1oz" else f"{prefix}-{which}.kicad_dru"
    return (DATA / prefix / name).read_text(encoding="utf-8")


def _forms(text: str) -> list[list]:
    """The top-level forms of a .kicad_dru as nested lists of strings; a
    quoted string keeps its quotes off and a marker on, as ('"', value)."""
    out: list[list] = []
    stack: list[list] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "#":
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif c == "(":
            stack.append([])
            i += 1
        elif c == ")":
            done = stack.pop()
            (stack[-1] if stack else out).append(done)
            i += 1
        elif c == '"':
            j = text.index('"', i + 1)
            stack[-1].append(('"', text[i + 1:j]))
            i = j + 1
        elif c.isspace():
            i += 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "()":
                j += 1
            if stack:
                stack[-1].append(text[i:j])
            i = j
    return out


def _mm(token) -> float | None:
    """'0.15mm' or '5mil' as mm."""
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)(mm|mil|in)?", token if isinstance(token, str) else "")
    if not m:
        return None
    return round(float(m.group(1)) * {"mm": 1.0, None: 1.0, "mil": 0.0254, "in": 25.4}[m.group(2)], 6)


def parse(text: str) -> list[tuple]:
    """A rule file as [(name, layer, condition, [(constraint, values)])].

    ``values`` is {'min': mm, 'max': mm, 'opt': mm} for a sized constraint
    and {'assert': expression} for an assertion.
    """
    rules = []
    for form in _forms(text):
        if not form or form[0] != "rule":
            continue
        name = form[1][1] if isinstance(form[1], tuple) else str(form[1])
        layer = condition = None
        constraints = []
        for part in form[2:]:
            if not isinstance(part, list) or not part:
                continue
            if part[0] == "layer":
                layer = part[1]
            elif part[0] == "condition":
                condition = part[1][1]
            elif part[0] == "constraint":
                if part[1] == "assertion":
                    constraints.append(("assertion", {"assert": part[2][1]}))
                    continue
                values = {}
                for v in part[2:]:
                    if isinstance(v, list) and len(v) == 2 and _mm(v[1]) is not None:
                        values[v[0]] = _mm(v[1])
                constraints.append((part[1], values))
        rules.append((name, layer, condition, constraints))
    return rules


def _nameable(net_class: str) -> bool:
    """Whether a rule's condition can name this class. One with a quote or
    a backslash in it would end the string it is written in (Codex, PR #160)."""
    return not any(c in net_class for c in "'\"\\")


def floors(rules: list[tuple], classes: dict[str, dict], board_rules: dict,
           left: list[dict] | None = None) -> list[tuple]:
    """``rules`` (parse) with every constraint that would lower something
    the board asks for taken out, and each clearance narrowed to the nets
    whose class has less. Same shape; a rule left with no constraint goes.

    A clearance that would have to step round a class a condition cannot
    name is left out whole, and listed in ``left`` as {rule, classes}: the
    rule written without the exception would lower that class's clearance.
    """
    gaps = {name: c.get("clearance") for name, c in classes.items()
            if isinstance(c.get("clearance"), (int, float))}
    out = []
    for name, layer, condition, constraints in rules:
        kept = []
        cond = condition
        for kind, values in constraints:
            if kind == "assertion":
                kept.append((kind, values))
                continue
            if kind in LEFT_OUT:
                continue
            values = {k: v for k, v in values.items() if k in ("min", "max")}
            low = values.get("min")
            if low is not None and kind == "clearance":
                under = [n for n, g in gaps.items() if g < low - 1e-9]
                odd = sorted(n for n in set(gaps) - set(under) if not _nameable(n))
                if gaps and not under:
                    del values["min"]
                elif odd:
                    del values["min"]
                    if left is not None:
                        left.append({"rule": name, "classes": odd})
                else:
                    # Either net in a class with as much or more: the class
                    # decides, as KiCad takes the larger of the two anyway.
                    for n in sorted(set(gaps) - set(under)):
                        cond = f"{cond} && A.NetClass != '{n}' && B.NetClass != '{n}'" if cond else \
                            f"A.NetClass != '{n}' && B.NetClass != '{n}'"
            elif low is not None:
                own = board_rules.get(BOARD_RULE.get(kind, ""))
                if isinstance(own, (int, float)) and low <= own + 1e-9:
                    del values["min"]
            if values:
                kept.append((kind, values))
        if kept:
            out.append((name, layer, cond, kept))
    return out


def text(rules: list[tuple]) -> list[str]:
    """``rules`` as .kicad_dru lines, with no version line. Every string is
    written by the s-expression writer the KiCad files are."""
    from ..emitter.sexpr import quote

    lines: list[str] = []
    for name, layer, condition, constraints in rules:
        lines += ["", f"(rule {quote(name)}"]
        if any(mark in name for mark in _COST):
            lines.append("  (severity warning)")
        if layer:
            lines.append(f"  (layer {layer if isinstance(layer, str) else quote(layer[1])})")
        if condition:
            lines.append(f"  (condition {quote(condition)})")
        for kind, values in constraints:
            if kind == "assertion":
                lines.append(f"  (constraint assertion {quote(values['assert'])})")
            else:
                lines.append(f"  (constraint {kind} "
                             + " ".join(f"({k} {values[k]:g}mm)" for k in ("min", "max") if k in values) + ")")
        lines[-1] += ")"
    return lines


def for_board(fab: str, *, layers: int, copper_outer_oz: float | None,
              classes: dict[str, dict], board_rules: dict) -> dict:
    """What ``fab`` asks of this board beyond what the board asks of itself:
    {fab, variant, rules: [...], lines: [...], left_out: [...]} (left_out as
    floors' ``left``). ValueError for a fab there are no rules for."""
    if fab not in FABS:
        raise ValueError(f"fabrication.design_rules: no rules for {fab!r}; one of {', '.join(sorted(FABS))}")
    which = variant(layers, copper_outer_oz)
    rules = parse(source_text(fab, which))
    if fab == "jlcpcb":
        rules += _JLCPCB_MORE["*"] + _JLCPCB_MORE.get(which, [])
    left: list[dict] = []
    rules = floors(rules, classes, board_rules, left)
    return {"fab": fab, "variant": which, "rules": rules, "lines": text(rules), "left_out": left}


def limit(rules: list[tuple], name_ends: str, kind: str) -> float | None:
    """The largest minimum ``kind`` among the rules whose name ends
    ``name_ends`` ('Pad to Trace'), or None."""
    found = [values["min"] for name, _l, _c, constraints in rules if name.endswith(name_ends)
             for k, values in constraints if k == kind and "min" in values]
    return max(found) if found else None
