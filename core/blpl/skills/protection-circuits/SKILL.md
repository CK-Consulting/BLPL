---
name: protection-circuits
description: Use whenever a design is being reviewed for production readiness, when power inputs, batteries, connectors, coils, load switches, or exposed ports are being added or changed, or when the user asks whether a board will survive the field — ESD, reverse polarity, overcurrent, overvoltage, inductive kickback, battery safety, watchdog/brownout, a FET gate or enable left floating at reset, mains power, and the firmware requirements that need hardware behind them (readout protection, signed and recoverable updates, no shared default password). Activates on vocabulary like protection, TVS, ESD, fuse, eFuse, PTC, flyback, kickback, reverse polarity, overvoltage, overcurrent, brownout, watchdog, gate pull-down, charger, thermistor, mains, AC-DC, readout protection, APPROTECT, OTA, DFU, default password, UN38.3, or "ready to ship".
---

# Production-Grade Protection Circuits

Adapted for BLPL from Predictable Designs' "Production-Grade Protection
Circuits Checklist" (John Teel, doc PRT-07 rev A, predictabledesigns.com).
The engineering substance is his; the procedure below is how to apply it to
a BLPL design. The section after the seven, and the amendments marked
"(21 rules)", come from the same author's "21 hardware design rules you
should never break"; see ACKNOWLEDGMENTS.md.

A prototype survives its designer; a product must survive strangers. They
plug in whatever adapter fits, carry static charge, stall motors, and cut
power mid-flash-write. Every protection below exists because one of those
things kills boards in the field. **Two of them (#5 overcurrent, #2
battery) are fire risks — treat a gap there as blocking, not advisory.**
One (#1 watchdog/brownout) costs nothing and is usually just turned off.

## How to run this checklist against a BLPL project

Work from the design markdown's BOM and pinout tables plus `.pipeline/`
artifacts — not from memory of what the design "probably" has:

1. Inventory the attack surface first, from the doc itself:
   - **Power inputs**: every row/pinout carrying VBUS, VIN, VBAT, VSYS in;
     barrel jacks; USB-C receptacles; battery connectors.
   - **Exposed ports**: every `J_` row a user can physically touch —
     USB, SD/SIM card slots, audio, screw terminals, pogo pads, and any
     inter-board connector a user is expected to plug/unplug.
   - **Coils**: relays, solenoids, DC motors, magnetic buzzers/transducers,
     anything driven through a low-side FET.
   - **Lithium cells**: main pack and any rechargeable backup/RTC cell.
2. For each surface, find the protection part **in the BOM table** (a TVS,
   ESD array, PTC, eFuse, flyback diode, protected-cell note, charger IC).
   A protection that exists only in prose is not in the netlist; if it is
   not a BOM row with a pinout or a stated placement, it does not exist.
3. Report gaps as a table: protection → surface → what covers it today →
   what to add (exact part class, and an MPN suggestion). Fixes go into the
   design markdown as BOM rows (with Symbol/Package pinned per the
   hardware-design skill) plus pinout/net entries — never only into chat.
4. Firmware-side items (#1) go into the design doc as explicit
   requirements, so they survive into the firmware spec.

## The seven protections (countdown order, as in the source)

### #7 Reverse polarity — every power input
- **Failure**: wrong barrel adapter or backward batteries; board dies in
  one second. A keyed connector is a convenience, not protection —
  customers defeat mechanical safeguards.
- **Add**: high-side P-channel MOSFET (body diode conducts under correct
  polarity, then the FET turns fully on — near-zero drop, unlike a series
  diode's 0.3–0.7 V of waste heat). For higher current, an ideal-diode
  controller (e.g. LM74610, MAX40200-class). A series Schottky is acceptable
  where the input can lose a few tenths of a volt (21 rules); say so in the
  row's Notes, so the drop is a decision and not an oversight.
- **BLPL check**: for each power-input pinout, is there a Q/U row between
  the connector and the first downstream rail? A `J_BATT`-style keyed JST
  alone does not pass.

### #6 ESD — every externally accessible line, power pins included, and exposed metal
- **Failure**: carpet-to-doorknob static is 8–15 kV; MCU pins' built-in
  ESD structures are rated for the assembly line, not a wool sweater. EU
  sale requires IEC 61000-4-2 immunity; failing at the lab is a respin.
- **Add**: ESD protection diodes/arrays at the connector, shortest
  possible return to ground. Low-capacitance parts on high-speed lines
  (USB HS, MIPI) so signal integrity survives (e.g. TPD-series,
  PESD/PRTR5V0U2X-class, USBLC6 for USB).
- **The trap the source calls out**: a grounded shield with no diode on
  the **power pin** — a real unit came back with the charger IC blown
  through USB VBUS. Protect VBUS/VIN, not just D+/D−.
- **Not only connectors** (21 rules): a signal that reaches metal a person
  can touch — charging contacts, a metal button, an exposed sense pad — is
  an external line and gets the same diode where it enters the board.
- **BLPL check**: every user-touchable `J_` row (USB-C, SD, SIM, audio,
  charging, screw terminals, inter-board receptacles users unplug) has an
  ESD part in the BOM whose pinout places it on those lines — data AND
  power pins.

### #5 Overcurrent — every power rail (FIRE RISK)
- **Failure**: a damaged cable or shorted part turns into smoke, melted
  traces, and a liability case. Retailers and safety standards expect it.
- **Add**: resettable PTC fuse for most consumer rails (cheap, self-
  resetting, but slow); eFuse IC when you need fast, precise limiting —
  it usually buys overvoltage lockout in the same part (TPS2595/TPS25942-
  class); a one-time fuse on safety-critical rails as the last line of
  defense — permanent is what you want when the alternative is fire.
  Size it for the traces and wiring behind it, not for the load (21
  rules): the fuse must open before the copper does.
- **BLPL check**: judge it by where fault current can come from and what
  stops it, not by counting fuses. How much protection a board needs
  follows from its parts and from the design as a whole.
  - **Each source** (a cell, VBUS, an adapter, a rail arriving from
    another board): a BOM row limits or interrupts what that source can
    drive into a dead short anywhere behind it. A fuse, PTC or eFuse where
    the source enters, or a protected cell whose protection is cited.
  - **Each rail behind it** (VSYS, 3V3, a switched rail): say what limits
    a short on that rail and cite it. The current limit or short-circuit
    protection of the converter or load switch feeding the rail counts
    when its data sheet states it and the project cites it ("U3 limits a
    shorted output to 1.2 A, data sheet section 7.3"). "The regulator
    probably folds back" is not an answer found in the BOM. A rail fed
    through a part with no limit of its own (a plain FET, a ferrite, a
    trace) has only what is upstream of it, and that part must open before
    the thinnest copper on the rail does.
  - **A PTC or eFuse on the rail itself** is called for where one limiter
    upstream cannot do the job: the rail has more than one source (USB and
    a battery, a backup supply), it leaves the board (sub-board power over
    a receptacle: users short those), or its copper or wiring cannot carry
    what the part at the source lets through. A board with one source and
    a few rails behind parts that limit themselves does not need one on
    every rail.

### #4 Overvoltage & transients — power inputs and USB-C
- **Failure**: the 12 V junk-drawer adapter that fits your 5 V jack;
  hot-plug spikes; load dump near vehicles. **The USB-C trap**: PD can
  negotiate up to 48 V on the same cable — a misbehaving charger or a PD
  negotiation bug pushes it into your 5 V rail without warning.
- **Add**: TVS diode on the input for short transients — standoff voltage
  above maximum normal operating voltage, clamping voltage below the
  damage threshold of what's downstream. A TVS absorbs bursts, not a
  wrong adapter all day: sustained overvoltage needs an eFuse/OVP IC that
  disconnects the input entirely. Plugging in a live adapter can overshoot
  to nearly twice its nominal voltage for an instant (21 rules), so "the
  adapter is only 5 V" is not the worst case; the regulator's absolute
  maximum input is what the clamp is checked against.
- **BLPL check**: TVS row placed at each power entry (and VBUS of every
  USB-C the user can reach); an OVP mechanism for sustained faults —
  either an eFuse row or a charger IC whose datasheet OVP threshold and
  input rating you have actually confirmed against worst-case PD voltage.

### #3 Inductive kickback — every coil
- **Failure**: relays, solenoids, DC motors, magnetic transducers store
  field energy; switching off fires a high-voltage spike back into the
  driver and MCU. It survives short bench tests, then units fail in the
  field one at a time, weeks apart — cumulative damage that looks like
  random bad luck.
- **Add**: flyback diode across every DC coil, placed at the coil, not
  back at the driver — the shorter the loop, the less damage the spike
  can do (1N4148W for small coils, Schottky like SS14 for motors).
- **BLPL check**: for every coil found in the inventory (including a
  magnetic buzzer switched by a low-side FET), is there a D row whose
  pinout puts it across that coil? Integrated drivers (e.g. haptic driver
  ICs with internal H-bridges) can cover their own load — verify in the
  datasheet, then note it in the doc so the next reviewer doesn't re-ask.

### #2 Battery — lithium cells (FIRE RISK)
- **Failure**: over-discharge quietly kills packs; overcharge and shorts
  mean swelling, venting, fire, recall.
- **Add**: protected cells (OV/UV/OC/short protection at the cell —
  also protects you during development while your charger circuit is
  still wrong); a dedicated charger IC with correct termination — never
  charge below freezing or above the rated limit (JEITA-aware parts).
- **The charger has a thermistor input, and it is connected** (21 rules):
  to a thermistor on the cell, so charging stops when the cell is too hot
  or too cold. Charging below freezing damages a cell that looks fine
  afterwards. A resistor, a diode, or a transistor that firmware switches
  is not a charger, whatever the cell's protection board does.
- **Prefer a bought, certified pack** with its protection board over
  building one (21 rules).
- **Legal**: UN38.3 testing is required just to ship lithium; markets and
  large retailers stack more on top. Plan it before production, not after.
- **BLPL check**: is the cell specified as protected (a BOM Notes fact,
  not an assumption)? Does the charger row's termination behavior match
  the cell datasheet? Is the charger's thermistor pin on a net that
  reaches a thermistor BOM row, or the pack connector's thermistor pin —
  and not tied off with a fixed resistor? Don't forget secondary cells — a rechargeable RTC
  coin cell has charge-path requirements too (trickle voltage/current
  within its rating).

### #1 Watchdog & brownout — free, and probably disabled
- **Failure**: the product locks up in a customer's home and earns a
  one-star review — or power dips during a flash write and the firmware
  corrupts itself permanently. The fix is already inside the MCU; teams
  disable the watchdog for debugging and never re-enable it for
  production.
- **Add**: the independent watchdog, enabled in production firmware, fed
  from the main loop **only after critical tasks check out** — never from
  an interrupt that fires no matter what. Brownout detector set above the
  minimum voltage for reliable flash writes, so the part resets cleanly
  instead of corrupting itself.
- **On "watchdogs just mask bugs"**: in the field, a product that
  recovers beats one that stays locked up, every time.
- **BLPL check**: the design doc states both requirements explicitly
  (watchdog policy, BOR threshold vs. flash-write minimum from the MCU
  datasheet), so they reach the firmware spec. This one is free — there
  is no BOM excuse.

## Beyond the seven (21 rules)

Three more from the same author. The first two can hurt somebody, and a gap
there blocks like #5 and #2 do.

### Defined state at reset — every FET gate and driver enable (CAN HURT SOMEONE)
- **Failure**: at power-up and on every reset, most microcontroller pins are
  high-impedance inputs until firmware configures them — milliseconds, or
  much longer on a part with a slow boot. A gate held off only by such a
  pin floats to whatever leakage and noise make it, which can be enough to
  turn the FET partly on. If that FET switches a motor, a heater or a pump,
  it runs before a line of code has.
- **Add**: a resistor that holds the device off, about 10 kΩ: a pull-down on
  a low-side N-channel gate, a pull-up to the source on a high-side
  P-channel gate, and the same on the input of a gate driver or the enable
  of a load switch or regulator that must start off.
- **The pin itself**: check the reset state of the exact pin chosen, in the
  MCU or module datasheet. Some pins enable an internal pull-up during
  startup and some drive a signal while the part boots; a pull-down on the
  gate does not win against either. Move the signal to a pin that is quiet
  at reset.
- **BLPL check**: list every Q row and every enable or gate-driver input
  driven by a GPIO. Each has a resistor BOM row, and a Connections row
  putting it between that net and the rail that holds the device off. The
  GPIO's pinout row, or the doc, states its reset state with the datasheet
  page. A pull that exists in prose is not in the netlist.

### Mains — not on this board (SHOCK AND FIRE RISK)
- **Failure**: an AC-to-DC supply designed in-house connects the circuit to
  wall power. Spacing between high and low voltage, insulation, and
  behaviour when a part fails are all set by safety standards (UL,
  IEC 62368-1), and a mistake is a shock or a fire, then a recall.
  Certification alone costs five figures and months.
- **Do instead**: a certified external wall adapter, so the product only
  ever sees a safe low voltage — and one that meets the adapter efficiency
  rules of each country it is sold in. If the supply must be inside the
  product, a pre-certified AC-to-DC module; the wiring, spacing and
  enclosure around it still need a safety review.
- **BLPL check**: no net in the design carries mains. The doc names the
  adapter (or module) and its certifications, and the power-input row is
  the low-voltage side. A design that needs mains on the board is outside
  what this checklist can sign off; say so and stop.

### Firmware requirements that need hardware behind them
Like #1, these are settings and code, and they go in the design doc as
requirements so they reach the firmware spec. Each also asks something of
the board, which is why they are reviewed here.

- **Readout protection on the debug port.** A product shipped with SWD or
  JTAG open gives its firmware to anyone with a debugger. Every family has
  the setting: readout protection levels on STM32, access port protection
  on Nordic parts, a fuse that disables the port plus flash encryption on
  ESP32. Set it as the last step of production programming, after the
  firmware is loaded and tested. Choose the level that blocks readout but
  still allows a full erase, so a returned unit can be reprogrammed; the
  permanent levels cannot be undone by anyone. *Hardware*: the programming
  and debug pins stay reachable in production (test points or a
  footprint-only pad pattern), because the erase-and-reflash path needs
  them.
- **A signed, recoverable update path.** Without one, the first serious bug
  is permanent in every unit sold. With an unsigned one, anyone who learns
  the protocol can load their own code. The device verifies a signature
  before it runs a new image, and a failed download or a power loss
  half-way leaves it running the old one — normally two image slots and a
  bootloader that switches only after verifying. Set up before the first
  unit leaves the factory. *Hardware*: flash for two images, internal or
  an external flash part; decide it when the MCU or module is chosen.
- **No password shared by every unit.** A universal default login is banned
  for connected consumer products in the UK (since April 2024), California
  requires a unique or user-set password on devices that can be logged
  into remotely (since 2020), and the EU's cybersecurity requirements for
  connected radio equipment (August 2025) treat a shared default as a
  failure. Confirm the current text for each market; do not rely on this
  summary. A unique credential per unit, generated at the factory and
  printed on the label, or the user sets one at first power-on.
  *Hardware and production*: a per-unit step in production programming and
  a label that carries its result.
- **BLPL check**: the doc states all three as requirements, with the chosen
  protection level, the image-slot layout against the flash size in the
  BOM, and how the per-unit credential is made. A design with no login and
  no radio or network says so in one line instead of leaving it unanswered.

## Ship gate

Before a design is called production-ready, every line answers "yes,
and here is the BOM row / doc statement that proves it":

| # | Protection | Proof looks like |
|---|---|---|
| 7 | Reverse polarity | P-FET/ideal-diode row on each power input |
| 6 | ESD | ESD diode row at every exposed connector, power pins included |
| 5 | Overcurrent | Fuse, PTC, eFuse or protected-cell row at each source; for each rail behind it, what limits a short, cited (the feeding part's stated limit, or the rail's own PTC/eFuse where it has a second source, leaves the board, or its copper cannot carry what the source lets through); one-time fuse on safety-critical rails |
| 4 | Overvoltage | TVS row at power entries + OVP for sustained faults, PD worst-case checked |
| 3 | Kickback | Flyback diode row at every coil (or datasheet-verified integrated driver, noted) |
| 2 | Battery | Protected cell noted in BOM; charger termination matches cell; charger thermistor pin reaches a thermistor on the cell; UN38.3 planned |
| 1 | Watchdog/brownout | Both stated as firmware requirements in the design doc |
| — | Reset state | Pull resistor row on every GPIO-driven gate and enable; reset state of the pin cited |
| — | Mains | No mains net; certified adapter or module named |
| — | Readout protection | Level stated; debug pins reachable for erase and reflash |
| — | Firmware update | Signed and recoverable, stated; flash holds two images |
| — | Credentials | Unique per unit or user-set, stated — or "no login" stated |

Findings that are fire-class (#5, #2) or can hurt someone (reset state,
mains) block; the rest are strong defaults —
overriding one is a decision the user makes explicitly in the doc, with the
reason written down, never a silent omission.
