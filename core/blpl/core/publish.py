"""Copy a board's latest emitted KiCad project to fixed names that git tracks.

Stage 6 writes into ``.pipeline/`` under a timestamped stem
(``verdacor-ear-tag_2026-10-16_124325Z.kicad_pcb``), and ``.pipeline/`` is
gitignored. That is right for a build directory and wrong for the one thing
an outside firm asks for: the board as it was when it shipped. Nothing in the
project's history held a schematic or a board at all.

Unignoring ``.pipeline/`` would commit every run, each under a new name, so a
diff between two runs would be a delete and an add. Instead the latest emit is
copied to one fixed set of names per board,

    <board dir>/kicad/<project>.kicad_pro
    <board dir>/kicad/<project>.kicad_sch
    <board dir>/kicad/<project>.kicad_pcb

and overwritten by the next run. Git then holds one copy per board, and its
history is the history of the board: each run that changed it is a diff.

Named after the project, not the board, because that is the name the emitted
schematic's symbol instances already carry (``(project "<name>")``) and KiCad
matches them to the ``.kicad_pro`` by name. Each board has its own directory,
so the names cannot collide. The board and schematic are copied byte for byte;
only the ``.kicad_pro``, which names its own files, is rewritten, and that is
JSON.

The project also carries its own libraries, because the ones it was built
from are not portable. ``.pipeline/``'s library tables hold absolute paths,
which differ between a host emit and a containerised autoroute and mean
nothing on an outside engineer's machine; without any table KiCad loads the
files but reports every symbol and footprint as missing from its library (91
of 145 ERC violations on verdacor-ear-tag were that, and nothing else). So
``kicad/libs/`` holds exactly the symbols and footprints this board uses, under
the nicknames the files already name, and ``kicad/sym-lib-table`` and
``kicad/fp-lib-table`` point at them through ``${KIPRJMOD}``. Symbols come from
the schematic's own cache (already flattened, so nothing ``extends`` a parent
that is not there); footprints are copied from the library files this emit
resolved them from.

What the run said about the board travels with it, in ``kicad/reports/``. The
review, the ERC and DRC results and the router's result are also written to
``.pipeline/``, so a project that was run in one place and read in another
arrived with a board that had 6 connections open and 7 DRC violations and
nothing saying which (verdacor-pet-collar's first run). They are small, they
are text, and each has one fixed name per board, so the same rule holds for
them as for the board: one copy, overwritten by the next run, and git's
history of the file is the history of the findings. See ``publish_reports``.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from blpl.emitter import sch as _sch, sexpr

PUBLISH_DIRNAME = "kicad"
_SUFFIXES = (".kicad_pro", ".kicad_sch", ".kicad_pcb")
RULES_SUFFIX = ".kicad_dru"
# Stage 6's stamp, as stage6_compile_kicad._utc_stamp writes it.
_STAMP = re.compile(r"_\d{4}-\d{2}-\d{2}_\d{6}Z$")
LIBS_DIRNAME = "libs"
REPORTS_DIRNAME = "reports"
# The artifacts a person reads to learn how a run went, as (name, suffix) the
# way project_manifest.artifact_path names them. Not the inputs to the next
# stage (hdm.yaml, bom.json and the rest): those are rebuilt from the design
# documents, and a tracked copy would only be a second place for them to be
# out of date.
REPORTS = (
    ("review", "md"),
    ("review_report", "json"),
    ("validation_report", "json"),
    ("autoroute_report", "json"),
    ("manual_library_work", "md"),
)
# The symbol library format of the KiCad this pipeline targets (10.x).
_SYMBOL_LIB_VERSION = "20251024"


def project_name(base: str, board: str | None) -> str:
    """The project name inside an emitted stem: ``<project>[_<board>]_<stamp>``."""
    stem = _STAMP.sub("", base)
    if board and stem.endswith(f"_{board}"):
        stem = stem[: -len(board) - 1]
    return stem


def publish(
    base_dir: Path, base: str, dest_dir: Path, name: str, *, board: str | None = None,
    footprints_root: Path | None = None,
) -> dict[str, Path]:
    """Copy ``base_dir/<base>.kicad_*`` to ``dest_dir/<name>.kicad_*``.

    Returns the published paths by kind (``pro``, ``sch``, ``pcb``, ``libs``),
    or nothing when the emit is not a whole project. All three or none: a
    board published beside the schematic of an earlier run is a pair that
    disagree while looking like one design, which is worse than a tracked copy
    one run behind. ``stage6-plugin`` alone writes only a board (Codex, PR
    #40); with ``--stamp`` shared with ``stage6`` it is whole and publishes.

    A schematic written as pages is published whole: the root as
    ``<name>.kicad_sch`` and each page beside it as ``<name>-pNN.kicad_sch``,
    flat, because the release packages take the files of ``kicad/`` and not
    its folders. The root is rewritten to name them there. Pages a run with
    more of them left behind are removed: KiCad would not load them, and a
    reader of the folder would.
    """
    srcs = {s: Path(base_dir) / f"{base}{s}" for s in _SUFFIXES}
    absent = [p.name for p in srcs.values() if not p.is_file()]
    if absent:
        print(f"        publish: skipped, {', '.join(absent)} not emitted; "
              "the tracked copy in kicad/ is unchanged")
        return {}
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    pages: dict[str, bytes] = {}
    # Read all of it before writing any: a root naming a page that is not
    # there raises here, and the tracked project stays the last whole one.
    content: dict[str, bytes] = {}
    for suffix, src in srcs.items():
        data = src.read_bytes()
        if suffix == ".kicad_pro":
            data = _renamed_project(data, base, name)
        elif suffix == ".kicad_sch":
            data, pages = _flattened_sheets(src, data, name)
        content[suffix] = data
    for suffix, data in content.items():
        dest = dest_dir / f"{name}{suffix}"
        _write_atomic(dest, data)
        out[suffix.removeprefix(".kicad_")] = dest
    # The board's custom rules, when the route wrote some (a part with its
    # own clearance, krt_route.write_part_rules): KiCad reads them by the
    # project's name, and without them its check fails what the project
    # allowed. Removed when this board has none, or last run's would pass it.
    rules = Path(base_dir) / f"{base}{RULES_SUFFIX}"
    dest = dest_dir / f"{name}{RULES_SUFFIX}"
    if rules.is_file():
        _write_atomic(dest, rules.read_bytes())
        out["dru"] = dest
    else:
        dest.unlink(missing_ok=True)
    for page, data in pages.items():
        _write_atomic(dest_dir / page, data)
    for old in dest_dir.glob(f"{name}-p*.kicad_sch"):
        if _PAGE.fullmatch(old.name[len(name):]) and old.name not in pages:
            old.unlink()
    out.update(_publish_libraries(Path(base_dir), out, dest_dir, board, footprints_root))
    return out


# What follows the project's name in a published page's: ``-p02.kicad_sch``.
_PAGE = re.compile(r"-p\d+\.kicad_sch")


def _flattened_sheets(root: Path, data: bytes, name: str) -> tuple[bytes, dict[str, bytes]]:
    """The root as published, and its pages by the names they are published under.

    A single-sheet schematic comes back as it went in, byte for byte. A paged
    one has each ``Sheetfile`` changed from the page's place under
    ``.pipeline/`` to its name beside the published root, through the parser:
    the pages themselves name no file and are copied as they are.
    """
    tree = sexpr.parse(data.decode("utf-8"))
    pages: dict[str, bytes] = {}
    for node in sexpr.find_all(tree, "sheet"):
        for prop in sexpr.find_all(node, "property"):
            if sexpr.unquote(prop[1]) != "Sheetfile":
                continue
            src = root.parent / sexpr.unquote(prop[2])
            m = re.search(r"-p(\d+)\.kicad_sch$", src.name)
            if m is None:
                raise ValueError(f"{root.name} names a sheet this pipeline did not write: {src.name}")
            page = f"{name}-p{m.group(1)}.kicad_sch"
            pages[page] = src.read_bytes()
            prop[2] = sexpr.quote(page)
    if not pages:
        return data, {}
    return sexpr.dump_top(tree).encode("utf-8"), pages


def publish_reports(
    pipeline_dir: Path, dest_dir: Path, *, board: str | None = None, pcb: Path | None = None,
) -> list[Path]:
    """Copy this board's run reports to ``dest_dir/reports/`` under fixed names.

    Each is copied byte for byte under its plain name, without the board
    qualifier ``.pipeline/`` gives it, because ``dest_dir`` is already the
    board's own. A report that does not exist is skipped, and one that no
    longer exists is removed from the tracked copy: a review from a run before
    the last would read as a statement about a board it never saw. ``reports/``
    itself goes when nothing is left in it.

    ``pcb`` is the board the reports are published beside, as it stands in
    ``.pipeline/``. A report older than it is treated as absent. A new compile
    or a route replaces the board and leaves the last validation and review
    where they were, so without this the tracked folder would hold a routed
    board under the DRC result of the unrouted one, and if the next stage then
    failed it would stay that way (Codex, PR #113). Every stage writes its
    report after it has finished with the board, so a report at least as new
    as the board file is about that board. ``manual_library_work.md`` is
    exempt: Stage 5 writes it before there is a board at all.

    ``manual_library_work.md`` is written once per project, never per board,
    so it alone is also looked for under its bare name. Nothing else is: a
    bare ``review.md`` beside a declared board's is some other run's.
    """
    pipeline_dir = Path(pipeline_dir)
    reports = Path(dest_dir) / REPORTS_DIRNAME
    out: list[Path] = []
    for name, suffix in REPORTS:
        dest = reports / f"{name}.{suffix}"
        candidates = [pipeline_dir / (f"{name}.{board}.{suffix}" if board else f"{name}.{suffix}")]
        if board and name == "manual_library_work":
            candidates.append(pipeline_dir / f"{name}.{suffix}")
        src = next((c for c in candidates if c.is_file()), None)
        if src is not None and name != "manual_library_work" and _older(src, pcb):
            src = None
        if src is None:
            dest.unlink(missing_ok=True)
            continue
        reports.mkdir(parents=True, exist_ok=True)
        _write_atomic(dest, src.read_bytes())
        out.append(dest)
    if reports.is_dir() and not any(reports.iterdir()):
        reports.rmdir()
    return out


def _older(report: Path, pcb: Path | None) -> bool:
    """Whether ``report`` was written before ``pcb`` last changed."""
    if pcb is None or not Path(pcb).is_file():
        return False
    return report.stat().st_mtime_ns < Path(pcb).stat().st_mtime_ns


def _publish_libraries(
    pipeline_dir: Path, out: dict[str, Path], dest_dir: Path, board: str | None,
    footprints_root: Path | None = None,
) -> dict[str, Path]:
    """Write ``libs/`` and the two tables beside the published project.

    Built in a fresh directory and swapped in whole, so a library a part no
    longer uses does not linger in the next commit.
    """
    staging = dest_dir / f".{LIBS_DIRNAME}.new"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    sym_nicks: list[str] = []
    fp_nicks: list[str] = []
    missing: list[str] = []
    if "sch" in out:
        sym_nicks = _write_symbol_libs(out["sch"], staging)
    if "pcb" in out:
        fp_nicks, missing = _write_footprint_libs(
            out["pcb"], staging, pipeline_dir, board, footprints_root)
    final = dest_dir / LIBS_DIRNAME
    if final.exists():
        shutil.rmtree(final)
    staging.rename(final)

    _write_atomic(dest_dir / "sym-lib-table", _table(
        "sym_lib_table", sym_nicks, lambda n: f"${{KIPRJMOD}}/{LIBS_DIRNAME}/{n}.kicad_sym").encode())
    _write_atomic(dest_dir / "fp-lib-table", _table(
        "fp_lib_table", fp_nicks, lambda n: f"${{KIPRJMOD}}/{LIBS_DIRNAME}/{n}.pretty").encode())
    if missing:
        # Said, not swallowed: the board still opens, but these footprints
        # will read as missing from their library in an outside KiCad.
        print("        publish: no library file found for " + ", ".join(missing))
    return {"libs": final}


def _write_symbol_libs(sch_path: Path, libs: Path) -> list[str]:
    by_nick: dict[str, list] = {}
    seen: set[str] = set()
    # Every page's cache, not the root's alone: the root of a paged schematic
    # is an index, and its cache holds the power flags and nothing a part uses.
    for path in (sch_path, *_sch.sheet_files(sch_path)):
        tree = sexpr.parse(path.read_text(encoding="utf-8"))
        cache = sexpr.find(tree, "lib_symbols") or []
        for sym in sexpr.find_all(cache, "symbol"):
            lib_id = sexpr.unquote(sym[1])
            nick, sep, name = lib_id.partition(":")
            if not sep or lib_id in seen:
                continue
            seen.add(lib_id)
            # The cache names a symbol by its lib_id; a library names it bare.
            by_nick.setdefault(nick, []).append(["symbol", sexpr.quote(name), *sym[2:]])
    for nick, symbols in by_nick.items():
        lib = ["kicad_symbol_lib", ["version", _SYMBOL_LIB_VERSION],
               ["generator", sexpr.quote("blpl.publish")], *symbols]
        (libs / f"{nick}.kicad_sym").write_text(sexpr.dump_top(lib), encoding="utf-8")
    return sorted(by_nick)


def _write_footprint_libs(
    pcb_path: Path, libs: Path, pipeline_dir: Path, board: str | None,
    footprints_root: Path | None = None,
) -> tuple[list[str], list[str]]:
    """Copy each footprint the board names from where it was built from.

    ``footprints_root``, when given, is the root the board was actually built
    against (``stage6-plugin --footprints-root``) and is the only place looked:
    a same-named footprint found through stage6's table instead could differ
    from the one on the board."""
    tree = sexpr.parse(pcb_path.read_text(encoding="utf-8"))
    wanted = sorted({sexpr.unquote(fp[1]) for fp in sexpr.find_all(tree, "footprint")
                     if len(fp) > 1 and ":" in sexpr.unquote(fp[1])})
    uris = _table_uris(pipeline_dir, "fp-lib-table", board)
    nicks: set[str] = set()
    missing: list[str] = []
    for lib_id in wanted:
        nick, _, name = lib_id.partition(":")
        if footprints_root is not None:
            src = Path(footprints_root) / f"{nick}.pretty" / f"{name}.kicad_mod"
        else:
            uri = uris.get(nick)
            src = Path(os.path.expandvars(uri)) / f"{name}.kicad_mod" if uri else None
        if src is None or not src.is_file():
            missing.append(lib_id)
            continue
        (libs / f"{nick}.pretty").mkdir(exist_ok=True)
        shutil.copyfile(src, libs / f"{nick}.pretty" / f"{name}.kicad_mod")
        nicks.add(nick)
    return sorted(nicks), missing


def _table_uris(pipeline_dir: Path, table: str, board: str | None) -> dict[str, str]:
    """Nickname → uri from the table this emit wrote, the board's own first."""
    for path in ([pipeline_dir / f"{table}.{board}"] if board else []) + [pipeline_dir / table]:
        if path.is_file():
            tree = sexpr.parse(path.read_text(encoding="utf-8"))
            out = {}
            for lib in sexpr.find_all(tree, "lib"):
                name, uri = sexpr.find(lib, "name"), sexpr.find(lib, "uri")
                if name and uri:
                    out[sexpr.unquote(name[1])] = sexpr.unquote(uri[1])
            return out
    return {}


def _table(kind: str, nicks: list[str], uri) -> str:
    rows = [["lib", ["name", sexpr.quote(n)], ["type", sexpr.quote("KiCad")],
             ["uri", sexpr.quote(uri(n))], ["options", '""'], ["descr", '""']] for n in nicks]
    return sexpr.dump_top([kind, ["version", "7"], *rows])


def _renamed_project(data: bytes, old: str, new: str) -> bytes:
    """The project file with its own stem renamed, and nothing else touched.

    It names its files in ``meta.filename`` and the sheet list. Matched as
    whole strings, never as substrings: a net class or a text variable that
    happened to contain the stem must not change.
    """
    renames = {old: new, **{f"{old}{s}": f"{new}{s}" for s in _SUFFIXES}}

    def walk(v):
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            return renames.get(v, v)
        return v

    return (json.dumps(walk(json.loads(data)), indent=2) + "\n").encode("utf-8")


def _write_atomic(path: Path, data: bytes) -> None:
    # Unchanged content is left alone, so a re-run that emitted the same board
    # does not churn the file's mtime (and an editor watching it).
    if path.is_file() and path.read_bytes() == data:
        return
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
