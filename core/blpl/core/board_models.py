"""The populated board as one STEP file, and which parts have no body in it.

A KiCad board file names a 3D model on each footprint. ``kicad-cli pcb export
step`` turns the board and those models into one assembly, every part where
the layout put it, which a mechanical CAD program opens as it is. Without
that file the route into CAD is to import the KiCad project and get a board
with a coloured box for each part, then replace the boxes by hand; the boxes
are what an enclosure is designed around, so the time went there.

The export is only as complete as the models. A footprint with no model, or
one naming a file that is not there, is left out by kicad-cli with a line on
stderr and a success exit, and the assembly opens looking finished. So this
module also says, part by part, what is missing — read from the board, and
checked against what the exporter itself reported.

A part with no body is not a gap: a fiducial, a test pad, a mounting hole, a
footprint that is only copper. Those are told apart by the footprint's own
attributes (not in the BOM, or board only), the same ones that keep them out
of the assembly files.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..emitter import sexpr

# Where KiCad's own models are when nothing says otherwise: the path its
# packages install to, and where the app's containers mount the library.
DEFAULT_MODEL_DIR = "/usr/share/kicad/3dmodels"

_KICAD_VAR = re.compile(r"\$[{(]KICAD\d*_3DMODEL_DIR[})]")
_PRJ_VAR = re.compile(r"\$[{(]KIPRJMOD[})]")
_ANY_VAR = re.compile(r"\$[{(][A-Za-z0-9_]+[})]")
# kicad-cli swaps a VRML model for a STEP of the same name (--subst-models),
# and a STEP assembly cannot carry VRML at all, so either spelling counts.
_SOLID = (".step", ".stp", ".STEP", ".STP", ".stpZ", ".stpz", ".igs", ".iges")

# The reason line is not always there (seeed_fusion.step_model reads the same
# output for its own package and has seen it without), so it is optional.
_NOT_FOUND = re.compile(r"Could not add 3D model for (\S+?)\.[ \t]*(?:\n[ \t]*File not found: ([^\n]+))?")


def model_dir() -> str:
    for name in ("KICAD10_3DMODEL_DIR", "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR"):
        if os.environ.get(name):
            return os.environ[name]
    return DEFAULT_MODEL_DIR


def resolve(raw: str, pcb_dir: Path, models: str | None = None) -> Path | None:
    """The file a footprint's model path names, or None if it is not there.

    ``${KICADn_3DMODEL_DIR}`` is KiCad's library, ``${KIPRJMOD}`` the board's
    folder, a relative path is relative to the board. Any other variable
    (a vendor's own, from the tool that exported the footprint) cannot be
    resolved by anyone but its author, and is reported as missing.
    """
    path = _KICAD_VAR.sub(models or model_dir(), raw)
    path = _PRJ_VAR.sub(str(pcb_dir), path)
    if _ANY_VAR.search(path):
        return None
    p = Path(path)
    if not p.is_absolute():
        p = pcb_dir / p
    if p.suffix in _SOLID and p.is_file():
        return p
    for ext in _SOLID:
        alt = p.with_suffix(ext)
        if alt.is_file():
            return alt
    return None


def _prop(fp: list, name: str) -> str:
    for c in fp:
        if isinstance(c, list) and c and c[0] == "property" and len(c) > 2 \
                and sexpr.unquote(c[1]) == name:
            return sexpr.unquote(c[2])
    return ""


def _attrs(fp: list) -> set[str]:
    for c in fp:
        if isinstance(c, list) and c and c[0] == "attr":
            return {a for a in c[1:] if isinstance(a, str)}
    return set()


def audit(pcb_path: Path, *, models: str | None = None) -> dict:
    """Every footprint on the board, with whether it has a 3D body.

    ``state`` per part:
      - ``ok``: a model is named and the file is there;
      - ``missing_file``: a model is named and the file is not there;
      - ``no_model``: the footprint names none, and the part has a body;
      - ``none_needed``: the footprint names none, and has no body to show.
    """
    pcb_path = Path(pcb_path)
    top = sexpr.parse(pcb_path.read_text(encoding="utf-8"))
    parts: list[dict] = []
    for fp in top:
        if not (isinstance(fp, list) and fp and fp[0] == "footprint"):
            continue
        ref = _prop(fp, "Reference")
        attrs = _attrs(fp)
        named = [sexpr.unquote(m[1]) for m in fp
                 if isinstance(m, list) and m and m[0] == "model"
                 and len(m) > 1 and isinstance(m[1], str)]
        row = {"ref": ref, "footprint": sexpr.unquote(fp[1]) if len(fp) > 1 else "",
               "value": _prop(fp, "Value"), "model": named[0] if named else None, "file": None}
        if "dnp" in attrs:
            # Before the model is looked at: the export leaves an unpopulated
            # part out (--no-dnp) whether or not its footprint names a model,
            # so it is neither a body present nor a body missing.
            row["state"] = "none_needed"
            row["why"] = "not populated"
        elif named:
            found = next((r for r in (resolve(n, pcb_path.parent, models) for n in named) if r), None)
            row["state"] = "ok" if found else "missing_file"
            row["file"] = str(found) if found else None
        elif attrs & {"exclude_from_bom", "board_only"}:
            row["state"] = "none_needed"
            row["why"] = "copper only: not a part that is bought or placed"
        else:
            row["state"] = "no_model"
        parts.append(row)
    parts.sort(key=lambda r: r["ref"])
    counts = {s: sum(1 for p in parts if p["state"] == s)
              for s in ("ok", "missing_file", "no_model", "none_needed")}
    return {"board": pcb_path.name, "model_dir": models or model_dir(),
            "summary": {"parts": len(parts), **counts}, "parts": parts}


# What turns the plain assembly (board body and parts) into a picture of the
# board: tracks and vias, pads, zones, the inner layers, and the silkscreen
# and solder mask as flat faces. KiCad's own manual calls the copper options
# time consuming, and the file is several times the size, so they are asked
# for and never the default: the enclosure's CAD wants the light one.
_DETAIL = ("--include-tracks", "--include-pads", "--include-zones", "--include-inner-copper",
           "--include-silkscreen", "--include-soldermask")


def export_step(pcb_path: Path, out: Path, *, models: str | None = None,
                origin: tuple[float, float] | None = None, timeout: int = 600,
                detailed: bool = False) -> dict:
    """Write the populated board to ``out`` with kicad-cli.

    ``detailed`` adds the copper, silkscreen and solder mask (``_DETAIL``).

    Returns ``{"ok", "step", "bytes", "left_out": [{"ref", "model"}], "reason"}``.
    ``left_out`` is what the exporter said it could not add: it exits 0 and
    writes a file without those parts, so its stderr is the only record.
    """
    cli = shutil.which("kicad-cli")
    if cli is None:
        return {"ok": False, "skipped": True, "step": None, "bytes": 0, "left_out": [],
                "reason": "kicad-cli not found; the STEP export needs KiCad"}
    pcb_path, out = Path(pcb_path), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # The file of an earlier run must not outlive this one failing: it would
    # sit at the same path and read as the STEP of the current board.
    out.unlink(missing_ok=True)
    where = models or model_dir()
    cmd = [cli, "pcb", "export", "step", "--force", "--subst-models", "--no-dnp",
           *(_DETAIL if detailed else ()),
           *[f"--define-var=KICAD{n}_3DMODEL_DIR={where}" for n in (8, 9, 10)],
           # Where the design's own 0, 0 is on the sheet, so the STEP is
           # measured from the same corner as project.yaml and mech.json.
           # Without it the origin is the corner of the drawing sheet.
           *([f"--user-origin={origin[0]:g}x{origin[1]:g}mm"] if origin else []),
           "--output", str(out), str(pcb_path)]
    # kicad-cli writes its settings under HOME and stops if it cannot.
    env = {**os.environ, "HOME": os.environ.get("HOME") or "/tmp"}
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              check=False, cwd=str(pcb_path.parent), env=env)
    except subprocess.TimeoutExpired:
        return {"ok": False, "skipped": False, "step": None, "bytes": 0, "left_out": [],
                "reason": f"kicad-cli did not finish the STEP export in {timeout} s"}
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    left_out = [{"ref": ref, "model": model.strip() or None}
                for ref, model in _NOT_FOUND.findall(text)]
    # A success exit with no file, or an empty one, is not a STEP.
    size = out.stat().st_size if out.is_file() else 0
    if proc.returncode != 0 or size == 0:
        return {"ok": False, "skipped": False, "step": None, "bytes": 0, "left_out": left_out,
                "reason": (text.strip()[-600:] or f"kicad-cli exited {proc.returncode}")}
    return {"ok": True, "skipped": False, "step": str(out), "bytes": size,
            "left_out": left_out, "reason": ""}


def run(pcb_path: Path, out_step: Path, *, models: str | None = None,
        origin: tuple[float, float] | None = None) -> dict:
    """Audit the board's models and export the STEP; one record of both.

    The two are cross-checked: a part the audit calls ``ok`` that the
    exporter left out is moved to ``missing_file``, because the exporter is
    the one whose opinion ends up in the file.
    """
    report = audit(pcb_path, models=models)
    export = export_step(pcb_path, out_step, models=models, origin=origin)
    dropped = {d["ref"] for d in export["left_out"]}
    for p in report["parts"]:
        if p["state"] == "ok" and p["ref"] in dropped:
            p["state"] = "missing_file"
            p["file"] = None
            p["why"] = "kicad-cli could not add this model to the STEP"
    report["summary"] = {"parts": len(report["parts"]), **{
        s: sum(1 for p in report["parts"] if p["state"] == s)
        for s in ("ok", "missing_file", "no_model", "none_needed")}}
    report["export"] = export
    report["ok"] = bool(export["ok"]) and not (
        report["summary"]["missing_file"] or report["summary"]["no_model"])
    return report
