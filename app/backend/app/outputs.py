"""The pipeline's outputs, grouped by the run that wrote them.

The list used to be every file directly in .pipeline/, newest first, as a name,
a size and a time: eighty rows on a small project, most of them one KiCad file
at fifteen different times, and nothing to say which rows belonged to the same
run or what any of them held. This builds the answer to both from two things
the pipeline now writes: a manifest per run (blpl.core.run_manifest) and a
description of each file (blpl.core.artifact_catalog).

Pure: it is handed the listing and the manifests, so the same code serves a
project read from the backend's own mount and one read through a workspace
agent, and a test needs neither.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from blpl.core import artifact_catalog

# Folders under .pipeline/ that are not outputs to list; the same ones the
# manifest recorder skips, and for the same reasons.
SKIP_TOP = ("runs", "archive")


# The time Stage 6 puts in a generated KiCad file's name.
_COMPILE_STAMP = re.compile(r"_(\d{4}-\d{2}-\d{2}_\d{6}Z)\.kicad_\w+$")


def stamp(mtime: float) -> str:
    """The time a manifest entry carries, from a file's mtime in seconds."""
    return datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def same_file(entry: dict, size: int, mtime: float) -> bool:
    """Whether the file on disk is still the one a manifest entry describes.

    By nanoseconds where the entry has them: a report rewritten within the
    same second at the same size is a different file. The disk time arrives
    as float seconds (a workspace agent reports it that way), which is exact
    to a few hundred nanoseconds at today's dates, so "the same" is within
    ten microseconds. An entry without nanoseconds is compared to the second.
    """
    if entry.get("size") != size:
        return False
    ns = entry.get("mtime_ns")
    if isinstance(ns, int):
        return abs(mtime * 1e9 - ns) < 10_000
    return stamp(mtime) == entry.get("modified")


def listable(path: str) -> bool:
    parts = path.split("/")
    return not any(p.startswith(".") for p in parts) and parts[0] not in SKIP_TOP


def _file(path: str, size: int | None, modified: str | None, boards: list[str]) -> dict:
    return {"path": path, "size": size, "modified": modified,
            **artifact_catalog.describe(path, boards)}


def _wanted(file_board: str | None, step_board: str | None, board: str | None) -> bool:
    """Whether a file belongs in the view of one board.

    A file about the whole project (crossboard.json) carries no board and is
    kept: it is about this board as much as any other. A file with no board
    in its name written by a step for another board is that board's (gaps.json
    is not board-qualified), so the step's board decides.
    """
    if board is None:
        return True
    if file_board is not None:
        return file_board == board
    return step_board in (None, board)


def build(
    on_disk: dict[str, tuple[int, float]],
    manifests: list[dict],
    *,
    boards: list[str],
    board: str | None = None,
    app_runs: dict[str, dict] | None = None,
) -> dict:
    """``{"runs": [...], "unrecorded": [...]}``.

    ``on_disk`` is ``path under .pipeline/ -> (size, mtime seconds)``.
    ``app_runs`` is the app's own record of a run by id (kind, status, who),
    for the manifests the app's worker produced.

    Each file in a run says whether it is still that run's file:
      - ``current``: on disk, with the size and time the run left it;
      - ``replaced``: on disk, but a later run has written over it;
      - ``gone``: no longer on disk.
    A file is ``current`` in at most the one run that wrote it last, so a
    reader can open "the DRC report" from the newest run and know the older
    runs' rows are history.

    A tool's working files (the router's attempts, the simulator's netlists)
    are counted per step, not listed: a hundred of them between the reports
    is what made the old list unreadable. They stay reachable in the tree.
    """
    app_runs = app_runs or {}
    claimed: set[str] = set()
    runs: list[dict] = []
    for man in manifests:
        steps = []
        for step in man.get("steps") or []:
            files = []
            work = {"count": 0, "bytes": 0}
            for f in step.get("files") or []:
                path = f.get("path")
                if not isinstance(path, str) or not listable(path):
                    continue
                row = _file(path, f.get("size"), f.get("modified"), boards)
                disk = on_disk.get(path)
                # What a run accounts for is decided before what this view
                # shows (Codex, PR #127): a file another board's step wrote
                # was filtered out here and then, unclaimed, came back under
                # "Earlier outputs" with no step to say whose it was.
                if row["work"]:
                    claimed.add(path)
                elif disk is not None and same_file(f, disk[0], disk[1]):
                    claimed.add(path)
                if not _wanted(row["board"], step.get("board"), board):
                    continue
                if row["work"]:
                    work["count"] += 1
                    work["bytes"] += int(f.get("size") or 0)
                    continue
                if disk is None:
                    row["state"] = "gone"
                elif path in claimed and same_file(f, disk[0], disk[1]):
                    row["state"] = "current"
                else:
                    row["state"] = "replaced"
                # The size on disk now, which is what opening the file reads:
                # for an overwritten file it is not the size this run left.
                row["disk_size"] = disk[0] if disk is not None else None
                files.append(row)
            if files or work["count"]:
                steps.append({"step": step.get("step"), "board": step.get("board"),
                              "exit_code": step.get("exit_code"), "files": files,
                              "work": work})
        if not steps:
            continue
        run_id = str(man.get("run_id"))
        mine = app_runs.get(run_id, {})
        runs.append({
            "run_id": run_id,
            "source": man.get("source") or "cli",
            "command": man.get("command"),
            "board": man.get("board"),
            "started": man.get("started"),
            "ended": man.get("ended"),
            "exit_code": man.get("exit_code"),
            # From the app's run table, when this was one of its runs.
            "kind": mine.get("kind"),
            "status": mine.get("status"),
            "by": mine.get("by"),
            "steps": steps,
        })

    # Everything on disk that no manifest accounts for as current: outputs
    # from before manifests existed, and any file a later, unrecorded process
    # changed. Grouped by the stage that writes them, since there is no run
    # to group by.
    by_stage: dict[str, list[dict]] = {}
    stage_work: dict[str, dict] = {}
    for path, (size, mtime) in on_disk.items():
        if path in claimed or not listable(path):
            continue
        row = _file(path, size, stamp(mtime), boards)
        if not _wanted(row["board"], None, board):
            continue
        if row["work"]:
            w = stage_work.setdefault(row["stage"] or "", {"count": 0, "bytes": 0})
            w["count"] += 1
            w["bytes"] += size
            continue
        row["state"] = "current"
        row["disk_size"] = size
        by_stage.setdefault(row["stage"] or "", []).append(row)
    # Generated KiCad files are never overwritten: every compile leaves a new
    # set, and a project has dozens. With no run to file them under, only the
    # newest set of each board is listed and the rest are counted.
    older: dict[str, dict] = {}
    for stage, rows in by_stage.items():
        newest: dict[str | None, str] = {}
        for r in rows:
            m = _COMPILE_STAMP.search(r["path"])
            if m and m.group(1) > newest.get(r["board"], ""):
                newest[r["board"]] = m.group(1)
        kept = []
        for r in rows:
            m = _COMPILE_STAMP.search(r["path"])
            if m and m.group(1) != newest[r["board"]]:
                o = older.setdefault(stage, {"count": 0, "bytes": 0})
                o["count"] += 1
                o["bytes"] += r["size"]
            else:
                kept.append(r)
        by_stage[stage] = kept
    order = {s: i for i, s in enumerate(
        ["stage0", "stage1", "stage2", "stage3", "stage4", "stage5", "stage6",
         "stage6a", "stage7", "stage8", "review-panel", "crossboard", ""])}
    unrecorded = [
        {"stage": stage,
         "files": sorted(by_stage.get(stage, []),
                         key=lambda r: (r["modified"] or "", r["path"]), reverse=True),
         "work": stage_work.get(stage, {"count": 0, "bytes": 0}),
         "older": older.get(stage, {"count": 0, "bytes": 0})}
        for stage in sorted(set(by_stage) | set(stage_work), key=lambda s: order.get(s, 99))
    ]
    return {"runs": runs, "unrecorded": unrecorded}
