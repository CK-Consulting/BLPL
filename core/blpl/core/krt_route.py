"""Stage 6a with KiCad Routing Tools instead of Freerouting.

KiCad Routing Tools (https://github.com/drandyhaas/KiCadRoutingTools, MIT,
drandyhaas and contributors) routes a ``.kicad_pcb`` directly: a Rust A* grid
router behind Python CLIs, with plane pours and their vias, no Specctra round
trip. On verdacor-ear-tag Freerouting stalled at 53 open connections from its
first pass, while this, given the same placement and the project's own rules,
left 3 and passed KiCad's DRC.

What BLPL has to do around it, each learned on that board:

- **Re-save the board through pcbnew first.** Its parser reads only the quoted
  s-expression spelling (``(pad "1" ...)``, ``(layers "F.Cu")``). A vendor
  footprint written in the older unquoted one — the MAX-M10M on verdacor —
  was invisible to it: its pads were never routed and a track ran across them.
  pcbnew writes every footprint in the current form.
- **Keep the project file.** pcbnew's save rewrites the ``.kicad_pro`` beside
  the board, and that rewrite dropped every net class but a 0.2 mm Default;
  the router then also writes relaxed DRC floors into it. BLPL owns that file,
  so it is restored after each step, and Stage 7 grades the board against the
  project's real rules rather than the router's.
- **Route class by class.** The router routes one track width per call and does
  not read net-class widths, so every net came out at the Default width — the
  50 ohm RF feeds and the 0.75 mm power rails at 0.2 mm. Each non-Default class
  is routed first at its own width, then everything else at Default, with the
  power classes as ``--power-nets`` at theirs. Escalation is off, so it never
  routes below the project's floors to finish.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HOME_ENV = "KRT_HOME"
DEFAULT_HOME = Path("/opt/kicad-routing-tools")

#: Classes routed as power nets in the final pass: wide, tapered into pads.
POWER_CLASS = re.compile(r"power|pwr|bulk|supply", re.I)

_NET = re.compile(r'\(net (?:\d+ )?"([^"]+)"\)')


def find_home() -> Path | None:
    declared = os.environ.get(HOME_ENV)
    for candidate in ([Path(declared)] if declared else []) + [DEFAULT_HOME]:
        if (candidate / "py_router" / "route.py").is_file():
            return candidate
    return None


def _python_ok(python: str) -> bool:
    try:
        proc = subprocess.run([python, "-c", "import numpy, scipy, shapely"],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _startup_problem(home: Path) -> str | None:
    """What KRT's own startup check says is wrong with this install, or None.

    A file named grid_router* and importable numpy said nothing about whether
    the router would start: a stale or wrong-ABI binary, or a dependency below
    KRT's floor, passed here and KRT then exited on its first call, with
    Freerouting usable and never chosen (Codex, PR #59). startup_checks.py is
    the gate every KRT script runs; run on its own it exits 1 with the reason
    (checked: a version mismatch and a missing module both do).
    """
    try:
        proc = subprocess.run([sys.executable, str(home / "py_router" / "startup_checks.py")],
                              capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    if proc.returncode == 0:
        return None
    lines = [l.strip() for l in ((proc.stdout or "") + (proc.stderr or "")).splitlines() if l.strip()]
    return lines[0] if lines else f"startup_checks.py exited {proc.returncode}"


def available() -> tuple[bool, str]:
    from . import autoroute

    home = find_home()
    missing = []
    if home is None:
        missing.append(f"KiCad Routing Tools (set {HOME_ENV})")
    elif not any((home / "rust_router").glob("grid_router*")):
        missing.append("its compiled router (rust_router/grid_router)")
    elif (problem := _startup_problem(home)) is not None:
        missing.append(f"an install that passes its own startup check ({problem})")
    if not _python_ok(sys.executable):
        missing.append("numpy, scipy and shapely")
    if autoroute.find_pcbnew_python() is None:
        missing.append("a Python that can import pcbnew")
    if missing:
        return False, "routing with KiCad Routing Tools needs " + ", ".join(missing)
    return True, ""


def _board_rules(pro: Path) -> dict:
    """The project's board-wide DRC minimums, from .kicad_pro.

    KiCad's defaults stand in for any the file leaves out, because they are
    what its DRC applies then. The router's own default for the edge is 0 mm:
    on a board whose .kicad_pro named no edge rule it routed to the edge and
    DRC failed on every track near it.
    """
    from ..emitter.pro import BOARD_RULE_DEFAULTS

    try:
        rules = ((json.loads(pro.read_text(encoding="utf-8")).get("board") or {})
                 .get("design_settings") or {}).get("rules") or {}
    except (OSError, ValueError):
        rules = {}
    return {**BOARD_RULE_DEFAULTS, **rules}


def _classes(pro: Path) -> tuple[dict[str, dict], list[tuple[str, str]]]:
    """Net classes by name, and the (pattern, class) assignments, from .kicad_pro."""
    try:
        ns = json.loads(pro.read_text(encoding="utf-8")).get("net_settings") or {}
    except (OSError, ValueError):
        return {}, []
    classes = {c.get("name"): c for c in ns.get("classes") or [] if c.get("name")}
    patterns = [(p.get("pattern", ""), p.get("netclass", "")) for p in ns.get("netclass_patterns") or []]
    patterns += [(n, c) for n, c in (ns.get("netclass_assignments") or {}).items() if isinstance(c, str)]
    return classes, patterns


def nets_by_class(pcb: Path, pro: Path) -> tuple[dict[str, list[str]], dict[str, dict]]:
    """Every net on the board, grouped by its net class (Default when unassigned)."""
    classes, patterns = _classes(pro)
    nets = sorted({n for n in _NET.findall(pcb.read_text(encoding="utf-8", errors="replace")) if n})
    out: dict[str, list[str]] = {}
    for net in nets:
        cls = next((c for p, c in patterns if p == net or fnmatch.fnmatchcase(net, p)), "Default")
        out.setdefault(cls if cls in classes else "Default", []).append(net)
    return out, classes


def board_copper(pcb: Path) -> list[str]:
    """The board's copper layers, in stack order, from its layer table."""
    text = pcb.read_text(encoding="utf-8", errors="replace")
    found = re.findall(r'\(\s*\d+\s+"((?:F|B|In\d+)\.Cu)"', text)
    order = {"F.Cu": -1, "B.Cu": 10_000}
    return sorted(dict.fromkeys(found), key=lambda l: order.get(l, int(l[2:-3]) if l.startswith("In") else 0))


def _pat(net: str) -> str:
    """``net`` as an fnmatch pattern that matches that name and no other.

    route.py and route_diff.py read every --nets value, and --power-nets, as
    an fnmatch pattern, with no exact-name fallback: a bus net DATA[0] selected
    DATA0 and not itself, and its "!" protection guarded the wrong net (Codex,
    PR #59). ``*``, ``?`` and ``[`` become one-character classes. route_planes.py
    takes literal names and is never given these. Checked against KRT's own
    expand_net_patterns: each of DATA[0], A*B, Q?, !RESET and RESET selects and
    excludes itself alone. KRT still lets an unqualified name match a sheet
    path's leaf ("GND" also takes "/Sheet/GND"), by design; BLPL's schematics
    are flat, so its boards carry no such pair.
    """
    return "".join(f"[{c}]" if c in "*?[" else c for c in net)


def _glob(net: str) -> str:
    """A --nets selector for ``net``. A leading "!" is KRT's exclusion mark
    there, so an active-low net such as !RESET takes KRT's ``\\!`` escape and is
    routed, not excluded. --power-nets has no exclusion and takes ``_pat``."""
    out = _pat(net)
    return "\\" + out if out.startswith("!") else out


def _not(net: str) -> str:
    """The --nets selector that keeps ``net`` out of a pass.

    KRT reads "!X" as including the net "!X" when the board has one, so with
    an active-low !RESET beside RESET, "!RESET" routed !RESET instead of
    protecting RESET. A bracketed first character ("![R]ESET") names no net
    and still matches only RESET.
    """
    p = _pat(net)
    if p and p[0] not in "![":
        p = f"[{p[0]}]{p[1:]}"
    return "!" + p


def impedance_layers(hdm: dict | None) -> dict[str, list[str]]:
    """Each net class's declared impedance layers, from the HDM.

    Stage 5 resolves them, tags included, onto ``net_classes.<name>.impedance``;
    the .kicad_pro the router reads has no place for them.
    """
    out: dict[str, list[str]] = {}
    for name, rules in ((hdm or {}).get("net_classes") or {}).items():
        imp = (rules or {}).get("impedance")
        layers = imp.get("layers") if isinstance(imp, dict) else None
        if layers:
            out[str(name)] = [str(l) for l in layers]
    return out


def _diff_pairs(nets: list[str]) -> list[tuple[str, str]]:
    """The class's nets as (positive, negative) pairs, when every net has its
    partner; empty when the class is not a set of differential pairs.

    Partners come from Stage 4's own table, the one that put these nets in a
    differential class: a second, shorter list here knew _DP only with _DN,
    so the USB_DP/USB_DM spelling Stage 4 pairs went to the single-ended
    router (Codex, PR #59). Each net takes its first partner present in the
    class, so a class may mix conventions: USB_DP/USB_DN beside CLK+/CLK-.
    """
    from .stage4_synthesize_nets import _diff_pair_complements

    names = set(nets)
    pairs: list[tuple[str, str]] = []
    paired: set[str] = set()
    for n in sorted(names):
        if n in paired:
            continue
        partner = next((c for c in _diff_pair_complements(n)
                        if c in names and c not in paired and c != n), None)
        if partner is None:
            continue
        # Every negative spelling ends N, M or "-"; every positive one P or "+".
        pairs.append((n, partner) if partner.upper()[-1] in "NM-" else (partner, n))
        paired |= {n, partner}
    return sorted(pairs) if pairs and paired == names else []


#: project.yaml's routing.search keys, and the flag each becomes on every
#: route.py and route_diff.py call. All of them steer the search and none
#: sets a size, a clearance or a layer, so no setting here can lay copper
#: below the project's own rules. The router's answer turns on them: on the
#: ear tag a hole added at one corner left a net open at the other, and
#: until these were settings the only lever was moving parts until it routed.
SEARCH_FLAGS = {
    "ordering": "--ordering",
    "direction": "--direction",
    "mps_reverse_rounds": "--mps-reverse-rounds",
    "max_ripup": "--max-ripup",
    "ripup_blocker_select": "--ripup-blocker-select",
    "max_iterations": "--max-iterations",
    "heuristic_weight": "--heuristic-weight",
}
_SEARCH_SCRIPTS = ("route.py", "route_diff.py")


def search_args(search: dict | None) -> list[str]:
    """The router flags for one routing.search mapping. A key the router does
    not take is an error, not a skip: a misspelt setting quietly ignored would
    route the board the default way while the project says otherwise."""
    unknown = sorted(set(search or {}) - set(SEARCH_FLAGS))
    if unknown:
        raise ValueError(f"routing.search: unknown setting(s) {', '.join(unknown)}; "
                         f"known: {', '.join(SEARCH_FLAGS)}")
    out: list[str] = []
    for key, flag in SEARCH_FLAGS.items():
        value = (search or {}).get(key)
        # A switch is its flag alone; false is the router's own default.
        if value is None or value is False:
            continue
        out += [flag] if value is True else [flag, f"{value:g}" if isinstance(value, float) else str(value)]
    return out


FANOUT = "bga_fanout.py"
#: A fan-out that is not a router call: a via in each enclosed pad, and no
#: track (``_in_pad_vias``).
IN_PAD = "@in-pad-vias"
FANOUT_ESCAPES = ("dogbone", "channel", "underpad", "auto", "inpad")
FANOUT_KEYS = ("ref", "escape", "pads", "clearance", "track_width", "via_dia", "via_drill")


def check_fanout(fanout) -> list[dict] | None:
    """routing.fanout, checked: a list of {ref, escape?, pads?, clearance?,
    track_width?, via_dia?, via_drill?} mappings, or None when the project
    does not set it.

    Stage 6a reads project.yaml without the schema, so a malformed entry
    reaches here as it was written. Refused before the board is touched, it
    is a reason in the report; found mid-route, it was a KeyError with the
    edge band still on the board and no report at all (Codex, PR #104).
    """
    if fanout is None:
        return None  # not set: the default, every U part (see _fanout_steps)
    if not isinstance(fanout, list):
        # ValueError, as every settings refusal here: route() turns those
        # into a failed result rather than a crash.
        raise ValueError("routing.fanout: a list of {ref, escape} entries")  # noqa: TRY004
    for i, entry in enumerate(fanout):
        if not isinstance(entry, dict) or not isinstance(entry.get("ref"), str) or not entry["ref"]:
            raise ValueError(f"routing.fanout[{i}]: each entry needs a ref, e.g. {{ref: U1}}")
        unknown = sorted(set(entry) - set(FANOUT_KEYS))
        if unknown:
            raise ValueError(f"routing.fanout[{i}]: unknown setting(s) {', '.join(unknown)}; "
                             f"known: {', '.join(FANOUT_KEYS)}")
        if entry.get("escape", "dogbone") not in FANOUT_ESCAPES:
            raise ValueError(f"routing.fanout[{i}]: escape {entry['escape']!r}; one of {', '.join(FANOUT_ESCAPES)}")
        if "pads" in entry:
            named = entry["pads"]
            if not isinstance(named, list) or not named or not all(isinstance(n, str) and n for n in named):
                raise ValueError(f"routing.fanout[{i}]: pads is a list of pad names, e.g. [J3, J5]")
            if entry.get("escape") != "inpad":
                # bga_fanout.py chooses its own pads; said, not dropped.
                raise ValueError(f"routing.fanout[{i}]: pads goes with escape: inpad only")
        for key in ("clearance", "track_width", "via_dia", "via_drill"):
            # bool is an int to Python, and `clearance: true` is not a size.
            if key in entry and (isinstance(entry[key], bool) or not isinstance(entry[key], (int, float))
                                 or entry[key] <= 0):
                raise ValueError(f"routing.fanout[{i}]: {key} is a size in mm, e.g. 0.1")
        if ("via_dia" in entry) != ("via_drill" in entry):
            raise ValueError(f"routing.fanout[{i}]: via_dia and via_drill go together")
        if "via_dia" in entry:
            if entry.get("escape") != "inpad":
                # Every other escape's via is the router's, at the class's size.
                raise ValueError(f"routing.fanout[{i}]: via_dia and via_drill go with escape: inpad only")
            if entry["via_drill"] >= entry["via_dia"]:
                raise ValueError(f"routing.fanout[{i}]: via_drill {entry['via_drill']:g} leaves no copper "
                                 f"round it in a {entry['via_dia']:g} mm via")
    return fanout


def fine_parts(fanout, default_class: dict | None) -> list[dict]:
    """The routing.fanout entries that let copper closer to a part than the
    Default class does, each as {ref, clearance, delta, via?, drill?, sized?}.

    ``delta`` is how much closer: the class clearance less the part's own.
    An entry whose clearance is not below the class's asks for nothing the
    class does not already give, and is not one of these. ``via`` and
    ``drill`` are the size of the vias an ``inpad`` entry puts in the part's
    pads, the entry's own (``sized``) or the class's.

    On the MN54LM-C20A (verdacor-ear-tag-arad) the pads are 0.3 mm apart, so
    a 0.1 mm track passes between two only with 0.1 mm either side. Lowering
    the class to 0.1 routed the board and put every track on it at JLCPCB's
    limit; 0.15 everywhere left 2 to 4 connections open whatever the
    placement. With 0.1 allowed against that part's own pads alone, the
    board routed at the first search order and 15 places on it, all at the
    module, were under 0.15.
    """
    out = []
    default = default_class or {}
    class_clearance = default.get("clearance")
    for entry in check_fanout(fanout) or []:
        local = entry.get("clearance")
        if local is None or not isinstance(class_clearance, (int, float)) or local >= class_clearance - 1e-9:
            continue
        part = {"ref": entry["ref"], "clearance": local, "delta": round(class_clearance - local, 6)}
        if entry.get("escape") == "inpad":
            part["via"] = entry.get("via_dia", default.get("via_diameter", 0.6))
            part["drill"] = entry.get("via_drill", default.get("via_drill", 0.3))
            if "via_dia" in entry:
                part["sized"] = True
        out.append(part)
    return out


def widened_nets(groups: dict[str, list[str]], classes: dict[str, dict],
                 class_layers: dict[str, list[str]] | None, width: float) -> list[str]:
    """The nets whose narrow track is brought back to ``width`` (the Default
    class's) after a narrow route: the Default class, and every class that is
    wider throughout, whose only narrow track is a tap necked down to the
    routing width.

    Never an impedance-controlled class, and never a class with a width of
    its own below the Default's: an RF class at 0.15 mm beside a 0.2 mm
    Default is 0.15 mm for its impedance, and widening it changes that
    (Codex, PR #158).
    """
    out: set[str] = set()
    for name, nets in groups.items():
        if name != "Default":
            if name in (class_layers or {}) or name not in classes:
                continue
            if min(_class_widths(classes[name])) < width - 1e-9:
                continue
        out.update(nets)
    return sorted(out)

_REF = re.compile(r'\(property "Reference" "([^"]+)"')


def footprint_pads(pcb_text: str) -> dict[str, list[tuple[float, float, str, float, float, bool]]]:
    """Each footprint's pads as (x, y, net, width, height, smd), in the
    footprint's own frame, so a part's grid reads the same at any rotation.
    ``smd`` is a surface pad with copper; a paste-only aperture is left out."""
    return {ref: [pad[1:] for pad in pads] for ref, pads in named_pads(pcb_text).items()}


def named_pads(pcb_text: str) -> dict[str, list[tuple[str, float, float, str, float, float, bool]]]:
    """``footprint_pads`` with each pad's name in front: (name, x, y, net,
    width, height, smd)."""
    from ..emitter import sexpr

    tree = sexpr.parse(pcb_text)
    top = tree if sexpr.head(tree) == "kicad_pcb" else tree[0]
    out: dict[str, list[tuple[str, float, float, str, float, float, bool]]] = {}
    for fp in sexpr.find_all(top, "footprint"):
        ref = next((sexpr.unquote(c[2]) for c in fp if isinstance(c, list) and sexpr.head(c) == "property"
                    and len(c) > 2 and sexpr.unquote(c[1]) == "Reference"), None)
        if ref is None:
            continue
        pads = []
        for pad in sexpr.find_all(fp, "pad"):
            at = sexpr.find(pad, "at")
            if at is None or len(at) < 3:
                continue
            layers = sexpr.find(pad, "layers")
            names = [sexpr.unquote(x) for x in (layers[1:] if layers is not None else [])]
            if names and not any(n.endswith(".Cu") for n in names):
                continue  # a paste or mask aperture, not a pad
            size = sexpr.find(pad, "size")
            w, h = (float(size[1]), float(size[2])) if size is not None and len(size) > 2 else (0.0, 0.0)
            net = sexpr.find(pad, "net")
            name = sexpr.unquote(net[-1]) if net is not None and len(net) > 1 else ""
            smd = len(pad) > 2 and pad[2] == "smd"
            pads.append((sexpr.unquote(pad[1]) if len(pad) > 1 else "",
                         float(at[1]), float(at[2]), name, w, h, smd))
        out[ref] = pads
    return out


def enclosed_pads(pads: list[tuple[str, float, float, str, float, float, bool]]) -> list[str]:
    """The names of a part's surface pads that are not on the outline of its
    pad field: every pad but the outermost row and column on each side.

    Read in the footprint's own frame, so it is the same answer for the part
    at any rotation, on either side, on any board outline. Those are the
    pads a track can only leave between two others, and on a module whose
    pads are staggered there is often no such gap: the MN54LM-C20A's inner
    0.4 mm pads sit 0.3 mm apart, and neither a track nor a fan-out stub
    left them.
    """
    smd = [p for p in pads if p[6]]
    if not smd:
        return []
    xs, ys = [p[1] for p in smd], [p[2] for p in smd]
    edge = 1e-3
    return [p[0] for p in smd
            if min(xs) + edge < p[1] < max(xs) - edge and min(ys) + edge < p[2] < max(ys) - edge]


def in_pad_vias(pads: list[tuple[str, float, float, str, float, float, bool]], names: list[str], *,
                via_mm: float, clearance_mm: float, skip_nets: set[str] | frozenset[str] = frozenset(),
                ) -> tuple[list[str], list[dict]]:
    """Which of the pads ``names`` take a via at their centre, and which do
    not, with the reason.

    A via goes in a surface pad that carries a signal. Not in one with no
    net, one whose net is in ``skip_nets`` (a plane's, which the plane step
    connects; an impedance-controlled one, which takes no via), or one where
    the via's copper would come closer than ``clearance_mm`` to another
    net's pad or to a via already chosen here: a 0.5 mm via in a 0.4 mm pad
    is wider than the pad, and what it has to clear is the neighbour. Two
    0.3 mm pads 0.6 mm apart each clear the other's copper with such a via
    and not the other's via (Codex, PR #157); the pad named first keeps its.
    """
    import math

    by_name: dict[str, list] = {}
    for p in pads:
        by_name.setdefault(p[0], []).append(p)
    place: list[str] = []
    chosen: list[tuple[str, float, float, str]] = []
    left: list[dict] = []
    for name in names:
        for p in by_name.get(name) or [None]:
            if p is None:
                left.append({"pad": name, "reason": "no pad with this name"})
                continue
            _, x, y, net, _w, _h, smd = p
            if not smd:
                left.append({"pad": name, "reason": "not a surface pad"})
            elif not net or net.startswith("unconnected-"):
                left.append({"pad": name, "reason": "not connected"})
            elif net in skip_nets:
                left.append({"pad": name, "reason": f"{net} is a plane or impedance-controlled net"})
            else:
                near = None
                for q in pads:
                    if q is p or q[3] == net:
                        continue
                    gap = math.hypot(max(abs(q[1] - x) - q[4] / 2, 0), max(abs(q[2] - y) - q[5] / 2, 0)) - via_mm / 2
                    if gap < clearance_mm - 1e-6 and (near is None or gap < near[1]):
                        near = (q[0], gap)
                for other, ox, oy, onet in chosen:
                    gap = math.hypot(ox - x, oy - y) - via_mm
                    if onet != net and gap < clearance_mm - 1e-6 and (near is None or gap < near[1]):
                        near = (f"{other}'s via", gap)
                if near:
                    what = near[0] if near[0].endswith("via") else f"pad {near[0]}"
                    left.append({"pad": name, "reason": f"a {via_mm:g} mm via would be {max(near[1], 0):.3f} mm "
                                                        f"from {what}; the clearance is {clearance_mm:g}"})
                else:
                    chosen.append((name, x, y, net))
                    if name not in place:
                        place.append(name)
    return place, left


def is_grid(pads: list[tuple[float, float, str, float, float, bool]]) -> bool:
    """Whether a part's pads fill a grid: some pad is surrounded by others.

    A BGA or an LGA module has pads with neighbours on every side, which is
    what the router cannot leave. A part whose pads all sit on its outline (a
    SOIC, a module's castellations, a 2 x 3 WCSP) is reached from outside
    already, and fanning it out only spends a via on every pin: on
    verdacor-ear-tag-bm20, fanning out every U part took the board from 6
    open connections to 15, with a short.

    So a pad counts as inside only with a pad on each of its four sides at
    about the part's own pitch, the way a ball in a BGA has. A QFN's exposed
    pad, its thermal vias and any paste split of it lie inside the ring too,
    but the ring is far from them, not a pitch away (Codex, PR #106; checked
    against KiCad's Package_DFN_QFN and Package_BGA libraries).
    """
    smd = [p for p in pads if p[5]]
    if len(smd) < 9:
        return False
    import math

    def dist(a, b) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    nearest = sorted(min(dist(p, q) for q in smd if q is not p) for p in smd)
    pitch = nearest[len(nearest) // 2]
    if pitch <= 0:
        return False
    reach = 1.5 * pitch
    sizes = sorted(max(p[3], p[4]) for p in smd)
    typical = sizes[len(sizes) // 2]

    def under_bigger(p) -> bool:
        return any(q is not p and max(q[3], q[4]) > max(p[3], p[4])
                   and abs(q[0] - p[0]) < q[3] / 2 and abs(q[1] - p[1]) < q[4] / 2 for q in pads)

    def surrounded(p) -> bool:
        if max(p[3], p[4]) > 1.5 * typical or under_bigger(p):
            return False  # an exposed pad, or a piece of one, not a ball
        sides = set()
        for q in smd:
            if q is p:
                continue
            dx, dy = q[0] - p[0], q[1] - p[1]
            if abs(dx) <= reach and abs(dy) <= 0.5 * pitch and abs(dx) > 0.5 * pitch:
                sides.add("+x" if dx > 0 else "-x")
            if abs(dy) <= reach and abs(dx) <= 0.5 * pitch and abs(dy) > 0.5 * pitch:
                sides.add("+y" if dy > 0 else "-y")
        return len(sides) == 4

    return any(surrounded(p) for p in smd)


def plan(pcb: Path, pro: Path, planes: dict[str, list[str]],
         copper_layers: list[str] | None = None, refused: list[dict] | None = None,
         band: bool | None = None, class_layers: dict[str, list[str]] | None = None,
         search: dict | None = None, fanout: list[dict] | None = None) -> list[dict]:
    """The calls, in order: fan-outs, planes, each special class, then the rest.

    Pure, so the order and the rules each call carries can be tested without a
    router. Each step is {"script", "args"}; paths are filled in by ``route``.
    ``search`` (routing.search) goes on every track-laying call; the plane
    calls only stitch and pour, and take none of it. ``fanout``
    (routing.fanout) comes first: the router reads the escapes as copper
    already laid and routes on from their vias.
    """
    extra = search_args(search)
    steps = _fanout_steps(pcb, pro, planes, copper_layers, refused, fanout, class_layers)
    steps += _plan(pcb, pro, planes, copper_layers, refused, band, class_layers, fanout)
    for step in steps:
        if step["script"] in _SEARCH_SCRIPTS:
            step["args"] = [*step["args"], *extra]
    return steps


def _fanout_steps(pcb: Path, pro: Path, planes: dict[str, list[str]],
                  copper_layers: list[str] | None, refused: list[dict] | None,
                  fanout: list[dict] | None,
                  class_layers: dict[str, list[str]] | None = None) -> list[dict]:
    """One fan-out step per routing.fanout entry, at the Default class: a
    bga_fanout.py call, or for ``escape: inpad`` a via in each enclosed pad.

    The router alone could not leave a dense grid of pads. On the BM20BC's
    0.9 mm LGA (verdacor-ear-tag-bm20) it left 18 of the module's
    connections open; fanned out first, between the pads, the whole board
    went to 10. Default's sizes because an escape is a short stub between
    pads whatever the net: a power class's width is what does not fit there.
    The escapes stay off the plane layers, as every signal does.

    ``inpad`` is for the part bga_fanout.py does not take: a module whose
    pads are staggered is not a grid to it, and it escaped nothing from the
    MN54LM-C20A while exiting 0. Presented with the module's inner block
    alone it did draw escapes, and the board routed no better (7 to 10 open
    against 8): a stub fixes the way out before the router has seen the
    board. A bare via in the pad leaves that choice to the router, and with
    0.1 mm rules the same board routed with nothing open.
    """
    fanout = check_fanout(fanout)
    text = Path(pcb).read_text(encoding="utf-8")
    on_board = set(_REF.findall(text))
    named = named_pads(text)
    pads = {ref: [p[1:] for p in ps] for ref, ps in named.items()}
    if fanout is None:
        # Not set: every IC (U1, U2, U_MCU) whose pads fill a grid, the part
        # the router cannot leave and nobody thought to name. Parts with
        # their pads on the outline are left alone (is_grid). An empty list
        # turns it off. Each part is optional here: one the fan-out cannot
        # handle is reported, and the route goes on.
        fanout = [{"ref": r, "optional": True} for r in sorted(on_board)
                  if r.startswith("U") and is_grid(pads.get(r, []))]
    if not fanout:
        return []
    groups, classes = nets_by_class(pcb, pro)
    default = classes.get("Default", {})
    # Never an escape on an impedance-controlled net: a stub and a via on a
    # 50 ohm feed is the discontinuity the class exists to avoid, and on
    # verdacor-ear-tag-bm20 both of U2's RF feeds were left open by it.
    controlled = {n for name in (class_layers or {}) for n in groups.get(name, [])}
    plane_layers = {l for ls in planes.values() for l in ls}
    signal_layers = [l for l in (copper_layers or board_copper(pcb)) if l not in plane_layers]
    steps = []
    for entry in fanout:
        ref = entry["ref"]
        if ref not in on_board:
            # A misspelt or removed part: said, and the rest still routes.
            if refused is not None:
                refused.append({"fanout": ref, "reason": "no footprint with this reference on the board"})
            continue
        if entry.get("escape") == "inpad":
            names = entry.get("pads") or enclosed_pads(named.get(ref, []))
            # The entry's own via when it names one: the class's is the
            # size for the whole board, and a via in a pad should not be
            # wider than the pad. The part's own clearance when it is the
            # closer one: these are the part's own pads and the vias under
            # it, which is what that clearance is for, and choosing by the
            # class's left out vias the part's rules allow (Codex, PR #158).
            via_mm = entry.get("via_dia", default.get("via_diameter", 0.6))
            place, left = in_pad_vias(
                named.get(ref, []), names, via_mm=via_mm,
                clearance_mm=min(default.get("clearance", 0.2), entry.get("clearance", float("inf"))),
                skip_nets=controlled | set(planes))
            if not entry.get("pads"):
                # Chosen by position, so a pad with no net or on a plane is
                # simply not one of them: only "no room" is worth saying.
                left = [l for l in left if "mm via would be" in l["reason"]]
            # A step even with nothing to place: the report then says this
            # part got no via, where no step would say nothing at all.
            steps.append({"script": IN_PAD, "args": [ref, *place], "left": left,
                          "via_mm": via_mm,
                          "drill_mm": entry.get("via_drill", default.get("via_drill", 0.3))})
            continue
        nets = sorted({p[2] for p in pads.get(ref, []) if p[2]})
        only: list[str] = []
        if controlled & set(nets):
            keep = [n for n in nets if n not in controlled]
            if not keep:
                continue
            only = ["--nets", *map(_glob, keep)]
        steps.append({"script": FANOUT, "optional": bool(entry.get("optional")), "args": [
            "--component", ref,
            "--escape-method", entry.get("escape", "dogbone"),
            "--track-width", f"{default.get('track_width', 0.2):g}",
            "--clearance", f"{default.get('clearance', 0.2):g}",
            "--via-size", f"{default.get('via_diameter', 0.6):g}",
            "--via-drill", f"{default.get('via_drill', 0.3):g}",
            "--layers", *signal_layers, *only,
            # As every other call: the project's rules, never relaxed.
            "--escalation", "off", "--no-fix-drc-settings"]})
    return steps


def _plan(pcb: Path, pro: Path, planes: dict[str, list[str]],
          copper_layers: list[str] | None, refused: list[dict] | None,
          band: bool | None, class_layers: dict[str, list[str]] | None,
          fanout: list[dict] | None = None) -> list[dict]:
    groups, classes = nets_by_class(pcb, pro)
    default = classes.get("Default", {})
    # A part reached only by narrower tracks than the class's: the class is
    # laid at that width, and widened again after (narrow_width, _widen).
    narrow = narrow_width(fanout, default.get("track_width"))
    if narrow is not None:
        default = {**default, "track_width": narrow}
        classes = {**classes, "Default": default}
    copper_layers = copper_layers or board_copper(pcb)

    def rules(c: dict) -> list[str]:
        return ["--clearance", f"{c.get('clearance', default.get('clearance', 0.2)):g}",
                "--via-size", f"{c.get('via_diameter', default.get('via_diameter', 0.6)):g}",
                "--via-drill", f"{c.get('via_drill', default.get('via_drill', 0.3)):g}"]

    steps: list[dict] = []
    held = ["--escalation", "off", "--no-fix-drc-settings"]
    pad_gap = default.get("clearance", 0.2)
    # The board's own edge and hole rules, which the router otherwise takes
    # from its defaults: on verdacor it ran VDD_LR2021 0.2 mm from the edge of
    # a board that asks for 0.5, and DRC failed 40 times on it.
    board = _board_rules(pro)
    for key, flag in (("min_copper_edge_clearance", "--board-edge-clearance"),
                      ("min_hole_to_hole", "--hole-to-hole-clearance")):
        if isinstance(board.get(key), (int, float)) and board[key] > 0:
            held += [flag, f"{board[key]:g}"]
    # The edge band as a keepout only when it was drawn: KRT blocks every
    # closed shape on the keepout layer, so with no band the flag turned
    # whatever else was drawn there into a wall (Codex, PR #59). ``route``
    # says whether it drew one; planned alone, the edge rule decides.
    if band is None:
        edge = board.get("min_copper_edge_clearance")
        band = isinstance(edge, (int, float)) and edge > 0
    if band:
        held += ["--keepout", "--keepout-layer", BAND_LAYER]
    if planes:
        def class_of(net: str) -> tuple[str, dict]:
            name = next((c for c, ns in groups.items() if net in ns), "Default")
            return name, classes.get(name, default)

        # One (net, layer) pair per plane, positionally: a net may be a plane
        # on more than one layer (GND on In1.Cu and In2.Cu), and taking each
        # net's first layer poured the second plane nowhere. One call per net
        # class, so each plane's vias and clearance are its own class's, not
        # whichever class came first (Codex, PR #59).
        by_class: dict[str, list[tuple[str, str]]] = {}
        for net, ls in sorted(planes.items()):
            by_class.setdefault(class_of(net)[0], []).extend((net, l) for l in ls)
        gaps = []
        for name, pairs in sorted(by_class.items()):
            cls = classes.get(name, default)
            # Plane vias kept off their own pads. Left to it, the router
            # dropped a via into every plane pad it could: 46 untented vias in
            # pads on verdacor, which wick solder away in reflow unless the fab
            # fills and caps them.
            gap = cls.get("clearance", default.get("clearance", 0.2))
            gaps.append(gap)
            steps.append({"script": "route_planes.py", "args": [
                "--nets", *[n for n, _ in pairs], "--plane-layers", *[l for _, l in pairs],
                *rules(cls), "--same-net-pad-clearance", f"{gap:g}",
                # Stage 6 has already poured each plane, to the outline or to
                # the polygon boundaries.copper_zones gives. Without this the
                # router replaces that zone with its own pour, which can put a
                # plane where the project restricted it (Codex, PR #59); with
                # it the zone stays and only the stitching vias are added.
                "--skip-existing-zones"]})
        pad_gap = max(gaps)
    # Signals stay off the plane layers. Routed on them, the planes were cut
    # into islands (38 for GND on verdacor) and every signal over a cut lost
    # its reference: Stage 8's reference-plane and split findings. With no
    # planes every copper layer is named all the same: left out, route_diff.py
    # falls back to F.Cu and B.Cu and a 4-layer board's inner layers go
    # unused (Codex, PR #59).
    plane_layers = {l for ls in planes.values() for l in ls}
    signal_layers = [l for l in copper_layers if l not in plane_layers]
    # Vias off same-net pads on every board, planes or none: the default
    # lets a via into a pad, which wicks solder in reflow (Codex, PR #59).
    held = [*held, "--same-net-pad-clearance", f"{pad_gap:g}"]
    if not signal_layers and planes:
        # Every copper layer is a plane. Without --layers the router falls
        # back to all of them, routes signals through every pour and splits
        # it (Codex, PR #59): the signals are left open, with the reason. The
        # plane nets still get the route step that welds their pads into the
        # pour, each on its own plane layers only, so no net cuts another's.
        for net, ls in sorted(planes.items()):
            _, cls = class_of(net)
            steps.append({"script": "route.py", "args": [
                "--nets", _glob(net), "--track-width",
                f"{cls.get('track_width', default.get('track_width', 0.2)):g}",
                *rules(cls), *held, "--layers", *ls]})
        if refused is not None:
            rest = sorted({n for ns in groups.values() for n in ns} - set(planes))
            if rest:
                refused.append({"class": "*", "nets": rest, "reason": (
                    f"every copper layer ({', '.join(copper_layers)}) carries a plane, so signals "
                    "have no layer to route on that would not cut one")})
        return steps
    layer_args = ["--layers", *signal_layers]

    def layers_for(name: str) -> list[str] | None:
        """--layers for one class: its declared impedance layers when it has
        them, which the .kicad_pro does not carry. A width calculated for F.Cu
        is another impedance on an inner layer, so routing the class on every
        signal layer could lay it at the wrong one (Codex, PR #59). None when
        none of its layers is free to route on."""
        declared = (class_layers or {}).get(name)
        if not declared:
            return layer_args
        usable = [l for l in declared if l in signal_layers]
        if not usable:
            if refused is not None:
                refused.append({"class": name, "nets": sorted(groups[name]), "reason": (
                    f"its impedance is for {', '.join(declared)}, and none of those is a signal "
                    f"layer on this board ({', '.join(signal_layers)})")})
            return None
        return ["--layers", *usable]
    power: list[tuple[str, str, float]] = []
    # Nets an earlier pass routed, excluded from every later one: KRT rips up
    # and rebuilds a blocking net it was not asked to route, at the current
    # pass's width, so a 0.35 mm RF trace could come back at 0.2 mm (Codex,
    # PR #59). "!NET" protects it.
    done: list[str] = []
    controlled_last = None
    # The impedance-controlled classes first: once they are down, the via
    # bands beside them (VIA_BANDS) keep every later pass's vias out of the
    # plane they are measured against.
    for name in sorted(groups, key=lambda n: (n not in (class_layers or {}), n)):
        if name == "Default":
            continue
        c = classes.get(name, {})
        # A power class by name, unless it is a set of pairs or carries its
        # own impedance layers: "LowPower_USB_90R" is a USB pair, and the
        # name alone sent it single-ended as power nets, without its pair
        # width and gap (Codex, PR #59).
        if (POWER_CLASS.search(name) and not _diff_pairs(groups[name])
                and not (class_layers or {}).get(name)):
            power += [(name, n, c.get("track_width", default.get("track_width", 0.2))) for n in groups[name]]
            continue
        protect = [_not(n) for n in done]
        on = layers_for(name)
        if on is None:
            continue
        if _diff_pairs(groups[name]):
            # A differential class goes to the differential router, with the
            # pair's own leg width and gap: route.py routes each half alone.
            gap = c.get("diff_pair_gap", c.get("clearance", 0.2))
            clear = c.get("clearance", default.get("clearance", 0.2))
            if gap < clear - 1e-9:
                # route_diff.py widens a gap below the clearance to the
                # clearance, so the pair would be laid at a different
                # impedance than its gap was calculated for, under a step that
                # still claimed the gap (Codex, PR #59). Left unrouted with
                # the reason, as Stage 8's ZC-012 reports it.
                if refused is not None:
                    refused.append({"class": name, "nets": sorted(groups[name]), "reason": (
                        f"diff_pair_gap {gap:g} mm is below the class clearance {clear:g} mm; "
                        "the router would widen it to the clearance and change the pair's impedance")})
                continue
            steps.append({"script": "route_diff.py", "args": [
                "--nets", *map(_glob, groups[name]), *protect,
                "--track-width", f"{c.get('diff_pair_width', c.get('track_width', 0.2)):g}",
                "--diff-pair-gap", f"{gap:g}",
                *rules(c), *held, *on]})
        else:
            steps.append({"script": "route.py", "args": [
                "--nets", *map(_glob, groups[name]), *protect, "--track-width", f"{c.get('track_width', 0.2):g}",
                *rules(c), *held, *on]})
        done += groups[name]
        if name in (class_layers or {}):
            controlled_last = len(steps)
    if controlled_last is not None:
        steps.insert(controlled_last, {"script": VIA_BANDS, "args": sorted(
            n for name in (class_layers or {}) for n in groups.get(name, []))})
    def power_args(nets: list[tuple[str, str, float]]) -> list[str]:
        return ["--power-nets", *[_pat(n) for _, n, _ in nets], "--power-nets-widths", *[f"{w:g}" for _, _, w in nets]]

    # A power class whose vias differ from Default's gets a pass of its own.
    # Explicit --via-size/--via-drill apply to every selected net, so routed
    # with the Default nets a Power_Bulk VBAT asking for a 0.9/0.5 via got
    # Default's 0.6/0.3 (Codex, PR #59). Still routed as power nets, so the
    # neck-down into small pads is the same as in the shared pass.
    def via_of(c: dict) -> tuple:
        return (c.get("via_diameter", default.get("via_diameter", 0.6)),
                c.get("via_drill", default.get("via_drill", 0.3)))

    shared = [p for p in power if via_of(classes.get(p[0], {})) == via_of(default)]
    for name in sorted({p[0] for p in power} - {p[0] for p in shared}):
        own = [p for p in power if p[0] == name]
        steps.append({"script": "route.py", "args": [
            "--nets", *[_glob(n) for _, n, _ in own], *map(_not, done),
            "--track-width", f"{default.get('track_width', 0.2):g}",
            *rules(classes.get(name, {})), *held, *layer_args, *power_args(own)]})
        done += [n for _, n, _ in own]
    # The last pass names its nets: Default and the power classes, never a
    # special class. Given "*" it re-selected an RF net its own pass had not
    # finished and routed it at the Default width, which an explicit
    # --track-width applies to every selected net (Codex, PR #59).
    rest = sorted(set(groups.get("Default", [])) | {n for _, n, _ in shared})
    if rest:
        final = ["--nets", *map(_glob, rest), *map(_not, done), "--track-width", f"{default.get('track_width', 0.2):g}",
                 *rules(default), *held, *layer_args]
        if shared:
            final += power_args(shared)
        steps.append({"script": "route.py", "args": final})
    return steps


#: How many routing attempts run at once. Unset, as many as the process has
#: CPUs and memory for (``_jobs``); 1 routes them one after another, as before.
JOBS_ENV = "BLPL_ROUTE_JOBS"

#: Set on an attempt's thread while attempts run side by side: the event that
#: says an earlier attempt already won, so this one's router can stop.
_ATTEMPT = threading.local()
CANCELLED = "cancelled: an earlier attempt already routed the board clean"


#: Where the kernel says what a container may use: cgroup v2, then v1.
_CGROUP = Path("/sys/fs/cgroup")

#: Memory one attempt is allowed for when counting how many fit. pet-collar's
#: eight peaked at 5.3 GB together, 0.66 GB each; a larger board takes more.
ATTEMPT_BYTES = 1024**3


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return ""


def _cpu_quota() -> float | None:
    """CPUs' worth of time the container's quota gives, or None with no quota.

    ``os.process_cpu_count()`` is affinity: Docker's ``--cpus`` (NanoCpus) is
    a CFS quota and leaves every core visible. The app's workspace gets two
    CPUs that way, and on a sixteen-core host all eight attempts would have
    started on them (Codex, PR #114).
    """
    fields = _read(_CGROUP / "cpu.max").split()  # v2: "<quota|max> <period>"
    if len(fields) != 2:
        fields = [_read(_CGROUP / "cpu" / "cpu.cfs_quota_us"), _read(_CGROUP / "cpu" / "cpu.cfs_period_us")]
    try:
        quota, period = int(fields[0]), int(fields[1])
    except ValueError:  # "max", or no such file
        return None
    return quota / period if quota > 0 and period > 0 else None


def _memory_limit() -> int | None:
    """The container's memory ceiling in bytes, or None with none set."""
    for path in (_CGROUP / "memory.max", _CGROUP / "memory" / "memory.limit_in_bytes"):
        text = _read(path)
        # v1 spells "no limit" as a number near 2**63.
        if text.isdigit() and int(text) < 2**60:
            return int(text)
    return None


def _jobs(attempts: int) -> int:
    """Attempts to run at once, never more than there are attempts.

    BLPL_ROUTE_JOBS when it is a positive number: the operator's word, taken
    as given. Otherwise what the process really has: the CPUs it may run on,
    cut to its container's CPU quota, and to its memory ceiling at
    ATTEMPT_BYTES an attempt -- running out of memory part-way loses every
    attempt, where one fewer at a time only takes longer.
    """
    try:
        wanted = int(os.environ.get(JOBS_ENV, "").strip() or 0)
    except ValueError:
        wanted = 0
    if wanted > 0:
        return max(1, min(attempts, wanted))
    fit = os.process_cpu_count() or 1
    quota = _cpu_quota()
    if quota is not None:
        fit = min(fit, int(quota))
    memory = _memory_limit()
    if memory is not None:
        fit = min(fit, memory // ATTEMPT_BYTES)
    return max(1, min(attempts, fit))


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    cancel = getattr(_ATTEMPT, "cancel", None)
    if cancel is None:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(cmd, 1, "", str(exc))
    # One of several attempts: the same call, but it gives up when told an
    # earlier attempt has won. Minutes of search for a board nobody will keep
    # are the cost of running them side by side, and this is what bounds it.
    if cancel.is_set():
        return subprocess.CompletedProcess(cmd, 1, "", CANCELLED)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))
    deadline = time.monotonic() + timeout
    while True:
        try:
            out, err = proc.communicate(timeout=0.5)
            return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        except subprocess.TimeoutExpired:
            late = time.monotonic() > deadline
            if not late and not cancel.is_set():
                continue
            proc.kill()
            proc.communicate()
            return subprocess.CompletedProcess(
                cmd, 1, "", f"timed out after {timeout} seconds" if late else CANCELLED)


def _resave(python: str, pcb: Path) -> subprocess.CompletedProcess:
    from . import autoroute

    return autoroute._pcbnew(python, (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
    ))


#: The User layer the edge band is drawn on, and the stroke width that marks
#: a shape as BLPL's own band so only those are removed afterwards.
BAND_LAYER = "Eco2.User"
_BAND_MARK_NM = 12_345


def _edge_band(python: str, pcb: Path, depth_mm: float, *, add: bool,
               hole_ring_mm: float = 0.0) -> subprocess.CompletedProcess:
    """Draw (or remove) a keepout band ``depth_mm`` wide inside every board edge.

    KRT holds the board-edge clearance in its main pass but not in all of
    them: on verdacor a power net's neck-down fallback laid 155 short segments
    0.2 mm from an angled edge of a board that asks for 0.5 mm. A band drawn
    on a User layer and handed to it as ``--keepout`` keeps every pass out,
    and is taken off the board again once routing is done.

    ``hole_ring_mm`` also rings every NPTH hole, that far beyond its edge.
    The router has no copper-to-hole rule: it held a track's ordinary
    clearance to J_DBG's alignment holes, 0.21 mm where DRC asks 0.25.
    """
    from . import autoroute

    # Any band already on the board goes first, adding or not: one left by
    # a run that died before its cleanup must not be doubled by the next.
    remove = (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"lay = b.GetLayerID({BAND_LAYER!r})\n"
        # One pass, before anything is removed: KiCad 10's binding cannot
        # walk GetDrawings() again after a Remove (a TypeError, or a crash).
        "ours, others = [], 0\n"
        "for d in list(b.GetDrawings()):\n"
        "    if d.GetLayer() == lay:\n"
        # Only a shape has a width: text or a dimension on the layer is the
        # board's own and has none to read (Codex, PR #59).
        f"        if isinstance(d, pcbnew.PCB_SHAPE) and d.GetWidth() == {_BAND_MARK_NM}:\n"
        "            ours.append(d)\n"
        "        else:\n"
        "            others += 1\n"
        "for d in ours:\n"
        "    b.Remove(d)\n"
    )
    if not add:
        return autoroute._pcbnew(python, remove + f"pcbnew.SaveBoard({str(pcb)!r}, b)\n")
    # KRT keeps out of every closed shape on the layer, not only the band's:
    # a layer someone else drew on is not BLPL's to use (Codex, PR #59). It
    # exits 3, after saving the stale band's removal, and draws nothing.
    taken = (
        "if others:\n"
        f"    pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "    print(f'{others} drawing(s) already on " + BAND_LAYER + "')\n"
        "    raise SystemExit(3)\n"
    )
    return autoroute._pcbnew(python, remove + taken + (
        "poly = pcbnew.SHAPE_POLY_SET()\n"
        "b.GetBoardPolygonOutlines(poly, True)\n"
        f"d = pcbnew.FromMM({depth_mm!r})\n"
        # Each outline's band runs inward, and each cutout's (a hole in the
        # outline) outward into the board around it: banding the outlines
        # alone let routing close in on an internal cutout (Codex, PR #59).
        "rings = []\n"
        "for o in range(poly.OutlineCount()):\n"
        "    rings.append((poly.Outline(o), 1))\n"
        "    for h in range(poly.HoleCount(o)):\n"
        "        rings.append((poly.Hole(o, h), -1))\n"
        "for ring, side in rings:\n"
        "    pts = [ring.CPoint(i) for i in range(ring.PointCount())]\n"
        "    area = sum(pts[i].x * pts[(i + 1) % len(pts)].y - pts[(i + 1) % len(pts)].x * pts[i].y for i in range(len(pts)))\n"
        "    sign = (1 if area > 0 else -1) * side\n"
        "    for i in range(len(pts)):\n"
        "        a, c = pts[i], pts[(i + 1) % len(pts)]\n"
        "        dx, dy = c.x - a.x, c.y - a.y\n"
        "        ln = (dx * dx + dy * dy) ** 0.5\n"
        "        if ln == 0:\n"
        "            continue\n"
        "        nx, ny = -dy / ln * sign, dx / ln * sign\n"
        "        q = [a, c, pcbnew.VECTOR2I(int(c.x + nx * d), int(c.y + ny * d)), pcbnew.VECTOR2I(int(a.x + nx * d), int(a.y + ny * d))]\n"
        "        sh = pcbnew.PCB_SHAPE(b)\n"
        "        sh.SetShape(pcbnew.SHAPE_T_POLY)\n"
        "        sh.SetPolyPoints(q)\n"
        "        sh.SetLayer(lay)\n"
        f"        sh.SetWidth({_BAND_MARK_NM})\n"
        "        sh.SetFilled(True)\n"
        "        b.Add(sh)\n"
        # A ring around each NPTH as a 24-sided polygon, the shape KRT is
        # known to block; an oval hole takes its longer axis.
        f"r_extra = pcbnew.FromMM({hole_ring_mm!r})\n"
        "import math\n"
        "if r_extra > 0:\n"
        "    for fp in b.GetFootprints():\n"
        "        for pad in fp.Pads():\n"
        "            if pad.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH:\n"
        "                continue\n"
        "            ds = pad.GetDrillSize()\n"
        "            r = max(ds.x, ds.y) / 2 + r_extra\n"
        "            c = pad.GetPosition()\n"
        "            q = [pcbnew.VECTOR2I(int(c.x + r * math.cos(2 * math.pi * k / 24)), int(c.y + r * math.sin(2 * math.pi * k / 24))) for k in range(24)]\n"
        "            sh = pcbnew.PCB_SHAPE(b)\n"
        "            sh.SetShape(pcbnew.SHAPE_T_POLY)\n"
        "            sh.SetPolyPoints(q)\n"
        "            sh.SetLayer(lay)\n"
        f"            sh.SetWidth({_BAND_MARK_NM})\n"
        "            sh.SetFilled(True)\n"
        "            b.Add(sh)\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
    ))


#: A step in ``plan`` that is not a router call: draw the via bands.
VIA_BANDS = "@via-bands"
#: The rule areas' name, by which they are found and taken off again.
VIA_BAND_NAME = "BLPL via band"


def via_bands(pcb_text: str, nets: list[str], *, via_mm: float, clearance_mm: float) -> list[list[tuple[float, float]]]:
    """Rectangles beside every measured sample of the controlled nets, inside
    which no other net's via may go.

    The release holds a controlled trace to filled plane under it out to
    ``impedance._PLANE_MARGIN_W`` widths past each edge, on its reference
    layer. Another net's via through that plane cuts a hole its radius plus
    the plane's clearance wide, and the router, routing the rest afterwards,
    put them there: on the ear tag VDD_LR2021's vias straddled RF_LRLF and
    left both of its edges over no plane. The band is that margin plus that
    hole, on the samples the release measures: the breakouts by the pads,
    which it does not measure, stay free for a dense part's fan-out.
    """
    from blpl.emitter import sexpr

    from . import impedance

    board = sexpr.parse(pcb_text)
    _, _, lines, arcs = impedance._routed(board)
    pads = impedance._pads(board)
    out = []
    for net in nets:
        for _lay, pt, nrm, w, step, _end in impedance._measured(net, lines, arcs, pads.get(net)):
            half_w = w / 2 + impedance._PLANE_MARGIN_W * w + via_mm / 2 + clearance_mm
            half_l = step / 2 + 0.05  # overlapping, so a run has no gaps
            tx, ty = -nrm[1], nrm[0]
            out.append([(pt[0] + sx * tx * half_l + sy * nrm[0] * half_w,
                         pt[1] + sx * ty * half_l + sy * nrm[1] * half_w)
                        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    return out


def _via_band_areas(python: str, pcb: Path, rects: list | None) -> subprocess.CompletedProcess:
    """Write ``rects`` as rule areas forbidding vias on every copper layer, or
    with None take every one this module drew off the board again.

    The rectangles go to the script in a file beside the board, not in its
    source: a sample every 0.25 mm makes 2,400 of them for 600 mm of
    controlled trace, and a script carrying them all was more than Linux
    takes as one ``python -c`` argument (Codex, PR #78)."""
    import json

    from . import autoroute

    geometry = pcb.with_name(pcb.name + ".via-bands.json")
    code = (
        "import json, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"for z in [z for z in b.Zones() if z.GetIsRuleArea() and z.GetZoneName() == {VIA_BAND_NAME!r}]:\n"
        "    b.Remove(z)\n"
    )
    if rects:
        geometry.write_text(json.dumps([[(round(x, 4), round(y, 4)) for x, y in r] for r in rects]),
                            encoding="utf-8")
        code += (
            f"for r in json.load(open({str(geometry)!r}, encoding='utf-8')):\n"
            "    z = pcbnew.ZONE(b)\n"
            "    z.SetIsRuleArea(True)\n"
            f"    z.SetZoneName({VIA_BAND_NAME!r})\n"
            "    z.SetDoNotAllowVias(True)\n"
            "    z.SetDoNotAllowTracks(False)\n"
            "    z.SetDoNotAllowZoneFills(False)\n"
            "    z.SetDoNotAllowPads(False)\n"
            "    z.SetDoNotAllowFootprints(False)\n"
            "    z.SetLayerSet(pcbnew.LSET.AllCuMask())\n"
            "    ol = z.Outline()\n"
            "    ol.NewOutline()\n"
            "    for x, y in r:\n"
            "        ol.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))\n"
            "    b.Add(z)\n"
        )
    code += f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
    try:
        return autoroute._pcbnew(python, code)
    finally:
        geometry.unlink(missing_ok=True)


#: Beside the board while a part's pads are drawn small: what they were.
FINE_PADS_SUFFIX = ".fine-pads.json"
# The pads given the fab's clearance for the route (_holed_pad_clearance).
FAB_PADS_SUFFIX = ".fab-pads.json"


def narrow_width(fanout, class_width: float | None) -> float | None:
    """The width the Default class is routed at when a routing.fanout entry
    asks for tracks narrower than the class's to reach its part: the
    narrowest asked, or None when none is below the class's.

    The router has one width per class, as it has one clearance, so the
    whole class is laid at the narrow width and every segment that has the
    room is brought back to the class's afterwards (_widen). On
    verdacor-ear-tag-arad the board closed with Default at 0.1 mm and left 1
    and 2 connections open at 0.15 and 0.2: between two of the module's pads
    there is 0.3 mm, a 0.1 mm track and its two clearances.
    """
    asked = [e["track_width"] for e in check_fanout(fanout) or [] if "track_width" in e]
    if not asked or not isinstance(class_width, (int, float)) or min(asked) >= class_width - 1e-9:
        return None
    return min(asked)


def _widen(python: str, pcb: Path, nets: list[str], *, width_mm: float, clearances: dict[str, float],
           clearance_mm: float, hole_mm: float, edge_mm: float) -> subprocess.CompletedProcess:
    """Bring every track segment of ``nets`` narrower than ``width_mm`` up to
    it, where the wider track still clears everything round it. Prints, as
    JSON, [width, segments, length in mm] for each width they end at.

    A segment stays as routed when at the full width it would come within
    the clearance (the larger of the two nets' classes', as KiCad takes it)
    of another net's track, via or pad, within the hole clearance of a hole,
    within the edge clearance of the outline, or into an area tracks are
    kept out of. So the narrow width is left exactly where a wider track
    does not fit: between a fine part's pads and on the way out from them.
    The width goes up 0.05 mm at a time, every segment tried at each step:
    laid at 0.1 mm the router packs tracks 0.3 mm apart, where both can be
    0.15 and only one could be 0.2 (on the Arad board 131 of 375 segments,
    319 mm, stayed at 0.1 when each was tried at the full width alone). A
    segment over 1 mm that is tight somewhere along it is halved, and
    again, so what stays narrow is the tight stretch and not the whole run.
    The shapes and the distances are pcbnew's own.
    """
    from . import autoroute

    return autoroute._pcbnew(python, (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"nets = set({sorted(nets)!r})\n"
        f"gaps = {dict(clearances)!r}\n"
        f"W, GAP = pcbnew.FromMM({width_mm!r}), {clearance_mm!r}\n"
        f"HOLE, EDGE = pcbnew.FromMM({hole_mm!r}), pcbnew.FromMM({edge_mm!r})\n"
        "def box(shape_or_item, grow=0):\n"
        "    r = shape_or_item.BBox() if hasattr(shape_or_item, 'BBox') else shape_or_item.GetBoundingBox()\n"
        "    return (r.GetLeft() - grow, r.GetTop() - grow, r.GetRight() + grow, r.GetBottom() + grow)\n"
        "def near(a, c):\n"
        "    return a[0] <= c[2] and c[0] <= a[2] and a[1] <= c[3] and c[1] <= a[3]\n"
        "copper = [l for l in b.GetEnabledLayers().CuStack()]\n"
        "# Per layer: (shape, box, net) of everything a track there has to clear.\n"
        "others = {l: [] for l in copper}\n"
        "holes, edges, areas = [], [], []\n"
        "mine = []\n"
        "for t in b.GetTracks():\n"
        "    if t.Type() == pcbnew.PCB_VIA_T:\n"
        "        for l in copper:\n"
        "            if t.IsOnLayer(l):\n"
        "                s = t.GetEffectiveShape(l)\n"
        "                others[l].append([s, box(s), t.GetNetname()])\n"
        # Its hole too: a wider track can keep its clearance to a via's
        # copper and lose the board's to its hole (Codex, PR #158).
        "        s = pcbnew.SHAPE_CIRCLE(t.GetPosition(), t.GetDrillValue() // 2)\n"
        "        holes.append([s, box(s), t.GetNetname()])\n"
        "        continue\n"
        "    l = t.GetLayer()\n"
        "    if l not in others:\n"
        "        continue\n"
        "    s = t.GetEffectiveShape(l)\n"
        "    entry = [s, box(s), t.GetNetname()]\n"
        "    others[l].append(entry)\n"
        "    if t.Type() == pcbnew.PCB_TRACE_T and t.GetNetname() in nets and t.GetWidth() < W:\n"
        "        mine.append((t, l, entry))\n"
        "for fp in b.GetFootprints():\n"
        "    for pad in fp.Pads():\n"
        "        for l in copper:\n"
        "            if pad.IsOnLayer(l):\n"
        "                s = pad.GetEffectiveShape(l)\n"
        # With the pad's own clearance when it has one: the fab's figure
        # for a through-hole pad is there while the board is routed.
        "                others[l].append([s, box(s), pad.GetNetname(), pad.GetLocalClearance() or 0])\n"
        "        if pad.GetDrillSize().x > 0:\n"
        "            s = pad.GetEffectiveHoleShape()\n"
        "            holes.append([s, box(s), pad.GetNetname()])\n"
        "for d in b.GetDrawings():\n"
        "    if d.GetLayer() == pcbnew.Edge_Cuts and hasattr(d, 'GetEffectiveShape'):\n"
        "        s = d.GetEffectiveShape(pcbnew.Edge_Cuts)\n"
        "        edges.append([s, box(s)])\n"
        "for z in b.Zones():\n"
        "    if z.GetIsRuleArea() and z.GetDoNotAllowTracks():\n"
        "        areas.append((z, box(z)))\n"
        "PADGAP = max([o[3] for l in copper for o in others[l] if len(o) > 3] or [0])\n"
        "STEP = pcbnew.FromMM(0.05)\n"
        "def fits(t, l, entry, net, width):\n"
        "    t.SetWidth(width)\n"
        "    s = t.GetEffectiveShape(l)\n"
        "    own = pcbnew.FromMM(gaps.get(net, GAP))\n"
        "    reach = box(s, max(pcbnew.FromMM(max([GAP] + list(gaps.values()))), HOLE, EDGE, PADGAP))\n"
        "    for o in others[l]:\n"
        "        if o is entry or o[2] == net or not near(reach, o[1]):\n"
        "            continue\n"
        "        if s.Collide(o[0], max(own, pcbnew.FromMM(gaps.get(o[2], GAP)), o[3] if len(o) > 3 else 0)):\n"
        "            return None\n"
        "    if any(near(reach, h[1]) and h[2] != net and s.Collide(h[0], HOLE) for h in holes):\n"
        "        return None\n"
        "    if any(near(reach, e[1]) and s.Collide(e[0], EDGE) for e in edges):\n"
        "        return None\n"
        "    if any(near(reach, a[1]) and a[0].IsOnLayer(l) and a[0].Outline().Collide(s, 0) for a in areas):\n"
        "        return None\n"
        "    return s\n"
        "SPLIT = pcbnew.FromMM(1.0)\n"
        "def lift(t, l, entry, net, level):\n"
        "    # The pieces of this segment after trying ``level`` on it: itself,\n"
        "    # wider; or itself as it was; or, tight somewhere along it, its two\n"
        "    # halves each tried on their own, so that what stays narrow is the\n"
        "    # tight stretch and not the whole run. Halves that gained nothing\n"
        "    # are one segment again.\n"
        "    was = t.GetWidth()\n"
        "    if was >= level:\n"
        "        return [(t, l, entry)]\n"
        "    s = fits(t, l, entry, net, level)\n"
        "    if s is not None:\n"
        "        entry[0], entry[1] = s, box(s)\n"
        "        return [(t, l, entry)]\n"
        "    t.SetWidth(was)\n"
        "    if t.GetLength() <= SPLIT:\n"
        "        return [(t, l, entry)]\n"
        "    a, z = t.GetStart(), t.GetEnd()\n"
        "    ax, ay, zx, zy = a.x, a.y, z.x, z.y\n"
        "    mid = pcbnew.VECTOR2I((ax + zx) // 2, (ay + zy) // 2)\n"
        "    half = pcbnew.PCB_TRACK(b)\n"
        "    b.Add(half)\n"
        "    half.SetStart(mid); half.SetEnd(pcbnew.VECTOR2I(zx, zy)); half.SetWidth(was)\n"
        "    half.SetLayer(l); half.SetNetCode(t.GetNetCode())\n"
        "    t.SetEnd(mid)\n"
        "    s = t.GetEffectiveShape(l)\n"
        "    entry[0], entry[1] = s, box(s)\n"
        "    s = half.GetEffectiveShape(l)\n"
        "    other = [s, box(s), net]\n"
        "    others[l].append(other)\n"
        "    first, second = lift(t, l, entry, net, level), lift(half, l, other, net, level)\n"
        "    if len(first) == 1 and len(second) == 1 and t.GetWidth() == was and half.GetWidth() == was:\n"
        "        others[l].remove(other)\n"
        "        b.Remove(half)\n"
        "        t.SetEnd(pcbnew.VECTOR2I(zx, zy))\n"
        "        s = t.GetEffectiveShape(l)\n"
        "        entry[0], entry[1] = s, box(s)\n"
        "        return [(t, l, entry)]\n"
        "    return first + second\n"
        "# A level at a time, every segment: laid at 0.1 mm the router packs\n"
        "# tracks 0.3 mm apart, where both can be 0.15 and only one could be 0.2,\n"
        "# and the first one tried would take it all.\n"
        "level = min([t.GetWidth() for t, _l, _e in mine] or [W])\n"
        "while level < W:\n"
        "    level = min(level + STEP, W)\n"
        "    mine = [piece for t, l, entry in mine for piece in lift(t, l, entry, t.GetNetname(), level)]\n"
        "by_width = {}\n"
        "for t, _l, _e in mine:\n"
        "    mm = round(pcbnew.ToMM(t.GetWidth()), 4)\n"
        "    n, length = by_width.get(mm, (0, 0.0))\n"
        "    by_width[mm] = (n + 1, length + pcbnew.ToMM(t.GetLength()))\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "import json\n"
        "print(json.dumps([[w, n, round(length, 2)] for w, (n, length) in sorted(by_width.items())]))\n"
    ))


def _part_pads(python: str, pcb: Path, parts: list[dict] | None, *, shrink: bool) -> subprocess.CompletedProcess:
    """Draw the surface pads of each of ``parts`` (fine_parts) smaller by its
    ``delta`` on every side, or put them back and give the vias in them
    their real size.

    The router has one clearance per net class and no notion of a part that
    may be approached closer; a pad's own clearance only ever raises its
    floor. So the allowance is made in the geometry: with the pad 0.05 mm
    smaller all round, the class's 0.15 mm from what the router sees is
    0.1 mm from the real pad. A via in such a pad is drawn smaller the same
    way (see _route_steps), and both go back before anything measures the
    board.

    Exact along a pad's sides and round a corner at least ``delta`` in
    radius (one of exactly that radius is drawn square for the route, which
    is the same shape). Round a square corner the router's arc is too tight by
    delta * (sqrt(2) - 1): 0.079 mm where 0.1 was asked, which is what a
    diagonal track past pad K4 came to (0.091). Shrinking prints, per part,
    the pads it shrank and how many of them have such a corner.

    What the pads were, and the size the vias in them are to get, is kept
    beside the board until they are put back, so a route that died half way
    leaves a board the next one can mend from that file alone, whatever the
    project says by then (``parts`` is not read to put them back).
    """
    from . import autoroute

    side = str(Path(pcb).with_suffix(FINE_PADS_SUFFIX))
    head = (
        "import json, os, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"parts = {[(p['ref'], p['delta'], p.get('via'), p.get('drill')) for p in parts or []]!r}\n"
        f"side = {side!r}\n"
        "L = pcbnew.F_Cu\n"
        "def smd(ref):\n"
        "    fp = b.FindFootprintByReference(ref)\n"
        "    return [p for p in (fp.Pads() if fp else []) if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD]\n"
        "def key(ref, pad):\n"
        "    at = pad.GetPosition()\n"
        "    return f'{ref}|{pad.GetNumber()}|{at.x}|{at.y}'\n"
    )
    if shrink:
        body = (
            "saved, said = {}, {}\n"
            "for ref, delta, _via, _drill in parts:\n"
            "    d = pcbnew.FromMM(delta); n = sharp = 0\n"
            "    for pad in smd(ref):\n"
            "        size, shape = pad.GetSize(L), pad.GetShape(L)\n"
            "        # Read out now: the size pcbnew hands back is the pad's own,\n"
            "        # and changes under the name when the pad is resized.\n"
            "        sx, sy = size.x, size.y\n"
            "        if min(sx, sy) <= 2 * d:\n"
            "            continue\n"
            "        rounded = shape == pcbnew.PAD_SHAPE_ROUNDRECT\n"
            "        radius = pad.GetRoundRectCornerRadius(L) if rounded else 0\n"
            "        ratio = pad.GetRoundRectRadiusRatio(L) if rounded else 0\n"
            "        saved[key(ref, pad)] = [sx, sy, int(shape), ratio]\n"
            "        pad.SetSize(L, pcbnew.VECTOR2I(sx - 2 * d, sy - 2 * d))\n"
            "        if rounded and radius > d:\n"
            "            pad.SetRoundRectRadiusRatio(L, (radius - d) / min(sx - 2 * d, sy - 2 * d))\n"
            "        elif rounded:\n"
            "            pad.SetShape(L, pcbnew.PAD_SHAPE_RECT)\n"
            "        sharp += shape not in (pcbnew.PAD_SHAPE_CIRCLE, pcbnew.PAD_SHAPE_OVAL) and radius < d\n"
            "        n += 1\n"
            "    said[ref] = [n, sharp]\n"
            "with open(side, 'w', encoding='utf-8') as f:\n"
            "    json.dump({'pads': saved, 'vias': {ref: [via, drill] for ref, _d, via, drill in parts}}, f)\n"
            f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
            "print(json.dumps(said))\n"
        )
    else:
        body = (
            "with open(side, encoding='utf-8') as f:\n"
            "    kept = json.load(f)\n"
            "saved = kept.get('pads') or {}\n"
            "n = vias = 0\n"
            "for ref, (via, drill) in (kept.get('vias') or {}).items():\n"
            "    on = {}\n"
            "    for pad in smd(ref):\n"
            "        was = saved.get(key(ref, pad))\n"
            "        at = pad.GetPosition(); on[(at.x, at.y)] = pad.GetNetCode()\n"
            "        if was is None:\n"
            "            continue\n"
            "        pad.SetSize(L, pcbnew.VECTOR2I(was[0], was[1]))\n"
            "        if was[2] == int(pcbnew.PAD_SHAPE_ROUNDRECT):\n"
            "            pad.SetShape(L, pcbnew.PAD_SHAPE_ROUNDRECT)\n"
            "            pad.SetRoundRectRadiusRatio(L, was[3])\n"
            "        n += 1\n"
            "    if via is None:\n"
            "        continue\n"
            "    for v in b.GetTracks():\n"
            "        if v.Type() != pcbnew.PCB_VIA_T:\n"
            "            continue\n"
            "        at = v.GetPosition()\n"
            "        if on.get((at.x, at.y)) == v.GetNetCode():\n"
            "            v.SetWidth(pcbnew.FromMM(via)); v.SetDrill(pcbnew.FromMM(drill)); vias += 1\n"
            f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
            "os.remove(side)\n"
            "print(n, vias)\n"
        )
    return autoroute._pcbnew(python, head + body)


RULES_MARK = "# Written by BLPL from routing.fanout in project.yaml; replaced by the next route."


def part_rules_text(parts: list[dict], default_class: dict) -> str:
    """The KiCad custom rules (a .kicad_dru beside the board) that say what
    ``parts`` (fine_parts) were routed to, so KiCad's own check passes what
    the project allowed and still fails the same gap anywhere else.

    Per part: the clearance, between its pads and other nets' tracks and
    vias, and between the vias under it and tracks; and for vias it names a
    size for, that size. The hole clearance follows from the two: copper at
    the part's clearance from a via is that plus the via's ring from its
    hole, and the board-wide figure (0.25 mm) is more than both.
    """
    lines = ["(version 1)", RULES_MARK]
    class_ring = (default_class.get("via_diameter", 0.6) - default_class.get("via_drill", 0.3)) / 2
    for p in parts:
        ref, gap = p["ref"], p["clearance"]
        ring = min([class_ring] + ([(p["via"] - p["drill"]) / 2] if "via" in p else []))
        sized = p.get("sized")
        # A hair under the sum: copper exactly at the clearance must pass.
        hole = max(gap + ring - 0.005, 0.0)
        lines += [
            "",
            f'(rule "{ref} pads: clearance to tracks and vias"',
            f'  (condition "A.Type == \'Pad\' && A.memberOfFootprint(\'{ref}\') && '
            "(B.Type == 'Track' || B.Type == 'Via')\")",
            f"  (constraint clearance (min {gap:g}mm))",
            f"  (constraint hole_clearance (min {hole:g}mm)))",
            "",
            f'(rule "{ref} vias under the part: clearance to tracks and vias"',
            f'  (condition "A.Type == \'Via\' && A.intersectsCourtyard(\'{ref}\') && '
            "(B.Type == 'Track' || B.Type == 'Via')\")",
            f"  (constraint clearance (min {gap:g}mm))",
            f"  (constraint hole_clearance (min {hole:g}mm)))",
        ]
        if sized:
            lines += [
                "",
                f'(rule "{ref} vias under the part: size"',
                f'  (condition "A.Type == \'Via\' && A.intersectsCourtyard(\'{ref}\')")',
                f"  (constraint via_diameter (min {p['via']:g}mm))",
                f"  (constraint hole_size (min {p['drill']:g}mm))",
                f"  (constraint annular_width (min {(p['via'] - p['drill']) / 2:g}mm)))",
            ]
    return "\n".join(lines) + "\n"


def copper_layers(pcb: Path) -> int:
    """How many copper layers the board file declares."""
    head = Path(pcb).read_text(encoding="utf-8", errors="replace")[:20000]
    return len(set(re.findall(r'\(\d+ "?((?:F|B|In\d+)\.Cu)"? ', head))) or 2


def fab_rules_for(pcb: Path, fab: dict | None) -> dict | None:
    """The fab's rules for this board (fab_rules.for_board), or None when
    the project names no fab. ``fab`` is {rules: 'jlcpcb', copper_outer_oz}."""
    from . import fab_rules

    if not fab or not fab.get("rules"):
        return None
    pro = Path(pcb).with_suffix(".kicad_pro")
    classes, _ = _classes(pro)
    try:
        own = ((json.loads(pro.read_text(encoding="utf-8")).get("board") or {})
               .get("design_settings") or {}).get("rules") or {}
    except (OSError, ValueError):
        own = {}
    # Only what the project file states, plus what BLPL's own boards are
    # given: a KiCad default nobody chose is not something to defend from
    # the fab's figure.
    from ..emitter.pro import BOARD_RULE_DEFAULTS

    return fab_rules.for_board(fab["rules"], layers=copper_layers(pcb),
                               copper_outer_oz=fab.get("copper_outer_oz"),
                               classes=classes, board_rules={**BOARD_RULE_DEFAULTS, **own})


def write_part_rules(pcb: Path, fanout, fab: dict | None = None) -> dict | None:
    """Write (or remove) the board's .kicad_dru: the fab's rules where they
    ask for more than the board does (``fab``, see fab_rules_for), then the
    fine parts' own. What was written, for the report, or None when the
    project asks for neither.

    The parts' rules come last because KiCad applies the last rule that
    matches: a part the project lets copper closer to is let closer than
    the fab's general figure too, and nothing else is.

    Removed when the project no longer asks: left behind, last run's
    allowance would go on passing this run's board. Only a file BLPL wrote
    is ever replaced or removed; someone's own rules are left and named.
    """
    from . import fab_rules

    pcb = Path(pcb)
    path = pcb.with_suffix(".kicad_dru")
    ours = not path.is_file() or RULES_MARK in path.read_text(encoding="utf-8", errors="replace")
    classes, _ = _classes(pcb.with_suffix(".kicad_pro"))
    default = classes.get("Default", {})
    parts = fine_parts(fanout, default)
    asked = fab_rules_for(pcb, fab)
    if not parts and not asked:
        if path.is_file() and ours:
            path.unlink()
        return None
    if not ours:
        return {"file": path.name, "written": False,
                "reason": "the board has custom rules BLPL did not write; add "
                          + " and ".join((["the part's clearance"] if parts else [])
                                         + (["the fab's rules"] if asked else [])) + " to them by hand"}
    lines = part_rules_text(parts, default).rstrip("\n").split("\n")
    said = {"file": path.name, "written": True}
    if asked:
        lines[2:2] = ["", f"# {fab_rules.FABS[asked['fab']]} {asked['variant']}, from {fab_rules.SOURCE}: only the",
                      "# rules that ask for more than this board's own classes and settings do.",
                      *asked["lines"]]
        if parts:
            lines.insert(2 + 3 + len(asked["lines"]), "")
            lines.insert(2 + 4 + len(asked["lines"]), "# The parts routing.fanout gives their own clearance.")
        said["fab"] = {"fab": asked["fab"], "variant": asked["variant"],
                       "rules": [name for name, *_ in asked["rules"]]}
        if asked["left_out"]:
            said["fab"]["left_out"] = asked["left_out"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return said


def _holed_pad_clearance(python: str, pcb: Path, mm: float | None, *, on: bool) -> subprocess.CompletedProcess:
    """Give every pad with a hole ``mm`` as its own clearance, or take it
    off again. Prints how many pads it changed.

    A fab asks more between a track and a through-hole pad than between two
    tracks (JLCPCB 0.2 mm), and the router has one clearance per class. A
    pad's own clearance is the one thing it reads that raises the floor for
    that pad alone, so the fab's figure goes there for the route and the
    widening. Routed without it, verdacor-ear-tag-arad had one track
    0.153 mm from a battery contact's pad.

    Only on a pad with none of its own, and off again from those pads
    alone: which they were is kept beside the board until then, so a pad
    whose library gives it this same figure keeps it, against zones and vias
    as well as tracks (Codex, PR #160). A route that died with the figure on
    leaves the file, and the next one takes that figure off the same pads
    before anything else, whatever fab the project names by then (``mm`` is
    not read to take it off).
    """
    from . import autoroute

    side = str(Path(pcb).with_suffix(FAB_PADS_SUFFIX))
    if on:
        change = ("        if has is None:\n"
                  "            pad.SetLocalClearance(want); n += 1; mine.add(key)\n")
        after = ("with open(side, 'w', encoding='utf-8') as f:\n"
                 "    json.dump({'clearance': want, 'pads': sorted(mine)}, f)\n")
    else:
        change = ("        if key in mine and has == want:\n"
                  "            pad.SetLocalClearance(None); n += 1\n")
        # The zones are filled again in the same save. KiCad takes a pad's
        # own clearance in place of the zone's, so a pour that asks 0.3 mm
        # was filled to 0.2 mm of these pads while the figure was on them,
        # and without it that is five clearance errors on the Arad board.
        after = ("zones = b.Zones()\n"
                 "if n and len(zones):\n"
                 "    pcbnew.ZONE_FILLER(b).Fill(zones)\n")
    return autoroute._pcbnew(python, (
        "import json, os, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"side = {side!r}\n"
        f"want = pcbnew.FromMM({(mm or 0)!r}); n = 0\n"
        "mine = set()\n"
        "if os.path.isfile(side):\n"
        "    with open(side, encoding='utf-8') as f:\n"
        "        kept = json.load(f)\n"
        "    mine = set(kept['pads'])\n"
        # Off, the figure is the one the file says was put on: the project
        # may name another fab by now, or none.
        + ("" if on else "    want = kept['clearance']\n") +
        "for fp in b.GetFootprints():\n"
        "    for pad in fp.Pads():\n"
        "        if not pad.HasHole():\n"
        "            continue\n"
        "        at = pad.GetPosition()\n"
        "        key = f'{fp.GetReference()}|{pad.GetNumber()}|{at.x}|{at.y}'\n"
        "        has = pad.GetLocalClearance()\n"
        + change + after +
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        + ("" if on else "if os.path.isfile(side):\n    os.remove(side)\n") +
        "print(n)\n"
    ))


def _in_pad_vias(python: str, pcb: Path, ref: str, names: list[str], *,
                 via_mm: float, drill_mm: float) -> subprocess.CompletedProcess:
    """A through via at the centre of each pad ``names`` of ``ref``, on the
    pad's net. Prints how many it placed, then how many of the pads had
    their net's via on them already.

    Through, whichever side the part is on: the via is the pad's way to
    every other layer, and the router picks the one it leaves on. A pad
    that already has a via on it keeps that one, and counts: routed again,
    a board is no less fanned out, and its vias are still in pads for the
    fab to fill (Codex, PR #157)."""
    from . import autoroute

    return autoroute._pcbnew(python, (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"fp = b.FindFootprintByReference({ref!r})\n"
        f"names = set({list(names)!r})\n"
        "have = {(v.GetPosition().x, v.GetPosition().y): v.GetNetCode()\n"
        "        for v in b.GetTracks() if v.Type() == pcbnew.PCB_VIA_T}\n"
        "n = kept = 0\n"
        "for pad in (fp.Pads() if fp else []):\n"
        "    at = pad.GetPosition()\n"
        "    if pad.GetNumber() not in names:\n"
        "        continue\n"
        "    if (at.x, at.y) in have:\n"
        "        kept += have[(at.x, at.y)] == pad.GetNetCode()\n"
        "        continue\n"
        "    v = pcbnew.PCB_VIA(b)\n"
        "    b.Add(v)\n"
        f"    v.SetPosition(at); v.SetWidth(pcbnew.FromMM({via_mm!r})); v.SetDrill(pcbnew.FromMM({drill_mm!r}))\n"
        "    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetNetCode(pad.GetNetCode())\n"
        "    have[(at.x, at.y)] = pad.GetNetCode(); n += 1\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "print(n, kept)\n"
    ))


_FANOUT_SUMMARY = re.compile(r"^JSON_SUMMARY:\s*(\{.*\})\s*$", re.M)


def fanout_summary(stdout: str) -> dict:
    """What a bga_fanout.py run says it did: {escaped, requested, ...}.

    It exits 0 when it escapes nothing. A part it does not take for a grid
    gets a warning line and no summary; one it does gets a JSON_SUMMARY
    line. Read here so that "0 of 9" and "not a grid" reach the report: on
    the ear tag the module's fan-out was such a run, the report listed the
    step as run, and the 8 connections left open were all at that module.
    """
    import json

    found = _FANOUT_SUMMARY.findall(stdout or "")
    if found:
        try:
            data = json.loads(found[-1])
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("escaped"), int):
            out = {"escaped": data["escaped"]}
            if isinstance(data.get("requested"), int):
                out["requested"] = data["requested"]
            if data.get("unescaped_nets"):
                out["unescaped_nets"] = [str(n) for n in data["unescaped_nets"]]
            return out
    warned = [l.strip() for l in (stdout or "").splitlines() if l.strip().lower().startswith("warning")]
    return {"escaped": 0, "reason": (warned[-1] if warned else "the fan-out reported no escapes")[:300]}


def fanout_review(report: dict, fabrication: dict | None = None) -> list[dict]:
    """Stage 8's findings from a routing report's fan-outs: one for each part
    whose fan-out escaped nothing, one for vias put in pads on a board whose
    fabrication settings do not ask for them to be filled and capped, and
    for a part with its own clearance, one when its pads' corners are too
    sharp for it to hold and one when its rules could not be written.

    A part that escaped nothing is where the open connections will be, and
    the routing report alone lists its step among those that ran. An open
    via in a pad takes the solder off the joint, and the fab builds what the
    order says."""
    out = []
    in_pads = [e for e in report.get("fanout") or []
               if isinstance(e, dict) and e.get("escape") == "inpad" and e.get("escaped")]
    if in_pads and (fabrication or {}).get("via_protection") != "filled_capped":
        refs = sorted({str(e.get("ref")) for e in in_pads})
        out.append({
            "source": "routing", "rule_id": "FO-002", "severity": "warning",
            "summary": f"{sum(e['escaped'] for e in in_pads)} via(s) are in the pads of {', '.join(refs)}, and "
                       "fabrication.via_protection is not filled_capped: an open via in a pad wicks the solder "
                       "away from the joint.",
            "recommendation": "Set fabrication.via_protection to filled_capped (IPC-4761 Type VII) and order the "
                              "board with filled and capped vias.",
            "components": refs, "nets": []})
    for part in report.get("part_clearance") or []:
        if not isinstance(part, dict) or not part.get("sharp_pads"):
            continue
        ref, gap = part.get("ref", "?"), part.get("clearance", 0)
        delta = (part.get("class_clearance") or gap) - gap
        out.append({
            "source": "routing", "rule_id": "FO-003", "severity": "warning",
            "summary": f"{part['sharp_pads']} of {ref}'s pads have corners sharper than {delta:g} mm, and "
                       f"routing.fanout lets copper within {gap:g} mm of them: a track passing a corner "
                       f"diagonally can come to {max(gap - delta * (2 ** 0.5 - 1), 0):.3f} mm.",
            "recommendation": f"Give {ref}'s pads a corner radius of at least {delta:g} mm (roundrect) in its "
                              "footprint; the clearance then holds all the way round.",
            "components": [ref], "nets": []})
    rules = report.get("rules_file")
    if isinstance(rules, dict) and rules.get("written") is False:
        out.append({
            "source": "routing", "rule_id": "FO-004", "severity": "warning",
            "summary": f"The board's custom rules ({rules.get('file')}) were not written: "
                       f"{rules.get('reason')}. KiCad's check will fail what the project allowed for a part, "
                       "and will not hold the board to the fab's rules.",
            "recommendation": "Remove the hand-written rules file and route again, or add the rules to it.",
            "components": [], "nets": []})
    for entry in report.get("fanout") or []:
        if not isinstance(entry, dict) or entry.get("escaped"):
            continue
        ref, escape = entry.get("ref", "?"), entry.get("escape", "dogbone")
        why = entry.get("reason") or f"0 of {entry.get('requested', 0)} pads escaped"
        out.append({
            "source": "routing", "rule_id": "FO-001", "severity": "warning",
            "summary": f"The fan-out of {ref} ({escape}) escaped nothing: {why}. Its inner pads were "
                       "left for the router to reach unaided.",
            "recommendation": (
                "Name other pads under routing.fanout, or check the Default class's via fits between this "
                "part's pads." if escape == "inpad" else
                f"If {ref}'s pads are staggered or irregular, set routing.fanout to "
                f"[{{ref: {ref}, escape: inpad}}]: a via in each enclosed pad, which the fab must fill and cap."),
            "components": [ref], "nets": []})
    return out


#: How far off a pad's copper a track end may be and still be joined to it: a
#: near miss on a chamfer, not a track that merely ends inside the pad's box.
_SNAP_REACH_MM = 0.15


def _snap_terminals(python: str, pcb: Path, clearance_mm: float = 0.0) -> subprocess.CompletedProcess:
    """Join a track end the router left inside a pad's box but off its copper.

    KRT lands a track on a pad's bounding rectangle. On a chamfered or rounded
    pad, the XIAO's castellations among them, the corner it picks can be the
    one the chamfer cut away: on verdacor's U1 pad 23 GNSS_RXD ended 0.06 mm
    off the copper and the net stayed open on every run, as did others on
    the same pads. A dangling end of the pad's own net that misses its copper
    by no more than ``_SNAP_REACH_MM`` gets a stub to the pad's centre, which
    lies on copper of the same net. The box alone is not enough: a rotated or
    concave pad's box holds space well away from its copper, where another
    net may run (Codex, PR #69). So the whole stub is checked against every
    other net's pads and tracks at the track's own clearance, and against any
    keepout that forbids tracks, and an end it would not clear is left open.
    ``clearance_mm`` is the project's floor, passed in rather than trusted to
    pcbnew, which reads 0 for a board loaded without its project file.
    Prints how many it joined.
    """
    from . import autoroute

    return autoroute._pcbnew(python, (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        "tracks = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_TRACE_T]\n"
        "vias = {(v.GetPosition().x, v.GetPosition().y) for v in b.GetTracks() if v.Type() == pcbnew.PCB_VIA_T}\n"
        "others = [t for t in b.GetTracks() if t.Type() in (pcbnew.PCB_TRACE_T, pcbnew.PCB_VIA_T, pcbnew.PCB_ARC_T)]\n"
        "pads = [p for fp in b.GetFootprints() for p in fp.Pads()]\n"
        # Footprint rule areas too: a module's antenna keep-out lives in its
        # footprint, not in b.Zones().
        "areas = [z for z in (list(b.Zones()) + [z for fp in b.GetFootprints() for z in fp.Zones()]) if z.GetIsRuleArea() and z.GetDoNotAllowTracks()]\n"
        f"reach = pcbnew.FromMM({_SNAP_REACH_MM})\n"
        f"floor = pcbnew.FromMM({float(clearance_mm)!r})\n"
        "def clear(stub, layer, net, gap):\n"
        "    for o in others:\n"
        "        if o.GetNetCode() != net and o.IsOnLayer(layer) and o.GetEffectiveShape(layer).Collide(stub, gap):\n"
        "            return False\n"
        "    for o in pads:\n"
        "        if o.GetNetCode() != net and o.IsOnLayer(layer) and o.GetEffectiveShape(layer).Collide(stub, gap):\n"
        "            return False\n"
        "    for z in areas:\n"
        "        if z.IsOnLayer(layer) and z.Outline().Collide(stub, 0):\n"
        "            return False\n"
        "    return True\n"
        "ends = {}\n"
        "for t in tracks:\n"
        "    for p in (t.GetStart(), t.GetEnd()):\n"
        "        k = (t.GetLayer(), p.x, p.y)\n"
        "        ends[k] = ends.get(k, 0) + 1\n"
        "joined = 0\n"
        "for fp in b.GetFootprints():\n"
        "    for pad in fp.Pads():\n"
        "        net = pad.GetNetCode()\n"
        "        if net <= 0:\n"
        "            continue\n"
        "        for layer in (pcbnew.F_Cu, pcbnew.B_Cu):\n"
        "            if not pad.IsOnLayer(layer):\n"
        "                continue\n"
        "            poly = pad.GetEffectivePolygon(layer, pcbnew.ERROR_INSIDE)\n"
        "            box = poly.BBox()\n"
        "            for t in tracks:\n"
        "                if t.GetNetCode() != net or t.GetLayer() != layer:\n"
        "                    continue\n"
        "                half = t.GetWidth() // 2\n"
        "                for p in (t.GetStart(), t.GetEnd()):\n"
        "                    if ends.get((layer, p.x, p.y), 0) > 1 or (p.x, p.y) in vias:\n"
        "                        continue\n"
        "                    if not (box.GetLeft() - half <= p.x <= box.GetRight() + half\n"
        "                            and box.GetTop() - half <= p.y <= box.GetBottom() + half):\n"
        "                        continue\n"
        "                    at = pcbnew.VECTOR2I(p.x, p.y)\n"
        "                    if poly.Collide(at, half) or not poly.Collide(at, half + reach):\n"
        "                        continue\n"
        "                    gap = max(floor, b.GetDesignSettings().m_MinClearance, t.GetOwnClearance(layer))\n"
        "                    if not clear(pcbnew.SHAPE_SEGMENT(at, pad.GetPosition(), t.GetWidth()), layer, net, gap):\n"
        "                        continue\n"
        "                    stub = pcbnew.PCB_TRACK(b)\n"
        "                    stub.SetStart(pcbnew.VECTOR2I(p.x, p.y))\n"
        "                    stub.SetEnd(pad.GetPosition())\n"
        "                    stub.SetWidth(t.GetWidth())\n"
        "                    stub.SetLayer(layer)\n"
        "                    stub.SetNetCode(net)\n"
        "                    b.Add(stub)\n"
        "                    others.append(stub)\n"
        "                    ends[(layer, p.x, p.y)] = 2\n"
        "                    joined += 1\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "print(joined)\n"
    ))


#: The longest dangling track removed from a board that still has connections
#: open. Longer, it is a partial route worth keeping for whoever finishes the
#: board by hand. On a board with none open there is nothing left to finish,
#: and dangling copper of any length goes (see _trim_dangling).
_STUB_MAX_MM = 1.0


#: Removal rounds before the trim stops: taking a stub can leave the next one
#: dangling, so it repeats, but a chain longer than this is not a stub.
_STUB_ROUNDS = 20


def _trim_dangling(python: str, pcb: Path) -> subprocess.CompletedProcess:
    """Remove the short track stubs the router leaves connected at one end only.

    KRT leaves a few: on verdacor 0.02 to 0.26 mm of GND, VDD_3V3 and
    VBAT_PROT ending in nothing, each a track_dangling warning in DRC and none
    carrying anything. Judged after the zones are filled, with KiCad's own
    test, because a stub into a pour is what connects its pad to the plane,
    and before the fill it looks dangling too. Removed until none is left
    (taking one can leave the next dangling), then the zones refilled around
    the copper that remains. The returned stdout's last line is how many.

    The length limit is for a board somebody still has to finish: there a
    longer dangling track is the start of a route. Once no connection is open
    it is only copper that carries nothing, so on such a board every dangling
    track goes whatever its length, and every dangling via with it (one
    joined on a single layer, or on none). The pouch-cell ear tag routed
    complete and still failed DRC's count on a 1.3 mm GND track and a GND via
    left from an attempt the router abandoned. Taking a dangling end off
    cannot open a connection, and that is checked all the same: if the board
    was complete before and is not after, the file is put back as it was.

    pcbnew only finds them. Removing a track through KiCad 10's binding
    leaves the process unable to walk the board again, or to load another
    (a TypeError, an AttributeError, then a segfault): one round was all the
    ear tag needed, and pathfinder's core, needing a second, failed its route
    there. So each round is its own process that reports the stubs' UUIDs,
    and they come out of the file through the s-expression parser.
    """
    import json

    from blpl.emitter import sexpr

    from . import autoroute

    find = (
        "import json, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        f"limit = pcbnew.FromMM({_STUB_MAX_MM})\n"
        "zones = b.Zones()\n"
        "if len(zones):\n"
        "    pcbnew.ZONE_FILLER(b).Fill(zones)\n"
        "b.BuildConnectivity()\n"
        "conn = b.GetConnectivity()\n"
        "open_ = int(conn.GetUnconnectedCount(True))\n"
        "TRACK, ARC, VIA = pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T, pcbnew.PCB_VIA_T\n"
        "def stub(t):\n"
        "    kind = t.Type()\n"
        "    if open_:\n"
        "        if kind != TRACK or t.GetLength() > limit:\n"
        "            return False\n"
        "    elif kind not in (TRACK, ARC, VIA):\n"
        "        return False\n"
        "    return conn.TestTrackEndpointDangling(t, False)\n"
        "stubs = [t.m_Uuid.AsString() for t in b.GetTracks() if stub(t)]\n"
        "if not stubs:\n"
        # Nothing left: the board is saved filled around what remains.
        f"    pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "print('STUBS ' + json.dumps({'open': open_, 'stubs': stubs}))\n"
    )
    removed = 0
    # The board as it came in, kept while it is complete: what goes back if
    # removing dangling copper ever leaves a connection open.
    complete: str | None = None
    for round_ in range(_STUB_ROUNDS):
        proc = autoroute._pcbnew(python, find)
        line = next((l for l in reversed((proc.stdout or "").splitlines()) if l.startswith("STUBS ")), None)
        if proc.returncode != 0 or line is None:
            return proc
        found = json.loads(line[len("STUBS "):])
        if complete is not None and found["open"]:
            pcb.write_text(complete, encoding="utf-8")
            removed = 0
            break
        stubs = set(found["stubs"])
        if not stubs:
            break
        text = pcb.read_text(encoding="utf-8")
        if round_ == 0 and not found["open"]:
            complete = text
        board = sexpr.parse(text)
        kept = [n for n in board if not (
            isinstance(n, list) and sexpr.head(n) in ("segment", "arc", "via")
            and sexpr.unquote(str((sexpr.find(n, "uuid") or [None, ""])[1])) in stubs)]
        gone = len(board) - len(kept)
        if gone == 0:
            break  # nothing matched: stop rather than loop on the same answer
        pcb.write_text(sexpr.dump_top(kept), encoding="utf-8")
        removed += gone
    return subprocess.CompletedProcess(proc.args, 0, f"{removed}\n", proc.stderr)


#: How close a ground via must be to the signal via or capacitor pad it
#: stitches, centre to centre: what Stage 8's RP-001 asks for.
_STITCH_REACH_MM = 1.0


def _stitch(python: str, pcb: Path, *, via_mm: float, drill_mm: float, clearance_mm: float,
            edge_mm: float, hole_mm: float, hole_to_hole_mm: float,
            ground: dict | None = None) -> subprocess.CompletedProcess:
    """Put a plane-net via beside each signal via, and beside each capacitor's plane pad.

    A signal that changes layer through a via changes reference plane with
    it, and its return current needs a way between the planes close by: on
    verdacor, with both inner layers GND, 18 signal vias had none within
    1 mm (RP-001), and C6 and C7, U3's decoupling, reached a ground via only
    through a long track (DC-003). The router does not place these.

    The plane nets are those with a zone on an inner layer. A signal via is
    stitched to the ground one; a capacitor pad on a plane net to its own net.
    For each signal via with no plane-net via, and each such pad with no via of
    its own net, within ``_STITCH_REACH_MM``, candidate spots on rings around it are tried
    nearest first; a via goes in the first that clears every other net's
    tracks, vias and pads on every copper layer the via passes, at the larger
    of the two items' class clearances, never under ``clearance_mm`` (as DRC
    judges a pair), stays off every pad (no via in a pad), keeps ``edge_mm``
    from the board edge and its cutouts, the hole clearances from
    every hole, is in no keepout that forbids vias, and is inside one of its
    net's inner-layer zones (and, after the refill, in that zone's fill, or it
    is taken out again: a via outside a partial plane would float). A
    capacitor's via is joined to its pad by a track that has to clear the same
    way and cross no keepout that forbids tracks. Where no spot
    clears, nothing is placed: an unstitched via is a review finding, a via
    shorted to a neighbour is a scrapped board. The zones are refilled
    afterwards.

    ``ground`` is routing.ground_vias, what a project asks for beyond that:
    ``parts`` are references whose ground pads each get a via as a
    capacitor's do; ``edge_mm`` walks the board edge and its cutouts and adds
    a ground via wherever the nearest is further than that; ``grid_mm`` does
    the same across the board. All under the rules above. Without them the
    pouch-cell ear tag had a ground via within 3 mm of 28% of its edge, and
    its coax connectors' ground pads reached one through up to 5.7 mm of track.
    ``areas``, each ``{net, via_mm, polygon}``, are the pours that ask for vias
    of their own: their area alone is filled at that spacing, for the ground
    beside a module's antenna, where the whole board at that pitch would be
    several hundred holes.

    Prints "placed missed". A place along the edge or on the grid with no room
    is not a miss: the walk tries again half a millimetre on.
    """
    from ..emitter import pcb as board_emitter
    from . import autoroute

    ground = dict(ground or {})
    if ground.get("areas"):
        ground["areas"] = [{**a, "polygon": [[float(x) + board_emitter._ORIGIN_X, float(y) + board_emitter._ORIGIN_Y]
                                             for x, y in a["polygon"]]} for a in ground["areas"]]
    return autoroute._pcbnew(python, (
        "import json, math, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        "mm = pcbnew.FromMM\n"
        f"VR, DR = mm({via_mm} / 2), mm({drill_mm} / 2)\n"
        f"CLR, EDGE, HOLE, H2H = mm({clearance_mm}), mm({edge_mm}), mm({hole_mm}), mm({hole_to_hole_mm})\n"
        f"REACH = mm({_STITCH_REACH_MM})\n"
        f"EXTRA = json.loads({json.dumps(ground)!r})\n"
        "PARTS = set(EXTRA.get('parts') or ())\n"
        "copper = list(b.GetEnabledLayers().CuStack())\n"
        "inner = [l for l in copper if l not in (pcbnew.F_Cu, pcbnew.B_Cu)]\n"
        "planes = {z.GetNetCode() for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetCode() > 0\n"
        "          and any(z.IsOnLayer(l) for l in inner)}\n"
        "GROUNDS = ('GND', 'VSS', 'AGND', 'DGND', 'PGND')\n"
        # Ground asked for by the project may be two pours and no plane, as on
        # a two-layer board. Only then: the stitching beside signal vias is
        # about the planes a signal changes between.
        "if EXTRA and not any(b.GetNetInfo().GetNetItem(c).GetNetname().upper().startswith(GROUNDS) for c in planes):\n"
        "    poured = [z.GetNetCode() for z in b.Zones() if not z.GetIsRuleArea()\n"
        "              and z.GetNetname().upper().startswith(GROUNDS)]\n"
        "    if poured:\n"
        "        planes.add(max(sorted(set(poured)), key=poured.count))\n"
        "        inner = copper\n"
        "if not planes:\n"
        "    print('0 0'); raise SystemExit(0)\n"
        "names = {c: b.GetNetInfo().GetNetItem(c).GetNetname() for c in planes}\n"
        "# A signal via is stitched to ground. A capacitor pad keeps its own\n"
        "# plane net: GND to GND, VDD to VDD, never one onto the other (Codex, PR #72).\n"
        "GROUND = sorted(planes, key=lambda c: (not names[c].upper().startswith(GROUNDS), c))[0]\n"
        "outline = pcbnew.SHAPE_POLY_SET()\n"
        "b.GetBoardPolygonOutlines(outline, True)\n"
        "edges = []\n"
        "for i in range(outline.OutlineCount()):\n"
        "    # Cutouts too: they are board edge, as the routing band treats them.\n"
        "    for ch in [outline.Outline(i)] + [outline.Hole(i, j) for j in range(outline.HoleCount(i))]:\n"
        "        pts = [ch.CPoint(k) for k in range(ch.PointCount())]\n"
        "        edges += [(pts[k], pts[(k + 1) % len(pts)]) for k in range(len(pts))]\n"
        "def edge_distance(at):\n"
        "    # SHAPE_POLY_SET's distance is 0 anywhere inside: the edge, measured here.\n"
        "    best = None\n"
        "    for a, c in edges:\n"
        "        dx, dy = c.x - a.x, c.y - a.y\n"
        "        L = dx * dx + dy * dy\n"
        "        t = 0.0 if L == 0 else max(0.0, min(1.0, ((at.x - a.x) * dx + (at.y - a.y) * dy) / L))\n"
        "        d = math.hypot(at.x - a.x - t * dx, at.y - a.y - t * dy)\n"
        "        best = d if best is None or d < best else best\n"
        "    return best if best is not None else 0\n"
        # The footprints' rule areas as well as the board's: b.Zones() holds
        # only board-level zones, so a keep-out a footprint carries (the
        # BM20BC's antenna area, ANT_LRHF's body) was invisible here and a
        # ground via went into it (verdacor-ear-tag-bm20, DRC
        # items_not_allowed).
        "rule_areas = (list(b.Zones()) + [z for fp in b.GetFootprints() for z in fp.Zones()])\n"
        "keepouts = [z for z in rule_areas if z.GetIsRuleArea() and z.GetDoNotAllowVias()]\n"
        "no_tracks = [z for z in rule_areas if z.GetIsRuleArea() and z.GetDoNotAllowTracks()]\n"
        # A net a pour asks vias for may have no plane, a second ground poured on
        # both outer layers beside a GND plane: there its pours are what they join.
        "asked = {b.FindNet(a['net']).GetNetCode() for a in EXTRA.get('areas') or () if b.FindNet(a['net'])}\n"
        "plane_zones = [z for z in b.Zones() if not z.GetIsRuleArea() and z.GetNetCode() in planes | asked]\n"
        "def in_plane(at, net):\n"
        "    # Inside one of the net's own inner-layer zones: a partial plane is\n"
        "    # allowed, and a via outside it would float (Codex, PR #72).\n"
        "    layers = inner if net in planes else copper\n"
        "    return any(z.GetNetCode() == net and any(z.IsOnLayer(l) and z.Outline().Contains(at) for l in layers)\n"
        "               for z in plane_zones)\n"
        "def link_ok(link, layer):\n"
        "    # A link crosses no keepout that forbids tracks, as _snap_terminals checks.\n"
        "    return not any(z.IsOnLayer(layer) and z.Outline().Collide(link, 0) for z in no_tracks)\n"
        "pads = [p for fp in b.GetFootprints() for p in fp.Pads()]\n"
        "items = [t for t in b.GetTracks()]\n"
        "holes = [(v.GetPosition(), v.GetDrillValue() // 2) for v in items if v.Type() == pcbnew.PCB_VIA_T]\n"
        "holes += [(p.GetPosition(), max(p.GetDrillSize().x, p.GetDrillSize().y) // 2) for p in pads\n"
        "          if p.GetDrillSize().x > 0]\n"
        "own_cache = {}\n"
        "def own(code):\n"
        "    # A net's own class clearance (GND in Power_Bulk at 0.25 on verdacor,\n"
        "    # over the Default 0.15): DRC takes the larger of the two items' clearances.\n"
        "    if code not in own_cache:\n"
        "        probe = pcbnew.PCB_VIA(b)\n"
        "        b.Add(probe)\n"
        "        probe.SetNetCode(code)\n"
        "        own_cache[code] = max(CLR, probe.GetOwnClearance(pcbnew.F_Cu))\n"
        "        b.Remove(probe)\n"
        "    return own_cache[code]\n"
        "def stitched(at, nets):\n"
        "    return any(v.Type() == pcbnew.PCB_VIA_T and v.GetNetCode() in nets\n"
        "               and (v.GetPosition() - at).EuclideanNorm() <= REACH for v in items)\n"
        "def clears(shape, layers, net, pads_same_too):\n"
        "    gap = own(net)\n"
        "    for t in items:\n"
        "        if t.GetNetCode() == net:\n"
        "            continue\n"
        "        for l in layers:\n"
        "            if t.IsOnLayer(l) and t.GetEffectiveShape(l).Collide(shape, max(gap, t.GetOwnClearance(l))):\n"
        "                return False\n"
        "    for p in pads:\n"
        "        same = p.GetNetCode() == net\n"
        "        if same and not pads_same_too:\n"
        "            continue\n"
        "        for l in layers:\n"
        "            if p.IsOnLayer(l) and p.GetEffectiveShape(l).Collide(shape, 0 if same else max(gap, p.GetOwnClearance(l))):\n"
        "                return False\n"
        "    return True\n"
        "def spot_ok(at, net):\n"
        "    if not outline.Contains(at) or edge_distance(at) < EDGE + VR:\n"
        "        return False\n"
        "    if not in_plane(at, net):\n"
        "        return False\n"
        "    for z in keepouts:\n"
        "        if z.Outline().Collide(pcbnew.VECTOR2I(at), VR):\n"
        "            return False\n"
        "    for c, r in holes:\n"
        "        d = (c - at).EuclideanNorm()\n"
        "        if d < r + DR + H2H or d < r + VR + HOLE:\n"
        "            return False\n"
        "    # A through via is copper on every layer it passes: an inner signal\n"
        "    # layer's tracks count as much as the outer ones' (Codex, PR #72).\n"
        "    return clears(pcbnew.SHAPE_CIRCLE(at, VR), copper, net, True)\n"
        "def place(at, net, link_from=None, width=0, link_layer=None):\n"
        "    v = pcbnew.PCB_VIA(b)\n"
        "    b.Add(v)\n"
        "    v.SetPosition(at); v.SetWidth(2 * VR); v.SetDrill(2 * DR)\n"
        "    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu); v.SetNetCode(net)\n"
        "    items.append(v); holes.append((at, DR))\n"
        "    added.append([v])\n"
        "    if link_from is not None:\n"
        "        t = pcbnew.PCB_TRACK(b)\n"
        "        b.Add(t)\n"
        "        t.SetStart(link_from); t.SetEnd(at); t.SetWidth(width)\n"
        "        t.SetLayer(link_layer); t.SetNetCode(net)\n"
        "        items.append(t); added[-1].append(t)\n"
        "def ring(c, radii):\n"
        "    for r in radii:\n"
        "        for k in range(24):\n"
        "            a = 2 * math.pi * k / 24\n"
        "            yield pcbnew.VECTOR2I(int(c.x + r * math.cos(a)), int(c.y + r * math.sin(a)))\n"
        "placed = missed = 0\n"
        "added = []\n"
        "for v in [t for t in items if t.Type() == pcbnew.PCB_VIA_T and t.GetNetCode() not in planes\n"
        "          and t.GetNetCode() > 0]:\n"
        "    c = v.GetPosition()\n"
        "    if stitched(c, planes):\n"
        "        continue\n"
        "    lo = v.GetWidth(pcbnew.F_Cu) // 2 + VR + max(own(GROUND), v.GetOwnClearance(pcbnew.F_Cu))\n"
        "    for at in ring(c, [r for r in (lo, lo + mm(0.1), REACH) if r <= REACH]):\n"
        "        if spot_ok(at, GROUND):\n"
        "            place(at, GROUND); placed += 1; break\n"
        "    else:\n"
        "        missed += 1\n"
        "for p in pads:\n"
        "    fp = p.GetParentFootprint()\n"
        "    net = p.GetNetCode()\n"
        "    served = fp.GetReference().startswith('C') or (net == GROUND and fp.GetReference() in PARTS)\n"
        "    if net not in planes or not served or p.GetDrillSize().x > 0:\n"
        "        continue\n"
        "    c = p.GetPosition()\n"
        "    if stitched(c, {net}):\n"
        "        continue\n"
        "    link_layer = pcbnew.F_Cu if p.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu\n"
        "    half = max(p.GetSize(link_layer).x, p.GetSize(link_layer).y) // 2\n"
        "    width = min(p.GetSize(link_layer).x, p.GetSize(link_layer).y, mm(0.3))\n"
        "    lo = half + VR + mm(0.05)\n"
        "    for at in ring(c, [r for r in (lo, lo + mm(0.1), REACH) if r <= REACH]):\n"
        "        link = pcbnew.SHAPE_SEGMENT(c, at, width)\n"
        "        if spot_ok(at, net) and clears(link, (link_layer,), net, False) and link_ok(link, link_layer):\n"
        "            place(at, net, c, width, link_layer); placed += 1; break\n"
        "    else:\n"
        "        missed += 1\n"
        "def cover(at, reach):\n"
        "    # A ground via at or just beside a place that has none within reach.\n"
        "    if any(v.Type() == pcbnew.PCB_VIA_T and v.GetNetCode() == GROUND\n"
        "           and (v.GetPosition() - at).EuclideanNorm() <= reach for v in items):\n"
        "        return 0\n"
        "    for q in [at, *ring(at, (mm(0.3), mm(0.6), mm(0.9)))]:\n"
        "        if spot_ok(q, GROUND):\n"
        "            place(q, GROUND)\n"
        "            return 1\n"
        "    return 0\n"
        "if EXTRA.get('edge_mm'):\n"
        "    step, inset = mm(0.5), EDGE + VR + mm(0.1)\n"
        "    for a, c in edges:\n"
        "        L = math.hypot(c.x - a.x, c.y - a.y)\n"
        "        if L == 0:\n"
        "            continue\n"
        "        ux, uy = (c.x - a.x) / L, (c.y - a.y) / L\n"
        "        for side in (1, -1):\n"
        "            for i in range(int(L / step) + 1):\n"
        "                at = pcbnew.VECTOR2I(int(a.x + ux * i * step - side * uy * inset),\n"
        "                                     int(a.y + uy * i * step + side * ux * inset))\n"
        "                if outline.Contains(at):\n"
        "                    placed += cover(at, mm(EXTRA['edge_mm']))\n"
        "if EXTRA.get('grid_mm'):\n"
        "    pitch, box = mm(EXTRA['grid_mm']), outline.BBox()\n"
        "    for y in range(box.GetTop() + pitch // 2, box.GetBottom(), pitch):\n"
        "        for x in range(box.GetLeft() + pitch // 2, box.GetRight(), pitch):\n"
        "            at = pcbnew.VECTOR2I(x, y)\n"
        "            if outline.Contains(at):\n"
        "                placed += cover(at, pitch * 7 // 10)\n"
        "for area in EXTRA.get('areas') or ():\n"
        "    code, pitch, poly = b.FindNet(area['net']).GetNetCode(), mm(area['via_mm']), pcbnew.SHAPE_POLY_SET()\n"
        "    poly.NewOutline()\n"
        "    for x, y in area['polygon']:\n"
        "        poly.Append(mm(x), mm(y))\n"
        "    box = poly.BBox()\n"
        # In steps finer than the spacing: a track across the area costs the
        # vias it covers and not the row behind it.
        "    for y in range(box.GetTop(), box.GetBottom() + 1, pitch // 4):\n"
        "        for x in range(box.GetLeft(), box.GetRight() + 1, pitch // 4):\n"
        "            at = pcbnew.VECTOR2I(x, y)\n"
        "            if (poly.Contains(at) and not any(\n"
        "                    v.Type() == pcbnew.PCB_VIA_T and v.GetNetCode() == code\n"
        "                    and (v.GetPosition() - at).EuclideanNorm() < pitch for v in items) and spot_ok(at, code)):\n"
        "                place(at, code); placed += 1\n"
        "zones = b.Zones()\n"
        "if len(zones):\n"
        "    pcbnew.ZONE_FILLER(b).Fill(zones)\n"
        "# Kept only where the fill actually connects it, by KiCad's own reckoning\n"
        "# (a via joins through thermal spokes, its centre in a gap of the fill):\n"
        "# a via inside the zone's outline can still sit in a void, and float.\n"
        "b.BuildConnectivity()\n"
        "conn = b.GetConnectivity()\n"
        "def joined(v):\n"
        "    return any(it.Type() == pcbnew.PCB_ZONE_T and it.GetNetCode() == v.GetNetCode()\n"
        "               for it in conn.GetConnectedItems(v))\n"
        # And anchored on two layers or more: a via touching one plane and
        # nothing else connects nothing, and DRC calls it dangling. On
        # pathfinder's core GND is a plane on In1.Cu alone (In2.Cu is 3V3), and
        # 130 such vias went in. Counted from what touches the via, not from
        # GetConnectedItems, which answers with the whole connected net.
        "def anchors(v):\n"
        "    at, code, r = v.GetPosition(), v.GetNetCode(), v.GetWidth(pcbnew.F_Cu) // 2\n"
        "    layers, plane = set(), False\n"
        "    for z in plane_zones:\n"
        "        if z.GetNetCode() != code:\n"
        "            continue\n"
        "        for l in z.GetLayerSet().Seq():\n"
        "            if v.IsOnLayer(l) and z.HitTestFilledArea(l, at, r):\n"
        "                layers.add(l)\n"
        "                plane = True\n"
        # The tracks as listed before any probe was added and taken away (a
        # board is not walked again after a Remove), and the links placed here.
        # Anywhere along a track counts, not only its ends: spot_ok lets a
        # via land partway along a same-net track, and that joins its layer
        # as surely as an end does (Codex, PR #83).
        "    for t in items + [it for g in added for it in g]:\n"
        "        if t.Type() in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T) and t.GetNetCode() == code and t.HitTest(at, r):\n"
        "            layers.add(t.GetLayer())\n"
        "    for p in pads:\n"
        "        if p.GetNetCode() == code and p.HitTest(at):\n"
        "            layers.update(l for l in p.GetLayerSet().Seq() if pcbnew.IsCopperLayer(l) and v.IsOnLayer(l))\n"
        "    return plane and len(layers) >= 2\n"
        # And not dangling by the test DRC itself applies. anchors' hit test
        # includes the edge, and copper that only meets at an edge connects
        # nothing as KiCad counts it. On the pouch-cell ear tag a 0.25 mm
        # ground track on In2.Cu ran 0.375 mm from a 0.5 mm stitching via,
        # edge on edge: it counted as the second layer, the via stayed, and
        # DRC called it dangling on a board routed complete. anchors stays for
        # what it alone says: that one of the layers is the plane.
        "def filled(v):\n"
        "    return joined(v) and anchors(v) and not conn.TestTrackEndpointDangling(v, False)\n"
        "orphans = [group for group in added if not filled(group[0])]\n"
        "for group in orphans:\n"
        "    for item in group:\n"
        "        b.Remove(item)\n"
        "placed -= len(orphans); missed += len(orphans)\n"
        "if orphans and len(zones):\n"
        "    pcbnew.ZONE_FILLER(b).Fill(zones)\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "print(placed, missed)\n"
    ))


#: What a pour's zone is named, after its net. It is how one is told from a
#: plane on a board read back: by ``_has_pour``, and by the script in ``_pour``.
_POUR_SUFFIX = " pour"


def _has_pour(pcb: Path) -> bool:
    """Whether the board carries a zone ``_pour`` added."""
    from ..emitter import sexpr

    try:
        board = sexpr.parse(Path(pcb).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — unreadable here is pcbnew's to report
        return False
    for zone in sexpr.find_all(board, "zone"):
        name = sexpr.find(zone, "name")
        if (name is not None and len(name) > 1 and sexpr.find(zone, "keepout") is None
                and sexpr.unquote(str(name[1])).endswith(_POUR_SUFFIX)):
            return True
    return False


def _pour(python: str, pcb: Path, pours: list[dict]) -> subprocess.CompletedProcess:
    """Pour each of ``pours`` on the routed board: a zone on its net and
    layer, filled round the copper that is there.

    A plane closes its layer to signals; a pour is what a layer the signals
    used can still carry. On the pouch-cell ear tag ground is a plane on
    In1.Cu alone, so a stitching via had one layer to touch and about 110 of
    125 were taken out as dangling; ground declared a plane on B.Cu as well
    kept 56 of them and left ten connections open, the signals having lost
    the layer. Poured after the tracks, the same copper costs the router
    nothing.

    Each of ``pours`` is the HDM's ``{net, layer, polygon}``, with
    ``clearance``, ``min_thickness`` and ``pads`` when the project gives them, the
    polygon in board coordinates. The zone has the settings an emitted plane has
    (emitter.pcb._plane_zone) and KiCad's default island removal, so a patch
    of it that reaches no pad or via of its net is not left floating. Every
    zone named as a pour that is already on the board comes off first: called
    with no pours, that is all it does. Prints a JSON list, one
    ``{net, layer, area_mm2}`` per pour: the area is the filled copper, and 0
    says the pour found nothing of its net to join.
    """
    from ..emitter import pcb as board_emitter
    from . import autoroute

    rows = [{"net": p["net"], "layer": p["layer"],
             "clearance": p.get("clearance", board_emitter.ZONE_CLEARANCE_MM),
             "min_thickness": p.get("min_thickness", board_emitter.ZONE_MIN_THICKNESS_MM),
             "solid": p.get("pads") == "solid",
             "polygon": [[float(x) + board_emitter._ORIGIN_X, float(y) + board_emitter._ORIGIN_Y]
                         for x, y in p["polygon"]]} for p in pours]
    return autoroute._pcbnew(python, (
        "import json, pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        "mm = pcbnew.FromMM\n"
        f"POURS = json.loads({json.dumps(rows)!r})\n"
        f"for z in [z for z in b.Zones() if not z.GetIsRuleArea() and z.GetZoneName().endswith({_POUR_SUFFIX!r})]:\n"
        "    b.Remove(z)\n"
        "made = []\n"
        "for p in POURS:\n"
        "    net, layer = b.FindNet(p['net']), b.GetLayerID(p['layer'])\n"
        "    if net is None or layer < 0 or not b.IsLayerEnabled(layer):\n"
        "        raise SystemExit('no net %s or no layer %s on this board' % (p['net'], p['layer']))\n"
        "    z = pcbnew.ZONE(b)\n"
        "    b.Add(z)\n"
        "    z.SetLayer(layer)\n"
        "    z.SetNetCode(net.GetNetCode())\n"
        f"    z.SetZoneName(p['net'] + {_POUR_SUFFIX!r})\n"
        "    z.SetLocalClearance(mm(p['clearance'])); z.SetMinThickness(mm(p['min_thickness']))\n"
        "    z.SetThermalReliefGap(mm(0.5)); z.SetThermalReliefSpokeWidth(mm(0.5))\n"
        "    z.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if p['solid'] else pcbnew.ZONE_CONNECTION_THERMAL)\n"
        "    z.Outline().NewOutline()\n"
        "    for x, y in p['polygon']:\n"
        "        z.Outline().Append(mm(x), mm(y))\n"
        "    made.append(z)\n"
        "zones = b.Zones()\n"
        "if len(zones):\n"
        "    pcbnew.ZONE_FILLER(b).Fill(zones)\n"
        "out = []\n"
        "for p, z in zip(POURS, made):\n"
        "    z.CalculateFilledArea()\n"
        "    out.append({'net': p['net'], 'layer': p['layer'], 'area_mm2': round(z.GetFilledArea() / 1e12, 2)})\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
        "print(json.dumps(out))\n"
    ))


def _fill(python: str, pcb: Path) -> subprocess.CompletedProcess:
    from . import autoroute

    return autoroute._pcbnew(python, (
        "import pcbnew\n"
        f"b = pcbnew.LoadBoard({str(pcb)!r})\n"
        "zones = b.Zones()\n"
        "if len(zones):\n"
        "    pcbnew.ZONE_FILLER(b).Fill(zones)\n"
        f"pcbnew.SaveBoard({str(pcb)!r}, b)\n"
    ))


def _off_layer(node, allowed: list[str]) -> list[str]:
    """The layers a track or via puts copper on that ``allowed`` does not include.

    A via is judged by both its ends, and on a net held to one layer any via
    at all is off it: a via exists only to leave the layer it starts on.
    """
    from ..emitter import sexpr

    if sexpr.head(node) == "via":
        layers = sexpr.find(node, "layers")
        ends = [sexpr.unquote(str(l)) for l in (layers or [])[1:]] or ["F.Cu", "B.Cu"]
        off = [l for l in ends if l not in allowed]
        return off or (ends if len(allowed) < 2 else [])
    layer = sexpr.find(node, "layer")
    name = sexpr.unquote(str(layer[1])) if layer is not None and len(layer) > 1 else "?"
    return [] if name in allowed else [name]


#: How far a routed width may sit from its class's before it is another width.
WIDTH_SLACK_MM = 0.001


def _class_widths(cls: dict) -> list[float]:
    """The widths a class's own pass lays: its track width, and its pair width
    when it is a pair class -- what route.py and route_diff.py are handed."""
    return sorted({float(cls[k]) for k in ("track_width", "diff_pair_width") if cls.get(k) is not None}) or [0.2]


def _restricted_nets(pcb: Path, class_layers: dict[str, list[str]] | None
                     ) -> dict[str, tuple[str, list[str], list[float]]]:
    """Each net whose class ``class_layers`` holds to layers:
    net -> (class, layers, the widths that class is routed at)."""
    if not class_layers:
        return {}
    groups, classes = nets_by_class(pcb, pcb.with_suffix(".kicad_pro"))
    return {net: (name, list(layers), _class_widths(classes.get(name, {})))
            for name, layers in class_layers.items() if layers for net in groups.get(name, [])}


def _off_width(node, widths: list[float]) -> str | None:
    """``"<layer> at <w> mm"`` for a track laid at none of ``widths``; None
    for a via, or a track at its class's width.

    Unprotected, KRT's plane finalize repairs a restricted net with the final
    pass's layers *and* its width: kept on F.Cu, RF_LRHF would still be laid
    at the Default 0.2 mm, which is not 50 ohm and passes a layer check
    (Codex, PR #109). Release refuses that copper (impedance.width_violations);
    the guard has to see it first, or such a route outranks a correct one.
    """
    from ..emitter import sexpr

    if sexpr.head(node) == "via":
        return None
    w = sexpr.find(node, "width")
    if w is None or len(w) < 2:
        return None
    width = float(w[1])
    if any(abs(width - want) <= WIDTH_SLACK_MM for want in widths):
        return None
    layer = sexpr.find(node, "layer")
    name = sexpr.unquote(str(layer[1])) if layer is not None and len(layer) > 1 else "?"
    return f"{name} at {width:g} mm"


def _strays(pcb: Path, class_layers: dict[str, list[str]] | None):
    """The parsed board, and each track or via on a layer-restricted net that
    leaves its class's layers or is laid at a width its class is not, as
    (index in the board, net, class, allowed, off-layers). A wrong width is
    reported as an off-layer of the form ``"F.Cu at 0.2 mm"``. (None, [])
    when nothing is restricted."""
    from ..emitter import sexpr

    restricted = _restricted_nets(pcb, class_layers)
    if not restricted:
        return None, []
    board = sexpr.parse(pcb.read_text(encoding="utf-8", errors="replace"))
    # Both spellings of an item's net: KiCad 10's (net "NAME") and the older
    # (net 5), read through the top-level table. Matching one form only is how
    # a routed board was once reported to have no netlist at all.
    numbered = {str(n[1]): sexpr.unquote(str(n[2])) for n in sexpr.find_all(board, "net") if len(n) >= 3}
    out = []
    for i, node in enumerate(board):
        if sexpr.head(node) not in ("segment", "arc", "via"):
            continue
        tag = sexpr.find(node, "net")
        if tag is None or len(tag) < 2:
            continue
        value = str(tag[-1])
        net = sexpr.unquote(value) if value.startswith('"') else numbered.get(value)
        if net not in restricted:
            continue
        name, allowed, widths = restricted[net]
        off = _off_layer(node, allowed)
        if not off:
            narrow = _off_width(node, widths)
            off = [narrow] if narrow else []
        if off:
            out.append((i, net, name, allowed, off))
    return board, out


def layer_violations(pcb: Path, class_layers: dict[str, list[str]] | None) -> list[dict]:
    """Copper on a layer-restricted net that is off the layers its class allows.

    One entry per offending net: its class, the allowed layers, the length of
    track on each layer it should not be on, and how many of its vias leave
    the allowed layers. Empty when nothing strays -- and when nothing is
    restricted, so an empty list is a pass only where ``class_layers`` named
    a class with nets.

    Read from the board file after the router and every BLPL pass after it,
    because that is what ships. verdacor-ear-tag-bm20 shipped its 2.4 GHz
    RF_LRHF, of a class held to F.Cu over the In1.Cu ground, with 22 mm of
    it on B.Cu and four vias, and the one number anyone looked at -- open
    connections -- had improved.
    """
    from ..emitter import sexpr

    board, strays = _strays(pcb, class_layers)
    found: dict[str, dict] = {}
    for i, net, name, allowed, off in strays:
        entry = found.setdefault(net, {"net": net, "class": name, "allowed": allowed, "tracks_mm": {}, "vias": 0})
        node = board[i]
        if sexpr.head(node) == "via":
            entry["vias"] += 1
            continue
        # Chords through start, mid and end: a figure for the report, not geometry.
        pts = [p for p in (sexpr.find(node, k) for k in ("start", "mid", "end")) if p is not None and len(p) >= 3]
        pts = [(float(p[1]), float(p[2])) for p in pts]
        mm = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(pts, pts[1:]))
        entry["tracks_mm"][off[0]] = entry["tracks_mm"].get(off[0], 0.0) + mm
    for entry in found.values():
        entry["tracks_mm"] = {k: round(v, 2) for k, v in sorted(entry["tracks_mm"].items())}
    return [found[n] for n in sorted(found)]


def width_shortfalls(pcb: Path) -> list[dict]:
    """Each net with track narrower than its class's width, on the board as
    it stands: one entry per net, with the length of all its track
    (``length_mm``), how much of that is under the class's width
    (``under_mm``), the narrowest width it has, and the length at each width.

    Read from the board file after the router and every BLPL pass after it,
    as the layer guard is, because the router's own figure is of another
    moment. It reports the power nets it laid under width when it lays them,
    and BLPL widens narrow track after that (``_widen``), so on one board the
    router's "min 0.1" for a rail described a board whose narrowest track on
    that rail ended at 0.2 mm. Its figure is also easy to misread: the length
    it gives is of everything under the requested width and the width beside
    it is the narrowest, and "delivered 0.1, length_mm 30.06" was taken for
    30 mm at 0.1 mm on a net with 4.5 mm of it.

    The Default class is left out. Its track is narrow only where a fine
    part's entry routes it narrow, and the report's ``track_widths`` counts
    that for the whole class; listed here it is a row for every signal that
    reaches the part. A pair class is judged by the narrower of its two
    widths, as the layer guard judges it.
    """
    from ..emitter import sexpr

    pcb = Path(pcb)
    groups, classes = nets_by_class(pcb, pcb.with_suffix(".kicad_pro"))
    wanted = {net: (name, min(_class_widths(classes[name])))
              for name, nets in groups.items() if name != "Default" and name in classes for net in nets}
    if not wanted:
        return []
    board = sexpr.parse(pcb.read_text(encoding="utf-8", errors="replace"))
    # Both spellings of an item's net, as in _strays.
    numbered = {str(n[1]): sexpr.unquote(str(n[2])) for n in sexpr.find_all(board, "net") if len(n) >= 3}
    lengths: dict[str, dict[float, float]] = {}
    for node in board:
        if sexpr.head(node) not in ("segment", "arc"):
            continue
        tag, w = sexpr.find(node, "net"), sexpr.find(node, "width")
        if tag is None or len(tag) < 2 or w is None or len(w) < 2:
            continue
        value = str(tag[-1])
        net = sexpr.unquote(value) if value.startswith('"') else numbered.get(value)
        if net not in wanted:
            continue
        # Chords through start, mid and end, as layer_violations measures.
        pts = [p for p in (sexpr.find(node, k) for k in ("start", "mid", "end")) if p is not None and len(p) >= 3]
        pts = [(float(p[1]), float(p[2])) for p in pts]
        mm = sum(((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(pts, pts[1:]))
        at = lengths.setdefault(net, {})
        at[float(w[1])] = at.get(float(w[1]), 0.0) + mm
    out = []
    for net in sorted(lengths):
        name, want = wanted[net]
        under = sum(mm for width, mm in lengths[net].items() if width < want - WIDTH_SLACK_MM)
        if under <= 0:
            continue
        out.append({
            "net": net, "class": name, "class_width": want,
            "length_mm": round(sum(lengths[net].values()), 2), "under_mm": round(under, 2),
            "narrowest": min(lengths[net]),
            "by_width": [{"width": width, "length_mm": round(mm, 2)} for width, mm in sorted(lengths[net].items())]})
    return out


#: Added to the report's log after a step in which the router says it wrote
#: the project file. The router lowers the file's floors to what it routed at
#: and says "the output project declares a smaller minimum ... every checker
#: grades against the NEW value". BLPL puts the file back after every step
#: (see the module docstring), so that is true of the router's copy for the
#: length of one step and of nothing that ships. The log is the router's own
#: output and it is read as a statement about the board: reviewers reported a
#: fab floor relaxed from 0.25 to 0.15 mm on a project that declared 0.25.
PROJECT_KEPT = ("blpl: the router's changes to the project file, reported above, did not stay. BLPL put the "
                "file back as it was after this step, so the project that ships declares its own rules, "
                "unchanged, and KiCad's checks grade the board against those.")
#: The same, when there was no project file to put back.
PROJECT_NOT_KEPT = ("blpl: there was no project file beside the board before this route to put back, so what "
                    "the router wrote, reported above, stands.")
#: And after a step in which the router reports power nets under width.
WIDTHS_ARE_THE_ROUTERS = ("blpl: the widths above are the router's own, of the board as it left it at this step. "
                          "In them a length is all of a net's track under the width asked for, and the width "
                          "beside it is the narrowest of that track, not the width of that whole length. BLPL "
                          "widens narrow track afterwards where it fits. The board as it ships is measured in "
                          "this report's under_width.")

_PROJECT_WRITES = re.compile(r"^PROJECT_WRITES_JSON:\s*(\{.*\})\s*$", re.M)


def _project_writes(stdout: str) -> list[str]:
    """What the router says it wrote into the project file, from its own
    PROJECT_WRITES_JSON lines; nothing where it wrote none or says so another way."""
    out: list[str] = []
    for found in _PROJECT_WRITES.finditer(stdout or ""):
        try:
            writes = json.loads(found.group(1)).get("writes")
        except (ValueError, AttributeError):
            continue
        out += [str(w) for w in writes or [] if str(w) not in out]
    return out


def _notes(shown: str, put_back: bool) -> str:
    """BLPL's own lines for the log, after a step's output as the log shows it.

    Keyed on what is shown, not on all the router printed: a note that
    answers a line cut from the log answers nothing the reader can see.
    """
    notes = []
    if "PROJECT_WRITES_JSON:" in shown or "FAB FLOOR" in shown or ".kicad_pro to match" in shown:
        notes.append(PROJECT_KEPT if put_back else PROJECT_NOT_KEPT)
    if "Power widths:" in shown or "power copper shipped under width" in shown:
        notes.append(WIDTHS_ARE_THE_ROUTERS)
    if not notes:
        return ""
    return ("" if shown.endswith("\n") or not shown else "\n") + "\n".join(notes)


def _enforce_layers(pcb: Path, result, class_layers: dict[str, list[str]] | None, work: Path):
    """Hold the kept board to its classes' layers, and say so loudly when it is not.

    Attempts are ranked clean-first before this runs, so violations here mean
    no attempt kept the restricted nets on their layers. The off-layer copper
    is then **stripped** and those nets read as open, rather than shipped.
    Deliberately: copper on the wrong layer is connected copper. The open
    count, Stage 7's DRC (which knows nothing of an impedance plan) and
    Stage 8 all read such a net as done, and a 50 ohm trace that is not
    50 ohm is invisible to every one of them -- exactly how RF_LRHF went out
    on B.Cu. An open is the one failure every later stage already reports,
    and twenty millimetres of RF is quicker to route by hand on the right
    layer than to find on the wrong one. The board as routed is kept beside
    the attempts as ``<board>.layer-violations.kicad_pcb``.
    """
    from ..emitter import sexpr
    from . import autoroute

    if not result.ok or not class_layers:
        return result
    found = layer_violations(pcb, class_layers)
    # How many nets were held to their layers, beside the verdict: an empty
    # violation list over no nets at all would read as a pass.
    result.extra["layer_checked_nets"] = len(_restricted_nets(pcb, class_layers))
    result.extra["layer_violations"] = found
    if not found:
        return result
    work.mkdir(parents=True, exist_ok=True)
    routed = work / f"{pcb.stem}.layer-violations.kicad_pcb"
    shutil.copyfile(pcb, routed)
    board, strays = _strays(pcb, class_layers)
    # Through the s-expression parser, as _trim_dangling removes its stubs and
    # for its reason: removing a track through KiCad 10's binding leaves the
    # process unable to walk the board again.
    drop = {i for i, *_ in strays}
    pcb.write_text(sexpr.dump_top([n for i, n in enumerate(board) if i not in drop]), encoding="utf-8")
    left = layer_violations(pcb, class_layers)
    nets = "; ".join(
        f"{e['net']} (class {e['class']}, allowed {'/'.join(e['allowed'])}: "
        + ", ".join([f"{mm} mm on {layer}" for layer, mm in e["tracks_mm"].items()]
                    + ([f"{e['vias']} via(s)"] if e["vias"] else []))
        + ")" for e in found)
    result.extra["layer_violations_stripped"] = len(drop)
    result.extra["layer_violations_board"] = str(routed)
    result.extra["layer_warning"] = (
        f"LAYER RESTRICTION BROKEN on every attempt: {nets}. The {len(drop)} off-layer track(s) "
        f"and via(s) were removed, so these nets read as open instead of shipping on the wrong "
        f"layer; the board as routed is {routed.name}")
    # A count that drops to zero is checked for what it counts: re-read from
    # disk, nothing the check finds may be left.
    if left:
        result.ok = False
        result.reason = (f"{result.extra['layer_warning']}; but {len(left)} net(s) still stray after "
                         "the strip, so the board is not trusted")
        return result
    # The pour is refilled into the space the stripped copper left, and the
    # board measured again: its open count is now the true one.
    pro = pcb.with_suffix(".kicad_pro")
    kept_pro = work / f"{pcb.stem}.kicad_pro.layer-guard"
    if pro.is_file():
        shutil.copyfile(pro, kept_pro)
    python = autoroute.find_pcbnew_python()
    filled = _fill(python, pcb)
    if kept_pro.is_file():
        shutil.copyfile(kept_pro, pro)  # pcbnew's save rewrites it; see the module docstring
    if filled.returncode != 0:
        result.ok = False
        result.reason = f"{result.extra['layer_warning']}; and pcbnew could not refill the zones: {autoroute._msg(filled)}"
        return result
    measured = autoroute._measure_board(python, pcb)
    if measured is None:
        result.ok = False
        result.reason = f"{result.extra['layer_warning']}; and the stripped board could not be measured"
        return result
    result.unrouted = measured.get("unconnected")
    result.segments = measured.get("segments")
    return result


def route(pcb: Path, *, work_dir: Path, timeout: int = 3600,
          class_layers: dict[str, list[str]] | None = None,
          search: dict | None = None, retry: list[dict] | None = None,
          fanout: list[dict] | None = None, fab: dict | None = None,
          pours: list[dict] | None = None,
          ground_vias: dict | None = None):
    """``_route``, and the board's custom rules written for what it was
    routed to: a part with its own clearance in routing.fanout gets a
    .kicad_dru beside the board saying so, whichever attempt was kept and
    even when none routed, so the next check reads the project's rules.

    ``fab`` is the fab whose rules the project asks for
    (fabrication.design_rules, with the outer copper weight). They go in the
    same file, and what they ask between a track and a pad with a hole is on
    those pads while the board is routed (_holed_pad_clearance).

    ``pours`` is the HDM's board_geometry.pours: copper poured round the
    tracks once they are down (_pour). ``ground_vias`` is
    routing.ground_vias, the ground vias asked for beyond the ones beside
    signal vias and capacitors (_stitch).
    """
    from . import autoroute, fab_rules

    pcb = Path(pcb)
    try:
        asked = fab_rules_for(pcb, fab)
    except (OSError, ValueError) as exc:
        return autoroute.RouteResult(False, str(exc), pcb=str(pcb), extra={"router": "kicad-routing-tools"})
    pad_gap = fab_rules.limit(asked["rules"], "Pad to Trace", "clearance") if asked else None
    ok, _why = available()
    pro = pcb.with_suffix(".kicad_pro")
    project_before = pro.read_bytes() if pro.is_file() else None

    def pads(on: bool) -> str:
        """The fab's pad clearance put on or taken off; what went wrong."""
        kept = pro.read_bytes() if pro.is_file() else None
        done = _holed_pad_clearance(autoroute.find_pcbnew_python(), pcb, pad_gap, on=on)
        if kept is not None:
            pro.write_bytes(kept)
        return "" if done.returncode == 0 else (
            f"pcbnew could not {'give' if on else 'take from'} the through-hole pads the fab's "
            f"clearance: {autoroute._msg(done)}")

    # A route that died with the fab's figure on the pads: off first, by
    # the file it left, even when the project no longer names a fab. Gated
    # on this run's fab, the figure stayed on the board for good once
    # fabrication.design_rules was taken out (Codex, PR #160).
    wrong = pads(False) if ok and pcb.with_suffix(FAB_PADS_SUFFIX).is_file() else ""
    if ok and pad_gap and not wrong:
        wrong = pads(True)
    if wrong:
        return autoroute.RouteResult(False, wrong, pcb=str(pcb), extra={"router": "kicad-routing-tools"})
    try:
        result = _route(pcb, work_dir=work_dir, timeout=timeout, class_layers=class_layers,
                        search=search, retry=retry, fanout=fanout, pours=pours,
                        ground_vias=ground_vias)
    finally:
        left = pads(False) if ok and pad_gap else ""
    if left:
        result.ok = False
        result.reason = f"{result.reason}; and {left}" if result.reason else left
    if not result.attempted:
        return result
    # The project file read again, not assumed: every step above is meant to
    # leave it as it was, and the log now says it did. ``kept`` false is the
    # file beside the board changed while it was routed, so the rules KiCad
    # grades against next are not the project's.
    project_after = pro.read_bytes() if pro.is_file() else None
    result.extra["project_file"] = {"kept": project_after == project_before,
                                    **result.extra.get("project_file", {})}
    if result.ok:
        # An empty list is measured and none; no key is not measured.
        try:
            result.extra["under_width"] = width_shortfalls(pcb)
        except (OSError, ValueError):
            pass
    try:
        written = write_part_rules(pcb, fanout, fab)
    except (OSError, ValueError) as exc:
        written = {"file": pcb.with_suffix(".kicad_dru").name, "written": False, "reason": str(exc)}
    if written:
        result.extra["rules_file"] = written
    return result


def _route(pcb: Path, *, work_dir: Path, timeout: int = 3600,
           class_layers: dict[str, list[str]] | None = None,
           search: dict | None = None, retry: list[dict] | None = None,
           fanout: list[dict] | None = None, pours: list[dict] | None = None,
           ground_vias: dict | None = None):
    """Route ``pcb`` in place with KiCad Routing Tools; the board's own measure.

    ``search`` is routing.search, on every attempt. ``retry`` is
    routing.retry: when a route leaves connections open, the board goes back
    to how it was before routing and is routed again with each entry laid over
    ``search`` in turn, until one leaves nothing open. The first such route is
    kept, or failing that the one with the fewest open, the earliest on a tie.
    Every attempt is in ``extra["attempts"]``, so the report says which
    settings the kept board came from and what the others left.

    The attempts run side by side (``_route_together``), ``BLPL_ROUTE_JOBS``
    of them at once or one per CPU, and are ranked in their own order
    whichever finished first, so the board kept does not depend on the count.

    ``class_layers`` is checked on the result, not only handed to the router
    as a flag: an attempt that leaves a restricted net off its layers ranks
    below every attempt that does not, and when every attempt did, the kept
    board has that copper stripped and the report says so loudly
    (``_enforce_layers``).

    When the board has restricted nets, each setting is routed twice: with
    them on KRT's protection list, then without. Protection stops the plane
    finalize carrying RF onto B.Cu, but it also stops every rip-up that would
    have moved RF to make room, and on ear-tag-bm20 that cost two nets: 3
    open protected against 1 unprotected, whose kept route had RF on F.Cu
    anyway. Neither wins everywhere, so both are tried and the guard above
    ranks them; a clean protected route skips its unprotected twin.
    """
    from . import autoroute

    # Every attempt's settings checked before anything touches the board. A
    # misspelt key found in plan() came after the edge band was drawn, so the
    # error left the band on the board and skipped run_for's report (Codex,
    # PR #95); refused here, the board is as it was and the report says why.
    try:
        for extra in [{}, *(retry or [])]:
            search_args({**(search or {}), **extra})
        check_fanout(fanout)
    except ValueError as exc:
        return autoroute.RouteResult(False, str(exc), pcb=str(pcb), extra={"router": "kicad-routing-tools"})
    pcb = Path(pcb)
    work = Path(work_dir)
    # A route that died with a fine part's pads drawn small: put back here,
    # on the board itself, before it is copied for the attempts. The copies
    # do not carry the file that says what the pads were, so each attempt
    # would shrink them again and restore them to the wrong size (Codex,
    # PR #158).
    ok, _why = available()
    mended = _restore_parts(pcb) if ok else ""
    if mended:
        return autoroute.RouteResult(False, mended, pcb=str(pcb), extra={"router": "kicad-routing-tools"})
    protects = (True, False) if _restricted_nets(pcb, class_layers) else (True,)
    runs = [(extra, protect) for extra in [{}, *(retry or [])] for protect in protects]
    # Named only when the project asks for one: most boards have none.
    poured = {**({"pours": pours} if pours else {}),
              **({"ground_vias": ground_vias} if ground_vias else {})}
    if len(runs) == 1:
        result = _route_once(pcb, work_dir=work, timeout=timeout,
                             class_layers=class_layers, search=search, fanout=fanout, **poured)
        return _enforce_layers(pcb, result, class_layers, work)
    work.mkdir(parents=True, exist_ok=True)
    # Every attempt starts from this, not from the last attempt's copper:
    # routed over, a retry would be finishing someone else's board.
    start = work / f"{pcb.stem}.unrouted.kicad_pcb"
    shutil.copyfile(pcb, start)

    def attempt(i: int, board: Path):
        """Attempt ``i`` routed on ``board``: its result and its strays."""
        extra, protect = runs[i]
        result = _route_once(board, work_dir=board.parent if board != pcb else work, timeout=timeout,
                             class_layers=class_layers, search={**(search or {}), **extra},
                             fanout=fanout, protect=protect, **poured)
        # Measured on the board this attempt left, before anything ranks it:
        # an attempt with a restricted net off its layers loses to every
        # attempt without, however many fewer connections it left open.
        # ear-tag-bm20 kept the attempt that left 9 open over the one that
        # left 10, and the 9 was the one with RF_LRHF on B.Cu.
        strays = layer_violations(board, class_layers) if result.ok else []
        return result, strays

    jobs = _jobs(len(runs))
    routed = _route_together(pcb, start, work, attempt, len(runs), jobs) if jobs > 1 else None
    attempts: list[dict] = []
    best = None
    result = None
    for i, (extra, protect) in enumerate(runs):
        settings = {**(search or {}), **extra}
        if routed is None:
            if i:
                shutil.copyfile(start, pcb)
            board = pcb
            result, strays = attempt(i, board)
        elif routed[i] is None:
            continue  # stopped: an earlier attempt was clean, and the loop ends there
        else:
            board, result, strays = routed[i]
        if not result.attempted:
            _clear_attempts(work, routed)
            return result  # not installed: no setting changes that
        attempts.append({"search": settings, "ok": result.ok, "unrouted": result.unrouted,
                         **({"protected": protect} if len(protects) > 1 else {}),
                         **({"layer_violations": [e["net"] for e in strays]} if strays else {}),
                         **({} if result.ok else {"reason": result.reason})})
        rank = (bool(strays), result.unrouted or 0)
        if result.ok and (best is None or rank < best[3]):
            kept = work / f"{pcb.stem}.attempt{i}.kicad_pcb"
            shutil.copyfile(board, kept)
            best = (kept, result, i, rank)
        if result.ok and not result.unrouted and not strays:
            break
    _clear_attempts(work, routed)
    if best is None:
        # Nothing routed at all: the last failure, with every attempt's reason.
        result.extra["attempts"] = attempts
        return result
    kept, result, i, _ = best
    shutil.copyfile(kept, pcb)
    result.extra["attempts"] = attempts
    result.extra["kept_attempt"] = i
    if routed is not None:
        result.extra["attempt_jobs"] = jobs
    return _enforce_layers(pcb, result, class_layers, work)


def _attempt_dir(work: Path, i: int) -> Path:
    return work / f"attempt{i}"


def _route_together(pcb: Path, start: Path, work: Path, attempt, count: int, jobs: int) -> list:
    """Every attempt routed ``jobs`` at a time; ``(board, result, strays)`` per
    attempt, or None for one stopped because an earlier one was clean.

    The attempts never depended on each other -- each starts from the unrouted
    board -- so what one after another took sixteen minutes on pet-collar's
    eight is the slowest attempt's two. Each gets a directory of its own
    holding the board and its project file under their own names: every step
    rewrites both in place, and the files BLPL keeps beside them (the saved
    project file, the pre-fan-out board) are named after the board. The board
    the caller gave is not touched here at all; the caller ranks the results
    in attempt order, exactly as it does when they come one at a time, so the
    board kept is the same board. The router is deterministic: pet-collar's
    first attempt came out segment for segment the same alone and beside seven
    others.

    One clean attempt stops every later one, since none of them can be kept
    over it. Earlier ones run on: one of those being clean too would win.
    """
    pro = pcb.with_suffix(".kicad_pro")
    stops = [threading.Event() for _ in range(count)]
    out: list = [None] * count

    def one(i: int):
        board = _attempt_dir(work, i) / pcb.name
        if board.parent.exists():
            shutil.rmtree(board.parent)  # a killed run's leftovers are not this attempt's
        board.parent.mkdir(parents=True)
        shutil.copyfile(start, board)
        if pro.is_file():
            shutil.copyfile(pro, board.with_suffix(".kicad_pro"))
        _ATTEMPT.cancel = stops[i]
        try:
            result, strays = attempt(i, board)
        finally:
            _ATTEMPT.cancel = None
        # The report names the board that was routed, and Stage 8 compares
        # that name with the compile it is reviewing.
        result.pcb = str(pcb)
        return board, result, strays

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(one, i): i for i in range(count)}
        try:
            for done in as_completed(futures):
                i = futures[done]
                if done.cancelled():
                    continue
                board, result, strays = done.result()
                if stops[i].is_set():
                    continue  # stopped part-way: its failure is not a finding
                out[i] = (board, result, strays)
                if result.ok and not result.unrouted and not strays:
                    for j in range(i + 1, count):
                        stops[j].set()
                    for future, j in futures.items():
                        if j > i:
                            future.cancel()
        except BaseException:
            # Nothing is left routing behind an error.
            for stop in stops:
                stop.set()
            for future in futures:
                future.cancel()
            raise
    return out


def _clear_attempts(work: Path, routed: list | None) -> None:
    """The per-attempt directories, once the boards worth keeping are copied out."""
    for i in range(len(routed or [])):
        shutil.rmtree(_attempt_dir(work, i), ignore_errors=True)


#: KRT's own record of nets its rip machinery must leave alone, in the
#: ``.kicad_pro`` beside the board (its protected_nets.py, issue #521).
KRT_NAMESPACE = "kicad_routing_tools"
KRT_PROTECTED = "protected_nets"
LAYER_PROTECTION = "layer-restricted (BLPL)"


def _protect_restricted(pcb: Path, class_layers: dict[str, list[str]] | None) -> str | None:
    """Mark every layer-restricted net protected in the project file KRT reads;
    the file's text as it was, to put back, or None when nothing was marked.

    The ``!`` that keeps an RF net out of a later pass does not keep KRT's
    hands off it. On ear-tag-bm20 the final signal pass, which also carries
    GND, ran KRT's in-run plane finalize (#562); its pad repair for C12.2
    ripped the blockers in its way -- VBAT_RAW, LR_NRESET and RF_LRHF, all
    three excluded from that pass -- and reconnected RF_LRHF with that
    pass's layers (F.Cu and B.Cu) and its 0.2 mm width: 22 mm on B.Cu and
    four vias, on a 50 ohm net held to F.Cu. That rip honours KRT's
    protection list and nothing else, so the list is where BLPL says it.
    Protection only stops ripping: a net named exactly in --nets still
    routes in its own pass, which is how every restricted class is routed.
    The guard in ``route`` remains the check; this keeps it from firing.
    """
    restricted = _restricted_nets(pcb, class_layers)
    pro = pcb.with_suffix(".kicad_pro")
    if not restricted or not pro.is_file():
        return None
    text = pro.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except ValueError:
        return None
    ns = data.setdefault(KRT_NAMESPACE, {})
    marked = ns.setdefault(KRT_PROTECTED, {})
    for net in restricted:
        marked.setdefault(net, LAYER_PROTECTION)
    # KRT reads the newer of the project's copy and one on the board by this
    # revision; one past whatever is here keeps the project's copy the winner.
    try:
        ns["records_rev"] = int(ns.get("records_rev") or 0) + 1
    except (TypeError, ValueError):
        ns["records_rev"] = 1
    pro.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return text


def _route_once(pcb: Path, *, work_dir: Path, timeout: int = 3600,
                class_layers: dict[str, list[str]] | None = None,
                search: dict | None = None, fanout: list[dict] | None = None,
                protect: bool = True, pours: list[dict] | None = None,
                ground_vias: dict | None = None):
    """One route of the board, with its layer-restricted nets protected from
    KRT's rip-up while it runs (unless ``protect`` is False) and the project
    file put back after."""
    pcb = Path(pcb)
    original = _protect_restricted(pcb, class_layers) if protect else None
    try:
        return _route_steps(pcb, work_dir=work_dir, timeout=timeout,
                            class_layers=class_layers, search=search, fanout=fanout, pours=pours,
                            ground_vias=ground_vias)
    finally:
        if original is not None:
            pcb.with_suffix(".kicad_pro").write_text(original, encoding="utf-8")


def _route_steps(pcb: Path, *, work_dir: Path, timeout: int = 3600,
                 class_layers: dict[str, list[str]] | None = None,
                 search: dict | None = None, fanout: list[dict] | None = None,
                 pours: list[dict] | None = None,
                 ground_vias: dict | None = None):
    """The route, and whatever it returns, with no part's pads left drawn
    small: a route that stopped half way put them back here."""
    from . import autoroute

    ok, why = available()
    if not ok:
        return autoroute.RouteResult(False, why, attempted=False, pcb=str(pcb))
    pcb = Path(pcb)
    try:
        result = _route_steps_fine(pcb, work_dir=work_dir, timeout=timeout,
                                   class_layers=class_layers, search=search, fanout=fanout,
                                   pours=pours, ground_vias=ground_vias)
    finally:
        left = _restore_parts(pcb)
    if left:
        result.ok = False
        result.reason = f"{result.reason}; and {left}" if result.reason else left
    return result


def _restore_parts(pcb: Path) -> str:
    """Put the fine parts' pads back if they are still drawn small; what
    went wrong, or nothing. The project file with it, as after every pcbnew
    save here."""
    from . import autoroute

    pcb = Path(pcb)
    if not pcb.with_suffix(FINE_PADS_SUFFIX).is_file():
        return ""
    pro = pcb.with_suffix(".kicad_pro")
    kept = pro.read_bytes() if pro.is_file() else None
    back = _part_pads(autoroute.find_pcbnew_python(), pcb, None, shrink=False)
    if kept is not None:
        pro.write_bytes(kept)
    return "" if back.returncode == 0 else f"pcbnew could not put the fine parts' pads back: {autoroute._msg(back)}"


def _route_steps_fine(pcb: Path, *, work_dir: Path, timeout: int = 3600,
                      class_layers: dict[str, list[str]] | None = None,
                      search: dict | None = None, fanout: list[dict] | None = None,
                      pours: list[dict] | None = None,
                      ground_vias: dict | None = None):
    """The route. It may return with a fine part's pads still drawn small;
    the caller puts them back whatever happened here."""
    from . import autoroute

    pcb = Path(pcb)
    pro = pcb.with_suffix(".kicad_pro")
    home = find_home()
    python = autoroute.find_pcbnew_python()
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    kept_pro = work / f"{pcb.stem}.kicad_pro.blpl"
    if pro.is_file():
        shutil.copyfile(pro, kept_pro)

    def restore_pro() -> bool:
        """The project file put back as it was; False when there was none."""
        if kept_pro.is_file():
            shutil.copyfile(kept_pro, pro)
            return True
        return False

    result = autoroute.RouteResult(False, "", pcb=str(pcb), extra={"router": "kicad-routing-tools"})
    log: list[str] = []
    resaved = _resave(python, pcb)
    restore_pro()
    if resaved.returncode != 0:
        result.reason = f"pcbnew could not re-save the board: {autoroute._msg(resaved)}"
        return result
    # A board routed before carries the pour that route added, and read as
    # it stands that is a plane: its layer closed to signals, which is what a
    # pour is there not to do. Off first, whether or not this project still
    # asks for one.
    if _has_pour(pcb):
        unpoured = _pour(python, pcb, [])
        restore_pro()
        if unpoured.returncode != 0:
            result.reason = f"pcbnew could not take the earlier route's pour off: {autoroute._msg(unpoured)}"
            return result
    rules = _board_rules(pro)
    classes, _ = _classes(pro)
    # Parts that may be approached closer than the class allows: their pads
    # drawn that much smaller until the tracks are down (_part_pads). First
    # of all, so the fan-outs and the band see the board the router will.
    fine = fine_parts(fanout, classes.get("Default", {}))
    deltas = {p["ref"]: p["delta"] for p in fine}
    if fine:
        shrunk = _part_pads(python, pcb, fine, shrink=True)
        restore_pro()
        if shrunk.returncode != 0:
            result.reason = f"pcbnew could not draw the fine parts' pads small: {autoroute._msg(shrunk)}"
            return result
        try:
            said = json.loads(((shrunk.stdout or "").strip().splitlines() or ["{}"])[-1])
        except ValueError:
            said = {}
        result.extra["part_clearance"] = [
            {"ref": p["ref"], "clearance": p["clearance"],
             "class_clearance": round(p["clearance"] + p["delta"], 6),
             "pads": (said.get(p["ref"]) or [0, 0])[0],
             **({"sharp_pads": said[p["ref"]][1]} if (said.get(p["ref"]) or [0, 0])[1] else {})}
            for p in fine]
    edge = rules.get("min_copper_edge_clearance")
    band = isinstance(edge, (int, float)) and edge > 0
    if band:
        widest = max([c.get("track_width", 0.2) for c in classes.values()] or [0.2])
        hole = rules.get("min_hole_clearance")
        ring = (hole + widest / 2) if isinstance(hole, (int, float)) and hole > 0 else 0.0
        banded = _edge_band(python, pcb, edge + widest / 2, add=True, hole_ring_mm=ring)
        restore_pro()
        if banded.returncode == 3:
            # The layer is the designer's: route without the band, and say so.
            band = False
            result.extra["edge_band"] = (f"not drawn: {BAND_LAYER} already carries the board's own "
                                         f"drawings ({((banded.stdout or '').strip().splitlines() or ['?'])[-1]}); the router "
                                         "holds the edge rule unaided")
        elif banded.returncode != 0:
            result.reason = f"pcbnew could not draw the edge band: {autoroute._msg(banded)}"
            return result
    refused: list[dict] = []
    steps = plan(pcb, pro, autoroute.plane_layers(pcb), refused=refused, band=band,
                 class_layers=class_layers, search=search, fanout=fanout)
    if refused:
        result.extra["refused"] = refused
    result.extra["steps"] = [" ".join([s["script"], *s["args"]]) for s in steps]
    bands = False
    widest_via = max([c.get("via_diameter", 0.6) for c in classes.values()] or [0.6])
    widest_gap = max([c.get("clearance", 0.2) for c in classes.values()] + [rules.get("min_clearance") or 0.0])

    def unband() -> str:
        if not bands:
            return ""
        off = _via_band_areas(python, pcb, None)
        restore_pro()
        return "" if off.returncode == 0 else f"pcbnew could not remove the via bands: {autoroute._msg(off)}"

    for step in steps:
        if step["script"] == VIA_BANDS:
            rects = via_bands(pcb.read_text(encoding="utf-8"), step["args"],
                              via_mm=widest_via, clearance_mm=widest_gap)
            drawn = _via_band_areas(python, pcb, rects)
            restore_pro()
            bands = True
            if drawn.returncode != 0:
                left = unband()
                result.reason = f"pcbnew could not draw the via bands: {autoroute._msg(drawn)}" + (f"; and {left}" if left else "")
                return result
            result.extra["via_bands"] = len(rects)
            log.append(f"$ via bands beside {', '.join(step['args'])}: {len(rects)} area(s)")
            continue
        if step["script"] == IN_PAD:
            ref, names = step["args"][0], step["args"][1:]
            via_mm, drill_mm = step["via_mm"], step["drill_mm"]
            # In a fine part the via is drawn small as its pad is, and gets
            # its size back with it. Not when that would leave it no ring.
            d = deltas.get(ref, 0.0)
            if d and via_mm - 2 * d > drill_mm - d + 0.02:
                via_mm, drill_mm = round(via_mm - 2 * d, 6), round(drill_mm - d, 6)
            placed = _in_pad_vias(python, pcb, ref, names, via_mm=via_mm, drill_mm=drill_mm)
            restore_pro()
            if placed.returncode != 0:
                left = unband()
                result.reason = (f"pcbnew could not place vias in {ref}'s pads: {autoroute._msg(placed)}"
                                 + (f"; and {left}" if left else ""))
                if band:
                    unbanded = _edge_band(python, pcb, 0, add=False)
                    restore_pro()
                    if unbanded.returncode != 0:
                        result.reason += f"; and pcbnew could not remove the edge band: {autoroute._msg(unbanded)}"
                return result
            # Placed now, and there already: both are vias in this part's pads.
            counts = ((placed.stdout or "").strip().splitlines() or ["0"])[-1].split()
            count = sum(int(c) for c in counts if c.isdigit())
            result.extra.setdefault("fanout", []).append({
                "ref": ref, "escape": "inpad", "escaped": count, "requested": len(names),
                **({"pads": names} if names else {}),
                **({"left": step["left"]} if step.get("left") else {}),
                **({} if names else {"reason": "no enclosed pad of this part takes a via"})})
            log.append(f"$ vias in {ref}'s pads {', '.join(names) or '(none)'}: {' '.join(counts)} (placed, there already)")
            continue
        script = str(home / "py_router" / step["script"])
        target = ([str(pcb), str(pcb)] if step["script"] == "route_planes.py"
                  else [str(pcb), "--output", str(pcb)] if step["script"] == FANOUT
                  else [str(pcb), "-O"])
        if step.get("optional"):
            # A defaulted fan-out (every U part) may meet a part it cannot
            # handle; the board goes back to how it was and the route goes on.
            before = work / f"{pcb.stem}.pre-fanout.kicad_pcb"
            shutil.copyfile(pcb, before)
        proc = _run([sys.executable, script, *target, *step["args"]], timeout)
        put_back = restore_pro()
        shown = f"{(proc.stdout or '')[-4000:]}{(proc.stderr or '')[-2000:]}"
        log.append(f"$ {step['script']} {' '.join(step['args'])}\n{shown}{_notes(shown, put_back)}")
        for write in _project_writes(proc.stdout):
            wrote = result.extra.setdefault("project_file", {"router_wrote": []})["router_wrote"]
            if write not in wrote:
                wrote.append(write)
        if proc.returncode != 0 and step.get("optional"):
            shutil.copyfile(before, pcb)
            ref = step["args"][step["args"].index("--component") + 1]
            result.extra.setdefault("fanout_skipped", []).append(
                {"ref": ref, "reason": f"exited {proc.returncode}: {autoroute._msg(proc)[-300:]}"})
            continue
        if proc.returncode == 0 and step["script"] == FANOUT:
            args = step["args"]
            result.extra.setdefault("fanout", []).append({
                "ref": args[args.index("--component") + 1],
                "escape": args[args.index("--escape-method") + 1],
                **fanout_summary(proc.stdout)})
        if proc.returncode != 0:
            left = unband()
            result.reason = f"{step['script']} exited {proc.returncode}: {autoroute._msg(proc)[-800:]}" + (f"; and {left}" if left else "")
            result.log = "\n".join(log)[-20000:]
            # A failed route still takes its band off: left on, the board
            # carries BLPL's scaffolding as if it were design (Codex, PR #59).
            if band:
                unbanded = _edge_band(python, pcb, 0, add=False)
                restore_pro()
                if unbanded.returncode != 0:
                    result.reason += f"; and pcbnew could not remove the edge band: {autoroute._msg(unbanded)}"
            return result
    result.log = "\n".join(log)[-20000:]
    # Off before the stitching pass: a ground via beside an RF trace is what
    # the band is for, not what it keeps out.
    unbanded_vias = unband()
    if unbanded_vias:
        result.reason = unbanded_vias
        return result
    unbanded = _edge_band(python, pcb, 0, add=False) if band else subprocess.CompletedProcess([], 0, "", "")
    restore_pro()
    if unbanded.returncode != 0:
        result.reason = f"pcbnew could not remove the edge band: {autoroute._msg(unbanded)}"
        return result
    # The tracks are down: the fine parts' pads and vias at their real size
    # again, before a track end is joined to one, a zone filled round one or
    # the board measured.
    restored = _restore_parts(pcb)
    if restored:
        result.reason = restored
        return result
    # Laid narrow to reach a fine part: back to the Default class's width
    # wherever that fits, before the stitching vias take the room.
    default_width = classes.get("Default", {}).get("track_width")
    narrow = narrow_width(fanout, default_width)
    if narrow is not None:
        groups, _ = nets_by_class(pcb, pro)
        gaps = {n: classes[c]["clearance"] for c, ns in groups.items() for n in ns
                if isinstance(classes.get(c, {}).get("clearance"), (int, float))}
        edge_mm = edge if isinstance(edge, (int, float)) else 0.5
        # Not the Default class alone: a power net's tap to a small pad is
        # necked down to the width this route ran at, and on the Arad board
        # that left 110 mm of 0.1 mm track on GND and the supply rails, away
        # from the part the width was for (widened_nets).
        widened = _widen(python, pcb, widened_nets(groups, classes, class_layers, default_width),
                         width_mm=default_width, clearances=gaps,
                         clearance_mm=max([classes.get("Default", {}).get("clearance") or 0.0,
                                           rules.get("min_clearance") or 0.0]),
                         hole_mm=rules.get("min_hole_clearance", 0.25), edge_mm=edge_mm)
        restore_pro()
        if widened.returncode != 0:
            result.reason = f"pcbnew could not widen the narrow tracks: {autoroute._msg(widened)}"
            return result
        try:
            rows = json.loads(((widened.stdout or "").strip().splitlines() or ["[]"])[-1])
        except ValueError:
            rows = []
        result.extra["track_widths"] = {
            "width": default_width, "routed_at": narrow,
            "by_width": [{"width": w, "segments": n, "length_mm": length} for w, n, length in rows]}
    floor = max([v for v in (rules.get("min_clearance"), classes.get("Default", {}).get("clearance"))
                 if isinstance(v, (int, float))] or [0.0])
    snapped = _snap_terminals(python, pcb, floor)
    restore_pro()
    if snapped.returncode != 0:
        result.reason = f"pcbnew could not join track ends to their pads: {autoroute._msg(snapped)}"
        return result
    joined = ((snapped.stdout or "").strip().splitlines() or ["0"])[-1]
    if joined.isdigit() and int(joined):
        result.extra["terminals_joined"] = int(joined)
    # The router leaves its zones unfilled, and an unfilled plane connects
    # nothing: measured as it stands, every plane pad would read as open.
    filled = _fill(python, pcb)
    restore_pro()
    if filled.returncode != 0:
        result.reason = f"pcbnew could not fill the zones: {autoroute._msg(filled)}"
        return result
    trimmed = _trim_dangling(python, pcb)
    restore_pro()
    if trimmed.returncode != 0:
        result.reason = f"pcbnew could not remove dangling track stubs: {autoroute._msg(trimmed)}"
        return result
    stubs = ((trimmed.stdout or "").strip().splitlines() or ["0"])[-1]
    if stubs.isdigit() and int(stubs):
        result.extra["stubs_removed"] = int(stubs)
    # The pours, now that every track is down and before the stitching: a
    # ground via beside a signal via is kept only where it joins two layers,
    # and the pour is the second one on a board with a single ground plane.
    if pours:
        poured = _pour(python, pcb, pours)
        restore_pro()
        if poured.returncode != 0:
            result.reason = f"pcbnew could not pour the copper zones: {autoroute._msg(poured)}"
            return result
        try:
            result.extra["pours"] = json.loads(((poured.stdout or "").strip().splitlines() or ["[]"])[-1])
        except ValueError:
            result.extra["pours"] = []
    # Ground vias beside signal vias and decoupling pads, at the project's own
    # rules: the default class's via and the board's clearances.
    default_class = classes.get("Default", {})
    areas = [{k: p[k] for k in ("net", "via_mm", "polygon")} for p in pours or [] if p.get("via_mm")]
    stitched = _stitch(
        python, pcb,
        via_mm=default_class.get("via_diameter", 0.6), drill_mm=default_class.get("via_drill", 0.3),
        clearance_mm=floor,
        edge_mm=edge if isinstance(edge, (int, float)) else 0.5,
        hole_mm=rules.get("min_hole_clearance", 0.25), hole_to_hole_mm=rules.get("min_hole_to_hole", 0.25),
        ground={**(ground_vias or {}), "areas": areas} if areas else ground_vias)
    restore_pro()
    if stitched.returncode != 0:
        result.reason = f"pcbnew could not place ground stitching vias: {autoroute._msg(stitched)}"
        return result
    counts = ((stitched.stdout or "").strip().splitlines() or ["0 0"])[-1].split()
    if len(counts) == 2 and all(c.isdigit() for c in counts):
        result.extra["stitching_vias"] = {"placed": int(counts[0]), "no_room": int(counts[1])}
    measured = autoroute._measure_board(python, pcb)
    if measured is None:
        result.reason = "the routed board could not be measured"
        return result
    result.unrouted = measured.get("unconnected")
    result.segments = measured.get("segments")
    # KRT finishes normally when it could route nothing and writes the board
    # back unchanged: no track with connections still open is a failed route,
    # as it is for Freerouting (Codex, PR #59). A board needing no track at
    # all is still complete.
    if not result.segments and result.unrouted:
        result.reason = (f"the router finished but the board has no track segments and "
                         f"{result.unrouted} connection(s) still open")
        return result
    result.ok = True
    return result
