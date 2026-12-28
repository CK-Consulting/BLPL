"""Where each pin of a library symbol came from, and whether the record still fits.

A library symbol is treated as the authority on a part: Stage 5 wires what it
says, and ERC judges the board by its pin types. Nothing recorded why a pin is
what it is. A symbol's ``Datasheet`` property names a URL, with no revision and
no page, and a vendor replaces the file behind a URL without telling anyone.
When a pin turns out wrong, or a vendor revises a part, "which document did we
read this from, and which revision of it" had no answer but someone's memory.

So a symbol may carry a record beside its library::

    <root>/<Lib>.kicad_symdir/<Name>.kicad_sym       the symbol
    <root>/<Lib>.provenance/<Name>.symbol.yaml       its record

The record names its documents by the SHA-256 of the file that was read, and
says for every pin what it is, where in which document that is stated, and how
far anyone has checked: ``unknown``, ``claimed`` or ``reviewed``. The schema is
``schemas/part_provenance.v1.json``; docs/part-provenance.md describes it.

**A citation is a claim, not a check.** A datasheet extraction on a real
project named another manufacturer and gave another kind of part's ratings,
every one with a page and a section cited. So a cited source is ``claimed``
until a named person has compared the pin with the page, and nothing here
promotes one to the other.

**The record repeats the pin's name and type on purpose.** That is what ties it
to the symbol. A pin retyped in the library without its record no longer
matches it, and ``check_root`` reports the pin, so the record cannot go on
vouching for something it never described.

``.provenance`` is not a library root and cannot become one: lookups probe
``<Lib>.kicad_symdir`` and ``<Lib>.pretty`` by exact name, as they do beside a
``<Lib>.source`` directory.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import yaml

from ..emitter import loaders, sexpr
from . import schema as _schema

SCHEMA_NAME = "part_provenance"
RECORD_DIR_SUFFIX = ".provenance"
SYMBOL_RECORD_SUFFIX = ".symbol.yaml"

# Most checked first. ``unrecorded`` is not a status a record can give: it
# counts the pins no readable record covers.
STATUSES = ("reviewed", "claimed", "unknown")
UNRECORDED = "unrecorded"

_SYMDIR_SUFFIX = ".kicad_symdir"
_SYM_SUFFIX = ".kicad_sym"


class RecordError(ValueError):
    """A record that cannot be read as one: not YAML, or not the schema's shape."""


class _TextLoader(yaml.SafeLoader):
    """YAML in which a value is the text that was written.

    The stock loader reads ``revision: 1.10`` as the number 1.1, a bare
    ``2026-01-02`` as a date object, and ``1:`` as an integer key. Each is a
    guess, and a record that changes a revision while being read is worse than
    no record. Only null keeps its meaning: ``source: null`` has to be able to
    say that nothing is known.
    """


_TextLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag == "tag:yaml.org,2002:null"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def _mapping(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict:
    """A mapping in which no key is written twice.

    YAML keeps the last of two equal keys and says nothing. Two entries for one
    pin are two claims about it, and dropping one silently hides exactly the
    disagreement a record exists to show.
    """
    seen: set[str] = set()
    for key_node, _value in node.value:
        if isinstance(key_node, yaml.ScalarNode):
            key = loader.construct_scalar(key_node)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"{key!r} is written twice in one mapping", key_node.start_mark
                )
            seen.add(key)
    return loader.construct_mapping(node, deep=True)


_TextLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def load_record(path: Path | str) -> dict[str, Any]:
    """Read and validate one record. Raises ``RecordError`` saying what is wrong."""
    path = Path(path)
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_TextLoader)  # noqa: S506 - a SafeLoader subclass
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise RecordError(f"cannot be read: {' '.join(str(exc).split())}") from exc
    if not isinstance(data, dict):
        raise RecordError("is not a mapping")
    errors = sorted(_schema.validator(SCHEMA_NAME).iter_errors(data), key=lambda e: [str(p) for p in e.absolute_path])
    if errors:
        shown = "; ".join(
            f"{'/'.join(str(p) for p in e.absolute_path) or 'record'}: {e.message}" for e in errors[:5]
        )
        more = f"; and {len(errors) - 5} more" if len(errors) > 5 else ""
        raise RecordError(f"does not fit the schema: {shown}{more}")
    data.setdefault("documents", {})
    return data


def symbols_in(root: Path | str, flat_cache: dict[Path, sexpr.Sexp] | None = None) -> list[tuple[str, str]]:
    """Every ``(library, name)`` a root holds, in both layouts the resolver accepts.

    A flat library file is parsed here to list its symbols; ``flat_cache``
    keeps that parse for ``symbol_pins``, so the file is read once per check.
    """
    root = Path(root)
    found: dict[tuple[str, str], None] = {}
    for lib_dir in sorted(root.glob(f"*{_SYMDIR_SUFFIX}")):
        if lib_dir.is_dir():
            for sym in sorted(lib_dir.glob(f"*{_SYM_SUFFIX}")):
                found[(lib_dir.name[: -len(_SYMDIR_SUFFIX)], sym.stem)] = None
    for flat in sorted(root.glob(f"*{_SYM_SUFFIX}")):
        if not flat.is_file():
            continue
        try:
            parsed = sexpr.parse(flat.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, sexpr.ParseError):
            continue  # nothing resolves from it either; Stage 7 is where a broken library is reported
        if flat_cache is not None:
            flat_cache[flat] = parsed
        for sym in sexpr.find_all(parsed, "symbol"):
            if len(sym) >= 2 and isinstance(sym[1], str):
                found.setdefault((flat.stem, sexpr.unquote(sym[1])), None)
    return list(found)


def symbol_pins(
    root: Path | str, lib: str, name: str, flat_cache: dict[Path, sexpr.Sexp] | None = None
) -> dict[str, tuple[str, str]]:
    """``{number: (name, electrical type)}`` for every pin of every unit.

    The pins the pipeline wires, read the way it reads them
    (``loaders.load_symbol_units``): a derived symbol's pins are its parent's,
    and a number drawn in two body styles is one pin.
    """
    units = loaders.load_symbol_units(f"{lib}:{name}", [Path(root)], flat_cache=flat_cache)
    return {rec["number"]: (rec["name"], rec["etype"]) for unit in sorted(units) for rec in units[unit]}


def record_path(lib: str, name: str) -> str:
    """Where a symbol's record sits, relative to its library root."""
    return f"{lib}{RECORD_DIR_SUFFIX}/{name}{SYMBOL_RECORD_SUFFIX}"


def _natural(pin: str) -> list:
    """A1, A2, A10 — not A1, A10, A2."""
    return [(0, int(run), "") if run.isdigit() else (1, 0, run) for run in re.findall(r"\d+|\D+", pin)]


def _finding(code: str, message: str, pin: str | None = None) -> dict[str, Any]:
    return {"code": code, "pin": pin, "message": message}


def _entry(part: str, kind: str, record: str | None, pins: int, status: dict[str, int],
           findings: list[dict[str, Any]]) -> dict[str, Any]:
    return {"part": part, "kind": kind, "record": record, "pins": pins, "status": status, "findings": findings}


def _blank() -> dict[str, int]:
    return dict.fromkeys((*STATUSES, UNRECORDED), 0)


def _check_documents(root: Path, documents: dict[str, dict]) -> list[dict[str, Any]]:
    """A copy the record says is kept has to be there, and be the file it names."""
    findings: list[dict[str, Any]] = []
    top = root.resolve()
    for key in sorted(documents):
        doc = documents[key]
        kept, digest = doc.get("kept"), doc.get("sha256")
        if not kept:
            continue
        target = (root / kept).resolve()
        if not target.is_relative_to(top):
            findings.append(_finding("kept_outside_root", f"document {key!r}: kept at {kept!r}, which is outside the library root"))
            continue
        if not target.is_file():
            findings.append(_finding("kept_missing", f"document {key!r}: no file at {kept!r}"))
            continue
        if not digest:
            findings.append(_finding(
                "document_not_pinned",
                f"document {key!r}: a copy is kept at {kept!r} and the record gives no sha256 for it",
            ))
            continue
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != digest:
            findings.append(_finding(
                "kept_differs",
                f"document {key!r}: the file at {kept!r} has sha256 {actual}, and the record says {digest}",
            ))
    return findings


def _check_pin(number: str, entry: dict, documents: dict[str, dict]) -> list[dict[str, Any]]:
    """What a pin's status asserts has to be backed by what the entry gives."""
    status, source = entry["status"], entry.get("source")
    if (status == "unknown") != (source is None):
        said = "gives a source" if source else "gives no source"
        return [_finding("status_source_mismatch", f"pin {number} is marked {status} and {said}", number)]
    if source is None:
        return []
    doc = documents.get(source["document"])
    if doc is None:
        return [_finding(
            "unknown_document", f"pin {number} cites document {source['document']!r}, which the record does not define", number,
        )]
    findings: list[dict[str, Any]] = []
    page, pages = source.get("page"), doc.get("page_count")
    if page and pages and int(page) > int(pages):
        findings.append(_finding(
            "page_out_of_range", f"pin {number} cites page {page} of {source['document']!r}, which has {pages} pages", number,
        ))
    if status == "reviewed":
        # A review is a statement someone can be asked about: which page they
        # looked at, who they are, when, and exactly which file it was.
        if not page:
            findings.append(_finding("page_required", f"pin {number} is marked reviewed and cites no page", number))
        if not (entry.get("by") and entry.get("date")):
            findings.append(_finding("review_unsigned", f"pin {number} is marked reviewed and does not say by whom and when", number))
        if not doc.get("sha256"):
            findings.append(_finding(
                "document_not_pinned",
                f"pin {number} is marked reviewed against {source['document']!r}, which has no sha256: "
                "the review cannot be tied to a file",
                number,
            ))
    return findings


def _check_symbol(
    root: Path, lib: str, name: str, require_records: bool, flat_cache: dict[Path, sexpr.Sexp]
) -> dict[str, Any]:
    part = f"{lib}:{name}"
    findings: list[dict[str, Any]] = []
    status = _blank()
    rel = record_path(lib, name)
    has_record = (root / rel).is_file()
    try:
        pins = symbol_pins(root, lib, name, flat_cache)
    except Exception as exc:  # noqa: BLE001 - whatever stops the symbol being read is the finding
        # Nothing can be compared with a symbol that cannot be read, and
        # reporting every recorded pin as missing from it would bury the one
        # thing that is wrong.
        findings.append(_finding("unreadable_symbol", f"the symbol cannot be read: {type(exc).__name__}: {exc}"))
        return _entry(part, "symbol", rel if has_record else None, 0, status, findings)

    if not has_record:
        status[UNRECORDED] = len(pins)
        if require_records:
            findings.append(_finding("no_record", f"no record at {rel}"))
        return _entry(part, "symbol", None, len(pins), status, findings)

    def unusable(code: str, message: str) -> dict[str, Any]:
        status[UNRECORDED] = len(pins)
        findings.append(_finding(code, message))
        return _entry(part, "symbol", rel, len(pins), status, findings)

    try:
        record = load_record(root / rel)
    except RecordError as exc:
        return unusable("unreadable_record", f"{rel} {exc}")
    if record["part"] != part or record["kind"] != "symbol":
        return unusable(
            "wrong_part",
            f"{rel} says it describes {record['kind']} {record['part']}, and is filed as the record of symbol {part}",
        )

    documents = record["documents"]
    findings.extend(_check_documents(root, documents))
    recorded = record["pins"]
    for number in sorted(set(pins) | set(recorded), key=_natural):
        if number not in recorded:
            status[UNRECORDED] += 1
            findings.append(_finding("pin_not_recorded", f"the symbol has pin {number} and the record does not", number))
            continue
        if number not in pins:
            findings.append(_finding("pin_not_in_symbol", f"the record has pin {number} and the symbol does not", number))
            continue
        entry = recorded[number]
        sym_name, sym_type = pins[number]
        wrong: list[dict[str, Any]] = []
        if entry["name"] != sym_name:
            wrong.append(_finding(
                "name_differs", f"the record names pin {number} {entry['name']!r} and the symbol names it {sym_name!r}", number,
            ))
        if entry["type"] != sym_type:
            wrong.append(_finding(
                "type_differs", f"the record types pin {number} {entry['type']} and the symbol types it {sym_type}", number,
            ))
        wrong.extend(_check_pin(number, entry, documents))
        findings.extend(wrong)
        # An entry that is wrong vouches for nothing. Counting it as what it
        # claims would have the summary say "reviewed" about a pin the lines
        # below it say was not.
        status["unknown" if wrong else entry["status"]] += 1
    return _entry(part, "symbol", rel, len(pins), status, findings)


def check_root(root: Path | str, *, require_records: bool = False) -> dict[str, Any]:
    """Check every symbol in one library root against its record.

    A symbol with no record is counted, under ``unrecorded``, and is a finding
    only with ``require_records``: a library adopts this one part at a time,
    and a check that failed on everything not yet written would be switched
    off before it caught anything. A record that is there has to be right.
    """
    root = Path(root)
    flat_cache: dict[Path, sexpr.Sexp] = {}
    symbols = symbols_in(root, flat_cache)
    parts = [_check_symbol(root, lib, name, require_records, flat_cache) for lib, name in symbols]

    # A record nothing reads is a record nobody will notice going stale: the
    # symbol was renamed or removed, or the file is misnamed and its symbol is
    # being counted as having none.
    known = {record_path(lib, name) for lib, name in symbols}
    for rec_dir in sorted(root.glob(f"*{RECORD_DIR_SUFFIX}")):
        if not rec_dir.is_dir():
            continue
        for path in sorted(rec_dir.iterdir()):
            rel = f"{rec_dir.name}/{path.name}"
            if path.name.endswith(SYMBOL_RECORD_SUFFIX):
                if rel not in known:
                    parts.append(_entry(rel, "record", rel, 0, _blank(), [
                        _finding("orphan_record", f"{rel} is the record of a symbol this root does not hold"),
                    ]))
            elif path.suffix in (".yaml", ".yml"):
                parts.append(_entry(rel, "record", rel, 0, _blank(), [
                    _finding("unrecognised_record", f"{rel} is not named <Name>{SYMBOL_RECORD_SUFFIX}, so nothing reads it"),
                ]))

    status = _blank()
    for part in parts:
        for key, count in part["status"].items():
            status[key] += count
    findings = sum(len(p["findings"]) for p in parts)
    return {
        "root": str(root),
        "ok": findings == 0,
        "summary": {
            "symbols": len(symbols),
            "with_record": sum(1 for p in parts if p["kind"] == "symbol" and p["record"]),
            "pins": sum(p["pins"] for p in parts),
            "status": status,
            "findings": findings,
        },
        "parts": parts,
    }


def render(report: dict[str, Any]) -> str:
    """The report as the lines the command prints."""
    s = report["summary"]
    counts = ", ".join(f"{s['status'][k]} {k}" for k in STATUSES)
    lines = [
        f"part-provenance: {report['root']}",
        f"  {s['symbols']} symbol{'' if s['symbols'] == 1 else 's'}, {s['with_record']} with a record",
        f"  {s['pins']} pin{'' if s['pins'] == 1 else 's'}: {counts}, {s['status'][UNRECORDED]} with no record",
    ]
    for part in report["parts"]:
        for f in part["findings"]:
            lines.append(f"  {part['part']}: {f['message']} [{f['code']}]")
    return "\n".join(lines)
