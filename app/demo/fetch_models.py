"""Fetch the 3D models the demo board uses, and only those.

KiCad's model library is several gigabytes; one board uses about a dozen files
of it. A model that is not in the library is reported and skipped, because the
board is still right without it and the 3D view says which parts have none.
"""

from __future__ import annotations

import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# The library's tag matching the KiCad release in the image.
TAG = "10.0.0"
BASE = f"https://gitlab.com/kicad/libraries/kicad-packages3D/-/raw/{TAG}/"
MODEL = re.compile(r"\$\{KICAD\d*_3DMODEL_DIR\}/([\w.+-]+\.3dshapes/[\w.,+-]+)")


def main(project: Path, dest: Path) -> int:
    names: set[str] = set()
    for board in project.rglob("*.kicad_pcb"):
        names.update(MODEL.findall(board.read_text(encoding="utf-8")))
    if not names:
        print("fetch_models: no board, or no part on it names a model", file=sys.stderr)
        return 1
    fetched = 0
    for name in sorted(names):
        try:
            with urllib.request.urlopen(BASE + urllib.parse.quote(name), timeout=60) as r:
                body = r.read()
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            print(f"fetch_models: {name}: not in the library")
            continue
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        fetched += 1
    print(f"fetch_models: {fetched} of {len(names)} models")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
