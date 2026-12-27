import { describe, expect, it } from "vitest";

import { parsePopout, popoutPath } from "./popout";

describe("a view's own address", () => {
  it("names the project and the view, and reads back as it was written", () => {
    expect(popoutPath("handheld", "git")).toBe("/view/handheld/git");
    expect(parsePopout("/view/handheld/git")).toEqual({ project: "handheld", view: "git" });
    // A project's name is not ours to restrict: whatever it holds survives.
    const odd = "a b/c%d";
    expect(parsePopout(popoutPath(odd, "git"))).toEqual({ project: odd, view: "git" });
    expect(parsePopout("/view/handheld/git/")).toEqual({ project: "handheld", view: "git" });
  });

  it("is nothing for any other address, or a view there is not", () => {
    for (const path of ["/", "/invite/12", "/view", "/view/handheld", "/view/handheld/nonsense", "/view//git", "/view/handheld/git/more", "/view/%E0%A4%A/git"]) {
      expect(parsePopout(path), path).toBeNull();
    }
  });
});
