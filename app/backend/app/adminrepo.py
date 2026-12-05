"""The record of every change an administrator makes: a git repository.

The admin side changes the installation: who administers it, which hosts
every run may reach, how large an upload may be. Each of those had its own
table of events, readable only through the screen that made the change, and
none could answer "what did this installation's configuration look like in
March" or "what exactly changed in that one edit". A git repository answers
both for free, and it is the form everything else in BLPL already takes:
text that diffs.

It lives at ``<data root>/admin-config`` and holds three files:

``settings.json``
    The settings an administrator changed from the admin side, over the
    deployment's environment. This file is the store: adminconfig reads it.
``network.json``
    The hosts administrators added for every run. A snapshot. The database
    is the store; this is written after each change so the change has a diff.
``admins.json``
    Who was granted the admin role and what each may change. A snapshot, for
    the same reason.

Every commit's author is the administrator who made the change. The
committer is the installation, so a commit made here is distinguishable from
one pushed in from elsewhere.

Nothing here is secret and nothing secret may be written here: the directory
is plain files under the data root and may be given a remote.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

SETTINGS = "settings.json"
NETWORK = "network.json"
ADMINS = "admins.json"
FILES = (SETTINGS, NETWORK, ADMINS)

_COMMITTER = ("BLPL admin interface", "admin-interface@blpl.invalid")
_SHA = re.compile(r"^[0-9a-f]{7,64}$")
# Between the fields of one log record and between records. Neither can
# appear in a subject or an email address.
_FIELD, _RECORD = "\x1f", "\x1e"


class RepoError(RuntimeError):
    """git refused. The message is git's own, which is the useful one."""


def root() -> Path:
    return Path(os.environ.get("BLPL_DATA_ROOT", "/app/data")) / "admin-config"


def _git(*args: str, env: dict[str, str] | None = None) -> str:
    full = {
        # No global or system config: the result must not depend on whose
        # home the server happens to run with, or on a hook someone left.
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", "/"), "LC_ALL": "C",
        **(env or {}),
    }
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", f"safe.directory={root()}",
         "-C", str(root()), *args],
        capture_output=True, text=True, env=full, timeout=30)
    if proc.returncode != 0:
        raise RepoError((proc.stderr or proc.stdout).strip() or f"git {args[0]} failed")
    return proc.stdout


@contextmanager
def _locked():
    """One writer at a time, across processes: the backend may run several
    workers, and two commits racing for the index is an error git reports to
    whichever lost, as a failed change."""
    ensure()
    with open(root() / ".git" / "blpl.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def ensure() -> Path:
    """The repository, created on first use."""
    path = root()
    if not (path / ".git").is_dir():
        path.mkdir(parents=True, exist_ok=True)
        _git("init", "-q", "-b", "main")
    return path


def read(name: str) -> str | None:
    """A file's current text, or None before its first change."""
    if name not in FILES:
        raise ValueError(f"not a file of the admin repository: {name}")
    try:
        return (root() / name).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


def dump(data) -> str:
    """The one spelling of a file here: sorted, indented, newline-ended, so a
    change to one entry is a diff of that entry and nothing else."""
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write(name: str, data, *, by: str, message: str) -> str | None:
    """Write ``data`` to ``name`` and commit it as ``by`` (an email address).

    Returns the new commit, or None when the file already said this: a save
    that changes nothing is not a change and must not appear as one.
    """
    return update(name, lambda _text: (data, message), by=by)


def update(name: str, mutate, *, by: str) -> str | None:
    """Read ``name``, change it and commit, as one step no other writer can
    come between.

    ``mutate`` is given the file's current text (None before its first
    change) and returns ``(data, message)``. It runs under the writer lock:
    a caller that read the file first and wrote a whole new one afterwards
    would let two overlapping saves each start from the same contents, and
    the second would quietly drop what the first had set (Codex, PR #150).

    If the commit fails the file is put back as it was. Readers obey the file,
    so leaving the new one in place would be a change in force that the
    caller is about to be told was not made.
    """
    if name not in FILES:
        raise ValueError(f"not a file of the admin repository: {name}")
    with _locked():
        path = root() / name
        before = path.read_text(encoding="utf-8") if path.is_file() else None
        data, message = mutate(before)
        text = dump(data)
        if before == text and not _git("status", "--porcelain", "--", name).strip():
            return None
        _replace(path, text)
        try:
            _git("add", "--", name)
            if not _git("status", "--porcelain", "--", name).strip():
                return None
            who = (by or "").strip() or "unknown"
            _git("commit", "-q", "-m", message, "--", name, env={
                "GIT_AUTHOR_NAME": who, "GIT_AUTHOR_EMAIL": who,
                "GIT_COMMITTER_NAME": _COMMITTER[0], "GIT_COMMITTER_EMAIL": _COMMITTER[1],
            })
            return _git("rev-parse", "HEAD").strip()
        except Exception:
            if before is None:
                path.unlink(missing_ok=True)
            else:
                _replace(path, before)
            try:
                # The index as well, or the next save would find the failed
                # one staged and commit it under its own message.
                _git("reset", "-q", "--", name)
            except RepoError:
                logger.exception("admin repository: could not unstage %s", name)
            raise


def _replace(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def history(limit: int = 50) -> list[dict]:
    """Commits, newest first, each with the files it touched."""
    if not (root() / ".git").is_dir():
        return []
    limit = max(1, min(500, int(limit)))
    try:
        out = _git("log", f"-n{limit}", "--name-only",
                   f"--format={_RECORD}%H{_FIELD}%an{_FIELD}%cn{_FIELD}%aI{_FIELD}%s")
    except RepoError as exc:
        # A repository with no commit yet has no HEAD to log from.
        if "does not have any commits" in str(exc) or "bad default revision" in str(exc):
            return []
        raise
    commits = []
    for record in out.split(_RECORD)[1:]:
        head, _, rest = record.partition("\n")
        sha, author, committer, at, subject = head.split(_FIELD)
        commits.append({
            "sha": sha, "by": author, "at": at, "summary": subject,
            # False for a commit that did not come from this interface: one
            # pulled in from the repository's remote, or made by hand.
            "made_here": committer == _COMMITTER[0],
            "files": [line for line in rest.splitlines() if line.strip()],
        })
    return commits


def show(sha: str) -> dict:
    """One commit and its diff."""
    if not _SHA.match(sha or ""):
        raise LookupError("not a commit")
    if not (root() / ".git").is_dir():
        raise LookupError("not a commit")
    try:
        head = _git("show", "-s", f"--format=%H{_FIELD}%an{_FIELD}%aI{_FIELD}%B", sha + "^{commit}")
        diff = _git("show", "--format=", "--no-color", "--no-ext-diff", sha + "^{commit}")
    except RepoError:
        raise LookupError("not a commit") from None
    full, author, at, body = head.split(_FIELD, 3)
    return {"sha": full, "by": author, "at": at, "message": body.strip(), "diff": diff}


def files() -> list[dict]:
    """The files as they stand."""
    return [{"name": name, "text": text}
            for name in FILES if (text := read(name)) is not None]
