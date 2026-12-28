"""Pipeline orchestrator CLI.

Subcommands wired:
  stage0-det       — deterministic Markdown -> design_artifact.json (no LLM)
  stage0-llm       — LLM Markdown -> design_artifact.json
  stage0-compare   — diff two design_artifact.json files (deterministic vs llm)
  stage1           — LLM design_artifact -> bom.json
  stage2           — scan KiCad libraries for coverage of a bom.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

from . import (
    llm_adapter,
    project_manifest,
    schema,
    stage0_compare,
    stage0_deterministic,
    stage0_llm,
    stage1_resolve_bom,
    stage2_library_lookup,
    stage3_generate,
    stage4_synthesize_nets,
    stage5_emit_yaml_hdm,
    stage6_compile_kicad,
    stage7_validate,
    stage8_review,
)
from . import doctor as _doctor
from . import run_manifest
from . import symbol_resolution
from . import init_project as _init


_STAGE_ORDER = [
    "stage0",
    "stage1",
    "stage2",
    "stage3",
    "stage4",
    "stage5",
    "stage6",
    # Autoroute, as a stage of its own. It ran inside stage6 before, so a range
    # could neither start at it nor stop short of it, and the app's progress bar
    # counted its "==> autoroute" header as nothing at all. 6a rather than a
    # renumber: stage7 and stage8 name the same work in every run log, report
    # and document written before this, and a renumber would quietly change
    # what each of those means.
    "stage6a",
    "stage7",
    "stage8",
]


# Three levels up from blpl/core/cli.py lands us at the pipeline's checkout root
# (core/ in the umbrella repository), where the kicad-symbols/kicad-footprints
# submodules live (real submodules). In the backend image it is /app.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_SYMBOLS = _REPO_ROOT / "kicad-symbols"
_DEFAULT_FOOTPRINTS = _REPO_ROOT / "kicad-footprints"


def _project_dir(args: argparse.Namespace) -> Path:
    p = Path(args.project_dir).resolve()
    (p / ".pipeline").mkdir(parents=True, exist_ok=True)
    return p


def _writable(proj: Path) -> int:
    """Refuse to start work on a project this process cannot write its results
    into; 0 when it can, after taking over what it could (see ``writable``).

    Asked before the first stage and before a route, not found out by the
    stage that writes: pet-collar routed for eighteen minutes and then could
    not write the report saying so.
    """
    from . import writable

    report = writable.ensure(proj)
    for line in writable.describe(proj, report):
        # Headlines are flush left; what they list is indented under them.
        head = "     " if line.startswith("  ") else ("note: " if report.ok else "error: ")
        print(f"{head}{line}", file=sys.stderr)
    if not report.ok:
        print("error: nothing was run; a stage would have failed at the first of these it had to write",
              file=sys.stderr)
        return 2
    return 0


def _board(args: argparse.Namespace, proj: Path) -> str | None:
    """Which board this invocation is about, or None for a single-board project.

    None is not a missing value — it is the answer for every project that has
    one board, which is every project written before boards existed. It also
    keeps their artifact names unchanged: ``bom.json`` stays ``bom.json``
    rather than becoming ``bom.<something>.json`` and orphaning what is already
    on disk and in git.
    """
    man = project_manifest.discover(proj)
    requested = getattr(args, "board", None)
    if man.implicit:
        if requested and requested != man.boards[0].name:
            raise SystemExit(
                f"error: {proj.name} is a single-board project; it has no board "
                f"{requested!r}. Add a project.md with a ## Boards section to split it."
            )
        return None
    if not requested:
        names = ", ".join(b.name for b in man.boards)
        raise SystemExit(
            f"error: {proj.name} has more than one board ({names}). "
            "Say which with --board."
        )
    if man.board(requested) is None:
        names = ", ".join(b.name for b in man.boards)
        raise SystemExit(f"error: no board {requested!r} in {proj.name}. Known: {names}")
    return requested


def _artifact(
    args: argparse.Namespace, proj: Path, name: str, *, suffix: str = "json"
) -> Path:
    """Where one stage artifact lives for the board being worked on.

    One ``.pipeline/`` per project, with the board as a filename qualifier — not
    one pipeline per board. Splitting them would fragment ``datasheets/``,
    ``modules/`` and part resolution, so two boards in one project could end up
    holding different absolute maximums for the same part. See
    project_manifest.pipeline_dir for the full argument.
    """
    return project_manifest.artifact_path(proj, name, board=_board(args, proj), suffix=suffix)


def _project_config(args: argparse.Namespace, proj: Path) -> Path:
    """Where this board's project.yaml is: board dir, then project root, then legacy."""
    board = _board(args, proj)
    candidates: list[Path] = []
    if board is not None:
        man = project_manifest.discover(proj)
        candidates.append(project_manifest.board_dir(proj, man, board) / "project.yaml")
    candidates.append(proj / "project.yaml")
    for c in candidates:
        if c.exists():
            return c
    legacy = _artifact(args, proj, "project", suffix="yaml")
    return legacy if legacy.exists() else candidates[0]


def _md_inputs(project_dir: Path, board: str | None = None) -> list[Path]:
    """Return the Markdown input files for a board.

    Default: all *.md files directly under the board's directory. Non-recursive,
    which is what keeps ``.notes/`` correspondence and ``.pipeline/`` output from
    being read as design intent.

    A single-board project's directory *is* the project directory, so this
    behaves exactly as it always did when there is no board.
    """
    root = Path(project_dir)
    if board is not None:
        man = project_manifest.discover(root)
        root = project_manifest.board_dir(root, man, board)
    return project_manifest.design_markdown(root)


def _make_adapter(args: argparse.Namespace) -> llm_adapter.LLMAdapter:
    return llm_adapter.get_adapter(provider=args.llm_provider, model=args.llm_model)


def _cmd_stage0_det(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    md_files = _md_inputs(proj, _board(args, proj))
    if not md_files:
        print(f"error: no .md files found under {proj}", file=sys.stderr)
        return 2
    out = _artifact(args, proj, "design_artifact.deterministic")
    artifact = stage0_deterministic.run(md_files, out)
    print(
        f"stage0-det: {len(artifact['components'])} components, "
        f"{len(artifact['connectors'])} connectors  ({len(md_files)} .md files)"
    )
    print(f"            wrote {out}")
    # A pin two tables put on different nets: the artifact is written, with the
    # Connections row left out, and the stage fails so nobody builds from it.
    if any(w.get("code") == stage0_deterministic.CONFLICT_CODE for w in artifact.get("warnings", [])):
        return 1
    return 0


def _cmd_stage0_llm(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    md_files = _md_inputs(proj, _board(args, proj))
    if not md_files:
        print(f"error: no .md files found under {proj}", file=sys.stderr)
        return 2
    adapter = _make_adapter(args)
    out = _artifact(args, proj, "design_artifact.llm")
    print(f"stage0-llm: using {adapter.provider}/{adapter.model} on {len(md_files)} files…", file=sys.stderr)
    artifact = stage0_llm.run(md_files, out, adapter=adapter)
    print(
        f"stage0-llm: {len(artifact['components'])} components, "
        f"{len(artifact['connectors'])} connectors"
    )
    print(f"            wrote {out}")
    # Connections rows go in deterministically here too, and fail the same way.
    if any(w.get("code") == stage0_deterministic.CONFLICT_CODE for w in artifact.get("warnings", [])):
        return 1
    return 0


def _cmd_stage0_compare(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    a = _artifact(args, proj, "design_artifact.deterministic")
    b = _artifact(args, proj, "design_artifact.llm")
    if not a.exists() or not b.exists():
        missing = [str(p) for p in (a, b) if not p.exists()]
        print(f"error: missing input artifact(s): {missing}", file=sys.stderr)
        print("       run stage0-det and stage0-llm first", file=sys.stderr)
        return 2
    out = _artifact(args, proj, "design_artifact.compare", suffix="md")
    diff = stage0_compare.run(a, b, out)
    c = diff["components"]
    print(
        f"stage0-compare: components only_det={len(c['only_a'])} only_llm={len(c['only_b'])} "
        f"in_both={len(c['both'])} disagreements={len(c['disagreements'])} "
        f"agreement_rate={c['agreement_rate']}"
    )
    print(f"                wrote {out}")
    return 0


def _cmd_stage1(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    source = args.source  # "det" | "llm"
    src_path = _artifact(args, proj, f"design_artifact.{source}")
    if source == "det":
        src_path = _artifact(args, proj, "design_artifact.deterministic")
    if not src_path.exists():
        print(f"error: {src_path} does not exist (run stage0-{source} first)", file=sys.stderr)
        return 2
    out = _artifact(args, proj, "bom")
    adapter = _make_adapter(args)
    print(f"stage1: resolving BOM from {src_path.name} via {adapter.provider}/{adapter.model}…", file=sys.stderr)
    bom = stage1_resolve_bom.run(src_path, out, adapter=adapter, full=args.full)
    low = stage1_resolve_bom.low_confidence_rows(bom)
    print(f"stage1: {len(bom['rows'])} rows ({len(low)} low-confidence, need review)")
    print(f"        wrote {out}")
    return 0


def _cmd_stage3(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    coverage = _artifact(args, proj, "coverage_report")
    bom = _artifact(args, proj, "bom")
    for p, label in [(coverage, "coverage_report"), (bom, "bom")]:
        if not p.exists():
            print(f"error: {label} missing at {p}", file=sys.stderr)
            return 2
    result = stage3_generate.run(
        coverage_path=coverage,
        bom_path=bom,
        project_dir=proj,
            board=_board(args, proj),
        auto_generate=args.auto_fill_gaps,
    )
    auto_count = sum(1 for g in result["gaps"] if g["auto_generated"])
    pending = len(result["gaps"]) - auto_count
    print(f"stage3: {auto_count} auto-generated, {pending} pending user input")
    print(f"        wrote {stage3_generate.paths_for(proj).gaps_md_path}")
    return 0 if pending == 0 else 1


def _cmd_stage1_synthesize_connectors(args: argparse.Namespace) -> int:
    """Append synthesized connector rows to an existing bom.json (no LLM call)."""
    proj = _project_dir(args)
    artifact_path = _artifact(args, proj, f"design_artifact.{args.source}")
    if args.source == "det":
        artifact_path = _artifact(args, proj, "design_artifact.deterministic")
    bom_path = _artifact(args, proj, "bom")
    for p, label in [(artifact_path, "design_artifact"), (bom_path, "bom")]:
        if not p.exists():
            print(f"error: {label} missing at {p}", file=sys.stderr)
            return 2
    before = len(schema.load_json(bom_path)["rows"])
    bom = stage1_resolve_bom.apply_connector_synthesis(artifact_path, bom_path)
    after = len(bom["rows"])
    added = after - before
    print(
        f"stage1-synthesize-connectors: appended {added} connector row(s); "
        f"bom now has {after} rows."
    )
    return 0


_DEFAULT_KICAD_PYTHON_CANDIDATES = (
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/3.9/bin/python3",
    "/usr/lib/kicad/bin/python3",
    "/opt/kicad/bin/python3",
)

_PLUGIN_PACKAGE_NAME = "blpl_kicad_plugin"


def _resolve_plugin_dir() -> Path | None:
    """The directory to put on KiCad's PYTHONPATH so the plugin package imports.

    The plugin is its own distribution now (plugin/ in the umbrella checkout,
    "blpl-kicad-plugin" once split), not a subpackage of blpl. It runs under
    KiCad's bundled Python, which cannot see our venv, so what is needed is the
    directory *containing* the package, not an import of it.

    Resolution order: BLPL_KICAD_PLUGIN_DIR > wherever the package is installed
    in this interpreter (an editable install of plugin/ resolves to plugin/) >
    plugin/ beside this checkout in the umbrella layout. ``find_spec`` locates
    the package without importing it — importing would run its pcbnew probe.
    Returns ``None`` when none of those has the package. A variable that names
    the wrong place is not quietly overridden by a guess: it returns ``None``.
    """
    env = os.environ.get("BLPL_KICAD_PLUGIN_DIR")
    if env:
        p = Path(env).expanduser()
        return p if (p / _PLUGIN_PACKAGE_NAME / "build_pcb.py").is_file() else None
    candidates: list[Path] = []
    try:
        import importlib.util

        spec = importlib.util.find_spec(_PLUGIN_PACKAGE_NAME)
    except (ImportError, ValueError):
        spec = None
    if spec is not None and spec.origin:
        candidates.append(Path(spec.origin).resolve().parent.parent)
    candidates.append(_REPO_ROOT.parent / "plugin")
    for c in candidates:
        if (c / _PLUGIN_PACKAGE_NAME / "build_pcb.py").is_file():
            return c
    return None


def _resolve_kicad_python(cli_value: str | None) -> Path | None:
    """Find the Python interpreter bundled with KiCad (has ``pcbnew`` importable).

    Resolution order: explicit CLI flag > HDM_KICAD_PYTHON env var > platform
    default paths > ``kicad-python`` on PATH. Returns ``None`` if nothing
    suitable is found (caller prints an actionable error).
    """
    if cli_value:
        p = Path(cli_value)
        return p if p.exists() else None
    envval = os.environ.get("HDM_KICAD_PYTHON")
    if envval:
        p = Path(envval)
        if p.exists():
            return p
    for candidate in _DEFAULT_KICAD_PYTHON_CANDIDATES:
        p = Path(candidate)
        if p.exists():
            return p
    which = shutil.which("kicad-python")
    if which:
        return Path(which)
    return None


def _cmd_stage6_plugin(args: argparse.Namespace) -> int:
    """Run the PCB plugin in standalone mode via KiCad's bundled Python."""
    proj = _project_dir(args)
    hdm_path = _artifact(args, proj, "hdm", suffix="yaml")
    if not hdm_path.exists():
        print(f"error: hdm.yaml missing at {hdm_path} — run stage5 first", file=sys.stderr)
        return 2

    kicad_python = _resolve_kicad_python(args.kicad_python)
    if kicad_python is None:
        print(
            "error: could not find KiCad's bundled Python. Pass --kicad-python or set "
            "HDM_KICAD_PYTHON to the path of the python3 shipped with KiCad (on macOS: "
            "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3).",
            file=sys.stderr,
        )
        return 2

    # Timestamp shared with the sch + pro the emitter already produced.
    from datetime import datetime, timezone

    stamp = args.stamp or datetime.now(tz=timezone.utc).strftime("%Y-%m-%d_%H%M%SZ")
    import re as _re

    # The emitted board is named for what it *is*. On a multi-board project the
    # project name alone would give two boards the same stem and let the second
    # overwrite the first, so the board joins the name when there is one.
    #
    # The project name is the HDM's, as stage6 names its schematic and project
    # file. It was the checkout directory's, so a project whose name differed
    # from its folder got a board whose stem matched nothing stage6 wrote, even
    # with --stamp shared, and was never published (Codex, PR #40).
    import yaml as _yaml

    with hdm_path.open() as f:
        hdm_data = _yaml.safe_load(f) or {}
    project_name = (hdm_data.get("project") or {}).get("name") or proj.name or "project"
    board_name = _board(args, proj)
    stem = f"{project_name}_{board_name}" if board_name else project_name
    base = _re.sub(r"[^A-Za-z0-9._-]+", "_", stem.strip()) or "project"
    out_path = project_manifest.pipeline_dir(proj) / f"{base}_{stamp}.kicad_pcb"

    # The plugin is its own package; PYTHONPATH needs the directory holding it
    # so `-m blpl_kicad_plugin.build_pcb` resolves under KiCad's Python.
    plugin_dir = _resolve_plugin_dir()
    if plugin_dir is None:
        print(
            f"error: the KiCad plugin package ({_PLUGIN_PACKAGE_NAME}) was not found. "
            "Install it (pip install -e plugin/) or set BLPL_KICAD_PLUGIN_DIR to the "
            f"directory that contains {_PLUGIN_PACKAGE_NAME}/.",
            file=sys.stderr,
        )
        return 2
    footprints_root = args.footprints_root or str(_DEFAULT_FOOTPRINTS)

    # KiCad's bundled Python doesn't ship with pyyaml; pre-convert to JSON so
    # the plugin reads via the stdlib json module.
    import json as _json

    hdm_json_path = _artifact(args, proj, "hdm.plugin")
    with hdm_json_path.open("w") as f:
        _json.dump(hdm_data, f, indent=2)

    cmd = [
        str(kicad_python),
        "-m",
        f"{_PLUGIN_PACKAGE_NAME}.build_pcb",
        "--hdm",
        str(hdm_json_path),
        "--out",
        str(out_path),
        "--footprints-root",
        str(footprints_root),
    ]
    env = os.environ.copy()
    # Prepend the plugin's directory so `-m blpl_kicad_plugin.build_pcb`
    # resolves. We intentionally don't touch KiCad's own site-packages — adding
    # to PYTHONPATH composes.
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{plugin_dir}{os.pathsep}{existing}" if existing else str(plugin_dir)

    print(f"stage6-plugin: using {kicad_python}", file=sys.stderr)
    result = subprocess.run(cmd, env=env)
    if result.returncode != 0:
        return result.returncode
    # pcbnew writes no stackup and knows nothing of `fabrication`; the board
    # is finished with stage6's own stackup, via protection and layer table,
    # so the two Stage 6s describe the same physical board.
    from blpl.emitter import pcb as _pcb, sexpr as _sexpr

    try:
        board = _pcb.finish_plugin_board(_sexpr.parse(out_path.read_text(encoding="utf-8")), hdm_data)
    except (OSError, ValueError) as exc:
        print(f"error: stage6-plugin: {out_path.name} could not be given its stackup: {exc}",
              file=sys.stderr)
        return 2
    out_path.write_text(_sexpr.dump_top(board), encoding="utf-8")
    print(f"stage6-plugin: wrote {out_path}", file=sys.stderr)
    # The other Stage 6, so the same tracked copy — when it is a whole project.
    # Alone it writes only a board, and publish refuses a board without its
    # schematic and project; with --stamp shared with stage6 they are there.
    # The footprints come from the root the board was built from: an override
    # resolved through stage6's table could package a same-named footprint
    # that is not the one on the board (Codex, PR #40).
    _publish(proj, board_name, out_path.stem, "stage6-plugin",
             footprints_root=Path(footprints_root) if args.footprints_root else None)
    return 0


def _resolve_backend_dir() -> Path:
    """Where the app backend's source root is, for ``blpl serve``.

    The backend is not part of this distribution: it is the app's (app/backend
    in the umbrella checkout, "blpl-app" once split). BLPL_APP_BACKEND names it
    explicitly; otherwise it is looked for beside this checkout, as
    ../app/backend. The caller checks that it is really there.
    """
    env = os.environ.get("BLPL_APP_BACKEND")
    if env:
        return Path(env).expanduser().resolve()
    return _REPO_ROOT.parent / "app" / "backend"


def _cmd_serve(args: argparse.Namespace) -> int:
    """Launch the FastAPI backend locally. Requires the app's requirements.

    This runs *the same* backend the container runs (app/backend), not a second
    one. There used to be two: blpl/webapp served the built React bundle against
    an API that had no auth, no git, and no /design, so the UI's first request
    404'd and nothing worked. `blpl serve` is now a local launcher for the real
    app — the difference between this and docker compose is only where KiCad
    comes from (your PATH here, the pinned image there).

    The container sets its own env in docker-compose.yml. Locally we default the
    same three roots under XDG data, so serving needs no configuration at all.
    """
    try:
        import uvicorn  # type: ignore[import-not-found]
    except ImportError:
        print(
            "error: uvicorn not installed. Install the app backend's requirements "
            "with: pip install -r app/backend/requirements.txt",
            file=sys.stderr,
        )
        return 2

    repo_root = _REPO_ROOT
    backend_dir = _resolve_backend_dir()
    if not (backend_dir / "app" / "main.py").is_file():
        print(
            f"error: backend not found at {backend_dir} — set BLPL_APP_BACKEND to the "
            "app's backend directory (the one containing app/main.py)",
            file=sys.stderr,
        )
        return 2

    data_root = Path(
        os.environ.get("BLPL_DATA_ROOT")
        or Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "blpl"
    ).expanduser()

    # BLPL_WORKSPACE is deliberately NOT honoured as a fallback. It meant "a root
    # to scan for projects at any depth", and in practice was pointed straight at
    # a single project directory. BLPL_PROJECTS_ROOT means "the directory whose
    # immediate children are projects" — so silently reusing the old value would
    # scan *inside* one board and report zero projects. Fail loudly instead.
    stale = os.environ.get("BLPL_WORKSPACE")
    if stale and not (args.workspace or os.environ.get("BLPL_PROJECTS_ROOT")):
        print(
            f"blpl serve: ignoring BLPL_WORKSPACE={stale!r} — it is no longer used.\n"
            "  It named one project; the app now lists the children of a projects "
            "directory.\n"
            "  Pass --workspace <dir-containing-your-projects>, or import projects "
            "from the browser.",
            file=sys.stderr,
        )

    projects_root = (
        args.workspace or os.environ.get("BLPL_PROJECTS_ROOT") or data_root / "projects"
    )
    projects_root = Path(projects_root).expanduser().resolve()
    try:
        projects_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"error: cannot use projects root {projects_root}: {exc}", file=sys.stderr)
        return 2

    os.environ.setdefault("BLPL_DATA_ROOT", str(data_root))
    os.environ["BLPL_PROJECTS_ROOT"] = str(projects_root)
    os.environ.setdefault("BLPL_VAULT_DB", str(data_root / "vault.db"))
    os.environ.setdefault("BLPL_CONFIG", str(data_root / "blpl.toml"))
    os.environ.setdefault("BLPL_KICAD_HAPPY", str(repo_root / "kicad-happy"))
    data_root.mkdir(parents=True, exist_ok=True)

    url = f"http://{args.host}:{args.port}"
    print(f"blpl serve: starting on {url}", file=sys.stderr)
    print(f"blpl serve: projects={projects_root}", file=sys.stderr)
    print(f"blpl serve: data={data_root}", file=sys.stderr)

    if not args.no_browser:
        import webbrowser
        import threading
        import time

        def _open_later() -> None:
            time.sleep(1.0)  # give uvicorn a moment to bind
            webbrowser.open(url)

        threading.Thread(target=_open_later, daemon=True).start()

    # app_dir rather than sys.path: the --reload supervisor spawns a fresh
    # process that would not inherit an in-process sys.path edit.
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level=args.log_level,
        app_dir=str(backend_dir),
    )
    return 0


def _cmd_resolve_pin_map(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    bom = _artifact(args, proj, "bom")
    if not bom.exists():
        print(f"error: bom.json missing at {bom}", file=sys.stderr)
        return 2
    try:
        result = stage3_generate.resolve_pin_map(
            local_id=args.local_id,
            bom_path=bom,
            lib_symbol=args.lib_symbol,
            csv_path=Path(args.csv) if args.csv else None,
            symbols_root=Path(args.symbols_root) if args.symbols_root else None,
            dry_run=args.dry_run,
        )
    except stage3_generate.ResolvePinMapError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    action = "would write" if args.dry_run else "wrote"
    print(
        f"resolve-pin-map: {action} pin_map for {result['local_id']} "
        f"(source={result['source']}, {len(result['pin_map'])} entries)"
    )
    for signal, pin in list(result["pin_map"].items())[:20]:
        print(f"        {signal:<12} -> {pin}")
    if len(result["pin_map"]) > 20:
        print(f"        ... ({len(result['pin_map']) - 20} more)")
    for w in result["warnings"]:
        print(f"        warning: {w}", file=sys.stderr)
    return 0


def _cmd_stage4(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    da_path = _artifact(args, proj, f"design_artifact.{args.source}")
    if args.source == "det":
        da_path = _artifact(args, proj, "design_artifact.deterministic")
    bom_path = _artifact(args, proj, "bom")
    if not da_path.exists():
        print(f"error: {da_path} missing — run stage0-{args.source} first", file=sys.stderr)
        return 2
    out = _artifact(args, proj, "nets")
    nets = stage4_synthesize_nets.run(
        design_artifact_path=da_path,
        bom_path=bom_path if bom_path.exists() else None,
        output_path=out,
    )
    total_members = sum(len(n["members"]) for n in nets["nets"])
    diff_pairs = sum(1 for n in nets["nets"] if "diff_pair_of" in n)
    print(f"stage4: {len(nets['nets'])} nets ({total_members} pad members, {diff_pairs // 2} diff pairs)")
    print(f"        wrote {out}")
    # A part nothing connects to is an error, not a warning: the board and the
    # schematic built from these nets are wrong in a way no later stage sees.
    # nets.json is still written, so the run can continue past it when told to.
    if any(w["code"] == stage4_synthesize_nets.UNCONNECTED_CODE for w in nets.get("warnings", [])):
        return 1
    return 0


def _cmd_stage5(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    da_path = _artifact(args, proj, "design_artifact.deterministic")
    if args.source == "llm":
        da_path = _artifact(args, proj, "design_artifact.llm")
    bom_path = _artifact(args, proj, "bom")
    nets_path = _artifact(args, proj, "nets")
    # project.yaml is hand-authored (or `blpl init`-generated) config, not a
    # build artifact — so it belongs beside the design markdown where it gets
    # committed, not in .pipeline/ which is generated and gitignored. On a
    # multi-board project each board has its own dimensions and stackup, so
    # the board's own directory is looked in first; the project root is the
    # shared fallback; the legacy .pipeline/ location keeps old projects working.
    proj_cfg = _project_config(args, proj)
    coverage = _artifact(args, proj, "coverage_report")

    for p, label in [(da_path, "design_artifact"), (bom_path, "bom"), (nets_path, "nets")]:
        if not p.exists():
            print(f"error: {label} missing at {p}", file=sys.stderr)
            return 2

    out = _artifact(args, proj, "hdm", suffix="yaml")
    try:
        hdm = stage5_emit_yaml_hdm.run(
            bom_path=bom_path,
            nets_path=nets_path,
            design_artifact_path=da_path,
            project_config_path=proj_cfg,
            output_path=out,
            coverage_path=coverage if coverage.exists() else None,
            project_dir=proj,
            board=_board(args, proj),
            stock_symbols_root=stage6_compile_kicad._DEFAULT_SYMBOLS,
            stock_footprints_root=stage6_compile_kicad._DEFAULT_FOOTPRINTS,
        )
    except stage5_emit_yaml_hdm.MissingProjectConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    comps_all = hdm.get("components", {})
    synthesized = [r for r, c in comps_all.items() if isinstance(c, dict) and c.get("synthesized")]
    tp = (hdm.get("synthesis") or {}).get("test_points") or {}
    print(
        f"stage5: emitted HDM with {len(comps_all) - len(synthesized)} components, "
        f"{len(hdm.get('nets', {}))} nets"
        + (f", {len(synthesized)} test points (policy: {tp.get('policy', '?')})" if synthesized else "")
    )
    print(f"        wrote {out}")
    audit = ((hdm.get("synthesis") or {}).get("placement") or {}).get("audit") or []
    if audit:
        print(f"  placement: {len(audit)} finding(s)")
        for f in audit[:12]:
            pin = " (pinned by a hint)" if f.get("pinned") else ""
            print(f"    {f['ref']}{pin}: {f['problem']} — {f['detail']}")
        if len(audit) > 12:
            print(f"    … and {len(audit) - 12} more in hdm.yaml synthesis.placement.audit")
    waived = ((hdm.get("synthesis") or {}).get("placement") or {}).get("audit_accepted") or []
    if waived:
        print(f"  placement: {len(waived)} accepted by project.yaml review.accept")
        for f in waived[:12]:
            print(f"    {f['ref']}: {f['problem']} — accepted: {f['accepted_reason']}")

    # A placeholder that slips by unnoticed is how you fab a board with the wrong
    # part on it. Make it impossible to miss at the console, not just in a file.
    comps = hdm.get("components", {})
    report = out.parent / "manual_library_work.md"
    custom = proj / symbol_resolution.CUSTOM_LIB_DIRNAME

    bad_fp = {r: c for r, c in comps.items() if c.get("needs_manual_footprint")}
    if bad_fp:
        print()
        print(f"  ***  {len(bad_fp)} COMPONENT(S) HAVE NO REAL FOOTPRINT  ***")
        print("       A pad-count-correct 2.54mm header was emitted in their place.")
        print("       A wrong footprint is copper. DO NOT FABRICATE THIS BOARD.")
        print()
        for refdes, comp in sorted(bad_fp.items()):
            print(f"       {refdes:<14} wanted {comp.get('requested_footprint')!r} — does not exist")
        print()
        print(f"       Draw them, save into {custom / 'footprints'} as <Lib>.pretty/<Name>.kicad_mod.")

    bad_sym = {r: c for r, c in comps.items() if c.get("needs_manual_symbol")}
    if bad_sym:
        print()
        print(f"  ***  {len(bad_sym)} COMPONENT(S) HAVE NO REAL SYMBOL  ***")
        print("       A generic placeholder was emitted so the board still opens.")
        print("       The placeholder is NOT the part.")
        print()
        for refdes, comp in sorted(bad_sym.items()):
            print(f"       {refdes:<14} wanted {comp.get('requested_symbol')!r} — does not exist")
        print()
        print(f"       Draw them, save into {custom / 'symbols'}.")

    if bad_fp or bad_sym:
        print()
        print(f"       Re-run stage5 once they exist. Details: {report}")
        print()
    return 0


def _cmd_stage2(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    bom_path = _artifact(args, proj, "bom")
    output_path = _artifact(args, proj, "coverage_report")
    if not bom_path.exists():
        print(f"error: no bom.json at {bom_path}", file=sys.stderr)
        return 2
    report = stage2_library_lookup.run(
        bom_path=bom_path,
        symbols_root=Path(args.symbols_root).resolve(),
        footprints_root=Path(args.footprints_root).resolve(),
        # Coverage must see every root Stage 5 resolves against, or a part the
        # shared library holds is re-reported as a gap forever — and worse, the
        # LLM's hint (which coverage exists to outrank) decides instead.
        project_dir=proj,
            board=_board(args, proj),
        output_path=output_path,
    )
    s = report["summary"]
    print(f"stage2: {s['hit']} hit / {s['needs_variant']} needs_variant / {s['miss']} miss (of {s['total']})")
    # The counts alone sent people digging through the report json for which
    # rows they meant — and the json needed a cross-reference to bom.json to
    # say what was even searched. Name them, with what was tried and what
    # (if anything) was found.
    def _side(match: dict | None, query: str) -> str:
        if match is None:
            return f"NO MATCH for '{query}'"
        if match["match_type"] == "exact":
            return "exact"
        score = f" {match['score']:.2f}" if "score" in match else ""
        return f"'{query}' ~ {match['lib']}:{match['name']} ({match['match_type']}{score})"

    for status in ("miss", "needs_variant"):
        rows = [r for r in report["rows"] if r["status"] == status]
        if not rows:
            continue
        print(f"        {status}:")
        for r in rows:
            print(f"          {r['local_id']:<14} symbol: {_side(r['symbol_match'], r['symbol_query'])}")
            print(f"          {'':<14} footprint: {_side(r['footprint_match'], r['footprint_query'])}")
    print(f"        wrote {output_path}")
    return 0 if s["miss"] == 0 else 1


def _stage_index(name: str) -> int:
    return _STAGE_ORDER.index(name)


def _cmd_run(args: argparse.Namespace) -> int:
    """Orchestrator: run each stage in order, honouring --from / --to and halt-on-error semantics."""
    start = _stage_index(args.start_stage)
    end = _stage_index(args.end_stage)
    if start > end:
        print(f"error: --from {args.start_stage} is after --to {args.end_stage}", file=sys.stderr)
        return 2
    rc = _writable(_project_dir(args))
    if rc:
        return rc

    # `--board all` on a multi-board project: every board in manifest order,
    # then the cross-board check, because a project is only built when the
    # boards have been checked against each other. Each board's failure is
    # reported and the rest still run — a broken daughterboard should not hide
    # what the carrier's review has to say.
    if getattr(args, "board", None) == "all":
        proj = _project_dir(args)
        man = project_manifest.discover(proj)
        if man.implicit:
            print(f"error: {proj.name} is a single-board project; omit --board.", file=sys.stderr)
            return 2
        worst = 0
        for b in man.boards:
            print(f"==> board {b.name}", file=sys.stderr)
            try:
                rc = _cmd_run(argparse.Namespace(**{**vars(args), "board": b.name}))
            except Exception:
                # A raised stage is the same event as a stage returning non-zero,
                # and the loop already isolates the second. Without this it did
                # not isolate the first: one board's traceback unwound straight
                # past the remaining boards and the cross-board check, which is
                # the opposite of what the comment above promises.
                traceback.print_exc()
                print(f"==> board {b.name} raised; continuing", file=sys.stderr)
                rc = 1
            worst = max(worst, rc)
        rc = _cmd_crossboard(argparse.Namespace(project_dir=args.project_dir))
        return max(worst, rc)

    # The worst return code any stage produced. --continue-on-error means carry
    # on past a failure, not forget it happened: without this the function ended
    # in an unconditional `return 0`, so a run that continued past a broken
    # stage exited 0 and reported success. Every rc in this function comes
    # through _attempt, so recording it here covers all of them.
    worst_rc = 0

    def _attempt(stage: str, fn, note: str = "") -> int:
        nonlocal worst_rc
        print(f"==> {stage}{' ' + note if note else ''}", file=sys.stderr)
        rec = run_manifest.active()
        if rec is not None:
            # Each stage is a step of the run's manifest, with the files it
            # wrote. `--board all` comes through here once per board.
            with rec.step(stage, board=getattr(args, "board", None)) as entry:
                rc = _attempt_inner(fn)
                entry["exit_code"] = rc
        else:
            rc = _attempt_inner(fn)
        worst_rc = max(worst_rc, rc)
        if rc != 0 and not args.continue_on_error:
            print(f"==> {stage} returned {rc}; halting (use --continue-on-error to proceed)", file=sys.stderr)
        return rc

    def _attempt_inner(fn) -> int:
        try:
            rc = fn()
        except Exception:
            # --continue-on-error only ever guarded a non-zero return, so any
            # stage that raised instead of returning ignored the flag entirely
            # and took the whole run with it. A schema validation failure in
            # stage1 is the case that found this. Turning the exception into a
            # non-zero rc lets the existing halt-or-continue logic below decide,
            # which is what the flag is for. KeyboardInterrupt and SystemExit
            # are not Exception subclasses, so Ctrl-C still stops the run.
            traceback.print_exc()
            rc = 1
        return rc

    # Thin namespaces reused for the per-stage command functions.
    base = argparse.Namespace(
        project_dir=args.project_dir,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        # Every stage resolves its own board through `_board`, which reads this.
        # Leaving it out made `run --board base` parse the flag and then drop
        # it, so stage0 saw no board and refused the whole pipeline on any
        # multi-board project.
        board=getattr(args, "board", None),
    )

    for i in range(start, end + 1):
        stage = _STAGE_ORDER[i]
        if stage == "stage0":
            rc = _attempt("stage0-det", lambda: _cmd_stage0_det(base))
            if rc != 0 and not args.continue_on_error:
                return rc
            if args.stage0_mode in ("llm", "both"):
                rc = _attempt("stage0-llm", lambda: _cmd_stage0_llm(base))
                if rc != 0 and not args.continue_on_error:
                    return rc
            if args.stage0_mode == "both":
                rc = _attempt("stage0-compare", lambda: _cmd_stage0_compare(base))
                if rc != 0 and not args.continue_on_error:
                    return rc
        elif stage == "stage1":
            ns = argparse.Namespace(
                **vars(base),
                source="llm" if args.stage0_mode in ("llm", "both") else "det",
                # _cmd_stage1 reads it unconditionally; without it every run that
                # reached stage 1 raised AttributeError and halted there.
                full=getattr(args, "full", False),
            )
            rc = _attempt("stage1", lambda: _cmd_stage1(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage2":
            ns = argparse.Namespace(**vars(base), symbols_root=args.symbols_root, footprints_root=args.footprints_root)
            rc = _attempt("stage2", lambda: _cmd_stage2(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage3":
            ns = argparse.Namespace(**vars(base), auto_fill_gaps=args.auto_fill_gaps)
            rc = _attempt("stage3", lambda: _cmd_stage3(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage4":
            ns = argparse.Namespace(**vars(base), source="llm" if args.stage0_mode in ("llm", "both") else "det")
            rc = _attempt("stage4", lambda: _cmd_stage4(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage5":
            ns = argparse.Namespace(**vars(base), source="llm" if args.stage0_mode in ("llm", "both") else "det")
            rc = _attempt("stage5", lambda: _cmd_stage5(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage6":
            rc = _attempt("stage6", lambda: _cmd_stage6(base))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage6a":
            # Routing sits between emission and validation so Stage 7's DRC and
            # Stage 8's review see the routed board. A missing router is not a
            # failure of the run — the step records why it did not route, and
            # Stage 8 reads that record — so only an attempted-and-failed route
            # is allowed to stop anything.
            #
            # --no-autoroute still announces the stage: the app's progress bar
            # waits for one header per stage in the range, and a stage that
            # vanished from the log would leave it short of 100% forever.
            if getattr(args, "no_autoroute", False):
                _attempt("stage6a", lambda: 0, note="skipped (--no-autoroute)")
            else:
                ns = argparse.Namespace(**vars(base), passes=getattr(args, "passes", 10))
                rc = _attempt("stage6a", lambda: _cmd_autoroute(ns))
                if rc != 0 and not args.continue_on_error:
                    return rc
        elif stage == "stage7":
            rc = _attempt("stage7", lambda: _cmd_stage7(base))
            if rc != 0 and not args.continue_on_error:
                return rc
        elif stage == "stage8":
            ns = argparse.Namespace(
                **vars(base), no_emc=getattr(args, "no_emc", False),
                no_spice=getattr(args, "no_spice", False),
                lifecycle=getattr(args, "lifecycle", False),
                no_lifecycle=getattr(args, "no_lifecycle", False),
            )
            rc = _attempt("stage8", lambda: _cmd_stage8(ns))
            if rc != 0 and not args.continue_on_error:
                return rc
    return worst_rc


def _cmd_stage6(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    hdm = _artifact(args, proj, "hdm", suffix="yaml")
    if not hdm.exists():
        print(f"error: hdm.yaml missing at {hdm} — run stage5 first", file=sys.stderr)
        return 2
    outputs = stage6_compile_kicad.run(
        hdm, project_manifest.pipeline_dir(proj), project_dir=proj, board=_board(args, proj)
    )
    file_outputs = {k: v for k, v in outputs.items() if k != "base"}
    print(f"stage6: compiled KiCad project ({len(file_outputs)} files, base={outputs['base']})")
    for kind, path in file_outputs.items():
        print(f"        {kind}: {path}")
    _publish(proj, _board(args, proj), outputs["base"], "stage6")
    _publish_reports(proj, _board(args, proj), "stage6")
    return 0


def _publish(proj: Path, board: str | None, base: str, who: str,
             footprints_root: Path | None = None) -> None:
    """Copy the board just written to the fixed names git tracks. See publish.py.

    After stage6 and again after a route, so the tracked board is the routed
    one whenever routing ran. A failure here is reported and not fatal: the
    emitted files in .pipeline/ are the stage's output, and they exist.
    """
    from . import publish

    man = project_manifest.discover(proj)
    dest = project_manifest.board_dir(proj, man, board or man.boards[0].name) / publish.PUBLISH_DIRNAME
    try:
        out = publish.publish(
            project_manifest.pipeline_dir(proj), base, dest, publish.project_name(base, board),
            board=board, footprints_root=footprints_root,
        )
    except (OSError, ValueError) as exc:
        print(f"{who}: could not publish the board to {dest}: {exc}", file=sys.stderr)
        return
    if out:
        print(f"        published to {dest} (tracked by git; replaced by the next run)")


def _publish_reports(proj: Path, board: str | None, who: str) -> None:
    """Copy the run's reports beside the tracked board. See publish.publish_reports.

    After each stage that writes one (the router, stage7, stage8), so the
    tracked reports are the ones for the tracked board whichever stage ran
    last, and after stage6, which writes none: a new compile replaces the
    tracked board, and the reports about the last one must go with it.
    Reported and not fatal, as _publish is: the report in .pipeline/ is the
    stage's output, and it exists.
    """
    from . import publish

    try:
        man = project_manifest.discover(proj)
        dest = project_manifest.board_dir(proj, man, board or man.boards[0].name) / publish.PUBLISH_DIRNAME
        pipeline_dir = project_manifest.pipeline_dir(proj)
        out = publish.publish_reports(
            pipeline_dir, dest, board=board, pcb=_newest_emitted(pipeline_dir, ".kicad_pcb", board))
    except (OSError, ValueError) as exc:
        print(f"{who}: could not publish the reports: {exc}", file=sys.stderr)
        return
    if out:
        print(f"        reports published to {dest / publish.REPORTS_DIRNAME} "
              "(tracked by git; replaced by the next run)")


def _newest_emitted(pipeline_dir: Path, suffix: str, board: str | None) -> Path | None:
    """The most recent compile of *this* board.

    Without the board filter a multi-board project validates whichever file
    is newest, so running stage7 on `sensor` right after compiling `base`
    reports on `base` and calls it `sensor` — a clean report for a board
    nobody checked. Stage 8 and the autorouter pick their input the same way,
    for the same reason.
    """
    found = sorted(pipeline_dir.glob(f"*{suffix}"), reverse=True)
    if board is not None:
        found = [p for p in found if f"_{board}_" in p.name]
    return found[0] if found else None


def _cmd_stage7(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    pipeline_dir = project_manifest.pipeline_dir(proj)
    board = _board(args, proj)

    pcb = _newest_emitted(pipeline_dir, ".kicad_pcb", board)
    sch = _newest_emitted(pipeline_dir, ".kicad_sch", board)
    report = stage7_validate.run(
        proj,
        pcb_path=pcb,
        sch_path=sch,
        generated_symbols_dir=proj / "generated" / "symbols",
        coverage_path=_artifact(args, proj, "coverage_report"),
        board=board,
        project_config=_project_yaml(args, proj),
    )
    status = {"warning": "PASS with warnings"}.get(report.get("state"), "PASS") if report["ok"] else "FAIL"

    def _label(r: dict) -> str:
        if r.get("skipped"):
            return "skipped"
        accepted = r.get("accepted_count") or 0
        if r["ok"] and r.get("state") == "warning":
            n = r.get("warning_count") or 0
            waived = f", {accepted} accepted" if accepted else ""
            return f"warning ({n} warning{'' if n == 1 else 's'}{waived})"
        if r["ok"]:
            return f"ok ({accepted} accepted)" if accepted else "ok"
        count = r.get("violation_count")
        if count is None:
            return f"fail (exit={r.get('exit_code')})"
        waived = f", {accepted} accepted" if accepted else ""
        return f"fail ({count - accepted} violations{waived}, exit={r.get('exit_code')})"

    klc_label = _label(report["klc_symbols"])
    erc_label = _label(report["erc"])
    drc_label = _label(report["drc"])
    cov = report["coverage"]
    cov_label = "skipped" if cov.get("skipped") else f"{cov.get('hit',0)} hit / {cov.get('miss',0)} miss"
    print(f"stage7: {status}  klc={klc_label}  erc={erc_label}  drc={drc_label}  coverage={cov_label}")
    for check in ("erc", "drc"):
        for v in report[check].get("accepted") or []:
            parts = ", ".join(v.get("components") or []) or "-"
            print(f"        {v['rule_id']} ({parts}) accepted: {v['accepted_reason']}")
    print(f"        wrote {_artifact(args, proj, 'validation_report')}")
    _publish_reports(proj, _board(args, proj), "stage7")
    return 0 if report["ok"] else 1


def _cmd_init(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    board = _board(args, proj)
    # A board's project.yaml lives beside that board's markdown: two boards in
    # one project do not share an outline or a stackup, and writing both to the
    # project root would let the second silently describe the first.
    target_dir = None
    if board is not None:
        target_dir = project_manifest.board_dir(proj, project_manifest.discover(proj), board)
    try:
        target, result = _init.write_config(
            proj, force=args.force, board=board, target_dir=target_dir
        )
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"init: wrote {target}")
    for f in result.found:
        print(f"        from your markdown: {f}")
    for d in result.defaulted:
        # Never let a made-up number pass as one the user wrote.
        print(f"        (default, check it): {d}")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    report = _doctor.run(proj, board=_board(args, proj))
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(_doctor.render_text(report))
    # Errors mean Stage 0 will drop or mangle real design data.
    return 0 if report.ok else 1


def _blob_cache() -> Path:
    return Path(os.environ.get("BLPL_BLOB_CACHE") or Path.home() / ".cache" / "blpl" / "blobs")


# Commands that do not read a project's libraries, or that are how a person
# deals with blobs by hand: fetching behind `blpl blobs status` would change
# the answer it is about to give.
_NO_BLOB_FETCH = frozenset({"blobs", "init", "doctor", "skills", "serve"})


def _fetch_blobs(proj: Path, cmd: str) -> dict | None:
    """Once per command, before any stage: fetch the files a blobs.json names
    that are not on disk (see blob_fetch). Returns what to record in the run's
    manifest, or None when there is nothing to say. Never the reason a
    command fails: a stage that needed a file that did not come says so."""
    if cmd in _NO_BLOB_FETCH:
        return None
    from . import blob_fetch

    try:
        # The app's worker fetches before it starts the sandboxed run, which
        # is given no bucket credentials, and leaves its report here. It has
        # already written these lines to the run's log.
        report = blob_fetch.from_env()
        if report is None:
            # The shared library the stages will load from, which without
            # BLPL_MODULES_ROOT is the one in the home folder (Codex, PR #136).
            from .symbol_resolution import shared_modules_root

            report = blob_fetch.fetch_missing(proj, modules_root=shared_modules_root())
            for line in blob_fetch.lines(report):
                print(line, flush=True)
    except Exception as exc:  # noqa: BLE001 - a fetch must not stop a stage that did not need it
        print(f"blobs: could not check for files kept in blob storage: {exc}", flush=True)
        return None
    return report if blob_fetch.has_news(report) else None


def _cmd_blobs(args: argparse.Namespace) -> int:
    """Large files kept in a bucket instead of git: see what a folder's
    blobs.json names, store a file, or fetch what is missing."""
    from . import blob_manifest, blobstore

    root = Path(args.dir).resolve()
    try:
        if args.action == "status":
            rows = blob_manifest.status(root)
            if not rows:
                print(f"blobs: no {blob_manifest.NAME} in {root}, or it names no files")
            for r in rows:
                # A pointer entry has no hash to show: the server that issued
                # the pointer holds it.
                name = r["sha256"][:12] if "sha256" in r else r["pointer"]
                print(f"blobs: {r['state']:8} {r['path']}  ({r.get('size', '?')} bytes, {name})")
            # A changed file is the one state that needs a person.
            return 1 if any(r["state"] == "changed" for r in rows) else 0
        cfg = blobstore.Config.from_env()
        if args.action == "add":
            if not args.files:
                print("error: blobs add needs at least one file", file=sys.stderr)
                return 2
            for f in args.files:
                e = blob_manifest.add(cfg, root, Path(f) if Path(f).is_absolute() else f,
                                      origin=args.origin or "")
                sent = "uploaded" if e["uploaded"] else "already in the bucket"
                print(f"blobs: {e['path']} recorded ({e['size']} bytes, {sent})")
            return 0
        result = blob_manifest.pull(cfg, root, _blob_cache(), only=args.files or None)
        for path in result["fetched"]:
            print(f"blobs: fetched {path}")
        for path in result["changed"]:
            print(f"blobs: left alone {path}: it differs from {blob_manifest.NAME}", file=sys.stderr)
        for path in result["pointers"]:
            print(f"blobs: not fetched {path}: it is named by a pointer, which only the server "
                  "that issued it can resolve", file=sys.stderr)
        print(f"blobs: {len(result['fetched'])} fetched, {len(result['present'])} already there, "
              f"{len(result['changed'])} changed"
              + (f", {len(result['pointers'])} behind a pointer" if result["pointers"] else ""))
        return 1 if result["changed"] else 0
    except (blobstore.BlobError, blob_manifest.ManifestError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _cmd_rules(args: argparse.Namespace) -> int:
    """Check a project's design-notes/rules-review.json as a record: one row
    per rule per board, proof behind every pass. The verdicts are the
    reviewer's; this says only whether the file can be relied on to hold them."""
    from . import design_rules

    project = Path(args.project_dir)
    try:
        review = design_rules.load(project)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if review is None:
        print(f"rules: no {design_rules.PATH} in {project}. The rules-review skill says how to write one.")
        return 1
    found = design_rules.problems(review)
    for line in found:
        print(f"rules: {line}")
    summary = design_rules.summarise(review)
    counts = ", ".join(f"{n} {s.replace('_', ' ')}" for s, n in summary["counts"].items() if n)
    print(f"rules: {summary['rows']} rows at commit {review.get('commit') or 'not recorded'}: {counts}")
    for line in design_rules.run_lines(review, project):
        print(f"rules: {line}")
    for row in summary["blocking_open"]:
        where = f" on {row['board']}" if row["board"] else ""
        print(f"rules: blocking and open: {row['id']}{where} ({row['status'].replace('_', ' ')})")
    return 1 if found else 0


def _cmd_skills(args: argparse.Namespace) -> int:
    from . import skills_install

    source = Path(args.source) if args.source else None

    if args.action == "list":
        avail = skills_install.available(source)
        if not avail:
            print(
                "no skills found — is kicad-happy checked out? "
                "(git submodule update --init, or set BLPL_KICAD_HAPPY)",
                file=sys.stderr,
            )
            return 1
        have = skills_install.installed(Path(args.project_dir).resolve()) if args.project_dir else {}
        for name, src in avail.items():
            state = ""
            if name in have:
                state = "  [installed]" if have[name] else "  [present, not blpl-installed]"
            default = "  (default)" if name in skills_install.DEFAULT_SET else ""
            print(f"{name:<18} {src}{default}{state}")
        return 0

    # install
    if not args.project_dir:
        print("error: install needs --project-dir", file=sys.stderr)
        return 2
    proj = Path(args.project_dir).resolve()
    names = args.skill or (
        list(skills_install.available(source)) if getattr(args, "all", False) else skills_install.DEFAULT_SET
    )
    result = skills_install.install(proj, names, source=source, force=args.force)
    for n in result.installed:
        print(f"skills: installed {n} -> {proj / '.claude' / 'skills' / n}")
    for n in result.refreshed:
        print(f"skills: refreshed {n}")
    for n in result.skipped:
        print(f"skills: skipped {n} (already present — use --force to overwrite)")
    for n in result.unknown:
        print(f"skills: unknown skill {n!r} — see `blpl skills list`", file=sys.stderr)
    return 1 if result.unknown else 0


def _cmd_stage8(args: argparse.Namespace) -> int:
    proj = _project_dir(args)
    pipeline_dir = project_manifest.pipeline_dir(proj)
    board = _board(args, proj)
    # Same "most recent timestamped compile of THIS board wins" rule as stage7.
    pcb = _newest_emitted(pipeline_dir, ".kicad_pcb", board)
    sch = _newest_emitted(pipeline_dir, ".kicad_sch", board)
    if pcb is None and sch is None:
        print(
            f"error: no emitted KiCad files in {pipeline_dir} — run stage6 first",
            file=sys.stderr,
        )
        return 2

    lifecycle: bool | None = None
    if getattr(args, "lifecycle", False):
        lifecycle = True
    elif getattr(args, "no_lifecycle", False):
        lifecycle = False

    report = stage8_review.run(
        proj,
        sch_path=sch,
        pcb_path=pcb,
        emc=not args.no_emc,
        spice=not args.no_spice,
        board=board,
        lifecycle=lifecycle,
    )
    if report.get("skipped"):
        print(f"stage8: skipped — {report['reason']}")
        return 0

    s = report["summary"]
    status = "PASS" if report["ok"] else "FAIL"
    print(
        f"stage8: {status}  emitter={s['emitter']}  design={s['design']}  "
        f"expected={s['expected']}  placeholders={s.get('placeholders', 0)}"
    )
    for d in report["emitter_defects"]:
        rule = d.get("rule_id") or d.get("check")
        print(f"        [emitter] {rule}: {d['summary']}")
    if report.get("placeholders"):
        print("        [placeholder] DO NOT FABRICATE — parts of this board are stand-ins:")
        for d in report["placeholders"]:
            print(f"        [placeholder] {d['summary']}")
    routing = report.get("autoroute") or {}
    if routing.get("attempted") and routing.get("ok"):
        left = routing.get("unrouted")
        who = "KiCad Routing Tools" if routing.get("router") == "kicad-routing-tools" else "Freerouting"
        print(f"        [route] {who} ran" + (f", {left} net(s) still open" if left is not None else ""))
    else:
        print(f"        [route] not routed — {routing.get('reason', 'autorouting was not attempted')}")
    lc = report.get("lifecycle") or {}
    if lc.get("ran"):
        print("        [lifecycle] distributor audit ran")
    elif lc.get("reason"):
        print(f"        [lifecycle] not run — {lc['reason']}")
    for rid, why in (report.get("expected_reasons") or {}).items():
        if rid not in ("RT-001", "LC-007"):
            print(f"        [expected] {rid}: {why}")
    sim = report.get("simulation") or {}
    if sim.get("skipped"):
        print(f"        [spice] not run — {sim.get('reason', 'unknown reason')}")
    elif sim.get("nothing_to_simulate") or sim.get("nothing_measured"):
        print(f"        [spice] {sim.get('headline', 'nothing was verified')}")
    elif sim.get("counts"):
        c = sim["counts"]
        print(
            f"        [spice] {c.get('total', 0)} simulated on {sim.get('simulator', '?')} — "
            f"{c.get('pass', 0)} pass, {c.get('warn', 0)} warn, {c.get('fail', 0)} fail"
        )
    print(f"        wrote {_artifact(args, proj, 'review', suffix='md')}")
    _publish_reports(proj, _board(args, proj), "stage8")
    # Emitter defects and placeholders gate; design issues are the user's to triage.
    return 0 if report["ok"] else 1


def _router(args: argparse.Namespace, proj: Path) -> str:
    """The router Stage 6a uses: project.yaml's routing.router when it names one.

    Otherwise KiCad Routing Tools when it is installed, and Freerouting when it
    is not. KRT is the default because on verdacor-ear-tag it routed every net
    where Freerouting stalled at 53 open; Freerouting stays as the backup and
    can still be named outright.
    """
    from . import krt_route

    named = _routing(args, proj).get("router")
    if named:
        return str(named)
    return "kicad-routing-tools" if krt_route.available()[0] else "freerouting"


def _project_yaml(args: argparse.Namespace, proj: Path) -> dict:
    """This board's project.yaml, {} when it has none or it cannot be read."""
    import yaml

    path = _project_config(args, proj)
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        cfg = {}
    return cfg if isinstance(cfg, dict) else {}


def _routing(args: argparse.Namespace, proj: Path) -> dict:
    """project.yaml's routing section, {} when it has none or cannot be read."""
    cfg = _project_yaml(args, proj)
    routing = cfg.get("routing")
    return routing if isinstance(routing, dict) else {}


def _cmd_autoroute(args: argparse.Namespace) -> int:
    """Bulk-route the most recent compile of a board and leave a record either way.

    Never fatal to a pipeline run: a missing router is a reason written into
    `.pipeline/autoroute_report[.board].json`, which Stage 8 reads to decide
    whether an unrouted net is a finding about the board or about the tooling.
    Exit 1 only when routing was attempted and failed — that is worth stopping
    for; "no jar installed" is not.
    """
    from . import autoroute

    proj = _project_dir(args)
    rc = _writable(proj)
    if rc:
        return rc
    pipeline_dir = project_manifest.pipeline_dir(proj)
    board = _board(args, proj)
    pcb = _newest_emitted(pipeline_dir, ".kicad_pcb", board)
    if pcb is None:
        print(f"error: no emitted .kicad_pcb in {pipeline_dir} — run stage6 first", file=sys.stderr)
        return 2
    report_path = _artifact(args, proj, "autoroute_report")
    work = pipeline_dir / ("autoroute" if board is None else f"autoroute.{board}")
    router = _router(args, proj)
    # Each controlled class's impedance layers, which only the HDM carries:
    # KRT is told to keep such a class on them.
    class_layers = None
    pours = None
    hdm_path = _artifact(args, proj, "hdm", suffix="yaml")
    if hdm_path.is_file():
        import yaml

        from . import krt_route

        hdm = yaml.safe_load(hdm_path.read_text(encoding="utf-8")) or {}
        if router == "kicad-routing-tools":
            class_layers = krt_route.impedance_layers(hdm)
        # The copper poured round the tracks once they are down
        # (boundaries.copper_zones, pour: true), which Stage 5 kept out of the
        # emitted board. The steps that add it are KRT's.
        pours = (hdm.get("board_geometry") or {}).get("pours") or None
        if pours and router != "kicad-routing-tools":
            print("autoroute: a pour in boundaries.copper_zones is added by KiCad Routing Tools; "
                  f"{router} routes without it and the board gets none")
            pours = None
    # The search settings and retries are KRT's flags. Freerouting has its
    # passes and nothing else, so for it they are said, not silently dropped.
    routing = _routing(args, proj)
    search, retry, fanout = routing.get("search"), routing.get("retry"), routing.get("fanout")
    ground_vias = routing.get("ground_vias")
    if router != "kicad-routing-tools" and (search or retry or fanout or ground_vias):
        print("autoroute: routing.search, routing.retry, routing.fanout and routing.ground_vias are "
              f"KiCad Routing Tools settings; {router} does not take them")
        search = retry = fanout = ground_vias = None
    # The fab whose limits the board is held to, with the copper weight that
    # picks which of its tables applies.
    fabrication = _project_yaml(args, proj).get("fabrication")
    fabrication = fabrication if isinstance(fabrication, dict) else {}
    fab = None
    if fabrication.get("design_rules"):
        copper = fabrication.get("copper_oz")
        fab = {"rules": fabrication["design_rules"],
               "copper_outer_oz": copper.get("outer") if isinstance(copper, dict) else None}
        if router != "kicad-routing-tools":
            print(f"autoroute: fabrication.design_rules is applied by KiCad Routing Tools; {router} "
                  "routes without it and no rules file is written")
            fab = None
    result = autoroute.run_for(pcb, report_path, passes=args.passes, work_dir=work, router=router,
                               class_layers=class_layers, search=search, retry=retry, fanout=fanout,
                               fab=fab, pours=pours, ground_vias=ground_vias)
    if not result.attempted:
        print(f"autoroute: skipped — {result.reason}")
        print(f"           wrote {report_path}")
        # A skipped or failed route is a result too, and the tracked report
        # must say so and not keep an earlier success (Codex, PR #113).
        _publish_reports(proj, board, "autoroute")
        return 0
    if not result.ok:
        print(f"autoroute: FAILED — {result.reason}", file=sys.stderr)
        print(f"           wrote {report_path}", file=sys.stderr)
        _publish_reports(proj, board, "autoroute")
        return 1
    # Connections, not nets: Freerouting's figure counts ratsnest items, so it
    # is routinely larger than the board's net count and saying "nets" makes a
    # board read as far worse than it is.
    left = f", {result.unrouted} connection(s) still open" if result.unrouted is not None else ""
    how = "with KiCad Routing Tools" if router == "kicad-routing-tools" else f"in {result.passes} passes"
    print(f"autoroute: routed {pcb.name} {how}{left}")
    attempts = (result.extra or {}).get("attempts")
    if attempts:
        kept = result.extra.get("kept_attempt", 0)
        tried = ", ".join("failed" if not a["ok"] else str(a["unrouted"]) for a in attempts)
        print(f"           kept attempt {kept + 1} of {len(attempts)} ({attempts[kept]['search'] or 'defaults'}); "
              f"open per attempt: {tried}")
    # Said on the summary line's own terms, not left in the JSON: a board whose
    # open count improved can still be the one with an RF net on the wrong layer.
    warning = (result.extra or {}).get("layer_warning")
    if warning:
        print(f"autoroute: {warning}", file=sys.stderr)
    # A fan-out that escaped nothing exits 0 and is in the list of steps that
    # ran: said here, since that part is where the open connections will be.
    for fan in (result.extra or {}).get("fanout") or []:
        if not fan.get("escaped"):
            print(f"autoroute: the fan-out of {fan.get('ref')} ({fan.get('escape')}) escaped nothing: "
                  f"{fan.get('reason') or 'no pad escaped'}", file=sys.stderr)
    # A part with its own clearance or track width (routing.fanout): where
    # the board is tighter than its classes, in the summary a person reads.
    for part in (result.extra or {}).get("part_clearance") or []:
        print(f"           {part.get('ref')}: clearance {part.get('clearance'):g} mm at its pads "
              f"(class {part.get('class_clearance'):g})")
    widths = (result.extra or {}).get("track_widths")
    if widths:
        rows = ", ".join(f"{r['length_mm']:g} mm at {r['width']:g}" for r in widths.get("by_width") or [])
        print(f"           routed at {widths.get('routed_at'):g} mm and widened toward {widths.get('width'):g}: {rows}")
    rules = (result.extra or {}).get("rules_file")
    if rules:
        print(f"           custom rules {rules.get('file')}" if rules.get("written") else
              f"autoroute: custom rules not written: {rules.get('reason')}",
              file=sys.stdout if rules.get("written") else sys.stderr)
    print(f"           snapshot {result.snapshot}")
    print(f"           wrote {report_path}")
    # The route changed the board in place; the tracked copy follows it.
    _publish(proj, board, pcb.stem, "autoroute")
    _publish_reports(proj, board, "autoroute")
    return 0


def _cmd_crossboard(args: argparse.Namespace) -> int:
    """Check every declared mate in every configuration, across the project.

    Project-level, not per-board: the report is about what happens where two
    boards meet, which no board's own pipeline can see. Reads each board's
    Stage 0 artifact, so boards that have not run Stage 0 are reported as
    unbuilt rather than silently left out of the check.
    """
    from . import crossboard

    proj = _project_dir(args)
    try:
        man = project_manifest.discover(proj)
    except project_manifest.ManifestError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if man.implicit:
        print(f"crossboard: {proj.name} is a single-board project; nothing mates with anything.")
        return 0
    for w in man.warnings:
        print(f"crossboard: project.md: {w}", file=sys.stderr)

    artifacts: dict[str, dict] = {}
    for b in man.boards:
        art = project_manifest.artifact_path(proj, "design_artifact.deterministic", board=b.name)
        if art.is_file():
            try:
                artifacts[b.name] = json.loads(art.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
    report = crossboard.check(man, artifacts)
    out = project_manifest.artifact_path(proj, "crossboard")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")

    by_sev: dict[str, int] = {}
    for f in report.findings:
        by_sev[f.severity] = by_sev.get(f.severity, 0) + 1
    status = "BLOCKED" if report.blocked else "PASS"
    print(
        f"crossboard: {status}  configurations={', '.join(report.checked)}  "
        f"errors={by_sev.get('error', 0)}  warnings={by_sev.get('warning', 0)}"
    )
    for f in report.findings:
        where = f" [{f.mate}{' pin ' + f.pin if f.pin else ''}]" if f.mate else ""
        print(f"        [{f.severity}] {f.configuration}: {f.kind}{where} — {f.message}")
    print(f"        wrote {out}")
    return 1 if report.blocked else 0


def _cmd_spice(args: argparse.Namespace) -> int:
    """Re-simulate without re-running the analyzers.

    Stage 8 already simulates once. This exists because the *interesting* runs
    are the second and third — narrowing to one subcircuit type, or asking for
    a Monte Carlo sweep — and paying for a full schematic and PCB analysis to
    change one flag is the kind of friction that stops people looking.
    """
    from ..agent.tools.spice import find_simulator, simulate

    proj = _project_dir(args)
    _rb = _board(args, proj)
    review_dir = project_manifest.pipeline_dir(proj) / ("review" if _rb is None else f"review.{_rb}")
    schematic_json = review_dir / "schematic.json"
    if not schematic_json.is_file():
        print(
            f"error: no schematic analysis at {schematic_json} — run stage8 first",
            file=sys.stderr,
        )
        return 2

    status = find_simulator(args.simulator)
    if not status.available:
        print(f"spice: skipped — {status.detail}", file=sys.stderr)
        return 2

    pcb_json = review_dir / "pcb.json"
    run = simulate(
        schematic_json,
        review_dir / "spice.json",
        pcb_json=pcb_json if pcb_json.is_file() else None,
        types=[t.strip() for t in args.types.split(",")] if args.types else None,
        timeout=args.timeout,
        monte_carlo=args.monte_carlo,
        simulator=args.simulator,
    )
    if not run.ok:
        print(f"spice: {run.reason}", file=sys.stderr)
        return 1

    print(f"spice: {run.headline()}")
    for r in run.results:
        if r.status == "pass":
            continue
        detail = ", ".join(f"{k} {v:+.1f}%" for k, v in (r.delta or {}).items() if v is not None)
        # A skip's reason is the whole story — "skip" alone tells the user
        # nothing about whether their circuit or our tooling fell short.
        detail = detail or r.note
        print(
            f"        [{r.status}] {r.subcircuit_type} {r.reference}"
            + (f" — {detail}" if detail else "")
        )
    print(f"        wrote {run.report_json}")
    # A failing simulation is a finding about the design, not a broken run —
    # same reason stage8 does not gate on design issues.
    return 0


def _cmd_bom_check(args: argparse.Namespace) -> int:
    """What the emitted board is still missing before anyone can order it.

    Deliberately reads the emitted `.kicad_sch` rather than `bom.json`: the
    point is to catch fields the emitter dropped on the way out, which no
    artifact-to-artifact comparison can see.
    """
    from ..agent.tools.bom import sourcing_gaps

    proj = _project_dir(args)
    pipeline = proj / ".pipeline"
    candidates = sorted(pipeline.glob("*.kicad_sch"), reverse=True) or sorted(
        proj.glob("*.kicad_sch"), reverse=True
    )
    if not candidates:
        print(f"error: no .kicad_sch in {proj} — run stage6 first", file=sys.stderr)
        return 2

    report = sourcing_gaps(candidates[0])
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    if report.get("skipped"):
        print(f"bom-check: skipped — {report['reason']}")
        return 0
    if not report.get("ok"):
        print(f"bom-check: failed — {report.get('reason', 'unknown')}", file=sys.stderr)
        return 1

    total = report.get("total_components") or report.get("component_count") or 0
    gaps = report.get("gaps") or report.get("missing") or []
    print(f"bom-check: {total} components, {len(gaps)} with sourcing gaps")
    for gap in gaps[:20]:
        if isinstance(gap, dict):
            ref = gap.get("reference") or gap.get("refdes") or "?"
            missing = ", ".join(gap.get("missing_fields") or []) or "incomplete"
            print(f"        {ref}: {missing}")
    if len(gaps) > 20:
        print(f"        … and {len(gaps) - 20} more")
    # Gaps are the user's to fill, not a pipeline failure.
    return 0


def _cmd_part_provenance(args: argparse.Namespace) -> int:
    """Check a library root's symbols against their provenance records.

    Takes library roots, not a project: the records sit beside the library they
    describe, and a shared library is checked without any project at hand.
    """
    from . import part_provenance

    roots = [Path(r) for r in args.roots]
    missing = [str(r) for r in roots if not r.is_dir()]
    if missing:
        print(f"error: not a directory: {', '.join(missing)}", file=sys.stderr)
        return 2
    reports = [part_provenance.check_root(r, require_records=args.require_records) for r in roots]
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        print("\n".join(part_provenance.render(r) for r in reports))
    return 0 if all(r["ok"] for r in reports) else 1


def _cmd_bom_assembly(args: argparse.Namespace) -> int:
    """Write the per-house upload files from the newest release package."""
    from ..agent.tools.bom import HOUSES, build_assembly
    from .stage6_compile_kicad import _DEFAULT_FOOTPRINTS

    proj = _project_dir(args)
    release_root = proj / "release"
    stamps = sorted((d for d in release_root.glob("*") if d.is_dir()), reverse=True)
    if not stamps:
        print(
            f"error: no release package in {release_root} — run the release build first",
            file=sys.stderr,
        )
        return 2
    out_dir = stamps[0]
    boms = sorted(out_dir.glob("bom/*-bom.csv"))
    if not boms:
        print(f"error: no BOM CSV in {out_dir / 'bom'}", file=sys.stderr)
        return 2

    positions = out_dir / "placement" / "positions.csv"
    houses = HOUSES if args.house == "both" else (args.house,)
    # The parts the package left for fitting by hand. The release BOM keeps
    # them, since they are bought, so without this list a re-run put them
    # back on the houses' orders (Codex, PR #82). The package's own record
    # first; a package older than it, from the board's HDM as it is now.
    try:
        hand_fit = set(json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))["hand_fit"])
    except (OSError, ValueError, KeyError, TypeError):
        from .release import _hand_fit, board_files
        try:
            src = board_files(proj)
            hand_fit = _hand_fit(src["pipeline"], src["hdm"])
        except Exception:
            hand_fit = set()
    rc = 0
    for house in houses:
        pkg = build_assembly(
            boms[0],
            positions if positions.is_file() else None,
            out_dir / "assembly",
            house=house,
            footprint_roots=[_DEFAULT_FOOTPRINTS],
            lcsc=args.lcsc,
            hand_fit=hand_fit,
        )
        if not pkg.ok:
            print(f"{house}: failed — {pkg.reason}", file=sys.stderr)
            rc = 1
            continue
        print(f"{house}: {len(pkg.files)} file(s)")
        for f in pkg.files:
            print(f"        {f.name}: {f.rows} rows → {f.path}")
        for w in pkg.warnings:
            print(f"        ! {w}")
    return rc


def _add_lifecycle_flags(p: argparse.ArgumentParser) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument(
        "--lifecycle",
        action="store_true",
        help=(
            "Force the distributor lifecycle audit in stage8, even with no keys "
            "(LCSC needs none). Default: run it when distributor credentials are set."
        ),
    )
    g.add_argument(
        "--no-lifecycle",
        action="store_true",
        help="Skip the distributor lifecycle audit in stage8.",
    )


def _add_llm_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--llm-provider", default=None, help="anthropic | openai | ollama (falls back to HDM_LLM_PROVIDER env)")
    p.add_argument("--llm-model", default=None, help="provider-specific model ID (falls back to HDM_LLM_MODEL env)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="blpl")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stage0-det", help="Deterministic Markdown -> design_artifact.json.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.set_defaults(func=_cmd_stage0_det)

    p = sub.add_parser("stage0-llm", help="LLM Markdown -> design_artifact.json.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    _add_llm_flags(p)
    p.set_defaults(func=_cmd_stage0_llm)

    p = sub.add_parser("stage0-compare", help="Diff deterministic vs LLM design_artifact outputs.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.set_defaults(func=_cmd_stage0_compare)

    p = sub.add_parser("stage1", help="LLM design_artifact -> bom.json.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--full",
        action="store_true",
        help=(
            "Re-resolve every component instead of only those whose design "
            "inputs changed. Wanted after changing the prompt or the model, "
            "since the reuse fingerprint covers the design, not the resolver. "
            "Note this also discards hand corrections made to the BOM."
        ),
    )
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--source",
        default="det",
        choices=("det", "llm"),
        help="Which Stage 0 output to feed into Stage 1 (default: deterministic).",
    )
    _add_llm_flags(p)
    p.set_defaults(func=_cmd_stage1)

    p = sub.add_parser(
        "stage1-synthesize-connectors",
        help="Append synthesized BOM rows for every connector in design_artifact not already in bom.json (no LLM call).",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--source",
        default="det",
        choices=("det", "llm"),
        help="Which Stage 0 artifact to read connectors from (default: deterministic).",
    )
    p.set_defaults(func=_cmd_stage1_synthesize_connectors)

    p = sub.add_parser("stage2", help="Scan KiCad libraries for symbol/footprint coverage.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--symbols-root", default=str(_DEFAULT_SYMBOLS))
    p.add_argument("--footprints-root", default=str(_DEFAULT_FOOTPRINTS))
    p.set_defaults(func=_cmd_stage2)

    p = sub.add_parser("stage6", help="Compile hdm.yaml to .kicad_pcb + .kicad_pro via yaml_to_kicad.py.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.set_defaults(func=_cmd_stage6)

    p = sub.add_parser(
        "stage6-plugin",
        help="Build .kicad_pcb via the KiCad plugin (pcbnew Python API). Requires KiCad installed.",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--kicad-python",
        default=None,
        help="Path to the Python interpreter bundled with KiCad. Defaults to the "
        "HDM_KICAD_PYTHON env var, then platform-standard locations.",
    )
    p.add_argument(
        "--footprints-root",
        default=None,
        help="Override the kicad-footprints library root (defaults to the bundled submodule).",
    )
    p.add_argument(
        "--stamp",
        default=None,
        help="Timestamp slug for the output filename; auto-generated if omitted.",
    )
    p.set_defaults(func=_cmd_stage6_plugin)

    p = sub.add_parser("stage7", help="Run KLC + DRC + coverage validation, write validation_report.json.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.set_defaults(func=_cmd_stage7)

    p = sub.add_parser(
        "init",
        help="Generate project.yaml from the design markdown (identity/stackup/net-class tables).",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--force", action="store_true", help="Overwrite an existing project.yaml.")
    p.set_defaults(func=_cmd_init)

    p = sub.add_parser(
        "doctor",
        help="Preflight: report what Stage 0 would silently discard. Run this first.",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--json", action="store_true", help="Emit the report as JSON.")
    p.set_defaults(func=_cmd_doctor)

    p = sub.add_parser(
        "stage8",
        help="Design review (kicad-happy): schematic + PCB + EMC analysis, write review_report.json.",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--no-emc",
        action="store_true",
        help="Skip the EMC rule pass (the slowest analyzer).",
    )
    p.add_argument(
        "--no-spice",
        action="store_true",
        help="Skip SPICE simulation of the detected subcircuits.",
    )
    _add_lifecycle_flags(p)
    p.set_defaults(func=_cmd_stage8)

    p = sub.add_parser(
        "autoroute",
        # stage6a is the same command under the name `run` gives it, so a
        # single-stage run and a range name the stage the same way.
        aliases=["stage6a"],
        help=(
            "Bulk-route the latest compiled board with Freerouting (needs java and "
            "FREEROUTING_JAR); always writes autoroute_report.json saying what happened."
        ),
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--passes", type=int, default=10, help="Freerouting optimisation passes (default 10).")
    p.set_defaults(func=_cmd_autoroute)

    p = sub.add_parser(
        "crossboard",
        help="Check every declared mate in project.md pin by pin; writes .pipeline/crossboard.json.",
    )
    p.add_argument("--project-dir", required=True)
    p.set_defaults(func=_cmd_crossboard)

    p = sub.add_parser(
        "spice",
        help="Simulate the subcircuits stage8 detected (needs ngspice/LTspice/Xyce).",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--types",
        help="Comma-separated subcircuit types to simulate (default: all supported).",
    )
    p.add_argument(
        "--timeout", type=int, default=5, help="Seconds per simulation (default: 5)."
    )
    p.add_argument(
        "--monte-carlo",
        type=int,
        default=0,
        metavar="N",
        help="Run N tolerance samples per subcircuit, to see whether it passes on real parts.",
    )
    p.add_argument(
        "--simulator",
        default="auto",
        choices=("auto", "ngspice", "ltspice", "xyce"),
        help="Which simulator to use (default: auto-detect).",
    )
    p.set_defaults(func=_cmd_spice)

    p = sub.add_parser(
        "bom-check",
        help="Sourcing readiness of the emitted schematic: which parts cannot be ordered yet.",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--json", action="store_true", help="Emit the analyzer report as JSON.")
    p.set_defaults(func=_cmd_bom_check)

    p = sub.add_parser(
        "part-provenance",
        help="Check library symbols against the records of where each pin came from.",
    )
    p.add_argument(
        "roots", nargs="+", metavar="ROOT",
        help="A library root: the directory holding <Lib>.kicad_symdir and <Lib>.provenance.",
    )
    p.add_argument(
        "--require-records", action="store_true",
        help="Fail on a symbol that has no record. Without it such a symbol is only counted.",
    )
    p.add_argument("--json", action="store_true", help="Emit the reports as JSON, one per root.")
    p.set_defaults(func=_cmd_part_provenance)

    p = sub.add_parser(
        "bom-assembly",
        help="Write JLCPCB / PCBWay upload files (BOM + CPL) from the latest release package.",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--house",
        default="both",
        choices=("both", "jlcpcb", "pcbway"),
        help="Which assembly house to write files for (default: both).",
    )
    p.add_argument(
        "--lcsc",
        action="store_true",
        help="Look up LCSC part numbers for the JLCPCB BOM. Needs network; JLCPCB "
             "orders assembly by LCSC number, so without this the BOM is not buildable.",
    )
    p.set_defaults(func=_cmd_bom_assembly)

    p = sub.add_parser("run", help="Run the full pipeline end-to-end (stages 0–8).")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--full",
        action="store_true",
        help=(
            "Stage 1 re-resolves every component, as `stage1 --full` does. "
            "Also discards hand corrections made to the BOM."
        ),
    )
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several. "
            "'all' runs every board in turn and then the cross-board check."
        ),
    )
    p.add_argument(
        "--no-autoroute",
        action="store_true",
        help="Skip stage6a, the Freerouting pass that otherwise runs after stage6 when a router is available.",
    )
    p.add_argument("--passes", type=int, default=10, help="Freerouting optimisation passes (default 10).")
    _add_lifecycle_flags(p)
    p.add_argument(
        "--from",
        dest="start_stage",
        default="stage0",
        choices=_STAGE_ORDER,
        help="Stage to start from (default: stage0).",
    )
    p.add_argument(
        "--to",
        dest="end_stage",
        default="stage8",
        choices=_STAGE_ORDER,
        help="Stage to stop after (default: stage8).",
    )
    p.add_argument(
        "--stage0",
        dest="stage0_mode",
        default="det",
        choices=("det", "llm", "both"),
        help="Stage 0 mode: det (deterministic, default), llm, or both (runs det + llm + compare).",
    )
    p.add_argument("--auto-fill-gaps", action="store_true", help="Pass through to stage3.")
    p.add_argument("--no-emc", action="store_true", help="Pass through to stage8: skip the EMC rule pass.")
    p.add_argument("--no-spice", action="store_true", help="Pass through to stage8: skip SPICE simulation.")
    _add_llm_flags(p)
    p.add_argument(
        "--symbols-root", default=str(_DEFAULT_SYMBOLS), help="Pass through to stage2."
    )
    p.add_argument(
        "--footprints-root", default=str(_DEFAULT_FOOTPRINTS), help="Pass through to stage2."
    )
    p.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Keep running subsequent stages even if a stage returns non-zero (e.g. stage2 misses, stage3 pending prompts).",
    )
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser(
        "serve",
        help="Launch the BLPL FastAPI backend on localhost (requires the app backend and its requirements).",
    )
    p.add_argument(
        "--workspace",
        default=None,
        help=(
            "Directory holding your BLPL projects (one subdirectory each). "
            "Defaults to $BLPL_PROJECTS_ROOT, else <data-root>/projects. "
            "(The old $BLPL_WORKSPACE named a single project and is no longer used.)"
        ),
    )
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1 — local only).")
    p.add_argument("--port", type=int, default=7878, help="Bind port (default: 7878).")
    p.add_argument(
        "--no-browser",
        action="store_true",
        help="Don't auto-open a browser window on startup.",
    )
    p.add_argument(
        "--reload",
        action="store_true",
        help="Uvicorn dev mode: auto-reload on code changes.",
    )
    p.add_argument(
        "--log-level",
        default="info",
        choices=("critical", "error", "warning", "info", "debug", "trace"),
    )
    p.set_defaults(func=_cmd_serve)

    p = sub.add_parser(
        "rules",
        help="Check a project's design rules review (design-notes/rules-review.json) is complete "
        "and well-formed, and print its counts and the blocking rules still open.",
    )
    p.add_argument("action", choices=("check",))
    p.add_argument("--project-dir", required=True)
    p.set_defaults(func=_cmd_rules)

    p = sub.add_parser(
        "skills",
        help="Install BLPL's Claude Code skills (hardware-design + the kicad-happy set) into a project's .claude/skills/.",
    )
    p.add_argument("action", choices=("list", "install"))
    p.add_argument("--project-dir", help="Required for install; optional for list (adds installed state).")
    p.add_argument(
        "--skill", action="append",
        help="Skill to install, repeatable. Default: the review set "
        "(hardware-design, kicad, emc, bom, datasheets, spice).",
    )
    p.add_argument("--all", action="store_true", help="Install every available skill, sourcing/fab included.")
    p.add_argument("--force", action="store_true", help="Overwrite skills already present in the project.")
    p.add_argument("--source", help="Explicit kicad-happy checkout (overrides BLPL_KICAD_HAPPY and the submodule).")
    p.set_defaults(func=_cmd_skills)

    p = sub.add_parser(
        "blobs",
        help="Large files (3D models, datasheets) kept in an S3-compatible bucket instead of git, "
        "by a blobs.json in the folder that holds them.",
    )
    p.add_argument("action", choices=("status", "add", "pull"),
                   help="status: each recorded file against the disk. add: store files in the "
                   "bucket and record them. pull: fetch the recorded files that are missing.")
    p.add_argument("--dir", required=True,
                   help="The folder with (or to get) the blobs.json: a project's libraries/, "
                   "the shared library, a datasheets/ folder.")
    p.add_argument("files", nargs="*", help="Files under --dir. For pull, limits it to these.")
    p.add_argument("--origin", help="For add: where the file came from, kept with its entry.")
    p.set_defaults(func=_cmd_blobs)

    p = sub.add_parser("stage3", help="Emit gap prompts (and optionally auto-generate generic symbols).")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--auto-fill-gaps",
        action="store_true",
        help="Also auto-generate generic rectangular symbols for rows whose pin_count is known. Off by default per decision #3.",
    )
    p.set_defaults(func=_cmd_stage3)

    p = sub.add_parser(
        "resolve-pin-map",
        help="Fill or overwrite a single BOM row's pin_map from a library symbol (fast path) or a CSV (manual).",
    )
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument(
        "--local-id",
        required=True,
        help="The BOM row's local_id whose pin_map should be (re-)resolved.",
    )
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--lib-symbol",
        help="Derive pin_map from a KiCad library symbol's pin-name table, e.g. 'Connector:USB_C_Receptacle'.",
    )
    group.add_argument(
        "--csv",
        help="Path to a CSV file with 'signal,pin' (or 'pin,signal') header and one row per mapping.",
    )
    p.add_argument(
        "--symbols-root",
        default=None,
        help="Override the kicad-symbols library root (defaults to the bundled submodule).",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the derived pin_map without writing it back to bom.json.",
    )
    p.set_defaults(func=_cmd_resolve_pin_map)

    p = sub.add_parser("stage4", help="Synthesize nets.json from design_artifact + bom.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--source", default="det", choices=("det", "llm"), help="Which Stage 0 artifact to use (default: det).")
    p.set_defaults(func=_cmd_stage4)

    p = sub.add_parser("stage5", help="Emit YAML HDM (hdm.yaml) consumable by yaml_to_kicad.py.")
    p.add_argument("--project-dir", required=True)
    p.add_argument(
        "--board",
        help=(
            "Which board, for a project that has more than one. Omit it on a "
            "single-board project; required when project.md declares several."
        ),
    )
    p.add_argument("--source", default="det", choices=("det", "llm"))
    p.set_defaults(func=_cmd_stage5)

    args = parser.parse_args(argv)
    # Record which files this command writes under .pipeline/, so the app can
    # show a run's outputs together (see run_manifest). Only for a command
    # that names a project that exists; `init` creates one and has nothing to
    # compare against.
    proj = getattr(args, "project_dir", None)
    if not proj or not Path(proj).is_dir():
        return args.func(args)
    with run_manifest.recording(
        Path(proj), command=args.cmd, board=getattr(args, "board", None)
    ) as rec:
        rc: int | None = None
        blobs = _fetch_blobs(Path(proj), args.cmd)
        if blobs is not None:
            rec.record["blobs"] = blobs
        try:
            rc = args.func(args)
            return rc
        finally:
            rec.finish(rc)


if __name__ == "__main__":
    sys.exit(main())
