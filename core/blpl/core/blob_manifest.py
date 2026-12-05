"""The line git keeps for a file whose bytes are in the bucket.

A folder that holds large files (a library's 3D models, a project's
datasheets) has one ``blobs.json`` at its top: for each file, its path under
the folder, its SHA-256 and its size. That file is small text and is
committed; the files it names are not, and a managed block in the folder's
``.gitignore`` keeps them out. Anyone with the manifest and the bucket can
put every file back where a tool expects it (``pull``), and can tell without
the bucket which are missing or changed (``status``).

The manifest is the record. A file on disk that differs from its entry is
reported, never silently uploaded over the entry or overwritten by it: which
of the two is right is a person's call.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath

from . import blobstore

NAME = "blobs.json"
SCHEMA_VERSION = 1
_BEGIN = "# >>> files kept in blob storage (managed by blpl blobs; see blobs.json)"
_END = "# <<< files kept in blob storage"


# A pointer: a name a BLPL server issued for one file, in place of the file's
# hash. Only that server can turn it back into the hash, and it does so only
# for the project it was issued to. A manifest of hashes lets anyone who learns
# a hash name the file; a manifest of pointers names nothing outside the server
# that wrote it, and the server's record says who registered each one and when.
POINTER = re.compile(r"bp_[A-Za-z0-9_-]{16,64}")


class ManifestError(ValueError):
    pass


def _rel(root: Path, path: Path | str) -> str:
    p = PurePosixPath(str(path).replace("\\", "/"))
    if p.is_absolute():
        try:
            p = PurePosixPath(Path(path).resolve().relative_to(Path(root).resolve()).as_posix())
        except ValueError:
            raise ManifestError(f"{path} is not under {root}") from None
    if ".." in p.parts or not p.parts:
        raise ManifestError(f"{path} is not a path under {root}")
    # And where it really leads (Codex, PR #130): a folder under root that is
    # a link to somewhere else passes the test above, and pull would then
    # write outside root, or add would upload bytes from outside it.
    real_root = Path(root).resolve()
    if not (real_root / p).resolve().is_relative_to(real_root):
        raise ManifestError(f"{path} leads outside {root} through a link")
    return p.as_posix()


def check_entry(entry: dict) -> str:
    """``"sha256"`` or ``"pointer"``: how this entry names its file. Raises for
    one that does neither or both; two names for one file is a question of
    which to believe."""
    if not isinstance(entry, dict):
        raise TypeError("an entry is a table")
    has_hash, has_pointer = "sha256" in entry, "pointer" in entry
    if has_hash == has_pointer:
        raise ValueError("an entry names its file by sha256 or by pointer, one of them")
    if has_pointer:
        if not isinstance(entry["pointer"], str) or not POINTER.fullmatch(entry["pointer"]):
            raise ValueError(f"{entry['pointer']!r} is not a pointer")
        return "pointer"
    blobstore.key_for(entry["sha256"])     # refuses anything that is not a hash
    return "sha256"


def load(root: Path) -> dict[str, dict]:
    """``path -> {"sha256" or "pointer", "size", ...}``; empty when there is
    no manifest."""
    f = Path(root) / NAME
    if not f.is_file():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        files = data["files"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ManifestError(f"{f} is not a blob manifest: {exc}") from exc
    for path, entry in files.items():
        _rel(root, path)
        try:
            check_entry(entry)
        except blobstore.BlobError:
            raise                                # not a hash: said as it always was
        except (ValueError, TypeError) as exc:
            raise ManifestError(f"{f}: {path}: {exc}") from exc
    return files


def save(root: Path, files: dict[str, dict]) -> None:
    """Sorted and one entry per line group, so a diff shows the file that
    changed and nothing else. Also rewrites the folder's ignore block."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    body = {"schema_version": SCHEMA_VERSION, "files": {k: files[k] for k in sorted(files)}}
    (root / NAME).write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _write_ignore(root, sorted(files))


def _write_ignore(root: Path, paths: list[str]) -> None:
    f = root / ".gitignore"
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    if _BEGIN in lines and _END in lines:
        a, z = lines.index(_BEGIN), lines.index(_END)
        lines = lines[:a] + lines[z + 1:]
    while lines and not lines[-1].strip():
        lines.pop()
    if paths:
        if lines:
            lines.append("")
        # Anchored at the folder, and escaped: a name is a literal path here,
        # not a pattern that could take other files out of git with it.
        lines += [_BEGIN, *("/" + _escape(p) for p in paths), _END]
    if lines or f.is_file():
        f.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _escape(path: str) -> str:
    out = path
    for ch in "\\*?[]!#":
        out = out.replace(ch, "\\" + ch)
    return out.replace(" ", "\\ ") if out.endswith(" ") else out


def status(root: Path) -> list[dict]:
    """Each manifest entry against the disk: ``present``, ``missing`` (not on
    disk; ``pull`` will fetch it) or ``changed`` (on disk with other bytes).

    An entry that names its file by pointer is ``pointer`` when the file is
    there and ``pointer_missing`` when it is not: there is no hash here to
    compare with or to fetch by. The server that issued the pointer does both.
    """
    root = Path(root)
    out = []
    for path, entry in sorted(load(root).items()):
        f = root / path
        if "pointer" in entry:
            state = "pointer" if f.is_file() else "pointer_missing"
        elif not f.is_file():
            state = "missing"
        elif f.stat().st_size != entry.get("size") or blobstore.sha256_file(f)[0] != entry["sha256"]:
            state = "changed"
        else:
            state = "present"
        out.append({"path": path, "state": state, **entry})
    return out


def add(cfg: blobstore.Config, root: Path, path: Path | str, **note: str) -> dict:
    """Store one file under ``root`` in the bucket and record it.

    ``note`` is kept with the entry: where the file came from, its licence.
    Returns the entry, with ``uploaded`` saying whether bytes were sent.
    """
    root = Path(root)
    rel = _rel(root, path)
    f = root / rel
    if not f.is_file():
        raise ManifestError(f"{rel} is not a file under {root}")
    stored = blobstore.put_file(cfg, f)
    files = load(root)
    entry = {"sha256": stored["sha256"], "size": stored["size"],
             **{k: v for k, v in note.items() if v}}
    files[rel] = entry
    save(root, files)
    return {**entry, "path": rel, "uploaded": stored["uploaded"]}


def remove(root: Path, path: Path | str) -> bool:
    """Drop the entry. The object stays in the bucket: another folder, or an
    older commit of this one, may name the same bytes."""
    files = load(root)
    rel = _rel(root, path)
    if rel not in files:
        return False
    del files[rel]
    save(root, files)
    return True


def pull(cfg: blobstore.Config, root: Path, cache_dir: Path, *, only: list[str] | None = None) -> dict:
    """Put every missing file in place from the cache or the bucket.

    A file that is there with other bytes is left alone and listed under
    ``changed``: it may be someone's edit not yet recorded.
    """
    root = Path(root)
    fetched, kept, changed, pointers = [], [], [], []
    for row in status(root):
        if only is not None and row["path"] not in only:
            continue
        if row["state"] == "pointer_missing":
            pointers.append(row["path"])
        elif row["state"] in ("present", "pointer"):
            kept.append(row["path"])
        elif row["state"] == "changed":
            changed.append(row["path"])
        else:
            blobstore.materialise(cfg, row["sha256"], root / row["path"], cache_dir)
            fetched.append(row["path"])
    return {"fetched": fetched, "present": kept, "changed": changed, "pointers": pointers}
