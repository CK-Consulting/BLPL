"""Which run wrote which pipeline files.

Until this, nothing did. The reports in ``.pipeline/`` have fixed names and
are overwritten by every run, the KiCad files carry a timestamp, and the only
thing joining a run to its outputs was the ``wrote ...`` lines in a log held
outside the project. So the app could list eighty files newest-first and say
nothing about which belonged together, and a person looking for "the DRC
report from the run I just did" had to read file times.

A manifest is one small JSON file per run, ``.pipeline/runs/<run-id>.json``.
It is made by looking, not by asking each stage what it wrote: the directory
is listed before a step and after, and whatever is new or changed is that
step's output. Forty call sites that each had to remember to report a file
would drift from the truth the first time someone added a forty-first; a
directory listing cannot.

What a manifest does **not** do is keep the files. A fixed-name report named
in an old manifest has since been overwritten by a newer run, and each entry
records the size and time it had (to the nanosecond) so a reader can tell: if
the file on disk differs from the entry, it is no longer that run's.
"""

from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 1

# The app's worker exports the id of the run it is executing, so the manifest
# and the run's row in the app are the same run. From a shell there is none,
# and the run is named for when it started.
RUN_ID_ENV = "BLPL_RUN_ID"

_RUNS_DIR = "runs"

# Not outputs: the manifests themselves, and the rotated copies of old boards
# that /design falls back to. Listing either as "written by this run" would be
# true of the first and noise for the second.
_SKIP_TOP = {_RUNS_DIR, "archive"}

# Manifests are small, but a project is run thousands of times. The newest
# this many are kept; the files they name are untouched either way.
KEEP = 200

_SAFE_ID = re.compile(r"[^A-Za-z0-9._-]+")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def runs_dir(project_dir: Path) -> Path:
    return Path(project_dir) / ".pipeline" / _RUNS_DIR


def snapshot(pipeline_dir: Path) -> dict[str, tuple[int, int]]:
    """Every file under ``.pipeline/`` as ``relative path -> (mtime_ns, size)``."""
    out: dict[str, tuple[int, int]] = {}
    root = Path(pipeline_dir)
    if not root.is_dir():
        return out
    stack = [root]
    while stack:
        here = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for e in entries:
            # Dot folders are other tools' own state: KiCad keeps a git
            # repository of local history in .history/, thousands of files
            # that are nobody's output.
            if e.name.startswith(".") or (here == root and e.name in _SKIP_TOP):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(Path(e.path))
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    out[Path(e.path).relative_to(root).as_posix()] = (st.st_mtime_ns, st.st_size)
            except OSError:
                # A file a stage deleted between the listing and the stat.
                continue
    return out


def changed(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[dict]:
    """Files that are new or different in ``after``, oldest write first."""
    # mtime_ns beside the readable time: a report rewritten within the same
    # second at the same size is a different file, and a reader comparing an
    # entry with the file on disk can only tell from the nanoseconds.
    rows = [
        {"path": path, "size": size, "modified": _stamp(mtime), "mtime_ns": mtime}
        for path, (mtime, size) in after.items()
        if before.get(path) != (mtime, size)
    ]
    rows.sort(key=lambda r: (r["mtime_ns"], r["path"]))
    return rows


class Recorder:
    """Records one run's steps and the files each wrote.

    The manifest is rewritten after every step, not once at the end: a run the
    app cancels is killed, and the stages it finished are exactly what someone
    then wants to look at.
    """

    def __init__(
        self,
        project_dir: Path,
        *,
        command: str,
        board: str | None = None,
        run_id: str | None = None,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.pipeline = self.project_dir / ".pipeline"
        started = _now()
        given = run_id if run_id is not None else os.environ.get(RUN_ID_ENV, "")
        given = _SAFE_ID.sub("-", given).strip("-.")
        # A shell run has no id to be given. The time it started names it, with
        # the process id so two started in the same second stay apart.
        self.run_id = given or f"cli-{started.replace(':', '').replace('-', '')}-{os.getpid()}"
        self.from_app = bool(given)
        self.record: dict = {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "source": "app" if self.from_app else "cli",
            "command": command,
            "board": board,
            "started": started,
            "ended": None,
            "exit_code": None,
            "steps": [],
        }
        self._before = snapshot(self.pipeline)

    @property
    def path(self) -> Path:
        return runs_dir(self.project_dir) / f"{self.run_id}.json"

    @contextmanager
    def step(self, name: str, *, board: str | None = None) -> Iterator[dict]:
        """One stage of the run. Set ``entry["exit_code"]`` inside the block."""
        entry: dict = {"step": name, "board": board, "started": _now(), "ended": None,
                       "exit_code": None, "files": []}
        try:
            yield entry
        finally:
            after = snapshot(self.pipeline)
            entry["files"] = changed(self._before, after)
            entry["ended"] = _now()
            self._before = after
            self.record["steps"].append(entry)
            self._write()

    def finish(self, exit_code: int | None, *, leftover_step: str | None = None) -> None:
        """Close the run. Files written outside any step are filed under
        ``leftover_step`` (the command itself), so nothing a run wrote is
        missing from its manifest because no step claimed it."""
        after = snapshot(self.pipeline)
        rest = changed(self._before, after)
        self._before = after
        if rest:
            self.record["steps"].append({
                "step": leftover_step or self.record["command"], "board": self.record["board"],
                "started": self.record["started"], "ended": _now(),
                "exit_code": exit_code, "files": rest,
            })
        self.record["ended"] = _now()
        self.record["exit_code"] = exit_code
        self._write()

    def _write(self) -> None:
        # A run that has written nothing has nothing to say: `blpl doctor` and
        # `blpl skills list` go through the same entry point as a stage.
        if not any(s["files"] for s in self.record["steps"]):
            return
        try:
            d = runs_dir(self.project_dir)
            d.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.record, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            _prune(d)
        except OSError:
            # The manifest describes the run; it must never be why one fails.
            # A read-only project is refused by the stages themselves, with a
            # message about the project, not about this file.
            pass


def _prune(directory: Path, keep: int = KEEP) -> None:
    files = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime)
    for old in files[:-keep] if len(files) > keep else []:
        try:
            old.unlink()
        except OSError:
            pass


def load_all(project_dir: Path) -> list[dict]:
    """Every readable manifest, newest run first. A file that does not parse
    is skipped: one damaged manifest must not hide the others."""
    out: list[dict] = []
    d = runs_dir(project_dir)
    if not d.is_dir():
        return out
    for p in d.glob("*.json"):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("steps"), list) and rec.get("run_id"):
            out.append(rec)
    out.sort(key=lambda r: str(r.get("started") or ""), reverse=True)
    return out


# The generated board, under .pipeline/. Stage 6 writes a new one and the
# router (6a) rewrites it; every later stage, the review panel and a person's
# review read what those left.
_BOARD_SUFFIX = ".kicad_pcb"


def brief(manifest: dict) -> dict:
    """A run as something to point at: its id and when it started."""
    return {"run_id": str(manifest.get("run_id")), "started": manifest.get("started"),
            "command": manifest.get("command"), "source": manifest.get("source") or "cli"}


def latest_build(
    manifests: list[dict], *, boards: list[str] | tuple[str, ...] = (), board: str | None = None,
) -> dict | None:
    """The newest run that generated or routed a board, as ``brief`` gives it.

    This is the run a review is about. A report written before it describes a
    board that has since been replaced, whatever the report's own date says,
    and "which run is this from" is the question a reader can answer from the
    run list, where a commit hash is not shown at all.

    The evidence is the board file itself, written or rewritten by the run.
    A report from Stage 6 or the router is not evidence: the router writes
    ``autoroute_report.json`` when it was skipped for want of a router too,
    having touched nothing, and counting that would call every review stale
    after a run that changed no board. Its working copies under
    ``autoroute/`` are not the board either.

    ``manifests`` is what ``load_all`` returns. ``boards`` is the project's
    board names, to read a board out of a file's name; ``board`` narrows to
    one of them, and None means any board. A run that only checked or
    reviewed (Stage 7, Stage 8, a panel) built nothing and is not one.
    """
    from . import artifact_catalog

    for man in sorted(manifests, key=lambda r: str(r.get("started") or ""), reverse=True):
        for step in man.get("steps") or []:
            for f in step.get("files") or []:
                path = f.get("path")
                if not isinstance(path, str) or not path.endswith(_BOARD_SUFFIX):
                    continue
                what = artifact_catalog.describe(path, boards)
                if not what["known"] or what["work"]:
                    continue
                if board is None or what["board"] in (None, board):
                    return brief(man)
    return None


# The recorder of the command now running, for the run loop to add its stages
# to. One process runs one command, so a module-level slot is enough.
_active: Recorder | None = None


def active() -> Recorder | None:
    return _active


@contextmanager
def recording(project_dir: Path, *, command: str, board: str | None) -> Iterator[Recorder]:
    global _active
    rec = Recorder(project_dir, command=command, board=board)
    previous, _active = _active, rec
    try:
        yield rec
    finally:
        _active = previous
