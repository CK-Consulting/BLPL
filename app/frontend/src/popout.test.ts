import { describe, expect, it } from "vitest";

import { POPOUT_TITLES, POPOUT_VIEWS, parsePopout, popoutOfTab, popoutPath } from "./popout";

const bare = { board: null, path: null };

describe("a view's own address", () => {
  it("names the project and the view, and reads back as it was written", () => {
    expect(popoutPath("handheld", "git")).toBe("/view/handheld/git");
    expect(parsePopout("/view/handheld/git")).toEqual({ project: "handheld", view: "git", ...bare });
    // A name may hold what an address gives a meaning to; it comes back as it went in.
    const odd = "a b+c%d&e=f";
    expect(parsePopout(popoutPath(odd, "git"))).toEqual({ project: odd, view: "git", ...bare });
    expect(parsePopout("/view/handheld/git/")).toEqual({ project: "handheld", view: "git", ...bare });
  });

  it("carries the board a view is about and the file it shows", () => {
    const bom = popoutPath("handheld", "bom", { board: "sb core" });
    expect(parsePopout(bom)).toEqual({ project: "handheld", view: "bom", board: "sb core", path: null });
    // A path holds what an address gives a meaning to; it comes back as it went in.
    const path = "docs/power & reset?#100%.md";
    const file = popoutPath("handheld", "file", { path });
    expect(file.startsWith("/view/handheld/file?")).toBe(true);
    expect(parsePopout(file)).toEqual({ project: "handheld", view: "file", board: null, path });
    // Nothing chosen is nothing said, and reads back as nothing chosen.
    expect(popoutPath("handheld", "bom", { board: null })).toBe("/view/handheld/bom");
    expect(parsePopout("/view/handheld/bom?board=")).toEqual({ project: "handheld", view: "bom", ...bare });
  });

  it("is nothing for any other address, or a view there is not", () => {
    for (const path of [
      "/", "/invite/12", "/view", "/view/handheld", "/view/handheld/nonsense", "/view//git",
      "/view/handheld/git/more", "/view/%E0%A4%A/git", "/?board=core",
      // The run controls do not stand alone: a run's live output belongs to
      // the window that started it.
      "/view/handheld/run",
    ]) {
      expect(parsePopout(path), path).toBeNull();
    }
  });

  it("is nothing for a project name the server would refuse, or that would not stay one segment of a request", () => {
    // Every request the page makes puts the name in a path. One with a
    // separator or a query in it would be a request to somewhere else, made by
    // following a link somebody else wrote.
    for (const name of ["../../admin", "a/b", "a\\b", ".hidden", "..", "a?b", "a#b"]) {
      expect(parsePopout(`/view/${encodeURIComponent(name)}/git`), name).toBeNull();
      expect(parsePopout(`/view/${encodeURIComponent(name)}/file?path=x.md`), name).toBeNull();
    }
  });

  it("has a name for every view, for the page that has no tab to say it", () => {
    for (const view of POPOUT_VIEWS) expect(POPOUT_TITLES[view], view).toBeTruthy();
  });
});

describe("the address of what a tab of the centre is showing", () => {
  it("is that tab's view, about the chosen board where the view is about a board", () => {
    const at = { board: "core", path: "docs/board.md" };
    for (const tab of ["preflight", "bom", "board", "schematic", "artifacts", "reports", "release"]) {
      expect(popoutOfTab("handheld", tab, at), tab).toBe(`/view/handheld/${tab}?board=core`);
    }
    // These are about the project, whichever board is chosen.
    for (const tab of ["lifecycle", "modules", "runs", "incoming", "changes"]) {
      expect(popoutOfTab("handheld", tab, at), tab).toBe(`/view/handheld/${tab}`);
    }
    expect(popoutOfTab("handheld", "bom", { board: null, path: null })).toBe("/view/handheld/bom");
  });

  it("is the open file for the tabs that show one, and nothing while none is open", () => {
    const want = popoutPath("handheld", "file", { path: "docs/board.md" });
    expect(popoutOfTab("handheld", "edit", { board: "core", path: "docs/board.md" })).toBe(want);
    expect(popoutOfTab("handheld", "kicad", { board: null, path: "out/core.kicad_pcb" })).toBe(
      popoutPath("handheld", "file", { path: "out/core.kicad_pcb" }),
    );
    expect(popoutOfTab("handheld", "edit", { board: "core", path: null })).toBeNull();
  });

  it("is nothing for the run controls, or for a tab there is no such view of", () => {
    expect(popoutOfTab("handheld", "run", { board: "core", path: null })).toBeNull();
    expect(popoutOfTab("handheld", "nonsense", { board: null, path: null })).toBeNull();
    // The history's own page is opened from the git row, not from a tab.
    expect(popoutOfTab("handheld", "git", { board: null, path: null })).toBeNull();
  });
});
