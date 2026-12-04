---
name: enclosure-design
description: Use when the enclosure or any mechanical part around a board is being designed, reviewed or changed, or when a mechanical decision is about to fix something on the board — where connectors sit, the board outline and cut-outs, mounting screws and standoffs, what is near the antenna, what a person can touch. Also for moulded plastic parts themselves — number of pieces, undercuts and side actions, snap fits against screws, and prototypes printed before tooling. Activates on vocabulary like enclosure, housing, case, mechanical, injection moulding, mold, tooling, undercut, side action, snap fit, screw boss, standoff, 3D print, CNC prototype, family mold, connector position.
---

# Enclosure and Mechanical Design Rules

Adapted for BLPL from Predictable Designs' "21 hardware design rules you
should never break" (John Teel, predictabledesigns.com). The rules are his;
the procedure and the BLPL checks are ours. See ACKNOWLEDGMENTS.md. The
electrical rules from the same list are in `protection-circuits`,
`hardware-design` and `routed-board-review`.

BLPL builds the board, not the enclosure. It has no model of the plastic. What
it does have is every place an enclosure decision lands on the board, and
that is where this review looks:

| Decided by the enclosure | Where the board records it |
|---|---|
| Board shape, cut-outs, slots | `boundaries.board_outline`, `boundaries.cutouts` in project.yaml |
| Where each connector, button and light pipe sits | `placement.hints.<ref>` (`x`, `y`, `rot`, `side`, `edge`) |
| Screws, standoffs, bosses | mounting-hole BOM rows and their hints |
| Volumes parts must stay out of | `boundaries.keepouts` |
| Mechanical parts in the architecture | `mechanical` nodes in the block diagram, `ENC` references |

An enclosure decision that is in none of those places has not reached the
board, and the board will be laid out without it.

## How to run this

1. Ask what exists: a drawing, a CAD model, a printed prototype, a molder's
   feedback, or nothing yet. Read what the project holds under `references/`
   and `design-notes/`; do not assume a detail that is not written down.
2. Go through the rules below. For each, give the state today and where it is
   recorded, or that it is not recorded anywhere.
3. Write the result to `design-notes/enclosure.md` (Stage 0 reads only the
   root's `*.md`, so it is never mistaken for design input), and propose the
   project.yaml and design-doc changes that follow from it through the normal
   proposal flow. A mechanical rule kept only in chat is lost at the next
   layout.
4. What only the mechanical designer or the molder can answer goes in a list
   of questions, asked together.

## Rules that reach the board

### Connector positions are an EMC decision, made here
Even a solid ground plane has a little resistance and inductance, so noise
currents leave a small voltage between one side of the board and the other. A
cable on the left edge and a cable on the right are then driven like the two
arms of an antenna; a few millivolts can be enough to fail radiated
emissions.

- Put the cable connectors together on one edge, and keep regulators and
  clocks from sitting between them.
- If they have to be on opposite edges, the ground and shield connection at
  each one, and filtering on the lines that need it, carry the weight
  instead.
- Connector positions are fixed when the enclosure is designed, not during
  layout. That is why the rule is here.
- **BLPL check**: every `J_` a cable plugs into has `placement.hints.<ref>.edge`,
  and they name the same edge — or the doc says why not and what filtering
  compensates. Stage 8's EMC findings for connectors (IO-001, CK-003) are
  read with this in mind.

### No metal in the antenna's keep-out — screws and standoffs included
Copper under an antenna detunes it and absorbs what it should radiate, and a
metal screw or standoff that close does the same. A pre-certified module is
certified only as its datasheet says to mount it; break the keep-out and it
no longer performs as certified.

- **BLPL check**: the module's keep-out from its datasheet is a
  `boundaries.keepouts` entry anchored to the module, on all copper layers.
  No mounting hole, boss, standoff or other metal part of the enclosure falls
  inside it or beside the antenna end. The placement audit reports a
  mounting-hole row inside a keep-out; metal that is only in the enclosure
  it cannot see, so check that against the drawing.

### What a person can touch is an external connection
Exposed metal that a signal reaches — charging contacts, a metal button, a
bezel wired to a sense line — takes a static discharge like a connector pin
does. A keyed connector or a shaped battery door is a convenience, not
protection; people defeat mechanical safeguards.

- **BLPL check**: list the touchable metal with the mechanical designer, and
  run `protection-circuits` #6 and #7 on each item.

### A supply inside the enclosure
If an AC-to-DC module is inside the product, the wiring, spacing and
enclosure around it need a safety review even though the module is
certified. See "Mains" in `protection-circuits`.

## Rules for the plastic itself

### Use the fewest separate plastic pieces
A printer makes a five-piece enclosure feel free. Each separate moulded piece
needs its own mould, and a mould costs thousands, often tens of thousands.

- Combine pieces wherever the design allows.
- Use a stock part where one does the job.
- For a few small pieces of similar size, ask the molder about a family
  mould, which forms several different parts in one tool.

### Find every undercut before tooling
An undercut is a feature that traps the part in the mould: a snap hook, a
side hole, a groove around the outside. A printer builds them without
complaint; a basic mould opens in one direction and cannot release them.
Side actions solve it, and each adds cost to the tool, a mechanism that
wears, and one more thing to go wrong every cycle.

Before accepting a side action:

1. Redesign the feature so it is not an undercut. Possible more often than
   it looks.
2. Put a hole in the wall directly below the feature, so the mould forms it
   through that hole with no side action. It is why there are holes under
   the snap hooks of so many commercial products.

### Do not trust a snap fit tuned on a 3D printer
A snap tuned print by print is tuned for that printer and that material.
Moulded ABS or polycarbonate differs in stiffness, friction and shrinkage,
and printed snaps are usually thickened to survive breaking along layer
lines, which leaves them too stiff once moulded.

- If the product does not need snap fits, use screws. Snaps take many
  iterations even at the mould.
- If it does, test the critical ones in the production plastic. A prototype
  CNC-machined from real ABS or polycarbonate is the way.
- Leave room to adjust the fit after the first moulded samples.

## Sign-off

| Rule | Proof looks like |
|---|---|
| Connectors on one edge | `edge` hints agree, or the exception and its filtering are written down |
| Antenna keep-out | keep-out in project.yaml on all layers; no enclosure metal in or beside it |
| Touchable metal | each item listed, with its ESD part |
| Supply inside | safety review noted, or "external adapter" stated |
| Piece count | pieces listed, each with why it is separate |
| Undercuts | each one listed with redesign, shut-off hole, or accepted side action |
| Snap fits | none, or tested in production plastic, with adjustment room |

Say plainly what could not be checked because nothing in the project
describes it. An enclosure that exists only as a printed prototype has not
passed the last three rows.
