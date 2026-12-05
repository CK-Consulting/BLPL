import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DesignView } from "./Visualizer";

let asked: string[];

function serve(body: unknown, status = 200) {
  asked = [];
  globalThis.fetch = vi.fn(async (url: string) => {
    asked.push(url);
    return { ok: status === 200, status, statusText: "x", json: async () => body };
  }) as unknown as typeof fetch;
}

const sch = (pages: number, pdf: string | null) => ({
  sources: [{ filename: "p_1.kicad_sch", content: "(kicad_sch)" }],
  archived: false,
  schematic: { root: "p_1.kicad_sch", pages, pdf },
});

describe("DesignView", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("asks for the schematic alone, says how many sheets, and offers the PDF for this board", async () => {
    serve(sch(20, "schematic.core.pdf"));
    render(<DesignView projectId="p" board="core" reloadToken={0} part="sch" />);
    expect(await screen.findByText(/20 sheets: an index, then a page per block/)).toBeTruthy();
    expect(asked).toEqual(["/api/projects/p/design?part=sch&board=core"]);
    const link = screen.getByRole("link", { name: "Download as PDF" });
    expect(link.getAttribute("href")).toBe("/api/projects/p/schematic.pdf?board=core");
    expect(link.hasAttribute("download")).toBe(true);
  });

  it("says there is no PDF yet rather than offering one that is not there", async () => {
    serve(sch(1, null));
    render(<DesignView projectId="p" board={null} reloadToken={0} part="sch" />);
    expect(await screen.findByText(/One sheet\./)).toBeTruthy();
    expect(screen.getByText(/No PDF yet/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Download as PDF" })).toBeNull();
  });

  it("asks for the board alone on the Board tab, with nothing about sheets", async () => {
    serve({ sources: [{ filename: "p_1.kicad_pcb", content: "(kicad_pcb)" }], archived: true, schematic: null });
    render(<DesignView projectId="p" board={null} reloadToken={0} part="pcb" />);
    expect(await screen.findByText(/archived/)).toBeTruthy();
    expect(asked).toEqual(["/api/projects/p/design?part=pcb"]);
    expect(screen.queryByText(/sheet/)).toBeNull();
  });

  it("names the part that is missing", async () => {
    serve({ detail: "no emitted schematic — run stage6 first" }, 404);
    render(<DesignView projectId="p" board={null} reloadToken={0} part="sch" />);
    expect(await screen.findByText("no emitted schematic — run stage6 first")).toBeTruthy();
    expect(screen.getByText(/to emit the schematic/)).toBeTruthy();
  });
});
