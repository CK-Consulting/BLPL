import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { SettingsForm, parsePoints, type SettingHelp } from "./SettingsForm";

/**
 * project.yaml had a form for its outline and its net classes' widths, and
 * nothing for the rest: planes, vias, placement hints, test points, routing.
 * Those were edited as text by whoever already knew the key existed. This
 * form is generated from the schema, so every key has a control and a line
 * saying what it does.
 *
 * The schema here is a small one with each shape the real one uses.
 */
const SCHEMA = {
  type: "object",
  required: ["project"],
  properties: {
    project: {
      type: "object",
      required: ["name"],
      properties: {
        name: { type: "string" },
        stackup: {
          type: "object",
          properties: { layers: { enum: [2, 4, 6] }, thickness: { type: "number", minimum: 0 } },
        },
      },
    },
    net_classes: {
      type: "object",
      required: ["Default"],
      additionalProperties: { type: "object", properties: { via_dia: { type: "number" } } },
    },
    planes: {
      oneOf: [
        { enum: ["auto", "none"] },
        { type: "array", items: { type: "object", properties: { net: { type: "string" } } } },
      ],
    },
    routing: {
      type: "object",
      properties: {
        search: { $ref: "#/$defs/search" },
        retry: { type: "array", items: { $ref: "#/$defs/search" } },
        fanout: { type: "array", items: { type: "object", properties: { ref: { type: "string" } } } },
      },
    },
    cutouts: {
      type: "array",
      items: {
        type: "object",
        properties: {
          points: { type: "array", items: { type: "array", minItems: 2, maxItems: 2, items: { type: "number" } } },
        },
      },
    },
    marking: { type: "object", properties: { at: { type: "array", minItems: 2, maxItems: 2, items: { type: "number" } } } },
    keepout: { type: "object", properties: { forbid: { type: "array", items: { enum: ["tracks", "vias", "pads"] } } } },
  },
  $defs: {
    search: {
      type: "object",
      properties: { max_ripup: { type: "integer", minimum: 0 }, reverse: { type: "boolean" } },
    },
  },
};

const HELP: Record<string, SettingHelp> = {
  project: { label: "Board", help: "The board's name and layer stack." },
  "project.stackup": { label: "Stackup", help: "Layers and thickness." },
  "project.stackup.thickness": { label: "Finished thickness", help: "Thickness of the finished board.", unit: "mm", default: "1.6" },
  "project.stackup.layers": { label: "Copper layers", help: "How many copper layers.", default: "2" },
  net_classes: { label: "Net classes", help: "Sizes per class of net." },
  "net_classes.*.via_dia": { label: "Via diameter", help: "Outer diameter of the class's vias.", unit: "mm" },
  planes: { label: "Copper planes", help: "Which nets are poured as planes.", default: "auto" },
  routing: { label: "Routing", help: "How the board is routed." },
  "routing.search": { label: "Search settings", help: "Applied to every attempt." },
  "routing.retry": { label: "Retries", help: "Other settings to try." },
  "routing.fanout": { label: "Fan-out", help: "Parts escaped before routing." },
  "$search.max_ripup": {
    label: "Blockers removed at once",
    help: "How many blocking nets may be taken up at once.",
    hint: "Raise it when one pad is walled in.",
    default: "3",
  },
  "$search.reverse": { label: "Hardest groups first", help: "Routes the most-crossed groups first." },
};

type Config = Record<string, unknown>;

function Harness({ start, errors = [], seen }: { start: Config; errors?: string[]; seen: { v: Config } }) {
  const [value, setValue] = useState<Config>(start);
  seen.v = value;
  return (
    <SettingsForm schema={SCHEMA} help={HELP} value={value} errors={errors}
      onChange={(next) => { seen.v = next; setValue(next); }} />
  );
}

function mount(start: Config, errors: string[] = []) {
  const seen = { v: start };
  render(<Harness start={start} errors={errors} seen={seen} />);
  return seen;
}

/** Opens the closed groups on the way to a setting. */
function open(...labels: string[]) {
  for (const label of labels) {
    const summary = screen.getAllByText(label).find((el) => el.closest("summary"));
    const details = summary!.closest("details")!;
    if (!details.open) {
      details.open = true;
      fireEvent(details, new Event("toggle"));
    }
  }
}

describe("a form for every setting, from the schema", () => {
  it("shows a setting's name, the key in the file, what it does, and its unit and default", () => {
    mount({ project: { name: "p" } });
    open("Board", "Stackup");
    const field = screen.getByLabelText("project.stackup.thickness").closest(".sf-field") as HTMLElement;
    expect(within(field).getByText("Finished thickness")).toBeTruthy();
    expect(within(field).getByText("project.stackup.thickness")).toBeTruthy();
    expect(within(field).getByText("Thickness of the finished board.")).toBeTruthy();
    expect(within(field).getByText("mm")).toBeTruthy();
    expect(within(field).getByText("default: 1.6")).toBeTruthy();
  });

  it("writes a number typed in, and removes the key when it is cleared", () => {
    const seen = mount({ project: { name: "p" } });
    open("Board", "Stackup");
    const input = screen.getByLabelText("project.stackup.thickness");
    fireEvent.change(input, { target: { value: "1.2" } });
    expect(seen.v).toEqual({ project: { name: "p", stackup: { thickness: 1.2 } } });
    // Cleared, the setting and the block that held only it are gone: the file
    // says what someone decided, and nobody decided an empty stackup.
    fireEvent.change(input, { target: { value: "" } });
    expect(seen.v).toEqual({ project: { name: "p" } });
  });

  it("keeps a required block even when it is emptied", () => {
    const seen = mount({ project: { name: "p" } });
    open("Board");
    fireEvent.change(screen.getByLabelText("project.name"), { target: { value: "" } });
    expect(seen.v).toEqual({ project: {} });
  });

  it("gives a choice of numbers back as a number", () => {
    const seen = mount({ project: { name: "p" } });
    open("Board", "Stackup");
    const select = screen.getByLabelText("project.stackup.layers") as HTMLSelectElement;
    expect(within(select).getByText("Not set (2)")).toBeTruthy();
    fireEvent.change(select, { target: { value: "2" } });
    expect(seen.v.project).toEqual({ name: "p", stackup: { layers: 6 } });
  });

  it("helps a shared definition's settings once, wherever it is used", () => {
    mount({ routing: { search: { max_ripup: 6 }, retry: [{ max_ripup: 3 }] } });
    open("Routing", "Search settings", "Retries", "Entry 1");
    for (const path of ["routing.search.max_ripup", "routing.retry.0.max_ripup"]) {
      const field = screen.getByLabelText(path).closest(".sf-field") as HTMLElement;
      expect(within(field).getByText("Blockers removed at once")).toBeTruthy();
      expect(within(field).getByText("Raise it when one pad is walled in.")).toBeTruthy();
    }
  });

  it("keeps an empty list apart from no list", () => {
    const seen = mount({ routing: { fanout: [{ ref: "U1" }] } });
    open("Routing", "Fan-out");
    fireEvent.click(screen.getByRole("button", { name: "Remove Entry 1" }));
    // Removing the last entry leaves the list, empty: for fan-out that means
    // "none", where no list at all means "automatic".
    expect(seen.v).toEqual({ routing: { fanout: [] } });
    fireEvent.click(screen.getByRole("button", { name: "Unset routing.fanout" }));
    expect(seen.v).toEqual({});
  });

  it("adds a list entry and reorders them", () => {
    const seen = mount({ routing: { retry: [{ max_ripup: 6 }] } });
    open("Routing", "Retries");
    const retries = screen.getAllByText("Retries").find((el) => el.closest("summary"))!.closest("details")!;
    fireEvent.click(within(retries).getByRole("button", { name: "Add entry" }));
    expect(seen.v).toEqual({ routing: { retry: [{ max_ripup: 6 }, {}] } });
    fireEvent.click(screen.getByRole("button", { name: "Move entry 2 of routing.retry up" }));
    expect(seen.v).toEqual({ routing: { retry: [{}, { max_ripup: 6 }] } });
  });

  it("adds a named entry, and does not offer to remove a required one", () => {
    const seen = mount({ net_classes: { Default: {} } });
    open("Net classes");
    expect(screen.queryByRole("button", { name: "Remove Default" })).toBeNull();
    fireEvent.change(screen.getByLabelText("New entry name for net_classes"), { target: { value: "Power" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(seen.v).toEqual({ net_classes: { Default: {}, Power: {} } });
    fireEvent.change(screen.getByLabelText("net_classes.Power.via_dia"), { target: { value: "0.9" } });
    expect(seen.v).toEqual({ net_classes: { Default: {}, Power: { via_dia: 0.9 } } });
    fireEvent.click(screen.getByRole("button", { name: "Remove Power" }));
    expect(seen.v).toEqual({ net_classes: { Default: {} } });
  });

  it("offers each way a setting can be written", () => {
    const seen = mount({});
    open("Copper planes");
    const select = screen.getByLabelText("planes") as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.text)).toEqual(["Not set (auto)", "auto", "none", "a list"]);
    fireEvent.change(select, { target: { value: "1" } });
    expect(seen.v).toEqual({ planes: "none" });
    fireEvent.change(select, { target: { value: "2" } });
    expect(seen.v).toEqual({ planes: [] });
    fireEvent.change(select, { target: { value: "" } });
    expect(seen.v).toEqual({});
  });

  it("edits a pair of numbers and a set of choices", () => {
    const seen = mount({});
    open("marking", "keepout");
    fireEvent.change(screen.getByLabelText("marking.at first value"), { target: { value: "44" } });
    expect(seen.v).toEqual({ marking: { at: [44, 0] } });
    fireEvent.click(within(screen.getByRole("group", { name: "keepout.forbid" })).getByLabelText("vias"));
    fireEvent.click(within(screen.getByRole("group", { name: "keepout.forbid" })).getByLabelText("tracks"));
    // In the schema's order, whatever order they were ticked in.
    expect(seen.v.keepout).toEqual({ forbid: ["tracks", "vias"] });
  });

  it("lets a pair be unset, which emptying its boxes cannot do", () => {
    // An emptied box is 0 while the other holds a number, so a shape's origin
    // could never be removed, and a polygon is refused while it has one.
    const seen = mount({ marking: { at: [44, 46] } });
    open("marking");
    fireEvent.change(screen.getByLabelText("marking.at first value"), { target: { value: "" } });
    expect(seen.v).toEqual({ marking: { at: [0, 46] } });
    fireEvent.click(screen.getByRole("button", { name: "Unset marking.at" }));
    expect(seen.v).toEqual({});
  });

  it("shows an entry's own points after the entry before it is removed", () => {
    // Entries are keyed by position: the second shape's control is the first
    // one's, reused. Left showing the old text, the next keystroke wrote the
    // removed shape's points over the one that remained.
    const seen = mount({ cutouts: [{ points: [[0, 0], [1, 0], [1, 1]] }, { points: [[5, 5], [6, 5], [6, 6]] }] });
    open("cutouts", "Entry 1", "Entry 2");
    expect((screen.getByLabelText("cutouts.0.points") as HTMLTextAreaElement).value).toBe("0, 0\n1, 0\n1, 1");
    fireEvent.click(screen.getByRole("button", { name: "Remove Entry 1" }));
    const left = screen.getByLabelText("cutouts.0.points") as HTMLTextAreaElement;
    expect(left.value).toBe("5, 5\n6, 5\n6, 6");
    fireEvent.change(left, { target: { value: left.value + "\n5, 6" } });
    expect(seen.v).toEqual({ cutouts: [{ points: [[5, 5], [6, 5], [6, 6], [5, 6]] }] });
  });

  it("keeps half-typed points on screen while they do not parse", () => {
    const seen = mount({ cutouts: [{ points: [[0, 0], [1, 0], [1, 1]] }] });
    open("cutouts", "Entry 1");
    const box = screen.getByLabelText("cutouts.0.points") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "0, 0\n1, 0\n1," } });
    expect(box.value).toBe("0, 0\n1, 0\n1,");
    expect(screen.getByRole("alert").textContent).toContain("Line 3");
    expect(seen.v).toEqual({ cutouts: [{ points: [[0, 0], [1, 0], [1, 1]] }] });
  });

  it("finds a setting by what it does, and opens the way to it", () => {
    mount({});
    fireEvent.change(screen.getByLabelText("Find a setting"), { target: { value: "walled in" } });
    // Only the routing settings are left, open down to the match.
    expect(screen.queryByText("Net classes")).toBeNull();
    expect(screen.getByLabelText("routing.search.max_ripup")).toBeTruthy();
    expect(screen.getByLabelText("routing.search.max_ripup").closest("details")!.open).toBe(true);
    fireEvent.change(screen.getByLabelText("Find a setting"), { target: { value: "no such thing" } });
    expect(screen.getByText(/No setting matches/)).toBeTruthy();
  });

  it("puts a refusal beside the setting it is about, and opens it", () => {
    mount({ routing: { search: { max_ripup: -1 } } }, ["routing.search.max_ripup: -1 is less than the minimum of 0"]);
    const field = screen.getByLabelText("routing.search.max_ripup").closest(".sf-field") as HTMLElement;
    expect(within(field).getByRole("alert").textContent).toBe("-1 is less than the minimum of 0");
    expect(field.closest("details")!.open).toBe(true);
  });

  it("says what else is in the file, and keeps it", () => {
    const seen = mount({ project: { name: "p" }, notes: "by hand" });
    expect(screen.getByText(/outside the schema/).textContent).toContain("notes");
    open("Board");
    fireEvent.change(screen.getByLabelText("project.name"), { target: { value: "q" } });
    expect(seen.v).toEqual({ project: { name: "q" }, notes: "by hand" });
  });
});

describe("points, one to a line", () => {
  it("reads commas or spaces", () => {
    expect(parsePoints("0, 0\n10 0\n10,5\n")).toEqual({ points: [[0, 0], [10, 0], [10, 5]], error: null });
  });
  it("says which line is wrong rather than guessing", () => {
    expect(parsePoints("0, 0\n10\n").error).toContain("Line 2");
  });
  it("is unset when empty", () => {
    expect(parsePoints(" \n")).toEqual({ points: undefined, error: null });
  });
});
