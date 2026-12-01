"""One board's project.yaml: the checks it must pass and the edits that keep it whole.

Two writers change a board's shape — the board panel, through
``PUT /boards/{board}/config``, and the agent, through ``propose_board_shape``
— and both have to agree with Stage 5 about what a valid file is. Stage 5's
``ensure_project_config`` runs three checks: the JSON Schema, then
``board_geometry.from_config``, which catches what a schema cannot say (a
polygon that crosses itself, a corner radius bigger than its edge, a cutout
that is really a notch, dimensions that disagree with the outline), then
``impedance.tags``, which catches a controlled-impedance tag naming a class
that does not exist or asking it for a different target (and, on emit,
``net_class_rules`` naming a class that does not exist, checked here too). The
write path used
to run only the first, so a file the form accepted could still stop the next
build. ``errors`` runs all three, in the same order, so a write refused here is
exactly a load Stage 5 would refuse.
"""

from __future__ import annotations

import copy

import yaml

from blpl.core import board_geometry, impedance
from blpl.core import stage5_emit_yaml_hdm as stage5
from blpl.core import schema as hdm_schema

HEADER = (
    "# Written by BLPL's project settings. Safe to hand-edit — Stage 5\n"
    "# validates this file every time it reads it, against\n"
    "# schemas/project_config.v1.json.\n\n"
)


def errors(config: dict) -> list[str]:
    """Everything Stage 5 would refuse this config for, as messages.

    Geometry is only checked once the schema passes: from_config assumes the
    types the schema guarantees, and reporting a crossing polygon whose points
    are strings would describe a symptom rather than the fault.
    """
    found = [
        ".".join(str(p) for p in e.absolute_path) + ": " + e.message
        for e in sorted(hdm_schema.validator("project_config").iter_errors(config),
                        key=lambda e: list(e.absolute_path))
    ]
    if found:
        return found
    try:
        board_geometry.from_config(config)
    except board_geometry.BoardGeometryError as exc:
        return [str(exc)]
    # Stage 5 checks the tags after the geometry; a file that passed the
    # schema and the outline but named a tag's class wrongly still stopped the
    # next build, and the panel that wrote it had said "Saved".
    try:
        impedance.tags(config)
    except impedance.ImpedanceConfigError as exc:
        return [str(exc)]
    # And the class table, which Stage 5 reads on emit: deleting a class in
    # the panel left a net_class_rules entry naming it, the PUT said "Saved",
    # and the next emit stopped on it (Codex, PR #34).
    try:
        stage5._project_class_rules(config)
    except stage5.NetClassConfigError as exc:
        return [str(exc)]
    return []


def render(config: dict, onto: str | None = None) -> str:
    """``config`` as the text of a project.yaml.

    ``onto`` is the file's text as it is now. Given it, the result is that
    text with the values changed: its comments, its key order and its flow
    style stay. A project.yaml is hand-written as often as not, and its
    comments are where the reasons live (why this clearance, which run a
    retry was added for). Dumped afresh from the parsed values, as every save
    was, one edit in the panel deleted all of them.

    Whatever the route, the text returned parses to exactly ``config``: a
    result that does not is thrown away for the plain dump, since what was
    validated is what must be written.
    """
    if onto is not None:
        try:
            if yaml.safe_load(onto) == config:
                return onto  # nothing changed: not a byte of the file does
        except yaml.YAMLError:
            pass
        kept = _render_onto(onto, config)
        if kept is not None:
            return kept
    return HEADER + yaml.safe_dump(config, sort_keys=False)


def _render_onto(text: str, config: dict) -> str | None:
    """``text`` with its values made ``config``'s, or None when that cannot
    be done faithfully (not a mapping, or the result reads back differently)."""
    import difflib
    import io

    from ruamel.yaml import YAML
    from ruamel.yaml.comments import CommentedMap
    from ruamel.yaml.error import YAMLError

    def attempt(offset: int) -> str | None:
        rt = YAML()
        rt.preserve_quotes = True
        rt.width = 4096  # never re-wrap a long line: that is a diff nobody asked for
        rt.indent(mapping=2, sequence=2 + offset, offset=offset)
        try:
            doc = rt.load(text)
        except YAMLError:
            return None
        if not isinstance(doc, CommentedMap):
            return None
        _sync(doc, config)
        out = io.StringIO()
        rt.dump(doc, out)
        result = out.getvalue()
        try:
            return result if yaml.safe_load(result) == config else None
        except yaml.YAMLError:
            return None

    # A list's dashes sit under their key or two columns in, and the writer
    # has one setting for the whole file. Both are tried and the one that
    # moves fewer lines is kept: on a file that mixes the two, as hand-written
    # ones do, the wrong choice re-indented 250 lines to change one value.
    before = text.splitlines()
    best: tuple[int, str] | None = None
    for offset in (2, 0):
        result = attempt(offset)
        if result is None:
            continue
        moved = sum(1 for line in difflib.ndiff(before, result.splitlines()) if line[:1] in "+-")
        if best is None or moved < best[0]:
            best = (moved, result)
    return best[1] if best else None


def _sync(old, new):
    """Make the round-trip node ``old`` equal ``new``, touching only what
    differs: an untouched key keeps its comment and its spelling."""
    if isinstance(old, dict) and isinstance(new, dict):
        for key in [k for k in old if k not in new]:
            del old[key]
        for key, value in new.items():
            if key in old and _same_kind(old[key], value):
                _sync(old[key], value)
            elif key not in old or old[key] != value:
                old[key] = copy.deepcopy(value)
    elif isinstance(old, list) and isinstance(new, list):
        # Entry by entry over the common length, so a list that gained or
        # lost its last entry keeps the comments on the rest.
        for i in range(min(len(old), len(new))):
            if _same_kind(old[i], new[i]):
                _sync(old[i], new[i])
            elif old[i] != new[i]:
                old[i] = copy.deepcopy(new[i])
        del old[len(new):]
        old.extend(copy.deepcopy(v) for v in new[len(old):])


def _same_kind(a, b) -> bool:
    return (isinstance(a, dict) and isinstance(b, dict)) or (isinstance(a, list) and isinstance(b, list))


def outline_size(outline: dict) -> tuple[float, float]:
    """The width and height ``project.dimensions`` must hold for this outline.

    Measured by core's own shape builder, so a rounded corner or a circle is
    measured the way Stage 5 will measure it rather than by its vertices: a
    rounded polygon's bounding box is smaller than its points', and a
    dimensions value taken from the points is refused at load.
    """
    x0, y0, x1, y1 = board_geometry.shape(
        outline, "boundaries.board_outline", default="origin").bbox
    return (round(x1 - x0, 3), round(y1 - y0, 3))


_UNSET = object()


def with_shape(config: dict, *, outline=_UNSET, cutouts=_UNSET, keepouts=_UNSET) -> dict:
    """``config`` with its board shape replaced, and dimensions made to match.

    Anything not passed is left as it was. A new outline replaces
    ``board_outline`` whole, which is what retires the legacy ``type: rect``
    block ``blpl init`` writes: merged instead, its ``start``/``end`` would sit
    beside a ``shape`` that contradicts them. ``outline=None`` removes the
    outline and leaves the board a rectangle of ``dimensions``.

    Raises ``BoardGeometryError`` if the outline cannot be built, since there
    is then no size to give dimensions.
    """
    out = copy.deepcopy(config)
    boundaries = dict(out.get("boundaries") or {})
    if outline is not _UNSET:
        if outline is None:
            boundaries.pop("board_outline", None)
        else:
            boundaries["board_outline"] = copy.deepcopy(outline)
            w, h = outline_size(outline)
            out["project"] = {**(out.get("project") or {}), "dimensions": [w, h]}
    for key, value in (("cutouts", cutouts), ("keepouts", keepouts)):
        if value is _UNSET:
            continue
        if value:
            boundaries[key] = copy.deepcopy(value)
        else:
            boundaries.pop(key, None)
    if boundaries:
        out["boundaries"] = boundaries
    else:
        out.pop("boundaries", None)
    return out


def with_impedance(config: dict, *, tags=_UNSET, classes=None) -> dict:
    """``config`` with its controlled-impedance tags and class fields changed.

    ``tags`` replaces the ``controlled_impedance`` list when given; an empty
    list removes it. ``classes`` maps a net class to the fields to set on it,
    merged into what is there so a class's clearance and vias survive a new
    width; a field given as None is removed. A class that does not exist is
    created from only what is given — not from Default, because a class
    copied from Default carries Default's width, and that width is the one
    thing Stage 8's ZC-001 exists to say is not an impedance.
    """
    out = copy.deepcopy(config)
    if tags is not _UNSET:
        if tags:
            out["controlled_impedance"] = copy.deepcopy(list(tags))
        else:
            out.pop("controlled_impedance", None)
    if classes:
        net_classes = dict(out.get("net_classes") or {})
        for name, fields in classes.items():
            if fields is None:
                net_classes.pop(name, None)
                continue
            merged = dict(net_classes.get(name) or {})
            for k, v in fields.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = copy.deepcopy(v)
            net_classes[name] = merged
        # A present net_classes must hold Default, and a file that had none
        # gets an empty one rather than a refusal (Codex, PR #34).
        if net_classes and "Default" not in net_classes:
            net_classes = {"Default": {}, **net_classes}
        out["net_classes"] = net_classes
    return out
