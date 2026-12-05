"""Showing a file that blob storage holds and this checkout does not.

A file an upload sent to the bucket is in the uploader's checkout and nowhere
else until a run fetches it: every other member's copy of the project has the
``blobs.json`` that names it and not the file. The tree would then not list
it, and opening it would be a 404 for a file the project plainly has.

So the tree lists what the manifests name, and a file asked for and absent is
read from the bucket. It is served from this process's cache and never
written into the checkout: a checkout is the workspace's to write (and with
workspaces on is not mounted here at all), and a run places the files it
needs itself (sandbox/jobs.py).

Only a pointer this server issued to the project is followed, as on the
worker, and for the reason given there: a hash is a name any member can copy
from another project's manifest into their own.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Callable

from blpl.core import blob_fetch, blob_manifest, blobstore
from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import blob_pointers

ReadText = Callable[[str], "str | None"]


def _files(text: str | None) -> dict[str, dict]:
    """What one manifest names, entry by entry; nothing for a manifest that
    cannot be read. A bad entry is left out and the rest still show: this is
    a view, and the run is what says a manifest is wrong."""
    if not text:
        return {}
    try:
        files = json.loads(text)["files"]
    except (ValueError, KeyError, TypeError):
        return {}
    if not isinstance(files, dict):
        return {}
    out: dict[str, dict] = {}
    for rel, entry in files.items():
        try:
            blob_manifest.check_entry(entry)
        except (ValueError, TypeError, blobstore.BlobError):
            continue
        if isinstance(rel, str) and _clean(rel) == rel:
            out[rel] = entry
    return out


def _clean(path: str) -> str | None:
    """``path`` as a plain relative path, or None for one that is not."""
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/") or any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def _size(entry: dict) -> int:
    """The size a manifest records, or 0 for one that records none it can
    use. Nothing checks it when the manifest is loaded, and a tree that would
    not list because one entry says "unknown" lists nothing at all."""
    size = entry.get("size")
    return size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else 0


def entry_for(read_text: ReadText, path: str) -> dict | None:
    """The manifest entry naming ``path``, from the nearest folder above it
    whose ``blobs.json`` does; None when none does."""
    clean = _clean(path)
    if clean is None:
        return None
    parts = clean.split("/")
    for depth in range(len(parts) - 1, -1, -1):
        folder = "/".join(parts[:depth])
        entry = _files(read_text((folder + "/" if folder else "") + blob_manifest.NAME)).get(
            "/".join(parts[depth:]))
        if entry is not None:
            return entry
    return None


def mark_tree(nodes: list[dict], read_text: ReadText, role: Callable[[Path], str]) -> list[dict]:
    """``nodes`` with every file a manifest names marked ``stored: "bucket"``,
    and one added (``absent``) for each that is named and not here, with the
    folders above it. The size shown for an absent file is the manifest's."""
    by_path = {n["path"]: n for n in nodes}
    added: list[dict] = []
    for node in list(nodes):
        if node["dir"] or node["name"] != blob_manifest.NAME:
            continue
        folder = node["path"].rpartition("/")[0]
        try:
            text = read_text(node["path"])
        except (HTTPException, OSError):
            continue                 # a manifest that cannot be read marks nothing
        for rel, entry in _files(text).items():
            path = (folder + "/" if folder else "") + rel
            have = by_path.get(path)
            if have is not None:
                if not have["dir"]:
                    have["stored"] = "bucket"
                continue
            parts = path.split("/")
            for depth in range(1, len(parts)):
                above = "/".join(parts[:depth])
                if above not in by_path:
                    by_path[above] = {"path": above, "name": parts[depth - 1], "dir": True,
                                      "role": role(Path(above))}
                    added.append(by_path[above])
            by_path[path] = {"path": path, "name": parts[-1], "dir": False, "role": role(Path(path)),
                             "bytes": _size(entry), "stored": "bucket", "absent": True}
            added.append(by_path[path])
    return nodes + added


def cached(session: Session, project_name: str, read_text: ReadText, path: str) -> Path | None:
    """The bucket's copy of ``path``, in this process's cache; None when no
    manifest names it. Raises the HTTP error for one that is named and cannot
    be had, with the reason: that is an answer, where a bare 404 would say
    the project has no such file."""
    entry = entry_for(read_text, path)
    if entry is None:
        return None
    if "pointer" not in entry:
        raise HTTPException(status_code=409, detail=(
            f"{path} is named in blobs.json by its hash, which this server does not follow; "
            "an administrator can register it"))
    sha256 = blob_pointers.resolve(session, project_name, blob_pointers.PROJECT, entry["pointer"])
    if sha256 is None:
        raise HTTPException(status_code=409, detail=(
            f"{path} is named by a pointer this server did not issue to this project"))
    try:
        cfg = blobstore.Config.from_env()
    except blobstore.NotConfigured:
        raise HTTPException(status_code=503, detail=(
            f"{path} is kept in blob storage, which is not configured on this server"))
    try:
        return blobstore.cached(cfg, sha256, blob_fetch.cache_dir())
    except blobstore.BlobError as exc:
        raise HTTPException(status_code=502,
                            detail=f"{path} could not be fetched from blob storage: {exc}")
