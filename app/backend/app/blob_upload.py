"""Keeping an uploaded file in blob storage instead of git.

The uploader asks for it per file. The file goes through quarantine first, as
every upload does, and only one that was released is sent: a held file stays
in ``retrieved/`` and never reaches the bucket. The bytes are then stored
under their hash, the project is issued a pointer for them
(blob_pointers.py), and the ``blobs.json`` of the folder the file landed in
names the file by that pointer, with the folder's ignore block keeping the
file itself out of git (docs/blob-storage.md).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from blpl.core import blob_manifest, blobstore

# The kinds whose released file is the uploaded bytes, whole and alone. A
# symbol or footprint is merged into a library file other parts share, and a
# bundle is many files, each of which would need its own answer.
STORABLE = frozenset({"datasheet", "reference", "3d_model"})


def manifest_for(path: str) -> tuple[str, str]:
    """(the folder whose blobs.json names ``path``, the path within it). The
    project's top-level folder: one manifest for ``libraries/``, one for
    ``datasheets/``, as the command line lays them out."""
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return "", path
    return parts[0], "/".join(parts[1:])


def put(cfg: blobstore.Config, data: bytes) -> dict:
    """Store ``data`` under its hash; ``{"sha256", "size", "uploaded"}``."""
    with tempfile.TemporaryDirectory(prefix="blpl-blob-") as tmp:
        f = Path(tmp) / "upload"
        f.write_bytes(data)
        return blobstore.put_file(cfg, f)


def rewrite(manifest: str | None, ignore: str | None, rel: str, entry: dict) -> tuple[str, str]:
    """The folder's ``blobs.json`` and ``.gitignore`` with ``rel`` named by
    ``entry``, from what they hold now (None: no such file). Written by core's
    own code, in a scratch folder, so the two files are exactly what
    ``blpl blobs add`` would have left."""
    with tempfile.TemporaryDirectory(prefix="blpl-blob-") as tmp:
        root = Path(tmp)
        if manifest is not None:
            (root / blob_manifest.NAME).write_text(manifest, encoding="utf-8")
        if ignore is not None:
            (root / ".gitignore").write_text(ignore, encoding="utf-8")
        files = blob_manifest.load(root)
        files[rel] = entry
        blob_manifest.save(root, files)
        return ((root / blob_manifest.NAME).read_text(encoding="utf-8"),
                (root / ".gitignore").read_text(encoding="utf-8"))
