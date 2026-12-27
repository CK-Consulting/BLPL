"""The design rules a review answers, and the file the answers are kept in.

BLPL's design and review rules live in four skills (protection-circuits,
hardware-design, routed-board-review, enclosure-design). A skill is prose for
whoever does the review; nothing in it is machine-readable, so a finished review
used to exist only as a chat reply. This module gives the review a place in the
project, ``design-notes/rules-review.json``, and a fixed list of rule ids so two
reviews of the same design can be compared row by row and the app can show them.

The file is written by a reviewer (a person, or a model following the
``rules-review`` skill), never by a pipeline stage. Everything here only reads
and checks it. A check that finds nothing wrong says the file is well-formed,
not that the design passes: the verdicts are the reviewer's.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import schema

PATH = "design-notes/rules-review.json"

STATUSES = ("pass", "gap", "not_recorded", "not_applicable", "cannot_check")

# A rule that is not settled: the design contradicts it, says nothing, or could
# not be inspected. Only pass and not_applicable close a rule.
OPEN = ("gap", "not_recorded", "cannot_check")


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    skill: str
    blocking: bool = False


# Order is the order the skills give them, which is the order a report shows.
RULES: tuple[Rule, ...] = (
    Rule("P7", "Reverse polarity on every power input", "protection-circuits"),
    Rule("P6", "ESD on every external line and touchable metal", "protection-circuits"),
    Rule("P5", "Overcurrent: each source limited, and what limits a short on each rail",
         "protection-circuits", True),
    Rule("P4", "Overvoltage on the input", "protection-circuits"),
    Rule("P3", "Inductive kickback on every switched coil", "protection-circuits"),
    Rule("P2", "Battery and charging", "protection-circuits", True),
    Rule("P1", "Watchdog and brownout", "protection-circuits"),
    Rule("P-RESET", "A defined state at reset for every driven gate and enable", "protection-circuits", True),
    Rule("P-MAINS", "No mains voltage on the board", "protection-circuits", True),
    Rule("P-READOUT", "Debug-port readout protection, with the debug pins reachable", "protection-circuits"),
    Rule("P-UPDATE", "Signed, recoverable firmware update, with flash for two images", "protection-circuits"),
    Rule("P-CRED", "No password shared by every unit", "protection-circuits"),
    Rule("D-MODULE", "A certified module rather than a bare wireless chip", "hardware-design"),
    Rule("D-SLEEP", "A sleep and quiescent current budget", "hardware-design"),
    Rule("D-DCBIAS", "Capacitors chosen by their DC-bias curve", "hardware-design"),
    Rule("D-TESTPOINTS", "Test points", "hardware-design"),
    Rule("D-GROUND", "One solid ground plane, not split or starred", "hardware-design"),
    Rule("B-GNDPLANE", "No ground-plane breaks under fast and RF nets", "routed-board-review"),
    Rule("B-ANT-KEEPOUT", "No copper under the antenna", "routed-board-review"),
    Rule("B-STITCH", "Stitching vias", "routed-board-review"),
    Rule("E-CONN-EDGE", "Connectors on one edge", "enclosure-design"),
    Rule("E-ANT-METAL", "No metal in the antenna keep-out", "enclosure-design"),
    Rule("E-TOUCH", "Touchable metal", "enclosure-design"),
    Rule("E-SUPPLY", "The supply inside the enclosure", "enclosure-design"),
    Rule("E-PIECES", "Piece count", "enclosure-design"),
    Rule("E-UNDERCUTS", "Undercuts", "enclosure-design"),
    Rule("E-SNAPS", "Snap fits", "enclosure-design"),
)

BY_ID = {r.id: r for r in RULES}


def catalogue() -> list[dict[str, Any]]:
    """The rules as plain data, for a caller that renders them."""
    return [{"id": r.id, "title": r.title, "skill": r.skill, "blocking": r.blocking} for r in RULES]


def load(project_dir: Path) -> dict[str, Any] | None:
    """The project's review, or None when it has none. Raises ValueError when
    the file is there but is not JSON or not the shape the schema gives: a
    review that cannot be read must not be shown as "no review yet"."""
    path = Path(project_dir) / PATH
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"{PATH} could not be read: {e}") from e
    try:
        schema.validate("rules_review", data)
    except Exception as e:  # jsonschema's error, reported as ours
        raise ValueError(f"{PATH} is not a rules review: {e}") from e
    return data


def problems(review: dict[str, Any]) -> list[str]:
    """What is wrong with a review as a record, in plain sentences. Empty means
    every rule has one row per board, with proof where it claims a pass. It says
    nothing about whether the verdicts are right."""
    out: list[str] = []
    boards = list(review.get("boards") or [])
    rows = list(review.get("rules") or [])
    seen: dict[tuple[str, str | None], int] = {}
    for row in rows:
        rid, board = row.get("id"), row.get("board")
        if rid not in BY_ID:
            out.append(f"{rid}: not a rule this version of BLPL knows.")
            continue
        if board is not None and board not in boards:
            out.append(f"{rid}: is about board {board!r}, which the review does not list.")
        seen[(rid, board)] = seen.get((rid, board), 0) + 1
        rule = BY_ID[rid]
        if "blocking" in row and bool(row["blocking"]) != rule.blocking:
            out.append(f"{rid}: marked {'blocking' if row['blocking'] else 'not blocking'}, "
                       f"but the rule is {'blocking' if rule.blocking else 'not blocking'}.")
        # A proof of blank strings is a list with something in it and no proof.
        if row.get("status") == "pass" and not any(str(x).strip() for x in row.get("proof") or []):
            out.append(f"{rid}{_on(board)}: says pass with no proof. A pass needs the place it was read.")
        if row.get("status") in ("gap",) and not (row.get("action") or "").strip():
            out.append(f"{rid}{_on(board)}: a gap with no action. Say what to change.")
    for (rid, board), n in seen.items():
        if n > 1:
            out.append(f"{rid}{_on(board)}: {n} rows. One row per rule per board.")
    # A rule is covered when it has a project-wide row, or a row for each board,
    # and not both: a pass for the whole project beside a different verdict for
    # one board is two answers to one question, and the counts would add them.
    multi = len(boards) > 1
    for rule in RULES:
        if (rule.id, None) in seen:
            also = sorted(k[1] for k in seen if k[0] == rule.id and k[1] is not None)
            if also:
                out.append(f"{rule.id}: a row for the whole project and a row for {', '.join(also)}. "
                           "Judge it once for the project, or once per board.")
            continue
        missing = [b for b in boards if (rule.id, b) not in seen] if multi else (
            [] if any(k[0] == rule.id for k in seen) else ["the board"])
        if missing:
            out.append(f"{rule.id}: no row for {', '.join(missing)}.")
    return out


def run_lines(review: dict[str, Any], project_dir: Path) -> list[str]:
    """Which run's board the review read, against the newest run that built
    one, in sentences for `blpl rules check`. Not problems: a review of an
    older board is still a sound record of that board. It is said so that the
    reviewer can write the run down, and so that a stale review is seen to be
    one where it is checked, not only in the app."""
    from . import project_manifest, run_manifest

    try:
        man = project_manifest.discover(Path(project_dir))
        boards = [] if man.implicit else [b.name for b in man.boards]
    except Exception:  # a project that cannot be described still has runs
        boards = []
    newest = run_manifest.latest_build(run_manifest.load_all(Path(project_dir)), boards=boards)
    named = review.get("run") if isinstance(review.get("run"), dict) else None
    out: list[str] = []
    if named:
        when = f", started {named['started']}" if named.get("started") else ""
        out.append(f"reviewed the board from run {named.get('run_id')}{when}.")
    if newest is None:
        if not named:
            out.append("no run has built a board here yet, so there is no run to record.")
        return out
    write = f'"run": {{"run_id": "{newest["run_id"]}", "started": "{newest["started"]}"}}'
    if not named:
        out.append("the review does not say which run's board it read. The newest run that "
                   f"built one is {newest['run_id']}, started {newest['started']}. If that is "
                   f"the board you read, add {write}")
    elif str(named.get("run_id")) != newest["run_id"]:
        out.append(f"the board has been rebuilt since, by run {newest['run_id']}, started "
                   f"{newest['started']}. The review describes the earlier board until it is redone.")
    return out


def _on(board: str | None) -> str:
    return f" on {board}" if board else ""


def summarise(review: dict[str, Any]) -> dict[str, Any]:
    """Counts per status, and the blocking rules that are still open. The
    blocking list is what decides whether a design is ready to order by these
    rules; the counts alone hide it."""
    counts = {s: 0 for s in STATUSES}
    blocking_open: list[dict[str, Any]] = []
    for row in review.get("rules") or []:
        status = row.get("status")
        if status in counts:
            counts[status] += 1
        rule = BY_ID.get(row.get("id"))
        if rule and rule.blocking and status in OPEN:
            blocking_open.append({"id": rule.id, "board": row.get("board"), "status": status})
    return {"counts": counts, "rows": sum(counts.values()), "blocking_open": blocking_open}
