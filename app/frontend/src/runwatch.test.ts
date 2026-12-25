import { describe, expect, it } from "vitest";

import { ended } from "./runwatch";

const row = (id: string, running: boolean) => ({ id, running });

describe("ended", () => {
  it("reports nothing on the first reading, or opening a project would count every past run", () => {
    expect(ended(null, [row("1", false), row("2", false)])).toBe(false);
  });

  it("reports a run that was going and is not", () => {
    expect(ended([row("1", true)], [row("1", false)])).toBe(true);
    expect(ended([row("1", true)], [row("1", true)])).toBe(false);
    expect(ended([row("1", false)], [row("1", false)])).toBe(false);
  });

  it("reports a run that started and ended between two readings", () => {
    expect(ended([row("1", false)], [row("2", false), row("1", false)])).toBe(true);
    // One that has only started has not ended.
    expect(ended([row("1", false)], [row("2", true), row("1", false)])).toBe(false);
  });

  it("does not report again a run the caller was already told about", () => {
    expect(ended([row("1", true)], [row("1", false)], new Set(["1"]))).toBe(false);
    // Another run ending in the same interval is still reported.
    expect(ended([row("1", true), row("2", true)], [row("1", false), row("2", false)], new Set(["1"]))).toBe(true);
  });

  it("compares ids as text, since the run list and a stream name them differently", () => {
    expect(ended([{ id: 7, running: true }], [{ id: "7", running: false }])).toBe(true);
    expect(ended([{ id: 7, running: true }], [{ id: 7, running: false }], new Set(["7"]))).toBe(false);
  });
});
