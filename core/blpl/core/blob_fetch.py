"""Before a run: put back the files a ``blobs.json`` names and the disk lacks.

A project whose STEP models are in the bucket (see ``blobstore``) is cloned
without them. Stage 8 then exports a board with no bodies and says each model
file is missing, which is true and useless: the file exists, one request away.
So a command that works on a project first looks for every ``blobs.json`` in
it and in the shared library, and fetches what is listed and absent.

Three things this is careful about.

**It only fetches what is missing.** A file that is there is not hashed and
not replaced, whatever its bytes: telling a person their copy differs from the
manifest is ``blpl blobs status``'s job, and hashing a library of models
before every stage would cost more than the stage.

**It never reports a file as there when it is not.** No store configured, a
network error, bytes that do not match their hash: each leaves the file
absent, names it, and lets the run go on. A stage that needed the file says so
in its own terms (Stage 8 lists the part as having no body, with the reason
from here beside it).

**It does not follow links.** The app runs this in its worker, outside the
sandbox a run gets, on a tree the project's members control. A ``blobs.json``
that is a link to another project's, or a folder that is a link to somewhere
the worker can write, would turn the fetch into a way to read or overwrite
what the member cannot. Every folder on the way to a file is opened without
following links, and the file is written and moved into place relative to that
open folder, so a link swapped in while this runs is refused, not followed.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping

from . import blob_manifest, blobstore

# Set by a caller that has already done the fetch for this command (the app's
# worker, which holds the bucket's credentials so that the sandboxed run does
# not have to): the report, as JSON. A command that finds it does not fetch
# again and does not say the store is unconfigured, which inside the sandbox
# it always is.
REPORT_ENV = "BLPL_BLOB_FETCH_REPORT"

# How far down a project a blobs.json is looked for, and how many are read.
# A manifest sits at the top of the folder it describes (libraries/, a
# datasheets folder); nothing puts one deeper than this.
_MAX_DEPTH = 3
_MAX_MANIFESTS = 50
# Fetched files are not inputs anyone committed, and other tools' state is
# not ours to walk: .git, .pipeline, a member's worktrees.
_SKIP_DIRS = {"retrieved", "node_modules", "__pycache__"}
# What a report carried through the environment may name before it says
# "and N more": an environment block is not the place for a thousand paths.
_ENV_NAMES = 40

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_SAFE = bool(_NOFOLLOW and _DIRECTORY and os.open in os.supports_dir_fd
             and os.rename in os.supports_dir_fd and os.stat in os.supports_dir_fd)

_last: dict | None = None


# Asked before each file: yes means fetch and write nothing more.
Stop = Callable[[], bool] | None


class _Refused(Exception):
    """A path that is not what a manifest may name: a link, or not a folder."""


def cache_dir(env: Mapping[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    return Path(e.get("BLPL_BLOB_CACHE") or Path.home() / ".cache" / "blpl" / "blobs")


# --- folders, opened without following links -----------------------------------


def _open_dir(base_fd: int | None, name: str, *, create: bool = False) -> int:
    flags = os.O_RDONLY | _DIRECTORY | _NOFOLLOW
    try:
        return os.open(name, flags, dir_fd=base_fd)
    except FileNotFoundError:
        if not create:
            raise
        try:
            os.mkdir(name, dir_fd=base_fd)
        except FileExistsError:
            pass
        return os.open(name, flags, dir_fd=base_fd)
    except OSError as exc:
        # ELOOP for a link, ENOTDIR for a file where a folder was expected.
        raise _Refused(f"{name} is a link or not a folder") from exc


def _descend(root_fd: int, parts: tuple[str, ...], *, create: bool = False) -> int:
    """The folder ``parts`` below ``root_fd``, each step refusing a link.
    The caller closes what is returned (never ``root_fd`` itself)."""
    fd = os.dup(root_fd)
    try:
        for part in parts:
            nxt = _open_dir(fd, part, create=create)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def _is_file(dir_fd: int, name: str) -> bool | None:
    """True for a regular file, False for nothing there, None for anything
    else (a link, a folder): something a fetch must not replace."""
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return True if stat.S_ISREG(st.st_mode) else None


def _read_manifest(dir_fd: int) -> dict[str, dict]:
    try:
        fd = os.open(blob_manifest.NAME, os.O_RDONLY | _NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise _Refused(f"{blob_manifest.NAME} is a link") from exc
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise _Refused(f"{blob_manifest.NAME} is not a file")
        raw = f.read()
    try:
        files = json.loads(raw.decode("utf-8"))["files"]
        if not isinstance(files, dict):
            raise TypeError("files is not a table")
        for path, entry in files.items():
            _parts(path)
            blob_manifest.check_entry(entry)
    except (ValueError, KeyError, TypeError, blobstore.BlobError) as exc:
        raise blob_manifest.ManifestError(f"not a blob manifest: {exc}") from exc
    return files


def _parts(path: str) -> tuple[str, ...]:
    p = PurePosixPath(str(path).replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(x in ("..", ".", "") for x in p.parts):
        raise ValueError(f"{path!r} is not a path under the manifest's folder")
    return p.parts


def _place(dir_fd: int, name: str, src: Path) -> bool:
    """Copy ``src`` to ``name`` in the open folder: written beside it under a
    temporary name and published whole. False when something appeared at
    ``name`` while the bytes were coming, which is left as it is.

    Published by a hard link, not a rename: a rename replaces whatever is
    there, and a download is long enough for someone to put their own file at
    the path meanwhile (Codex, PR #136). Where the filesystem has no hard
    links the rename is what is left, after one more look.
    """
    tmp = f".{name}.{os.getpid()}.part"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o644, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
            shutil.copyfileobj(inp, out, 1024 * 1024)
        try:
            os.link(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except FileExistsError:
            return False
        except OSError:
            if _is_file(dir_fd, name) is not False:
                return False
            os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        return True
    finally:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass


# --- which folders carry a manifest --------------------------------------------


def manifest_dirs(root: Path) -> list[str]:
    """Folders under ``root`` (and ``root`` itself, as ``""``) holding a
    ``blobs.json``, as paths relative to it. Links are not walked into."""
    root = Path(root)
    found: list[str] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack and len(found) < _MAX_MANIFESTS:
        here, depth = stack.pop()
        try:
            entries = sorted(os.scandir(here), key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            try:
                if e.name == blob_manifest.NAME and e.is_file(follow_symlinks=False):
                    found.append("" if here == root else here.relative_to(root).as_posix())
                elif (depth < _MAX_DEPTH and e.is_dir(follow_symlinks=False)
                      and not e.name.startswith(".") and e.name not in _SKIP_DIRS):
                    stack.append((Path(e.path), depth + 1))
            except OSError:
                continue
    return sorted(found)


# --- the fetch -----------------------------------------------------------------


def _empty(configured: bool) -> dict:
    return {"configured": configured, "fetched": [], "failed": [], "not_fetched": []}


# What turns a pointer into a hash: (scope, pointer) -> sha256, or None for a
# pointer it does not know in that scope. ``scope`` is "project" or "library".
Resolve = Callable[[str, str], "str | None"]


class _Names:
    """How entries are turned into the hash to fetch, for one fetch.

    ``pointers_only`` is a server's rule: there, an entry that names a file by
    its hash is refused, because anyone who learns a hash could otherwise write
    it into their own project and be handed the file.
    """

    def __init__(self, resolve: Resolve | None, pointers_only: bool) -> None:
        self.resolve, self.pointers_only = resolve, pointers_only

    def sha256(self, entry: dict, scope: str) -> str:
        if "pointer" not in entry:
            if self.pointers_only:
                raise _Refused(
                    "named by its hash; on this server a file is named by a pointer the "
                    "server issued. An administrator can register it for this project")
            return entry["sha256"]
        if self.resolve is None:
            raise _Refused("named by a pointer, which only the server that issued it can resolve")
        found = self.resolve(scope, entry["pointer"])
        if not found:
            where = "the shared library" if scope == "library" else "this project"
            raise _Refused(f"pointer {entry['pointer']} was not issued for {where}")
        blobstore.key_for(found)
        return found


def _one_file(cfg: blobstore.Config | None, folder_fd: int, parts: tuple[str, ...],
              entry: dict, names: _Names, scope: str, cache: Path) -> str:
    """Fetch one entry if it is absent. Returns the list it belongs in
    (``fetched`` or ``not_fetched``), or ``""`` for a file already there."""
    try:
        parent: int | None = _descend(folder_fd, parts[:-1])
    except FileNotFoundError:
        parent = None
    try:
        there = False if parent is None else _is_file(parent, parts[-1])
        if there:
            return ""
        if there is None:
            raise _Refused("something that is not a file is at this path; left alone")
        if cfg is None:
            return "not_fetched"
        # Into the cache first: a folder is only made for a file that came.
        src = blobstore.cached(cfg, names.sha256(entry, scope), cache)
        if parent is None:
            parent = _descend(folder_fd, parts[:-1], create=True)
        # A file that appeared meanwhile is a file that is there.
        return "fetched" if _place(parent, parts[-1], src) else ""
    finally:
        if parent is not None:
            os.close(parent)


def _fetch_folder(report: dict, cfg: blobstore.Config | None, root: Path, rel: str,
                  label: str, cache: Path, names: _Names, stop: Stop = None) -> None:
    scope = "library" if label else "project"

    def name(path: str) -> str:
        return label + (f"{rel}/{path}" if rel else path)

    try:
        root_fd = os.open(root, os.O_RDONLY | _DIRECTORY)
    except OSError as exc:
        report["failed"].append({"path": name(blob_manifest.NAME), "error": str(exc)})
        return
    folder_fd = None
    try:
        folder_fd = _descend(root_fd, PurePosixPath(rel).parts if rel else ())
        files = _read_manifest(folder_fd)
        for path in sorted(files):
            if stop is not None and stop():
                report["stopped"] = True
                break
            try:
                state = _one_file(cfg, folder_fd, _parts(path), files[path], names, scope, cache)
            except (_Refused, blobstore.BlobError, OSError) as exc:
                report["failed"].append({"path": name(path), "error": str(exc)})
                continue
            if state:
                report[state].append(name(path))
    except (_Refused, blob_manifest.ManifestError, ValueError, OSError) as exc:
        report["failed"].append({"path": name(blob_manifest.NAME), "error": str(exc)})
    finally:
        if folder_fd is not None:
            os.close(folder_fd)
        os.close(root_fd)


def _fetch_folder_plain(report: dict, cfg: blobstore.Config | None, root: Path, rel: str,
                        label: str, cache: Path, names: _Names, stop: Stop = None) -> None:
    """Where folders cannot be opened link-safely (Windows): the manifest's
    own checks, which resolve each path and refuse one that leaves the folder."""
    folder = root / rel if rel else root

    def name(path: str) -> str:
        return label + (f"{rel}/{path}" if rel else path)

    try:
        files = blob_manifest.load(folder)
    except (blob_manifest.ManifestError, OSError) as exc:
        report["failed"].append({"path": name(blob_manifest.NAME), "error": str(exc)})
        return
    for path in sorted(files):
        if stop is not None and stop():
            report["stopped"] = True
            break
        dest = folder / path
        if dest.is_file():
            continue
        if cfg is None:
            report["not_fetched"].append(name(path))
            continue
        try:
            sha = names.sha256(files[path], "library" if label else "project")
            blobstore.materialise(cfg, sha, dest, cache)
            report["fetched"].append(name(path))
        except (_Refused, blobstore.BlobError, OSError) as exc:
            report["failed"].append({"path": name(path), "error": str(exc)})


def fetch_missing(project_dir: Path, *, modules_root: Path | str | None = None,
                  env: Mapping[str, str] | None = None, stop: Stop = None,
                  resolve: Resolve | None = None, pointers_only: bool = False) -> dict:
    """Fetch every file a ``blobs.json`` names that is not on disk, in the
    project and in the shared library. Never raises for a file it could not
    get: the report says which, and why.

    ``fetched``: put in place now. ``failed``: asked for and not got (the
    error beside it). ``not_fetched``: absent, and no store is configured to
    ask. Project files are named by their path in the project, the shared
    library's with ``shared library: `` in front.

    ``stop`` is asked before each file. Once it answers yes nothing more is
    fetched or written and the report carries ``stopped``: whoever cancelled
    can wait for this to return and know the folders are no longer being
    written to. A request already on its way is finished first.

    ``resolve`` turns an entry's pointer into its hash; without it a pointer
    entry fails with the reason. ``pointers_only`` refuses entries that name a
    file by hash (see ``_Names``).
    """
    e = os.environ if env is None else env
    try:
        cfg: blobstore.Config | None = blobstore.Config.from_env(dict(e))
    except blobstore.NotConfigured:
        cfg = None
    report = _empty(cfg is not None)
    cache = cache_dir(e)
    one = _fetch_folder if _SAFE else _fetch_folder_plain
    names = _Names(resolve, pointers_only)
    roots = [(Path(project_dir), "")]
    if modules_root and Path(modules_root).is_dir():
        roots.append((Path(modules_root), "shared library: "))
    for root, label in roots:
        for rel in manifest_dirs(root):
            if report.get("stopped") or (stop is not None and stop()):
                report["stopped"] = True
                break
            one(report, cfg, root, rel, label, cache, names, stop)
    remember(report)
    return report


# --- saying what happened ------------------------------------------------------


def lines(report: dict) -> list[str]:
    """The run log's account of a fetch. Nothing when there was nothing to do:
    a project with no blobs.json is not told about a store it does not use."""
    out = [f"blobs: fetched {p}" for p in report.get("fetched", [])]
    out += [f"blobs: could not fetch {f['path']}: {f['error']}" for f in report.get("failed", [])]
    missing = report.get("not_fetched", [])
    if missing:
        out.append(
            f"blobs: {len(missing)} file(s) named in {blob_manifest.NAME} are not on disk and "
            "blob storage is not configured here, so they were not fetched: "
            + ", ".join(missing[:10]) + (f", and {len(missing) - 10} more" if len(missing) > 10 else ""))
    more = sum(int(report.get(k, 0) or 0) for k in ("more_fetched", "more_failed", "more_not_fetched"))
    if more:
        out.append(f"blobs: and {more} more file(s) not listed here")
    return out


def has_news(report: dict | None) -> bool:
    return bool(report and (report.get("fetched") or report.get("failed") or report.get("not_fetched")))


def to_env(report: dict) -> str:
    """The report, short enough to hand a run through its environment."""
    out: dict = {"configured": bool(report.get("configured"))}
    for key in ("fetched", "failed", "not_fetched"):
        rows = list(report.get(key, []))
        out[key] = rows[:_ENV_NAMES]
        if len(rows) > _ENV_NAMES:
            out[f"more_{key}"] = len(rows) - _ENV_NAMES
    return json.dumps(out, separators=(",", ":"))


def from_env(env: Mapping[str, str] | None = None) -> dict | None:
    """The report a caller left for this command, or None if it left none (or
    left something that is not one: then this command does its own fetch)."""
    raw = (os.environ if env is None else env).get(REPORT_ENV, "")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not all(
            isinstance(data.get(k, []), list) for k in ("fetched", "failed", "not_fetched")):
        return None
    report = {**_empty(bool(data.get("configured"))), **data}
    report["failed"] = [f for f in report["failed"]
                        if isinstance(f, dict) and "path" in f and "error" in f]
    remember(report)
    return report


def remember(report: dict | None) -> None:
    global _last
    _last = report


def last() -> dict | None:
    """This command's fetch report, for a stage that wants to say why a file
    it needed is not there."""
    return _last


def reason_for(filename: str) -> str:
    """Why the file with this name is absent, if the fetch knows: it was
    asked for and not got, or there was no store to ask. Matched on the file's
    name, which is all a footprint's model path and a manifest entry share."""
    report = _last or {}
    want = PurePosixPath(str(filename).replace("\\", "/")).name
    if not want:
        return ""
    for f in report.get("failed", []):
        if PurePosixPath(f["path"]).name == want:
            return f"in {blob_manifest.NAME} but not fetched: {f['error']}"
    for p in report.get("not_fetched", []):
        if PurePosixPath(p).name == want:
            return f"in {blob_manifest.NAME} but not fetched: blob storage is not configured"
    return ""
