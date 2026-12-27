# Claude Code Skills

BLPL carries two kinds of skill guidance for Claude Code, installed into a project with one command:

```bash
blpl skills install --project-dir <project>     # the review set (default)
blpl skills install --project-dir <p> --all     # + sourcing/fab skills
blpl skills list --project-dir <p>              # what's available / installed
```

- **`hardware-design`** (ships inside the blpl package): the input/output contract for design markdown — the table shapes Stage 0 parses, the naming conventions Stage 4 assumes, the accumulated pitfalls, and the design rules to settle while authoring.
- **The design and review rules** (also in the package): `protection-circuits` (what a board needs to survive the field, and the firmware requirements that need hardware behind them), `design-guidelines` (datasheet reference circuits), `controlled-impedance`, `plane-mappings`, `erc-drc-resolution`, `routed-board-review` (sign-off of a routed board), and `enclosure-design` (the mechanical rules: connector positions, metal near the antenna, moulded parts, snap fits).
- **`rules-review`** (also in the package): one pass over a design against the rules in those skills, written to `design-notes/rules-review.json` with a readable copy beside it. Each rule gets a row with a status (`pass`, `gap`, `not_recorded`, `not_applicable`, `cannot_check`), the place it was read, and what to change. The skill's "Status" section says what each status means and which to choose where two seem to fit; the review panel is given that section word for word when it is asked the rules. Four rules block: overcurrent, battery and charging, a defined state at reset, and no mains on the board. `blpl rules check --project-dir <proj>` checks the file is complete and well-formed (one row per rule per board, proof behind every pass) and prints the blocking rules still open; it does not judge the verdicts. The rule ids and titles are in `core/blpl/core/design_rules.py`, the file's shape in `core/schemas/rules_review.v1.json`.
- **The kicad-happy set** (the submodule, or `BLPL_KICAD_HAPPY`): `kicad` (design review), `emc`, `bom`, `datasheets`, `spice` in the default set; the distributor/fab skills (`digikey`, `mouser`, `lcsc`, `element14`, `jlcpcb`, `pcbway`) are opt-in via `--all` or `--skill` because they trigger on broad vocabulary.

Installation is a **copy** into `<project>/.claude/skills/` — deliberately not a symlink, so the snapshot travels with the git-backed project to any machine or container. Each installed skill carries a `.blpl-installed` marker; refresh with `--force` (which will overwrite hand edits — a skill without the marker is never touched without `--force` either).

## Two different things share the word "skill"

This is the distinction that matters, because the kicad-happy submodule is used
in two unrelated ways:

- **The guidance** — `SKILL.md` files, copied into `<project>/.claude/skills/`
  so a Claude Code session working on your design loads them. That is what
  `blpl skills install` does, and what the rest of this page is about.
- **The scripts** — `skills/*/scripts/*.py`, which BLPL calls directly as
  subprocesses, with no LLM involved. That path needs no install and no Claude
  Code session; it is ordinary Python the pipeline shells out to.

Every one of the eleven skills is wired into BLPL through the second path:

| Skill | Where BLPL calls it |
|---|---|
| `kicad`, `emc` | Stage 8 analyzers; `fab_release_gate.py` on release |
| `spice` | Stage 8 simulation and `blpl spice` |
| `bom` | `blpl bom-check`, `blpl bom-assembly`, and the release build |
| `digikey`, `mouser`, `lcsc`, `element14` | `search_parts` / `fetch_datasheet` |
| `datasheets` | `extract_datasheet_specs` |
| `jlcpcb`, `pcbway` | Documentation only — no scripts. Served by BLPL's per-house BOM/CPL writers instead. |

`blpl/agent/kicad_happy.py` is the single seam for all of it: it locates the
checkout, remaps credential names to the ones each script reads, and turns a
process into a structured result. That remapping is not tidiness — this repo's
`.env` says `DIGIKEY_OAUTH_CLIENT_ID` while every kicad-happy script reads
`DIGIKEY_CLIENT_ID`, and without the remap the scripts do not fail. They quietly
report "no credentials" and fall through to a distributor that has none of the
parts you asked about. A missing credential is reported as a **named skip**
instead.

## What a skill is

A Claude Code skill is a markdown file with frontmatter that Claude reads when it detects the skill's activation cues. The frontmatter declares the skill's `name` and a `description` Claude uses to decide whether to load it. The body of the file is guidance Claude follows while the skill is active.

Skills differ from `CLAUDE.md` files: `CLAUDE.md` is always loaded when working in a repo, while a skill loads only when relevant. That keeps context lean and avoids "please-remember-this" fatigue on every turn.

## What this skill does

It activates on hardware-design vocabulary: `schematic`, `PCB`, `KiCad`, `footprint`, `pinout`, `net`, `BOM`, `HDM`, `refdes`, `layout`, `routing`, `ERC`, `DRC`, `stackup`, `net class`, `differential pair`. Once active, it briefs Claude on:

- **Input contract** — the 7 things to elicit from the user before producing design markdown (project identity, stackup, net classes, subsystems, component list with generic/specific classification, refdes policy, pinouts for specific parts).
- **Output contract** — the exact markdown table shapes Stage 0 parses (BOM columns, pinout columns, heading conventions) and the naming conventions that matter (refdes anchoring, subsystem-qualified signal names, diff-pair suffixes, power-rail regex alignment, KiCad library-form package strings).
- **Known pitfalls** — patterns that have broken the pipeline before: grouped pin ranges, ambiguous connector headings, hallucinated footprint MPNs, connectors missing from the BOM, specific parts without pin_maps, A4 notch on placements.
- **Pipeline map** — every `blpl` subcommand with a one-liner.
- **Review/debug mode** — when to stop generating markdown and start reading `.pipeline/*.json` to diagnose.
- **Escalation rules** — when to auto-resolve vs when to ask the user, matching the classifier's behavior.

## How it runs

In Claude Code:

1. User starts a conversation in a project under the BLPL workspace.
2. User types something hardware-shaped: "help me design a PCB for …" or "why is this board wrong?".
3. Claude detects the activation cues in the message and loads `SKILL.md`.
4. Claude follows the skill's contracts for the rest of the conversation.

You can force-activate with a slash command — `/hardware-design` — if Claude didn't auto-detect.

## Where skills live

The **sources of truth** are `core/blpl/skills/hardware-design/` (in the package) and `core/kicad-happy/skills/*` (the submodule). Project copies under `<project>/.claude/skills/` are installed snapshots — edit the source, then `blpl skills install --force` to refresh projects.

## Editing the hardware-design skill

The skill is a contract — changes affect Claude's behavior across every hardware-design conversation. When updating:

1. Edit `blpl/skills/hardware-design/SKILL.md` (the packaged source).
2. Refresh any project copies: `blpl skills install --project-dir <p> --skill hardware-design --force`.
3. Think about the description field: too narrow and Claude won't load it when it should; too broad and it loads on unrelated messages.
4. New pitfalls discovered in the wild belong in the "Known pitfalls" section of the skill — that's where the accumulated scar tissue lives.

## Writing additional skills

Create a sibling directory under `.claude/skills/`:

```
.claude/skills/
    hardware-design/SKILL.md
    routing-review/SKILL.md     # example: a skill for post-layout review
    llm-prompt-debugging/SKILL.md
```

Each skill is independent; Claude loads any that match the conversation. Keep skill descriptions focused — overlapping activation cues produce context bloat.
