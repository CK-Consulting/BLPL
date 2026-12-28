# Acknowledgments

BLPL stands on other people's work. Everything below is used under a permissive
license, and none of it is modified in place — we vendor what we need into our
own tree and build on top, leaving the upstream projects untouched.

## KiCAD-Prism — Apache License 2.0

<https://github.com/krishna-swaroop/KiCAD-Prism> — Krishna Swaroop and contributors.

Prism is a web platform for browsing, reviewing, and operating on KiCad
repositories from the browser. Two ideas of theirs are load-bearing here:

- **KiCad as the base image.** Building the backend `FROM kicad/kicad`, so
  `kicad-cli` is part of the deployment rather than a per-workstation install.
  This is the single decision that makes moving between machines painless, and
  we took it directly from `backend/Dockerfile`.
- **The ecad-viewer integration.** `app/frontend/src/components/Visualizer.tsx`
  is adapted from Prism's `frontend/src/components/visualizer.tsx` — the
  `<ecad-blob>` hydration sequence and `load_src()` handshake are theirs. The
  TypeScript declarations in `app/frontend/src/types/ecad-viewer.d.ts` are
  copied from Prism.

Changes we made, as Apache-2.0 asks us to state: the viewer host was rewritten
to fetch from BLPL's own `/api/projects/{id}/design` endpoint and to reload when
a pipeline stage emits a new board; comment overlays and cross-probing are not
yet wired up. We did **not** adopt Prism's job runner — BLPL streams stage output
over SSE rather than polling a job table.

## ecad-viewer — MIT

<https://github.com/Huaqiu-Electronics/ecad-viewer> — Huaqiu Electronics.

The browser-side KiCad renderer. `.kicad_sch` and `.kicad_pcb` files are parsed
and drawn client-side. Vendored as prebuilt bundles in `app/frontend/public/`
(`ecad-viewer.js`, `glyph-full.js`, `3d-viewer.js`, `three/`).

ecad-viewer itself builds on:

- **KiCanvas** — MIT — <https://github.com/theacodes/kicanvas> — Thea Flowers.
  The original in-browser KiCad renderer that ecad-viewer derives from.
- **three-gltf-viewer** — MIT — <https://github.com/donmccurdy/three-gltf-viewer> —
  Don McCurdy. Backs the 3D view.

## three.js — MIT

<https://github.com/mrdoob/three.js> — the three.js authors. Vendored in
`app/frontend/public/three/` for the 3D viewer. License text in
`licenses/three.js.txt`.

## Tailwind CSS colour palette — MIT

<https://github.com/tailwindlabs/tailwindcss> — Tailwind Labs, Inc.
`core/mermaid/customization-inspirations/tailwind-colors.css` is Tailwind's default
palette, read by `core/mermaid/tools/palette.py`. License text in
`licenses/tailwindcss.txt`.

## kicad-happy — MIT

<https://github.com/aklofas/kicad-happy> — Andrew Klofas.

The design-review analyzers behind `blpl stage8`: schematic and PCB parsing,
subcircuit detection, EMC pre-compliance, SPICE, thermal. See
`core/kicad-happy/ATTRIBUTION.md` for the details of our divergence.

## KiCad Routing Tools — MIT

<https://github.com/drandyhaas/KiCadRoutingTools> — drandyhaas and contributors.

A KiCad autorouter: a Rust A* grid router behind Python command-line tools,
with plane pours and their vias. Two things of theirs are used here:

- **The router itself.** Stage 6a routes with it by default
  (`core/blpl/core/krt_route.py`), with Freerouting as the backup. It is not
  vendored: the backend and workspace images install release v0.23.1, its
  commit and compiled router pinned by hash (`app/backend/Dockerfile`,
  `app/workspace/Dockerfile`), and BLPL runs its CLIs as separate programs. On
  verdacor-ear-tag it routed every net where Freerouting stalled at 53 open.
- **Four of its Claude Code skills, adapted.** `routed-board-review` from
  `review-routed-board`, `plane-mappings` from `recommend-plane-mappings`, and
  two checks in `controlled-impedance` from `recommend-stackup` and
  `find-high-speed-nets` (all under `core/blpl/skills/`). Changes we made: the
  procedures were rewritten around BLPL's own reports, project.yaml and stages
  rather than the router's CLIs, and shortened; the methods are theirs. Each
  adapted skill names its source.

License text in `licenses/kicad-routing-tools.txt`.

## Seeed Studio OSHW-XIAO-Series: MIT

<https://github.com/Seeed-Studio/OSHW-XIAO-Series>, Seeed Studio.

The KiCad library for their XIAO modules. The public demo's project, a carrier board of our own for a XIAO, uses one symbol and one footprint from it (`app/demo/project/libraries/`). Changes we made: the footprint's links to 3D models that are not in the library are replaced by one to a body of our own, and the library holds only the one symbol the board uses. The board, its design document and the 3D body of the module are ours.

License text in `app/demo/project/libraries/LICENSE.Seeed_Studio_XIAO_Series`.

## Predictable Designs

John Teel, https://predictabledesigns.com

Two of his published checklists are the substance of design rules in BLPL's
skills (under `core/blpl/skills/`), restated in our words and turned into
checks against a BLPL project:

- "Production-Grade Protection Circuits Checklist" (PRT-07 rev A): the seven
  protections in `protection-circuits`.
- "21 hardware design rules you should never break": the rest of
  `protection-circuits`, the "Design rules to settle while authoring" in
  `hardware-design`, steps 4 and 5 of `routed-board-review`, and
  `enclosure-design`.

Neither document is redistributed here. Each skill names its source.

## KiCad — GPL / CC-BY-SA

<https://www.kicad.org> — the KiCad project and its contributors.

The official `kicad/kicad:10.0.0` container image provides `kicad-cli`. The
symbol, footprint, and 3D model libraries (`kicad-symbols`, `kicad-footprints`,
`kicad-packages3D`) are used as published. KiCad is invoked as a separate
program over its CLI; it is not linked into BLPL.

## Anta: SIL Open Font License 1.1

<https://fonts.google.com/specimen/Anta>, by the Anta Project Authors.

The word in the BLPL logo is drawn from this typeface. The logo files hold only the outlines of those letters; the font itself is not included.
