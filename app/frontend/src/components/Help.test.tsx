import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { anchor, DOCS, docUrl, HelpHeading, type DocKey } from "./Help";

// The docs live at the repository root, beside app/; vitest runs from
// app/frontend.
const docs = "../../docs";
// The same test runs while the frontend image is built, and that build's
// context is app/frontend alone: the repository, docs/ included, is not
// there. Outside the repository there is nothing to check the links against,
// and failing stopped the image from building at all. Inside it, a missing
// docs/ still fails.
const repoRoot = "../../AGENTS.md";

describe("the documentation links", () => {
  it("each name a file and a heading that are in docs/", async (ctx) => {
    // @ts-expect-error -- node's fs, present under vitest; the app has no node types
    const fs = await import("node:fs");
    if (!fs.existsSync(repoRoot)) return ctx.skip();
    expect(fs.existsSync(docs), `docs/ not found at ${docs}`).toBe(true);
    for (const [key, d] of Object.entries(DOCS)) {
      const path = `${docs}/${d.file}`;
      expect(fs.existsSync(path), `${key}: docs/${d.file} is missing`).toBe(true);
      if (!d.heading) continue;
      const text: string = fs.readFileSync(path, "utf8");
      const headings = text
        .split("\n")
        .filter((l) => /^#{1,6} /.test(l))
        .map((l) => l.replace(/^#+ /, "").trim());
      expect(headings, `${key}: docs/${d.file} has no heading "${d.heading}"`).toContain(d.heading);
    }
  });

  it("make the anchor the way GitHub does", () => {
    expect(anchor("Stage 7: is it a legal KiCad project?")).toBe("stage-7-is-it-a-legal-kicad-project");
    expect(anchor("Stage 6 — KiCad compilation")).toBe("stage-6--kicad-compilation");
    expect(anchor("Preflight (doctor)")).toBe("preflight-doctor");
    expect(docUrl("release")).toBe(
      "https://github.com/CK-Consulting/BLPL/blob/main/docs/user-guide.md#release-package",
    );
    expect(docUrl("skills" as DocKey)).toBe("https://github.com/CK-Consulting/BLPL/blob/main/docs/skills.md");
  });
});

describe("HelpHeading", () => {
  it("keeps the help closed until asked, then shows it with a link that leaves the app safely", async () => {
    render(
      <HelpHeading title="Routing" doc="routing">
        How many connections are still open.
      </HelpHeading>,
    );
    expect(screen.getByRole("heading", { level: 3 }).textContent).toContain("Routing");
    expect(screen.queryByText(/How many connections/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "What is this?" }));
    expect(screen.getByText(/How many connections/)).toBeTruthy();
    const link = screen.getByRole("link", { name: "Read more in the guide" });
    expect(link.getAttribute("href")).toBe(docUrl("routing"));
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    await userEvent.click(screen.getByRole("button", { name: "Hide help" }));
    expect(screen.queryByText(/How many connections/)).toBeNull();
  });
});
