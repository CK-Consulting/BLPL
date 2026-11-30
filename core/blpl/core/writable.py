"""Can this process write the project it is about to spend minutes on?

A pipeline run reads its inputs long before it writes its last report. On
pet-collar a ``git pull`` made as root on the host left ``project.yaml`` and
two reports under ``.pipeline/`` owned by root, in a tree the app works in as
an ordinary user. Every stage could read them, so the run compiled the board,
routed it for eighteen minutes, and only then failed, at the line that writes
``autoroute_report.json``; Stage 8 went on to review the previous run's
report as if it were this one's. The answer was knowable in the first second.

What is looked for is narrow on purpose: something **owned by another user**
that this process cannot write. A file its own user made read-only is that
user's decision and is left alone.

A file like that in a directory this process can write is put right without
asking anyone: its bytes are copied to a new file beside it and renamed over
it, so the content, mode and modification time are what they were and the
owner is now us. That
needs no privilege, which is the point: the run has none. A directory cannot
be taken over that way, so it is reported with the command that fixes it.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Report:
    #: Files that were another user's and are now this process's, content unchanged.
    taken_over: list[Path] = field(default_factory=list)
    #: What is still not writable, each with why it could not be put right.
    blocked: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocked


def _foreign(path: Path, st: os.stat_result, uid: int) -> bool:
    need = os.W_OK | os.X_OK if stat.S_ISDIR(st.st_mode) else os.W_OK
    return st.st_uid != uid and not os.access(path, need)


def _read_only(path: Path) -> bool:
    """Whether ``path`` is on a filesystem mounted read-only.

    Asked of the mount, not guessed from the device: the app binds a
    project's ``.git`` read-only over the project in its run containers, and
    a bind of a directory on the same disk has the same ``st_dev`` as what is
    around it (Codex, PR #115).
    """
    try:
        return bool(os.statvfs(path).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def find(project_dir: Path, uid: int | None = None) -> list[Path]:
    """Everything under the project owned by another user that this process
    cannot write, the project directory itself included.

    Symlinks are not followed, and neither another filesystem mounted inside
    the tree nor anything mounted read-only is entered or reported: whoever
    mounted it that way meant it, no stage is going to write there, and no
    change of owner would let one.
    Git's object files are read-only by design, so under ``.git/objects`` only
    the directories are looked at -- one of those owned by root is what makes
    a later commit fail on whichever object happens to hash into it.
    """
    root = Path(project_dir)
    uid = os.geteuid() if uid is None else uid
    try:
        top = root.lstat()
    except OSError:
        return []
    found = [root] if _foreign(root, top, uid) else []
    objects = root / ".git" / "objects"
    for here, dirs, files in os.walk(root, followlinks=False):
        here = Path(here)
        kept = []
        for name in dirs:
            path = here / name
            try:
                st = path.lstat()
            except OSError:
                continue
            if not stat.S_ISDIR(st.st_mode) or st.st_dev != top.st_dev or _read_only(path):
                continue
            kept.append(name)
            if _foreign(path, st, uid):
                found.append(path)
        dirs[:] = kept
        if here == objects or objects in here.parents:
            continue
        for name in files:
            path = here / name
            try:
                st = path.lstat()
            except OSError:
                continue
            # A single file can be a read-only mount too.
            if stat.S_ISREG(st.st_mode) and _foreign(path, st, uid) and not _read_only(path):
                found.append(path)
    return sorted(found)


def _take_over(path: Path) -> str | None:
    """Replace ``path`` with a copy this process owns; why not, or None when done."""
    if not os.access(path.parent, os.W_OK | os.X_OK):
        return "its directory is not writable either"
    if not os.access(path, os.R_OK):
        return "it cannot be read, so it cannot be copied"
    was = path.lstat()
    mode = stat.S_IMODE(was.st_mode)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".blpl-own", dir=path.parent)
    os.close(fd)
    try:
        shutil.copyfile(path, tmp)
        os.chmod(tmp, mode | stat.S_IWUSR)
        # Its times too. The pipeline reads freshness from them: a report
        # older than its board is not that board's (publish._older), and a
        # copy stamped now would turn a stale report into a current one, or
        # a current board into one newer than its reports (Codex, PR #115).
        os.utime(tmp, ns=(was.st_atime_ns, was.st_mtime_ns))
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return str(exc)
    return None


def ensure(project_dir: Path, uid: int | None = None) -> Report:
    """Find what another user owns and this process cannot write; take over
    the files that can be, and report the rest."""
    report = Report()
    for path in find(project_dir, uid):
        if path.is_dir():
            report.blocked.append((path, "a directory can only be given back by its owner or root"))
            continue
        why = _take_over(path)
        if why is None:
            report.taken_over.append(path)
        else:
            report.blocked.append((path, why))
    return report


def describe(project_dir: Path, report: Report, limit: int = 10) -> list[str]:
    """The report as lines for a person, paths relative to the project."""
    root = Path(project_dir)

    def rel(p: Path) -> str:
        return "." if p == root else str(p.relative_to(root))

    lines = []
    if report.taken_over:
        lines.append(f"{len(report.taken_over)} file(s) belonged to another user and could not be written; "
                     "replaced with copies this run owns, content unchanged:")
        lines += [f"  {rel(p)}" for p in report.taken_over[:limit]]
        if len(report.taken_over) > limit:
            lines.append(f"  ... and {len(report.taken_over) - limit} more")
    if report.blocked:
        lines.append(f"{len(report.blocked)} path(s) belong to another user and cannot be written by this run "
                     f"(uid {os.geteuid()}):")
        lines += [f"  {rel(p)} -- {why}" for p, why in report.blocked[:limit]]
        if len(report.blocked) > limit:
            lines.append(f"  ... and {len(report.blocked) - limit} more")
        # In a container this path is the mount's, not the host's: say so.
        lines.append(f"  fix as root, on the project directory (here {root}): "
                     f"chown -R {os.geteuid()}:{os.getegid()} {root}")
    return lines
