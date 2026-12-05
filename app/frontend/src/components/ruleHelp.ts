// What a KiCad ERC or DRC violation type means for the design, and what
// usually settles it. KiCad's own description, shown beside the type, says
// what was found ("Pin not connected"); it does not say whether that is a
// short on the board or a label nobody reads. Only types are listed here
// whose meaning does not depend on the design; a type with no entry shows
// KiCad's description alone, as before.

export type RuleHelp = { means: string; fix: string };

export const RULE_HELP: Record<string, RuleHelp> = {
  // --- schematic (ERC) ---
  pin_not_connected: {
    means: "A pin has no wire, label or no-connect mark on it. The pin floats on the board.",
    fix: "Connect it in the design document, or mark the pin unconnected there if the part's datasheet allows it.",
  },
  pin_not_driven: {
    means: "An input pin's net has no pin that drives it: every pin on the net is an input or passive.",
    fix: "Check the net has its source. If a connector or passive network is the source, the driving pin's type in the symbol is usually what is wrong.",
  },
  power_pin_not_driven: {
    means: "A power input pin's net has no power output on it, so KiCad cannot see where the supply comes from.",
    fix: "The regulator or connector pin feeding the rail should be a power output in its symbol. A rail fed only through passives needs a power flag.",
  },
  pin_to_pin: {
    means: "Two pins on one net have types that conflict, for example two outputs driving each other.",
    fix: "If both really drive the net, the circuit is wrong. If one is open-drain or bidirectional, correct that pin's type in the symbol.",
  },
  isolated_pin_label: {
    means: "A net label is attached to one pin only, so the net goes nowhere else on this board.",
    fix: "Expected for a signal that leaves through a connector on another sheet or board. Otherwise the other end is missing or its name is spelled differently.",
  },
  multiple_net_names: {
    means: "One wire carries two different net names. KiCad picks one and the other is silently dropped.",
    fix: "Two nets were joined that the design names apart. Find where they meet and decide whether they are one net.",
  },
  no_connect_connected: {
    means: "A pin marked not-connected has something wired to it.",
    fix: "Remove the connection, or remove the not-connected mark if the pin is meant to be used.",
  },
  lib_symbol_issues: {
    means: "A symbol on the schematic does not match its library: the library or the symbol in it could not be found, or differs from the copy on the sheet.",
    fix: "Check the library table lists the library at a path this machine has. After emitting one board, re-validate the others: they share the merged library folder.",
  },
  lib_symbol_mismatch: {
    means: "The symbol on the sheet differs from the one now in its library.",
    fix: "Re-emit the board so the sheet takes the library's current symbol.",
  },
  footprint_link_issues: {
    means: "A symbol's footprint field names a footprint that is not in the footprint libraries.",
    fix: "Check the footprint's name and library in the part's row, and that the library table resolves on this machine.",
  },
  missing_unit: {
    means: "A part with several units (gates, op-amp halves) has a unit that is not placed.",
    fix: "Place the unused unit and tie its inputs as the datasheet says; an unplaced unit's pins float.",
  },
  missing_power_pin: {
    means: "A multi-unit part's power unit is not placed, so the part has no supply pins on the schematic.",
    fix: "Place the power unit and connect it.",
  },
  missing_input_pin: {
    means: "An unplaced unit has input pins, which float on the board.",
    fix: "Place the unit and tie its inputs.",
  },
  missing_bidi_pin: {
    means: "An unplaced unit has bidirectional pins, which float on the board.",
    fix: "Place the unit and connect or terminate its pins.",
  },
  endpoint_off_grid: {
    means: "A pin or wire end is off the connection grid. Wires that look joined may not be.",
    fix: "Usually a symbol drawn on another grid. Nothing electrical is wrong unless a pin on that part also reports as unconnected.",
  },
  // --- board (DRC) ---
  unconnected_items: {
    means: "Two pads on the same net are not joined by copper: the board is not fully routed.",
    fix: "Route the connection. A board cannot be ordered with any of these open unless the open net is one the design accepts.",
  },
  clearance: {
    means: "Two copper items on different nets are closer than the design rules allow. At worst they short when made.",
    fix: "Move or reroute one of them. Between two pads of one footprint it is the footprint or the clearance rule, not the routing.",
  },
  copper_edge_clearance: {
    means: "Copper is closer to the board edge than the rules allow, and can be cut or exposed when the board is routed out.",
    fix: "Move the part or track inward, or pull the zone back from the edge.",
  },
  shorting_items: {
    means: "Copper on two different nets touches. This is a short on the made board.",
    fix: "Reroute. Do not order with one of these open.",
  },
  tracks_crossing: {
    means: "Two tracks on different nets cross on the same layer: a short.",
    fix: "Reroute one of them, or move it to another layer with vias.",
  },
  via_dangling: {
    means: "A via connects on one layer only, so it joins nothing.",
    fix: "Harmless electrically, usually left by a rerouted track. Remove it; near RF traces a stub via matters.",
  },
  track_dangling: {
    means: "A track ends in the open instead of at a pad, via or another track.",
    fix: "Usually a leftover from rerouting. Remove it, or finish it if the connection it was for is still open.",
  },
  silk_over_copper: {
    means: "Silkscreen is drawn over exposed copper (a pad), where it will be clipped off by the fabricator.",
    fix: "Cosmetic: a reference or outline is partly lost. Move the text if the marking matters for assembly.",
  },
  silk_overlap: {
    means: "Two silkscreen items overlap and will be hard to read.",
    fix: "Cosmetic. Move one of the texts.",
  },
  silk_edge_clearance: {
    means: "Silkscreen runs to or past the board edge and will be cut off.",
    fix: "Cosmetic. Move the text inward.",
  },
  courtyard_overlap: {
    means: "Two parts' courtyards overlap: they may not fit side by side, or cannot be placed by machine.",
    fix: "Move one part. If the parts are meant to stack or nest, the courtyard in the footprint is what to correct.",
  },
  malformed_courtyard: {
    means: "A footprint's courtyard is not a closed outline, so overlap with other parts cannot be checked for it.",
    fix: "Correct the courtyard in the footprint. Until then, a clean overlap check says nothing about this part.",
  },
  lib_footprint_issues: {
    means: "A footprint on the board could not be found in its library.",
    fix: "Check the footprint library table resolves on this machine.",
  },
  lib_footprint_mismatch: {
    means: "A footprint on the board differs from the one now in its library.",
    fix: "Re-emit the board to take the library's footprint, or accept it if the board's copy was changed on purpose.",
  },
  padstack: {
    means: "A pad's layers, hole and copper do not make sense together, for example a through hole with no copper around it.",
    fix: "Correct the pad in the footprint. A mounting hole meant to have no copper should be a non-plated hole.",
  },
  drill_out_of_range: {
    means: "A hole is smaller or larger than the design rules allow.",
    fix: "Check the size against what the fabricator drills; change the footprint or via, or the rule if the fabricator allows it.",
  },
  hole_clearance: {
    means: "A hole is too close to copper on another net.",
    fix: "Move the track or the hole.",
  },
  hole_to_hole: {
    means: "Two holes are closer than the fabricator can drill without breaking through.",
    fix: "Move one of them apart.",
  },
  annular_width: {
    means: "The copper ring around a hole is narrower than the rules allow, and may break out when drilled.",
    fix: "Use a larger pad or via, or a smaller hole.",
  },
  track_width: {
    means: "A track is narrower or wider than the rules for its net class allow.",
    fix: "Redraw it at the class's width. For a power or impedance-controlled net the width is the design, not a preference.",
  },
  starved_thermal: {
    means: "A pad joins its zone through fewer thermal spokes than the rules ask, so the connection carries less current than intended.",
    fix: "Give the pad room for its spokes, or connect it solid if it carries real current.",
  },
  solder_mask_bridge: {
    means: "The solder mask opening of two pads on different nets is one opening, so solder can bridge them.",
    fix: "Usual on fine-pitch parts. Check the fabricator's minimum mask sliver; otherwise move the pads' mask back.",
  },
  invalid_outline: {
    means: "The board outline is not one closed shape. The board cannot be made from it, and edge checks did not run.",
    fix: "Close the outline on the Edge.Cuts layer.",
  },
  footprint_type_mismatch: {
    means: "A footprint is marked through-hole or surface-mount and its pads say otherwise. Placement files may leave the part out.",
    fix: "Correct the footprint's type.",
  },
};

export function ruleHelp(type: string | undefined | null): RuleHelp | null {
  return (type && RULE_HELP[type]) || null;
}
