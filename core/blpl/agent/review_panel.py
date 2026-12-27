"""A panel of different models reviewing the same board, and the merge of what they say.

The observation this is built on: when several different models review the same
change, they mostly do *not* find the same things. Overlap is the minority case;
the union is where the value is, and in practice almost all of it is real. One
model reviewing a board is one perspective with one set of blind spots, and the
blind spots are the whole problem — a board's defects are exactly what its
designer did not think to look for.

So this runs *every* endpoint routed to the ``review_panel`` task, not the first
one that answers. That is the one place in BLPL where the endpoint chain means
"all of these" rather than "these in order", and it is why the config has a
per-task registry at all.

Three design rules, each guarding against a way panels usually go wrong:

**They review evidence, not files.** The pack is built from the deterministic
artifacts — the BOM, the nets, coverage, validation — so every panelist sees
identical input. Handing each model the raw project would make disagreement
uninterpretable: you would never know whether two panelists disagreed about the
board or just read different parts of it.

**Agreement ranks, it never suppresses.** A finding only one model raised is
kept, tagged single-source, and shown. Dropping singletons would discard exactly
the findings the panel exists to surface — the one model that noticed the thing
the others missed. Agreement raises a finding's rank because corroboration is
evidence, and that is all it does.

**Merging is deterministic first.** Findings are grouped by a normalised key
(rule, severity, and the parts they name) in plain code. Only the residue — the
ones that look similar but do not group — goes to a model to adjudicate, and
that adjudicator can merge or decline but can never delete. A merge step that
was itself a model call would make the same panel produce different reports on
the same input, which is not a report anyone can act on.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..core import limits, llm_adapter

# The artifacts a panelist sees. Ordered by how much a reviewer needs them, and
# capped when large, because the pack has to fit in the smallest context on the
# panel — a local model that silently truncates would review half a board and
# report confidently on the rest.
#
# By the names the pipeline writes them under (``artifact_catalog`` is the list,
# and a test holds these to it). Three were names no stage writes, so a panel
# reviewed a board without its parts list, its parsed design or its library
# gaps, was told each was missing, and spent findings on saying so.
EVIDENCE = (
    "design_artifact.deterministic.json",
    "design_artifact.llm.json",
    "bom.json",
    "coverage_report.json",
    "gaps.json",
    "nets.json",
    "validation_report.json",
    "review_report.json",
)

# Read when the artifact it stands in for is absent. Stage 0 has two readers of
# the design markdown and later stages take either; the parser's comes first,
# as it does there, and never both, which are two readings of one document.
#
# A stand-in is in ``EVIDENCE`` as well, though it is shown only in the other's
# place. The app takes that list as the files a later run makes a panel's
# report stale by rewriting, and a panel that read the stand-in is stale when
# the stand-in is rewritten. The price is a report called stale by a run that
# rewrote a stand-in the panel had no need of, which errs the safe way.
_STAND_INS = {"design_artifact.deterministic.json": "design_artifact.llm.json"}

# The most of any one artifact, whatever the room.
_MAX_ARTIFACT_CHARS = 60_000

# Characters to a token, for sizing a pack to a window. The adapter's figure,
# so that the room a pack leaves for an answer is the room the adapter then
# finds beside it.
_CHARS_PER_TOKEN = limits.CHARS_PER_TOKEN

# No pack is sized below this. A window smaller than the answer it is asked for
# leaves no room by the sum; that reviewer cannot take part whatever it is
# sent, and sizing to it would leave the rest of the panel nothing to review.
_SMALLEST_PACK = 24_000

# Beside the pack in every request: the adapter's own words around the system
# prompt and the schema, and the line it adds when it asks again.
_ADAPTER_WORDS = 2_000

# Room kept for the note that says how much of an artifact was left out.
_NOTE_ROOM = 80


def _qualified(name: str, board: str | None) -> str:
    """``bom_resolved.json`` on board ``base`` is ``bom_resolved.base.json``.

    Matches ``project_manifest.artifact_path``; a single-board project keeps the
    unqualified name it already has on disk.
    """
    if not board:
        return name
    stem, _, suffix = name.rpartition(".")
    return f"{stem}.{board}.{suffix}" if stem else f"{name}.{board}"


def _own_path(root: Path, *parts: str) -> Path | None:
    """``root/parts``, when that is a path of the project's own; None when it,
    or a folder between it and ``root``, is a link.

    Anyone who can write to a project can commit a link in it, and a link
    points wherever its author likes: at another project's folder, on a server
    that keeps several. What a panel reads goes to the reviewers its author
    routed, so a panel does not read through one. Checking the file alone is
    not enough: under a folder that is a link, no file is one.

    ``root`` may itself be reached through a link, which is whoever runs the
    panel's business: a checkout under a linked home, a mount.
    """
    path = Path(root).resolve().joinpath(*parts)
    try:
        return path if path.resolve() == path else None
    except OSError:
        return None


FINDINGS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["findings"],
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                # Every property, which is what OpenAI's strict mode takes: a
                # schema with an optional property is refused there before the
                # model reads anything. A reviewer with nothing to say in a
                # field says so with an empty one, and ``run_panelist`` reads
                # an empty field and an absent one alike.
                "required": [
                    "rule_id", "severity", "summary", "recommendation",
                    "components", "evidence", "confidence",
                ],
                "properties": {
                    "rule_id": {
                        "type": "string",
                        "description": "Short stable slug for the kind of problem, e.g. 'missing-decoupling'.",
                    },
                    "severity": {"type": "string", "enum": ["error", "warning", "info"]},
                    "summary": {"type": "string"},
                    "recommendation": {"type": "string"},
                    "components": {"type": "array", "items": {"type": "string"}},
                    "evidence": {
                        "type": "string",
                        "description": "Which part of the evidence pack supports this.",
                    },
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                },
            },
        }
    },
}

SYSTEM = """You are reviewing a hardware design that a deterministic pipeline has already \
compiled into a KiCad project. You are one member of a panel of different models, each \
reviewing the same evidence independently. Your findings will be merged with theirs.

Because you are one of several, do not hedge toward the obvious. The value of a panel is \
that its members notice different things, so report what YOU see, including findings you \
suspect others would miss. Equally, do not invent findings to seem thorough: an invented \
finding costs a person real time to chase, and the merge cannot tell it from a real one.

Ground every finding in the evidence you were given, and say which part of it supports the \
finding. If the evidence does not let you judge something, that absence is itself worth \
reporting as an info finding — a board nobody can assess is not a board ready to fabricate.

Severity: error means do not fabricate; warning means fix before the next spin; info means \
worth knowing. Name the affected refdes in components whenever you can, because that is what \
lets a person go look."""


@dataclass
class Panelist:
    """One endpoint's turn on the panel."""

    endpoint: str
    kind: str
    model: str
    findings: list[dict] = field(default_factory=list)
    error: str = ""
    # Findings that came back in a shape the panel could not read, and were
    # left out. Counted, so that leaving them out is said.
    unread: int = 0

    @property
    def model_id(self) -> str:
        return f"{self.endpoint}/{self.model}" if self.model else self.endpoint


def panel_entries() -> list[dict]:
    """The chain entries for this run, one per panelist.

    ``HDM_LLM_CHAIN`` normally means "try these in order". For the panel task the
    app injects the ``review_panel`` chain and every entry runs, which is exactly
    the semantics the config documents.
    """
    raw = os.environ.get("HDM_LLM_CHAIN")
    if not raw:
        return []
    try:
        chain = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [c for c in chain if isinstance(c, dict) and (c.get("provider") or c.get("kind"))]


@dataclass
class Evidence:
    """The pack, what is in it, and what was left out of it to make it fit."""

    text: str = ""
    included: list[str] = field(default_factory=list)
    # One per artifact that is not whole: its name, how many characters it is,
    # and how many of them the reviewers were not shown.
    cut: list[dict] = field(default_factory=list)
    # Whether the size it was asked to fit is what cut it. An artifact is also
    # cut for being larger than any one artifact is allowed to be, and that is
    # nobody's window.
    fitted: bool = False
    # Artifacts that are there as links, and were not read (``_own_path``).
    linked: list[str] = field(default_factory=list)


def build_evidence(pipeline_dir: Path, board: str | None = None) -> tuple[str, list[str]]:
    """The pack every panelist sees, and the list of what is in it.

    ``gather_evidence`` without a size to fit, for a caller that wants only
    these two.
    """
    pack = gather_evidence(pipeline_dir, board)
    return pack.text, pack.included


def gather_evidence(
    pipeline_dir: Path, board: str | None = None, budget: int | None = None
) -> Evidence:
    """Assemble the pack every panelist sees.

    A missing artifact is reported rather than skipped, because "no coverage
    report" changes how much weight a reviewer should give the rest.

    ``board`` qualifies the names the way the rest of the pipeline does, so a
    multi-board project reviews the board it was asked about. Without it every
    artifact reads as missing — the panel would answer, honestly but uselessly,
    that there is nothing to review.

    An artifact goes in without its indentation, which was a quarter of the
    pack's tokens and none of what it said.

    ``budget`` is the most characters the whole pack may be. Over it, what has
    to go comes out of the middle of the large artifacts, in equal shares, and
    the small ones are whole: cutting each by the same fraction would take
    half of a list of three gaps to save a few hundred characters.
    """
    found: list[tuple[str, str]] = []
    missing: list[str] = []
    linked: list[str] = []
    folder = Path(pipeline_dir)

    for name in EVIDENCE:
        if name in _STAND_INS.values():
            # Read below, in the place of the one it stands in for, or not at all.
            continue
        stand_in = _STAND_INS.get(name)
        path = Path(pipeline_dir) / _qualified(name, board)
        if not path.is_file() and stand_in:
            other = Path(pipeline_dir) / _qualified(stand_in, board)
            if other.is_file():
                name, path = stand_in, other
        if not path.is_file():
            missing.append(name)
            continue
        if _own_path(folder.parent, folder.name, path.name) is None:
            linked.append(name)
            missing.append(f"{name} (a link, which a panel does not read through)")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            missing.append(f"{name} ({exc})")
            continue
        found.append((name, _compact(text)))

    notice = ""
    if missing:
        notice = (
            "=== artifacts NOT available to this review ===\n"
            + "\n".join(missing)
            + "\nJudge accordingly: anything these would have shown is unreviewed, not clean."
        )

    pack = Evidence(included=[name for name, _ in found], linked=linked)
    shares = [min(len(text), _MAX_ARTIFACT_CHARS) for _, text in found]
    if budget is not None:
        fixed = len(notice) + sum(len(_headed(name, "")) + 2 + _NOTE_ROOM for name, _ in found)
        if sum(shares) > budget - fixed:
            shares = _shares(shares, budget - fixed)
            pack.fitted = True

    parts = [notice] if notice else []
    for (name, text), share in zip(found, shares, strict=True):
        shown = _middle_out(text, share)
        if shown != text:
            pack.cut.append(
                {"artifact": name, "characters": len(text), "left_out": _left_out(len(text), share)}
            )
        parts.append(_headed(name, shown))
    pack.text = "\n\n".join(parts)
    return pack


def _headed(name: str, text: str) -> str:
    return f"=== {name} ===\n{text}"


def _compact(text: str) -> str:
    """An artifact as the same JSON on one line, or as it is if it is not JSON."""
    try:
        return json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False)
    except ValueError:
        return text


def _left_out(size: int, share: int) -> int:
    return size - 2 * (share // 2)


def _middle_out(text: str, share: int) -> str:
    """``text`` in at most ``share`` characters of its own: both ends, and a
    note of what went from between them. A head-only cut loses exactly the
    summary and findings that usually sit at the end of an artifact."""
    if len(text) <= share:
        return text
    half = share // 2
    note = f"\n\n… [{_left_out(len(text), share)} characters elided from the middle] …\n\n"
    # ``text[-0:]`` is all of it, not none of it.
    return text[:half] + note + text[-half:] if half else note


def _shares(sizes: list[int], room: int) -> list[int]:
    """How much of each artifact fits when all of them do not.

    Smallest first: one that is no bigger than an even share of the room is
    whole, and what it did not use is shared among the rest.
    """
    shares = [0] * len(sizes)
    left = max(room, 0)
    waiting = sorted(range(len(sizes)), key=lambda i: sizes[i])
    while waiting:
        even = left // len(waiting)
        if sizes[waiting[0]] > even:
            for i in waiting:
                shares[i] = even
            break
        i = waiting.pop(0)
        shares[i] = sizes[i]
        left -= sizes[i]
    return shares


# ---------------------------------------------------------------------------
# Running the panel
# ---------------------------------------------------------------------------


def run_panelist(entry: dict, evidence: str) -> Panelist:
    """One endpoint's review. A failure is recorded, never raised.

    A panel where one member's outage aborts the whole review would be less
    reliable than a single reviewer, which would defeat the point.
    """
    return _ask(*_seat(entry), evidence)


def _seat(entry: dict) -> tuple[Panelist, Any]:
    """A reviewer and the adapter it is asked through, or why there is none.

    Apart from the asking, because this part is quick and is done for every
    reviewer in the order they were routed, whoever is then asked at once.
    """
    kind = entry.get("provider") or entry.get("kind") or ""
    panelist = Panelist(
        endpoint=str(entry.get("endpoint") or kind),
        kind=str(kind),
        model=str(entry.get("model") or ""),
    )
    try:
        adapter = llm_adapter.build_adapter(
            kind,
            panelist.model or None,
            api_key=os.environ.get(entry["key_env"]) if entry.get("key_env") else None,
            base_url=entry.get("base_url") or None,
            headers=llm_adapter.entry_headers(entry),
            max_output_tokens=llm_adapter.entry_output_limit(entry),
        )
    except Exception as exc:  # noqa: BLE001 — any failure is one absent panelist
        panelist.error = llm_adapter.error_text(exc)
        return panelist, None
    return panelist, adapter


def _ask(panelist: Panelist, adapter: Any, evidence: str) -> Panelist:
    """Put the evidence to one seated reviewer and read what comes back."""
    if adapter is None:
        return panelist
    try:
        result = adapter.complete_json(SYSTEM, evidence, FINDINGS_SCHEMA)
    except Exception as exc:  # noqa: BLE001 — any failure is one absent panelist
        panelist.error = llm_adapter.error_text(exc)
        return panelist

    raw = result.get("findings") if isinstance(result, dict) else None
    if not isinstance(raw, list):
        # Not the same as an empty list. A reviewer that found nothing says so
        # with one; a reply without the list is a reply that was not read, and
        # counting it as a clean review would be the panel vouching for it.
        panelist.error = f"the reply had no list of findings; {_what_came(result)}"
        return panelist
    fields: set[str] = set()
    for f in raw:
        if not isinstance(f, dict) or not f.get("summary"):
            panelist.unread += 1
            if isinstance(f, dict):
                fields.update(str(k) for k in f)
            continue
        panelist.findings.append(
            {
                "rule_id": str(f.get("rule_id") or "unclassified"),
                "severity": _severity(f.get("severity")),
                "summary": str(f["summary"]).strip(),
                "recommendation": str(f.get("recommendation") or ""),
                "components": sorted({str(c).strip() for c in (f.get("components") or []) if c}),
                "evidence": str(f.get("evidence") or ""),
                "confidence": str(f.get("confidence") or "medium"),
            }
        )
    if panelist.unread and not panelist.findings:
        # A local model that was never shown the schema sent two findings with
        # fields of its own (``finding``, ``kind``, ``refdes``). Each was
        # dropped for want of a summary, and the reviewer then read as one
        # that had answered and found nothing.
        panelist.error = (
            f"{panelist.unread} finding(s) came back and none could be read: a finding "
            f"needs a summary, and these had {', '.join(sorted(fields)) or 'no fields at all'}"
        )
    return panelist


def _window_of(entry: dict) -> int | None:
    """How many tokens this reviewer's server says it reads, if it says.

    Asked the way the review will be: with the reviewer's key, and through
    whatever stands in front of its server. Without those the answer is a
    proxy's sign-in page, which reads as a server that says nothing about
    itself, and the pack is then not sized for the one reviewer that most
    needed it to be.
    """
    kind = entry.get("provider") or entry.get("kind") or ""
    if kind not in ("openai-compatible", "vllm") or not entry.get("base_url"):
        # A hosted provider at its usual address has no listing that states a
        # window, and none of them has one a board's pack comes near.
        return None
    try:
        context, _ = limits.describe(
            str(entry["base_url"]),
            os.environ.get(entry["key_env"]) if entry.get("key_env") else None,
            str(entry.get("model") or ""),
            llm_adapter.entry_headers(entry),
        )
    except Exception:  # noqa: BLE001 — found out, and recorded, when it is asked to review
        return None
    return context or None


def _smallest_window(entries: list[dict]) -> tuple[str, int] | None:
    """The reviewer with the least room, and how much: the one the pack has to fit.

    Every server is asked at once, since one that does not answer takes its
    whole timeout to say so.
    """
    if not entries:
        return None
    with ThreadPoolExecutor(max_workers=len(entries)) as pool:
        windows = list(pool.map(_window_of, entries))
    stated = [(window, i) for i, window in enumerate(windows) if window]
    if not stated:
        return None
    window, i = min(stated)
    entry = entries[i]
    return str(entry.get("endpoint") or entry.get("provider") or entry.get("kind") or ""), window


def _pack_budget(window: int) -> int:
    """The most characters of pack a reviewer with this window can be sent.

    A window is the question and the answer together. The answer is asked for
    at no less than the adapter's usual limit, so that much of the window is
    not the pack's to fill: a server that does not refuse the request writes
    until the window is full and stops part-way through, and the reply is
    thrown away. An endpoint that gives more is asked for more only as far as
    the window has room beside the pack, which the adapter works out with the
    same characters to a token, so no more than this needs keeping.
    """
    beside = len(SYSTEM) + len(json.dumps(FINDINGS_SCHEMA, indent=2)) + _ADAPTER_WORDS
    room = int((window - llm_adapter._DEFAULT_MAX_TOKENS) * _CHARS_PER_TOKEN) - beside
    return max(room, _SMALLEST_PACK)


def _cut_said(cut: list[dict], sized_for: dict | None) -> str:
    """One sentence on what the reviewers were not shown, and why."""
    if not cut:
        return ""
    each = ", ".join(
        f"{c['artifact']} by {c['left_out']:,} of {c['characters']:,} characters" for c in cut
    )
    if sized_for:
        return (
            f"the evidence was cut to fit {sized_for['endpoint']}, whose "
            f"{sized_for['context_tokens']:,}-token window is the smallest on the panel "
            f"({each}); every reviewer was shown the same cut evidence"
        )
    return f"the evidence was cut to the most one artifact is given ({each})"


def _server_of(entry: dict) -> str:
    """Where an entry is asked, to tell apart the reviewers that share a server."""
    base = str(entry.get("base_url") or "")
    try:
        host = urlsplit(base).netloc.lower()
    except ValueError:
        # Not a URL at all: an IPv6 address with its bracket left open, say.
        # That is this reviewer's failure, to be found and recorded when it is
        # asked. Raised from here it ended the panel before anyone was.
        return base.lower()
    # No base URL is a hosted provider at its usual address, one per kind.
    return host or f"kind:{entry.get('provider') or entry.get('kind') or ''}"


def _took(seconds: float) -> str:
    """How long something took, the way it would be read: 42s, 3m 05s, 1h 02m."""
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m {whole % 60:02d}s"
    return f"{whole // 3600}h {whole % 3600 // 60:02d}m"


# What else a reviewer is asked once its review is in. Given its place on the
# panel, its routed entry, its turn so far, the adapter it was asked through
# (none, when it could not be seated) and a way to say a line of progress.
After = Callable[[int, dict, Panelist, Any, Callable[[str], None]], None]

# Told each time a reviewer's turn is over, review and what followed it: the
# reviewers whose turns are over, in the order they were routed, and the ones
# still to finish.
Landed = Callable[[list[Panelist], list[Panelist]], None]


def ask_all(
    entries: list[dict],
    evidence: str,
    progress: Callable[[str], None] | None = None,
    after: After | None = None,
    landed: Landed | None = None,
) -> list[Panelist]:
    """Every reviewer's review, in the order the reviewers were routed.

    Different servers are asked at once. One after another, a panel took as
    long as its members summed, and a slow one held up everyone routed after
    it: a local model writing five tokens a second was routed first, and two
    hosted reviewers that answer in a minute were not asked at all for most of
    an hour. Reviewers share nothing but the evidence, which none of them
    changes, so there is nothing for them to wait on each other for.

    Reviewers on the same server are still asked one after the other. A server
    of one's own often serves a single request at a time, and a second request
    sent beside the first waits in silence, which is the thing the adapter's
    patience is measured against.

    ``progress`` is told who is being asked and how each one ended, as it
    happens. Without it a run's log named the reviewers and then said nothing
    until all of them were done, and a panel waiting on a slow reviewer looked
    the same as one that had stopped.

    ``after`` is called for each reviewer when its review is in, in the
    reviewer's own turn: the next reviewer on its server waits for it, and the
    reviewers on other servers do not. The design rules are asked this way
    (``rules_panel``). Nothing it does can lose the review it follows.

    ``landed`` is told when a reviewer's turn is over, with who is done and
    who is not, so that what the panel has can be written down while the rest
    are still answering. One call at a time, and a fault in it loses nothing.
    """
    seated = [_seat(entry) for entry in entries]
    lanes: dict[str, list[int]] = {}
    for i, entry in enumerate(entries):
        lanes.setdefault(_server_of(entry), []).append(i)

    one_at_a_time = threading.Lock()
    over: set[int] = set()
    one_landing = threading.Lock()

    def say(line: str) -> None:
        if progress is not None:
            with one_at_a_time:
                progress(line)

    def land(i: int) -> None:
        with one_landing:
            over.add(i)
            try:
                landed(
                    [seated[j][0] for j in sorted(over)],
                    [seated[j][0] for j in range(len(seated)) if j not in over],
                )
            except Exception as exc:  # noqa: BLE001 — the reviews are in, written down or not
                say(f"panel: what the panel had when {seated[i][0].endpoint} finished "
                    "could not be handed on: " + " ".join(llm_adapter.error_text(exc).split()))

    def work(lane: list[int]) -> None:
        for i in lane:
            panelist, adapter = seated[i]
            say(f"panel: asking {panelist.endpoint} ({panelist.model or 'its default model'})")
            began = time.monotonic()
            _ask(panelist, adapter, evidence)
            took = _took(time.monotonic() - began)
            if panelist.error:
                say(f"panel: {panelist.endpoint} failed after {took}: "
                    + " ".join(panelist.error.split()))
            else:
                say(f"panel: {panelist.endpoint} answered in {took}: "
                    f"{len(panelist.findings)} finding(s)")
            if after is not None:
                try:
                    after(i, entries[i], panelist, adapter, say)
                except Exception as exc:  # noqa: BLE001 — the review is in, and stays in
                    say(f"panel: what {panelist.endpoint} was asked after its review failed: "
                        + " ".join(llm_adapter.error_text(exc).split()))
            if landed is not None:
                land(i)

    if len(lanes) == 1:
        work(next(iter(lanes.values())))
    else:
        with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
            for asked in [pool.submit(work, lane) for lane in lanes.values()]:
                asked.result()
    return [panelist for panelist, _ in seated]


def _what_came(result: Any) -> str:
    """What a reply was, when it was not the object that was asked for."""
    if isinstance(result, dict):
        return f"it had {', '.join(sorted(str(k) for k in result)) or 'no fields at all'}"
    return f"it was a {type(result).__name__}"


def _severity(value: Any) -> str:
    v = str(value or "").lower()
    return v if v in ("error", "warning", "info") else "warning"


# ---------------------------------------------------------------------------
# The merge
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+")
# Words that carry no distinguishing signal in a finding summary. Keeping them
# in the key makes two unrelated findings look alike.
_STOP = frozenset(
    {
        "the", "a", "an", "is", "are", "be", "to", "of", "on", "in", "for", "and", "or", "this",
        "that", "it", "its", "with", "has", "have", "no", "not", "should", "may", "might", "would",
        "board", "design", "circuit", "component", "components", "part", "parts",
    }
)


def _key(finding: dict) -> tuple:
    """The grouping key: same rule, same severity, same parts.

    Deliberately strict. Two findings that group are treated as the same finding
    and their sources merged, so a loose key would manufacture agreement — the
    one number in this report that must never be inflated.
    """
    return (
        finding["rule_id"].lower().strip(),
        finding["severity"],
        tuple(sorted(c.upper() for c in finding["components"])),
    )


def _signature(finding: dict) -> frozenset[str]:
    # Two-character tokens are kept because refdes are two characters ("U1",
    # "C7") and a refdes is the strongest signal in a summary that two reviewers
    # are talking about the same thing.
    return frozenset(
        w for w in _WORD.findall(finding["summary"].lower()) if w not in _STOP and len(w) >= 2
    )


def _similar(a: dict, b: dict) -> float:
    """Jaccard overlap of the summaries' content words."""
    sa, sb = _signature(a), _signature(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _same_rule(a: dict, b: dict) -> float:
    """Overlap of the words in what each reviewer called the rule.

    Reviewers make the name up, so it is never a reason to propose a pair, but
    two that saw one problem often call it nearly the same thing:
    ``pin-map-stale`` and ``stale-pin-map``.
    """
    ra, rb = (
        frozenset(w for w in _WORD.findall(f["rule_id"].lower()) if w not in _STOP and len(w) >= 2)
        for f in (a, b)
    )
    if not ra or not rb:
        return 0.0
    return len(ra & rb) / len(ra | rb)


# Above this, two findings are proposed to the adjudicator as possibly-the-same.
# Below it they stay separate. The threshold is only ever a *proposal*: nothing
# merges on similarity alone.
#
# It was 0.6, which two models writing about one problem do not come near. On
# one board's 45 findings from two reviewers the most alike of 454 pairs shared
# 0.24 of their words, so the adjudicator was not asked once and the report
# said nothing was corroborated, when eleven pairs were the same finding read
# side by side. Those eleven shared between 0.07 and 0.24.
_SIMILARITY = 0.1

# Or this much of the parts they name, whatever their words. Two findings about
# the same parts are the likeliest to be one finding, and are the pairs whose
# wording has least in common: one reviewer names the capacitor and the other
# what it is too far from. With this, all eleven were among twenty proposed.
_SAME_PARTS = 1 / 3

# The most pairs put to the adjudicator in one run, likeliest first. Each is a
# question to a model, and the adjudicator is as easily a local one that takes
# a quarter of a minute over each as a hosted one that takes a second.
_MOST_COMPARISONS = 60

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}

# What the adjudicator is asked of a pair, and what it is shown of each.
#
# It was shown the two summaries and told to answer false when unsure. A
# summary is one line, and two reviewers put different things in theirs: of
# fifteen pairs on one board that read as one finding (the same line of the
# same report cited, the same fix asked for), it called three the same. Shown
# the whole of each and told what does not make two findings two, the same
# reviewer called ten of them the same, and still kept apart all twelve pairs
# tried that shared parts and were about different things. The five it left
# were one finding that covered more than the other, which is arguable.
SAME_FINDING = """Two reviewers of the same board each wrote one of these findings, without \
seeing the other's. Say whether they are the same finding: the same problem, or the same \
thing left unverified, on the same parts or nets, so that one line on a list of things to fix \
would cover both.

They are the same when their subject is the same and they differ only in wording, in which \
part of the evidence they cite, in how severe they think it is, or in that one of them adds a \
detail or a further point the other does not make.

They are different when their subjects are different parts, different nets or different \
faults, even if they name some of the same parts; and when doing what one recommends would \
leave the subject of the other untouched.

When you cannot tell, answer false. Give your reason in a sentence, then the answer."""

# Both required, which is what a hosted API in strict mode takes (see
# FINDINGS_SCHEMA). The reason comes first so that it is given before the
# answer and not made to fit it.
SAME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["why", "same"],
    "properties": {
        "why": {"type": "string"},
        "same": {"type": "boolean"},
    },
}


def side_by_side(a: dict, b: dict) -> str:
    """Two findings as the adjudicator is shown them."""
    def shown(finding: dict) -> dict:
        return {
            "rule": finding["rule_id"],
            "parts": list(finding["components"]),
            "summary": finding["summary"],
            "evidence": finding.get("evidence", ""),
            "recommendation": finding.get("recommendation", ""),
        }
    return json.dumps({"a": shown(a), "b": shown(b)}, indent=2)


def merge(
    panelists: list[Panelist],
    *,
    adjudicator=None,
    tally: dict | None = None,
    progress: Callable[[str], None] | None = None,
) -> list[dict]:
    """Group identical findings, propose near-identical ones, keep everything.

    ``adjudicator`` is an optional callable ``(a, b) -> bool`` — usually a cheap
    model — answering "are these the same finding?". It can merge or decline; it
    is never given the option to delete, and if it is absent or errors, the two
    findings simply stay separate. Erring toward separate keeps a duplicate on
    the report, which costs a moment; erring toward merged loses a finding.

    ``tally`` is filled with how the comparing went: how many pairs were worth
    asking about, how many were asked, how many were the same, how many were
    left unasked, and why it stopped if it did.
    """
    groups: dict[tuple, dict] = {}
    order: list[tuple] = []

    for panelist in panelists:
        for finding in panelist.findings:
            key = _key(finding)
            group = groups.get(key)
            if group is None:
                group = dict(finding)
                group["sources"] = []
                groups[key] = group
                order.append(key)
            if panelist.model_id not in group["sources"]:
                group["sources"].append(panelist.model_id)
            # Keep the longest recommendation: panelists vary in how much they
            # write, and the fuller one is the more useful to act on.
            if len(finding.get("recommendation", "")) > len(group.get("recommendation", "")):
                group["recommendation"] = finding["recommendation"]
            if len(finding.get("evidence", "")) > len(group.get("evidence", "")):
                group["evidence"] = finding["evidence"]

    merged = [groups[k] for k in order]

    if adjudicator is not None:
        merged = _adjudicate(merged, adjudicator, tally if tally is not None else {}, progress)

    total = len([p for p in panelists if not p.error])
    for group in merged:
        group["agreement"] = f"{len(group['sources'])}/{total}" if total else "0/0"
        group["single_source"] = len(group["sources"]) == 1
    merged.sort(
        key=lambda g: (
            _SEVERITY_RANK.get(g["severity"], 3),
            -len(g["sources"]),
            g["rule_id"],
            g["summary"],
        )
    )
    return merged


def _same_parts(a: dict, b: dict) -> float:
    """How much of the parts two findings name is common to both."""
    pa = {str(c).upper() for c in a["components"]}
    pb = {str(c).upper() for c in b["components"]}
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / len(pa | pb)


def _share_a_reviewer(a: dict, b: dict) -> bool:
    return bool(set(a["sources"]) & set(b["sources"]))


def _ratings(finding: dict) -> dict[str, str]:
    """What each reviewer of a finding rated it."""
    return finding.get("rated") or dict.fromkeys(finding["sources"], finding["severity"])


def _proposals(findings: list[dict]) -> list[tuple[int, int]]:
    """The pairs worth asking about, likeliest first.

    Never two findings that have a reviewer in common. A reviewer that wrote
    two findings did not think them one, and putting them together would add
    no second reviewer to either.

    Whatever each was rated. Only pairs of one severity were proposed, and two
    reviewers that see one problem often weigh it differently: a clearance the
    router had relaxed was an error to one and a warning to the other, in
    nearly the same words, and the two were never compared.
    """
    scored: list[tuple[float, int, int]] = []
    for i, a in enumerate(findings):
        for j in range(i + 1, len(findings)):
            b = findings[j]
            if _share_a_reviewer(a, b):
                continue
            words, parts = _similar(a, b), _same_parts(a, b)
            if words < _SIMILARITY and parts < _SAME_PARTS:
                continue
            # Likeliest first is the pair alike in the most ways together, and
            # what each reviewer called the rule is one of them. By the larger
            # of words and parts, two findings that named the same parts and
            # had nothing else in common came before two a little alike in
            # every way: on one board the ten pairs that were one finding were
            # spread as far as 82nd of 85 proposed, and by the three together
            # all ten were in the first 43. That run stayed under
            # _MOST_COMPARISONS either way; the order decides what a run that
            # reaches it leaves uncompared.
            scored.append((words + parts + _same_rule(a, b), i, j))
    scored.sort(key=lambda t: (-t[0], t[1], t[2]))
    return [(i, j) for _, i, j in scored]


def _adjudicate(
    findings: list[dict],
    adjudicator,
    tally: dict,
    progress: Callable[[str], None] | None = None,
) -> list[dict]:
    """Fold pairs the adjudicator confirms are the same finding."""
    pairs = _proposals(findings)
    tally.update(
        proposed=len(pairs), compared=0, merged=0, not_compared=0,
        stopped=tally.get("stopped", ""),
    )
    if pairs and progress is not None:
        of = f" with {tally['by']}" if tally.get("by") else ""
        progress(
            f"panel: comparing similar findings{of}: "
            f"up to {min(len(pairs), _MOST_COMPARISONS)} pair(s)"
        )

    # Which finding each has been folded into, if any.
    into: dict[int, int] = {}

    def kept(i: int) -> int:
        while i in into:
            i = into[i]
        return i

    # Pairs compared and found to be two findings.
    apart: set[tuple[int, int]] = set()

    for i, j in pairs:
        i, j = sorted((kept(i), kept(j)))
        if i == j:
            # Settled by the comparisons before it: both are one finding now.
            continue
        if (i, j) in apart:
            # And so is this. A finding that has taken another in stands for
            # both, so a third proposed against each of the two comes here once
            # for each: seven of 56 comparisons on one board were a question
            # already answered.
            continue
        finding, other = findings[i], findings[j]
        if _share_a_reviewer(finding, other):
            # Not when they were proposed; one of them has since taken in a
            # finding of the other's reviewer.
            continue
        if tally["stopped"] or tally["compared"] >= _MOST_COMPARISONS:
            tally["not_compared"] += 1
            continue
        try:
            same = bool(adjudicator(finding, other))
        except Exception as exc:  # noqa: BLE001 — an adjudicator that fails leaves them separate
            # And is not asked again. One that is refused or down is so for
            # every pair, and one that says nothing takes its whole patience
            # to say it, each time.
            tally["stopped"] = llm_adapter.error_text(exc) or type(exc).__name__
            tally["not_compared"] += 1
            continue
        tally["compared"] += 1
        if not same:
            apart.add((i, j))
            continue
        tally["merged"] += 1
        into[j] = i
        rated = {**_ratings(finding), **_ratings(other)}
        if len(set(rated.values())) > 1:
            # They agree on the problem and not on its weight. The finding is
            # as severe as the reviewer that thought worst of it, and says who
            # rated it what.
            finding["rated"] = rated
            finding["severity"] = min(rated.values(), key=lambda s: _SEVERITY_RANK.get(s, 3))
        for src in other["sources"]:
            if src not in finding["sources"]:
                finding["sources"].append(src)
        finding["components"] = sorted(set(finding["components"]) | set(other["components"]))
        # Its own wording, and any it had taken in. Pairs are compared likeliest
        # first, so ``other`` may already be two reviewers' finding.
        finding.setdefault("merged_summaries", []).extend(
            [other["summary"], *other.get("merged_summaries", [])]
        )
        if len(other.get("recommendation", "")) > len(finding.get("recommendation", "")):
            finding["recommendation"] = other["recommendation"]

    if pairs and progress is not None:
        progress(
            f"panel: {tally['merged']} of {tally['compared']} pair(s) compared were the same finding"
            + (f"; stopped: {_brief(tally['stopped'])}" if tally["stopped"] else "")
        )
    return [f for i, f in enumerate(findings) if i not in into]


def _compared_said(tally: dict) -> str:
    """One sentence on similar findings that were not compared, if any were not."""
    if not tally:
        return ""
    apart = (
        "findings listed separately may be the same, and the corroborated count is the "
        "least it could be"
    )
    by = tally.get("by") or "the adjudicator"
    left = tally.get("not_compared", 0)
    if tally.get("stopped"):
        how_many = f" with {left} pair(s) still to compare" if left else ""
        return (
            f"similar findings were not all compared ({by} failed{how_many}: "
            f"{_brief(tally['stopped'])}); {apart}"
        )
    if left:
        return (
            f"{left} pair(s) of similar findings were not compared, the least alike of them "
            f"(at most {_MOST_COMPARISONS} are); {apart}"
        )
    return ""


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def run(
    pipeline_dir: Path,
    *,
    entries: list[dict] | None = None,
    adjudicator=None,
    adjudicator_of: Callable[[dict], Any] | None = None,
    now: str = "",
    board: str | None = None,
    progress: Callable[[str], None] | None = None,
    after: After | None = None,
    landed: Callable[[dict], None] | None = None,
) -> dict:
    """Run the panel over a project's artifacts and return the report.

    ``adjudicator_of`` makes the adjudicator out of a routed entry, and is
    given the last routed reviewer that answered. Last, because that is the
    cheapest by the convention a route is ordered on, and the question ("are
    these two the same finding?") does not need the strongest model on the
    panel. One that answered, because the last routed was the adjudicator
    whatever had become of it: refused for lack of credits as a reviewer, it
    was then to be asked to compare what the others found. ``adjudicator`` is
    one already made.

    ``after`` is what else each reviewer is asked once it has reviewed (see
    ``ask_all``). It is not called when the panel does not sit.

    ``landed`` is given the report so far each time a reviewer's turn is
    over: the findings of those who are done, grouped but not yet compared,
    marked ``partial`` and naming who it is ``waiting_on``. A slow reviewer can
    take most of an hour, and a run stopped in that hour left nothing of the
    reviewers that answered in its first minutes, because the only report was
    the one made at the end.

    The report is written by the caller so this stays testable without a
    filesystem, and so a panel run that produces nothing still returns a report
    saying why rather than an empty file.
    """
    entries = panel_entries() if entries is None else entries
    # One pack, sized to the reviewer with the least room. A pack each to its
    # own window would have two reviewers disagree about what they were shown
    # rather than about the board.
    smallest = _smallest_window(entries)
    pack = gather_evidence(
        Path(pipeline_dir), board, _pack_budget(smallest[1]) if smallest else None
    )
    evidence, included = pack.text, pack.included
    # Named only when its window is what cut the pack. One that had room for
    # all of it decided nothing.
    sized_for = (
        {"endpoint": smallest[0], "context_tokens": smallest[1]}
        if smallest and pack.fitted else None
    )

    if not entries:
        return _envelope(
            [], [], included, now, skipped=True,
            reason=(
                "no endpoints are routed to the review_panel task — add at least two in "
                "blpl.toml, ideally from different providers, since the panel's value is that "
                "its members have different blind spots"
            ),
        )
    if not included:
        return _envelope(
            [], [], included, now, skipped=True, linked=pack.linked,
            reason=(
                # Not "run the pipeline first": it has run, and that is not
                # what is wrong.
                f"nothing to review: {_linked_said(pack.linked)}" if pack.linked
                else "no pipeline artifacts to review — run the pipeline first"
            ),
        )

    if progress is not None and pack.cut:
        # Before anyone is asked: a reviewer can take most of an hour, and
        # this is what it is about to spend it on.
        progress(f"panel: {_cut_said(pack.cut, sized_for)}")
    def so_far(done: list[Panelist], waiting: list[Panelist]) -> None:
        # Grouped, and not compared: comparing asks a model about each pair,
        # and is done once, when everyone who will answer has.
        landed(_envelope(
            done, merge(done), included, now, cut=pack.cut, sized_for=sized_for,
            linked=pack.linked, waiting_on=[p.endpoint for p in waiting],
        ))

    panelists = ask_all(entries, evidence, progress, after, so_far if landed is not None else None)

    tally: dict = {}
    if adjudicator is None and adjudicator_of is not None:
        answered = [
            (entry, p) for entry, p in zip(entries, panelists, strict=True) if not p.error
        ]
        # One reviewer alone has nobody to be compared with.
        if len(answered) > 1:
            entry, last = answered[-1]
            tally["by"] = last.endpoint
            try:
                adjudicator = adjudicator_of(entry)
            except Exception as exc:  # noqa: BLE001 — the reviews are in; they are not lost to this
                tally["stopped"] = llm_adapter.error_text(exc)
    findings = merge(panelists, adjudicator=adjudicator, tally=tally, progress=progress)
    return _envelope(
        panelists, findings, included, now, cut=pack.cut, sized_for=sized_for, compared=tally,
        linked=pack.linked,
    )


def _linked_said(linked: list[str]) -> str:
    """One sentence on the artifacts that were links."""
    return (
        f"{', '.join(linked)} {'is' if len(linked) == 1 else 'are'} there as a link, which a "
        "panel does not read through, since a link can point outside the project"
    )


def _envelope(
    panelists: list[Panelist],
    findings: list[dict],
    included: list[str],
    now: str,
    *,
    skipped: bool = False,
    reason: str = "",
    cut: list[dict] | None = None,
    sized_for: dict | None = None,
    compared: dict | None = None,
    linked: list[str] | None = None,
    waiting_on: list[str] | None = None,
) -> dict:
    """The report. ``waiting_on`` makes it the report so far: ``panelists``
    are the reviewers whose turns are over, and these are the rest."""
    answered = [p for p in panelists if not p.error]
    failed = [p for p in panelists if p.error]
    report = {
        "report": "review_panel",
        "schema_version": 1,
        "generated_at": now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "skipped": skipped,
        "ok": not any(f["severity"] == "error" for f in findings),
        "evidence": included,
        "panel": [
            {
                "endpoint": p.endpoint,
                "model_id": p.model_id,
                "findings": len(p.findings),
                "unread": p.unread,
                "error": p.error,
            }
            for p in panelists
        ],
        "summary": {
            "panelists": len(panelists),
            "answered": len(answered),
            "failed": len(failed),
            "findings": len(findings),
            "agreed": sum(1 for f in findings if len(f["sources"]) > 1),
            "single_source": sum(1 for f in findings if len(f["sources"]) == 1),
            "errors": sum(1 for f in findings if f["severity"] == "error"),
        },
        "findings": findings,
    }
    if reason:
        report["reason"] = reason
    said: list[str] = []
    if waiting_on is not None:
        # Written while the panel was still sitting. If no later report took
        # its place, the run was stopped, and this is all there is of it.
        report["partial"] = True
        report["waiting_on"] = waiting_on
        said.append(
            "written before the panel finished"
            + (f", while still waiting on {', '.join(waiting_on)}" if waiting_on
               else ", before what the reviewers found was compared")
        )
    if failed:
        # A panel that quietly shrank is a panel whose agreement counts mean
        # something different than they appear to.
        # Each with its reason. The names alone read as "the models were
        # silent", and sent one user looking for a concurrency fault when both
        # had been refused for lack of credits (HTTP 402): the reason was only
        # on the per-reviewer lines, which the app's default log level hides.
        said.append(
            f"{len(failed)} of {len(panelists)} panelists did not answer "
            f"({'; '.join(f'{p.endpoint}: {_brief(p.error)}' for p in failed)}); "
            f"agreement counts are out of {len(answered)}, not {len(panelists)}"
        )
    for p in answered:
        if p.unread:
            # Kept apart from the ones that did not answer: this reviewer's
            # other findings are in the report, and it is short by these.
            said.append(
                f"{p.endpoint}: {p.unread} of {p.unread + len(p.findings)} findings had no "
                "summary and were left out"
            )
    if linked:
        # Said to whoever reads the report as well as to the reviewers: the
        # review was made without these.
        report["evidence_linked"] = linked
        if not skipped:
            said.append(_linked_said(linked))
    if sized_for:
        # The reviewer whose window the evidence was cut to fit.
        report["evidence_sized_for"] = sized_for
    if cut:
        # In the report, and in the line the app shows under it. The cut was
        # said only inside the pack, to the reviewers; whoever read the report
        # was not told the review was of part of an artifact.
        report["evidence_cut"] = cut
        said.append(_cut_said(cut, sized_for))
    if compared:
        # How the comparing of similar findings went. Findings left apart
        # because nobody could be asked read exactly like findings two
        # reviewers disagree on, and "0 corroborated" like a panel that agreed
        # on nothing.
        report["adjudication"] = {
            "by": compared.get("by", ""),
            "proposed": compared.get("proposed", 0),
            "compared": compared.get("compared", 0),
            "merged": compared.get("merged", 0),
            "not_compared": compared.get("not_compared", 0),
            "stopped": compared.get("stopped", ""),
        }
        if _compared_said(compared):
            said.append(_compared_said(compared))
    if said:
        report["trust_summary"] = "; ".join(said)
    return report


def _brief(error: str, limit: int = 160) -> str:
    """One line of an error, short enough to sit in a sentence."""
    line = " ".join(str(error).split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def write_report(
    pipeline_dir: Path, report: dict, board: str | None = None, *, dated: bool = True,
) -> Path:
    """Write the timestamped report, plus the stable name the UI reads.

    Without ``dated``, the stable name alone: a report so far, which the next
    one replaces. A dated copy is of a report that was finished.
    """
    pipeline_dir = Path(pipeline_dir)
    pipeline_dir.mkdir(parents=True, exist_ok=True)
    stamp = report["generated_at"].replace(":", "").replace("-", "")
    body = json.dumps(report, indent=2) + "\n"
    if dated:
        (pipeline_dir / _qualified(f"review_panel_{stamp}.json", board)).write_text(
            body, encoding="utf-8"
        )
    latest = pipeline_dir / _qualified("review_panel.json", board)
    _replace(latest, body)
    return latest


def _replace(path: Path, body: str) -> None:
    """Write a file whole or not at all.

    A report so far is rewritten while reviewers answer, under the name the
    app reads. Written in place, a run stopped mid-write leaves half a file
    where there had been a report.
    """
    scratch = path.with_name(path.name + ".part")
    scratch.write_text(body, encoding="utf-8")
    os.replace(scratch, path)
