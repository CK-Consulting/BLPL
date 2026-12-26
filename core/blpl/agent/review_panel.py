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

from ..core import llm_adapter

# The artifacts a panelist sees. Ordered by how much a reviewer needs them, and
# capped when large, because the pack has to fit in the smallest context on the
# panel — a local model that silently truncates would review half a board and
# report confidently on the rest.
EVIDENCE = (
    "design_artifact.json",
    "bom_resolved.json",
    "coverage_report.json",
    "gap_report.json",
    "nets.json",
    "validation_report.json",
    "review_report.json",
)

_MAX_ARTIFACT_CHARS = 60_000


def _qualified(name: str, board: str | None) -> str:
    """``bom_resolved.json`` on board ``base`` is ``bom_resolved.base.json``.

    Matches ``project_manifest.artifact_path``; a single-board project keeps the
    unqualified name it already has on disk.
    """
    if not board:
        return name
    stem, _, suffix = name.rpartition(".")
    return f"{stem}.{board}.{suffix}" if stem else f"{name}.{board}"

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


def build_evidence(pipeline_dir: Path, board: str | None = None) -> tuple[str, list[str]]:
    """Assemble the pack every panelist sees, and the list of what is in it.

    Returns the text and the artifact names included. A missing artifact is
    reported rather than skipped, because "no coverage report" changes how much
    weight a reviewer should give the rest.

    ``board`` qualifies the names the way the rest of the pipeline does, so a
    multi-board project reviews the board it was asked about. Without it every
    artifact reads as missing — the panel would answer, honestly but uselessly,
    that there is nothing to review.
    """
    parts: list[str] = []
    included: list[str] = []
    missing: list[str] = []

    for name in EVIDENCE:
        path = Path(pipeline_dir) / _qualified(name, board)
        if not path.is_file():
            missing.append(name)
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            missing.append(f"{name} ({exc})")
            continue
        if len(text) > _MAX_ARTIFACT_CHARS:
            keep = _MAX_ARTIFACT_CHARS // 2
            text = (
                text[:keep]
                + f"\n\n… [{len(text) - _MAX_ARTIFACT_CHARS} characters elided from the middle] …\n\n"
                + text[-keep:]
            )
        parts.append(f"=== {name} ===\n{text}")
        included.append(name)

    if missing:
        parts.insert(
            0,
            "=== artifacts NOT available to this review ===\n"
            + "\n".join(missing)
            + "\nJudge accordingly: anything these would have shown is unreviewed, not clean.",
        )
    return "\n\n".join(parts), included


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


def ask_all(
    entries: list[dict], evidence: str, progress: Callable[[str], None] | None = None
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
    """
    seated = [_seat(entry) for entry in entries]
    lanes: dict[str, list[int]] = {}
    for i, entry in enumerate(entries):
        lanes.setdefault(_server_of(entry), []).append(i)

    one_at_a_time = threading.Lock()

    def say(line: str) -> None:
        if progress is not None:
            with one_at_a_time:
                progress(line)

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


# Above this, two findings in the same severity are proposed to the adjudicator
# as possibly-the-same. Below it they stay separate. The threshold is only ever
# a *proposal*: nothing merges on similarity alone.
_SIMILARITY = 0.6

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}


def merge(panelists: list[Panelist], *, adjudicator=None) -> list[dict]:
    """Group identical findings, propose near-identical ones, keep everything.

    ``adjudicator`` is an optional callable ``(a, b) -> bool`` — usually a cheap
    model — answering "are these the same finding?". It can merge or decline; it
    is never given the option to delete, and if it is absent or errors, the two
    findings simply stay separate. Erring toward separate keeps a duplicate on
    the report, which costs a moment; erring toward merged loses a finding.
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
        merged = _adjudicate(merged, adjudicator)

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


def _adjudicate(findings: list[dict], adjudicator) -> list[dict]:
    """Fold pairs the adjudicator confirms are the same finding."""
    out: list[dict] = []
    absorbed: set[int] = set()

    for i, finding in enumerate(findings):
        if i in absorbed:
            continue
        for j in range(i + 1, len(findings)):
            if j in absorbed:
                continue
            other = findings[j]
            if other["severity"] != finding["severity"]:
                continue
            if _similar(finding, other) < _SIMILARITY:
                continue
            try:
                same = bool(adjudicator(finding, other))
            except Exception:  # noqa: BLE001 — an adjudicator that fails leaves them separate
                same = False
            if not same:
                continue
            absorbed.add(j)
            for src in other["sources"]:
                if src not in finding["sources"]:
                    finding["sources"].append(src)
            finding["components"] = sorted(set(finding["components"]) | set(other["components"]))
            finding.setdefault("merged_summaries", []).append(other["summary"])
            if len(other.get("recommendation", "")) > len(finding.get("recommendation", "")):
                finding["recommendation"] = other["recommendation"]
        out.append(finding)
    return out


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def run(
    pipeline_dir: Path,
    *,
    entries: list[dict] | None = None,
    adjudicator=None,
    now: str = "",
    board: str | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Run the panel over a project's artifacts and return the report.

    The report is written by the caller so this stays testable without a
    filesystem, and so a panel run that produces nothing still returns a report
    saying why rather than an empty file.
    """
    entries = panel_entries() if entries is None else entries
    evidence, included = build_evidence(Path(pipeline_dir), board)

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
            [], [], included, now, skipped=True,
            reason="no pipeline artifacts to review — run the pipeline first",
        )

    panelists = ask_all(entries, evidence, progress)
    findings = merge(panelists, adjudicator=adjudicator)
    return _envelope(panelists, findings, included, now)


def _envelope(
    panelists: list[Panelist],
    findings: list[dict],
    included: list[str],
    now: str,
    *,
    skipped: bool = False,
    reason: str = "",
) -> dict:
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
    if said:
        report["trust_summary"] = "; ".join(said)
    return report


def _brief(error: str, limit: int = 160) -> str:
    """One line of an error, short enough to sit in a sentence."""
    line = " ".join(str(error).split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def write_report(pipeline_dir: Path, report: dict, board: str | None = None) -> Path:
    """Write the timestamped report, plus the stable name the UI reads."""
    pipeline_dir = Path(pipeline_dir)
    pipeline_dir.mkdir(parents=True, exist_ok=True)
    stamp = report["generated_at"].replace(":", "").replace("-", "")
    body = json.dumps(report, indent=2) + "\n"
    (pipeline_dir / _qualified(f"review_panel_{stamp}.json", board)).write_text(
        body, encoding="utf-8"
    )
    latest = pipeline_dir / _qualified("review_panel.json", board)
    latest.write_text(body, encoding="utf-8")
    return latest
