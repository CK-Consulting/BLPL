"""The schematic as a PDF, one page of it per sheet.

A schematic that does not fit one page is written as several (see
``emitter/sch.py``), and a set of ``.kicad_sch`` files is only readable in
KiCad or a viewer that understands them. The PDF is the same pages for
everyone else: to read on a screen, to print, to attach to a review.
``kicad-cli sch export pdf`` on the root file follows it to every page and
gives each the paper size its sheet declares.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def pdf_name(board: str | None = None) -> str:
    """The PDF's name under ``.pipeline/``, qualified by board like the other
    per-board outputs: two boards compiled into one folder each keep theirs."""
    return "schematic.pdf" if board is None else f"schematic.{board}.pdf"


def export(sch_path: Path, out: Path, *, timeout: int = 300) -> dict:
    """Write the schematic at ``sch_path`` (the root file) to ``out`` as a PDF.

    Returns ``{"ok", "skipped", "pdf", "bytes", "reason"}``. ``skipped`` is
    for a machine with no KiCad, where there is nothing to run; any other
    failure is ``ok: False`` with the reason, for the caller to say out loud.
    """
    # Absolute, because the command runs from the schematic's folder: given
    # out/x.kicad_sch and run from out/, kicad-cli looked for out/out/x.kicad_sch
    # and wrote no PDF on a machine that has KiCad (Codex, PR #137).
    sch_path, out = Path(sch_path).resolve(), Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    # The PDF of an earlier compile must not outlive this one failing, or
    # being skipped: it would sit under the same name and read as the
    # schematic that was just generated.
    out.unlink(missing_ok=True)
    cli = shutil.which("kicad-cli")
    if cli is None:
        return {"ok": False, "skipped": True, "pdf": None, "bytes": 0,
                "reason": "kicad-cli not found; the schematic PDF needs KiCad"}
    # kicad-cli writes its settings under HOME and stops if it cannot.
    env = {**os.environ, "HOME": os.environ.get("HOME") or "/tmp"}
    cmd = [cli, "sch", "export", "pdf", "--output", str(out), str(sch_path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              check=False, cwd=str(sch_path.parent), env=env)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        return {"ok": False, "skipped": False, "pdf": None, "bytes": 0,
                "reason": f"kicad-cli did not finish the schematic PDF in {timeout} s"}
    except OSError as exc:
        return {"ok": False, "skipped": False, "pdf": None, "bytes": 0,
                "reason": f"kicad-cli could not be run: {exc}"}
    # A success exit with no file, or an empty one, is not a PDF.
    size = out.stat().st_size if out.is_file() else 0
    if proc.returncode != 0 or size == 0:
        out.unlink(missing_ok=True)
        text = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return {"ok": False, "skipped": False, "pdf": None, "bytes": 0,
                "reason": text[-600:] or f"kicad-cli exited {proc.returncode}"}
    return {"ok": True, "skipped": False, "pdf": str(out), "bytes": size, "reason": ""}
