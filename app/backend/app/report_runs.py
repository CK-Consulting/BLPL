"""Which run each part of the Reports tab is from.

The tab showed five things written at five different times by different
hands, and dated one of them: the design rules review, with a date and a
commit hash, in small grey text. A commit hash is shown nowhere else in the
app; what a person can look up is a run, by the time it started, in the run
list. So after rebuilding a board nothing said that the panel's findings and
the rules review were about the board before it, and nothing said that the
checks beside them were not.

This answers, for each part, two questions:

- **which run left it as it is now**, read from the run manifests
  (blpl.core.run_manifest) the same way app.outputs reads them;
- **whether the board has been rebuilt since**, by a run it has not seen.

"Rebuilt" means a later run generated or routed the board
(``run_manifest.latest_build``). A later run that only checked or reviewed it
changed nothing a review is about, and does not make one stale.

Pure: it is handed the listing, the manifests and the two files it reads, so
the same code serves a project read from the backend's own mount and one read
through a workspace agent.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterator

from blpl.agent import review_panel, rules_panel
from blpl.core import artifact_catalog, run_manifest

from . import outputs

CHECKS = "validation_report.json"
REVIEW = "review_report.json"
PANEL = "review_panel.json"
# The panel's reviewers' answers to the design rules, written by the same run.
RULES_PANEL = "rules_panel.json"

# What the panel is taken to have read when its report does not list it.
_PANEL_READS = (CHECKS, REVIEW)
# Everything the panel is handed when it exists. A file that did not exist
# when the panel sat is one it was told was missing, and judged without.
_PANEL_INPUTS = tuple(review_panel.EVIDENCE)
# The reports the design rules are answered from, which are fewer: the review's
# evidence has files no rule is answered from, and a run that rewrote one of
# those left the answers as true as they were.
_RULES_PANEL_INPUTS = tuple(rules_panel.ARTIFACTS)


def _name(name: str, board: str | None) -> str:
    """``review_report.json`` on board ``core`` is ``review_report.core.json``."""
    if not board:
        return name
    stem, _, suffix = name.rpartition(".")
    return f"{stem}.{board}.{suffix}"


def _files(man: dict) -> Iterator[tuple[dict, dict]]:
    for step in man.get("steps") or []:
        for f in step.get("files") or []:
            if isinstance(f.get("path"), str):
                yield step, f


def _started(man: dict) -> str:
    return str(man.get("started") or "")


def _run(man: dict, app_runs: dict[str, dict]) -> dict[str, Any]:
    """A run as the page names it.

    ``started`` is the time the run list shows for that run, when the app has
    one: the point of naming a run by its time is that the two can be matched
    by eye, and the worker's clock and the command's differ by a second or two.
    """
    mine = app_runs.get(str(man.get("run_id")), {})
    return {
        "run_id": str(man.get("run_id")),
        "started": mine.get("started_at") or man.get("started"),
        "kind": mine.get("kind") or man.get("command"),
        "status": mine.get("status"),
        "source": man.get("source") or "cli",
    }


def _left(path: str, on_disk: dict[str, tuple[int, float]], newest_first: list[dict]) -> dict | None:
    """The run that left ``path`` as it is on disk now, if a manifest says."""
    disk = on_disk.get(path)
    if disk is None:
        return None
    for man in newest_first:
        for _, f in _files(man):
            if f["path"] == path and outputs.same_file(f, disk[0], disk[1]):
                return man
    return None


def _source(
    path: str, on_disk: dict[str, tuple[int, float]], newest_first: list[dict],
    built: dict | None, app_runs: dict[str, dict],
) -> dict[str, Any]:
    """One pipeline report: the run it is from, and the build it has not seen."""
    disk = on_disk.get(path)
    if disk is None:
        return {"present": False, "modified": None, "run": None, "behind": None}
    man = _left(path, on_disk, newest_first)
    modified = outputs.stamp(disk[1])
    # A file no manifest accounts for is placed by its own time: it is from
    # before manifests, or something outside a run rewrote it.
    at = _started(man) if man else modified
    behind = None
    if built is not None and _started(built) > at and (
            man is None or man.get("run_id") != built.get("run_id")):
        behind = _run(built, app_runs)
    return {"present": True, "modified": modified,
            "run": _run(man, app_runs) if man else None, "behind": behind}


def _is_build(man: dict, boards: list[str], board: str | None) -> bool:
    return run_manifest.latest_build([man], boards=boards, board=board) is not None


def _wrote_any(man: dict, names: tuple[str, ...], boards: list[str], board: str | None) -> bool:
    for step, f in _files(man):
        plain, file_board = artifact_catalog.strip_board(f["path"], boards)
        if plain in names and outputs._wanted(file_board, step.get("board"), board):
            return True
    return False


def _listed(names: Any) -> tuple[str, ...]:
    return tuple(n for n in names if isinstance(n, str)) if isinstance(names, list) else ()


def _panel(
    on_disk: dict[str, tuple[int, float]], newest_first: list[dict], boards: list[str],
    board: str | None, app_runs: dict[str, dict], report: Any,
    *, name: str = PANEL, inputs: tuple[str, ...] = _PANEL_INPUTS,
) -> dict[str, Any]:
    """The panel's report: its own run, the run whose reports it read, and
    the newer run it has not seen.

    The same for the file of its reviewers' answers to the design rules
    (``name``), which the same run writes from a shorter list of reports
    (``inputs``).

    The panel reads the pipeline's reports when it starts. So what it read is
    what the newest run before it had left, and it is behind as soon as a
    later run rewrites one of its inputs or rebuilds the board.

    "Its inputs" is everything the panel is handed when it exists, not only
    what existed then. The report lists what it read; a panel that sat before
    Stage 7 had run lists no validation report, and was told there was none.
    When Stage 7 then writes one, the panel's findings were made without it,
    which is the case most worth saying (Codex, PR #185).
    """
    path = _name(name, board)
    disk = on_disk.get(path)
    if disk is None:
        return {"present": False, "modified": None, "run": None, "read": None,
                "behind": None, "generated_at": None}
    man = _left(path, on_disk, newest_first)
    modified = outputs.stamp(disk[1])
    generated = report.get("generated_at") if isinstance(report, dict) else None
    generated = generated if isinstance(generated, str) and generated else None
    # A report from before panel runs were recorded has only the time it was
    # written, which is when the panel finished.
    at = _started(man) if man else (generated or modified)
    # What it read: the review lists its evidence, and the rule answers the
    # reports they were shown.
    shown = report.get("shown") if isinstance(report, dict) else None
    names = (_listed(report.get("evidence")) if isinstance(report, dict) else ()) or _listed(
        shown.get("artifacts") if isinstance(shown, dict) else None)
    names = names or _PANEL_READS

    read = behind = None
    for other in newest_first:
        if man is not None and other.get("run_id") == man.get("run_id"):
            continue
        if _started(other) <= at:
            if read is None and _wrote_any(other, names, boards, board):
                read = other
        elif behind is None and (_wrote_any(other, inputs, boards, board)
                                 or _is_build(other, boards, board)):
            behind = other
    return {
        "present": True, "modified": modified, "generated_at": generated,
        "run": _run(man, app_runs) if man else None,
        "read": _run(read, app_runs) if read else None,
        "behind": _run(behind, app_runs) if behind else None,
    }


def _utc(text: str) -> str | None:
    """A date-time as the manifests write one, or None when it is not one."""
    try:
        when = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rules(
    review: Any, newest_first: list[dict], built: dict | None, app_runs: dict[str, dict],
) -> dict[str, Any]:
    """The design rules review, which no run writes.

    When it names the run whose board it read, that is the answer. When it
    does not, it is placed by ``reviewed_at``, and a date with no time cannot
    be placed against a run of the same day: that is said (``uncertain``), not
    resolved in the review's favour.
    """
    if not isinstance(review, dict):
        return {"present": False, "reviewed_at": None, "run": None, "behind": None,
                "uncertain": False}
    reviewed_at = review.get("reviewed_at")
    reviewed_at = reviewed_at if isinstance(reviewed_at, str) and reviewed_at.strip() else None
    named = review.get("run")
    named = named if isinstance(named, dict) and named.get("run_id") else None

    run = None
    behind = None
    uncertain = False
    if named is not None:
        run_id = str(named["run_id"])
        man = next((m for m in newest_first if str(m.get("run_id")) == run_id), None)
        # A run whose manifest is gone (only the newest are kept) is still
        # the run the review names; it is shown as the review wrote it.
        run = _run(man, app_runs) if man else {
            "run_id": run_id, "started": named.get("started") or None,
            "kind": None, "status": None, "source": None}
        at = _started(man) if man else str(named.get("started") or "")
        if built is not None and str(built.get("run_id")) != run_id and (
                not at or _started(built) > at):
            behind = built
    elif built is not None:
        if reviewed_at is None:
            uncertain = True
        elif len(reviewed_at.strip()) <= 10:
            day = _started(built)[:10]
            if day > reviewed_at.strip():
                behind = built
            elif day == reviewed_at.strip():
                uncertain = True
        else:
            at = _utc(reviewed_at)
            if at is None:
                uncertain = True
            elif _started(built) > at:
                behind = built
    return {"present": True, "reviewed_at": reviewed_at, "run": run,
            "behind": _run(behind, app_runs) if behind else None, "uncertain": uncertain}


def build(
    on_disk: dict[str, tuple[int, float]],
    manifests: list[dict],
    *,
    boards: list[str],
    board: str | None = None,
    app_runs: dict[str, dict] | None = None,
    panel: Any = None,
    rules: Any = None,
    rules_panel: Any = None,
) -> dict[str, Any]:
    """``{"built", "checks", "review", "panel", "rules", "rules_panel"}``.

    ``on_disk`` is ``path under .pipeline/ -> (size, mtime seconds)`` and
    ``manifests`` the run manifests, as app.outputs.build takes them.
    ``app_runs`` is the app's own record of a run by id (kind, status,
    started_at). ``panel`` is the parsed review_panel.json, ``rules`` the
    parsed design-notes/rules-review.json and ``rules_panel`` the parsed
    rules_panel.json, or None for any of them.

    ``built`` is the newest run that generated or routed the board. Every
    part's ``behind`` is that run, or for the panel the newer run it has not
    seen, when the part is older; None when it is not.
    """
    app_runs = app_runs or {}
    newest_first = sorted(manifests, key=_started, reverse=True)
    brief = run_manifest.latest_build(newest_first, boards=boards, board=board)
    built = None
    if brief is not None:
        built = next(m for m in newest_first if str(m.get("run_id")) == brief["run_id"])
    return {
        "built": _run(built, app_runs) if built else None,
        "checks": _source(_name(CHECKS, board), on_disk, newest_first, built, app_runs),
        "review": _source(_name(REVIEW, board), on_disk, newest_first, built, app_runs),
        "panel": _panel(on_disk, newest_first, boards, board, app_runs, panel),
        "rules": _rules(rules, newest_first, built, app_runs),
        "rules_panel": _panel(on_disk, newest_first, boards, board, app_runs, rules_panel,
                              name=RULES_PANEL, inputs=_RULES_PANEL_INPUTS),
    }
