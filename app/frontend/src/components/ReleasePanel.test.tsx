import userEvent from "@testing-library/user-event";
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "../api";
import { ReleasePanel, builtWith } from "./ReleasePanel";
import css from "../styles.css?raw";

describe("the Release tab", () => {
  afterEach(() => vi.restoreAllMocks());

  it("builds, reads and downloads the release of the board on screen", async () => {
    const getJSON = vi.spyOn(api, "getJSON").mockResolvedValue({
      exists: true, quotable: true, created: "2026-11-02_152427Z", options: { lcsc: true, odb: false },
    });
    const readSSE = vi.spyOn(api, "readSSE").mockResolvedValue();
    render(<ReleasePanel projectId="p" board="base" reloadToken={0} />);

    expect(getJSON).toHaveBeenCalledWith("/api/projects/p/release?board=base");
    // Named for when it was built: "latest.zip" said nothing about whether the
    // package was from today or last month.
    const link = await screen.findByRole("link", {
      name: "Download latest package: release_2026-11-02_152427Z.zip",
    });
    expect(link.getAttribute("href")).toBe("/api/projects/p/release/latest.zip?board=base");
    expect(screen.getByText("Built with LCSC part numbers looked up, no ODB++ package.")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[0][0]).toBe("/api/projects/p/release?board=base");
  });

  it("lists the packages built before the newest, each under the time it was built", async () => {
    vi.spyOn(api, "getJSON").mockImplementation(async (url: string) =>
      url.includes("/releases")
        ? {
            releases: [
              { created: "2026-11-02_152427Z", latest: true, quotable: true, options: {}, incomplete: [], bytes: 10 },
              { created: "2026-10-01_090000Z", latest: false, quotable: false, options: { lcsc: true, odb: true },
                steps: [{ step: "odb", ok: false }], incomplete: ["odb"], bytes: 2 * 1024 * 1024 },
              { created: "2026-09-30_010101Z", latest: false, unreadable: true },
              // Built before options were recorded.
              { created: "2026-08-01_000000Z", latest: false, quotable: true, incomplete: [], bytes: 5 },
            ],
          }
        : { exists: true, quotable: true, created: "2026-11-02_152427Z", options: {} },
    );
    render(<ReleasePanel projectId="p" board="base" reloadToken={0} />);

    // The newest is the download above, not a row of its own.
    expect(await screen.findByText("Earlier packages (3)")).toBeTruthy();
    const link = screen.getByRole("link", { name: "release_2026-10-01_090000Z.zip" });
    expect(link.getAttribute("href")).toBe("/api/projects/p/release/2026-10-01_090000Z.zip?board=base");
    expect(screen.getByText("not cleared")).toBeTruthy();
    expect(screen.getByText(/did not export: odb/)).toBeTruthy();
    expect(screen.getByText("2.0 MB")).toBeTruthy();
    // An export that was asked for and failed is not described as included,
    // and a package from before options were recorded says they are unknown.
    expect(screen.getByText(/ODB\+\+ package requested but not produced/)).toBeTruthy();
    expect(screen.queryByText(/ODB\+\+ package included/)).toBeNull();
    expect(screen.getByText(/Built before its options were recorded/)).toBeTruthy();
    // A build with no manifest and no zip is said to be that, with nothing to click.
    expect(screen.getByText("did not finish")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /2026-09-30/ })).toBeNull();
  });

  it("calls a step missing only when it wrote nothing, and a failed check a failed check", async () => {
    vi.spyOn(api, "getJSON").mockImplementation(async (url: string) =>
      url.includes("/releases")
        ? { releases: [] }
        : {
            exists: true, quotable: false, created: "2026-12-22_165339Z", options: {},
            steps: [
              { step: "gerbers", ok: true, detail: "", outputs: ["a.gbr"] },
              // The file is in the package; what failed is the check on the board.
              { step: "impedance", ok: false, detail: "no plane under RF_915", outputs: ["fab/impedance.md"] },
              { step: "odb", ok: false, detail: "kicad-cli failed", outputs: [] },
            ],
          },
    );
    render(<ReleasePanel projectId="p" board="base" reloadToken={0} />);
    const badge = async (step: string) =>
      (await screen.findByText(step)).closest("li")!.querySelector(".badge")!.textContent;
    expect(await badge("gerbers")).toBe("ok");
    expect(await badge("impedance")).toBe("failed check");
    expect(await badge("odb")).toBe("missing");
  });

  it("asks for LCSC part numbers from a checkbox rather than a command line flag", async () => {
    vi.spyOn(api, "getJSON").mockResolvedValue({ exists: false });
    const readSSE = vi.spyOn(api, "readSSE").mockResolvedValue();
    render(<ReleasePanel projectId="p" board={null} reloadToken={0} />);

    await userEvent.click(screen.getByLabelText("Look up LCSC part numbers"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[0][0]).toBe("/api/projects/p/release?lcsc=true");
  });

  it("asks for an ODB++ job from its own checkbox, alongside LCSC", async () => {
    vi.spyOn(api, "getJSON").mockResolvedValue({ exists: false });
    const readSSE = vi.spyOn(api, "readSSE").mockResolvedValue();
    render(<ReleasePanel projectId="p" board="base" reloadToken={0} />);

    await userEvent.click(screen.getByLabelText("Include ODB++ package as a .zip file"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[0][0]).toBe("/api/projects/p/release?odb=true&board=base");
    await userEvent.click(screen.getByLabelText("Look up LCSC part numbers"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[1][0]).toBe("/api/projects/p/release?lcsc=true&odb=true&board=base");
    await userEvent.click(screen.getByLabelText("Export CircuitHub design package"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[2][0])
      .toBe("/api/projects/p/release?lcsc=true&odb=true&circuithub=true&board=base");
  });

  it("asks for a gerber zip and a Seeed Fusion package from their own checkboxes", async () => {
    vi.spyOn(api, "getJSON").mockResolvedValue({ exists: false });
    const readSSE = vi.spyOn(api, "readSSE").mockResolvedValue();
    render(<ReleasePanel projectId="p" board={null} reloadToken={0} />);

    await userEvent.click(screen.getByLabelText("Include gerbers as a .zip file"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[0][0]).toBe("/api/projects/p/release?gerber_zip=true");
    await userEvent.click(screen.getByLabelText("Include gerbers as a .zip file"));
    await userEvent.click(screen.getByLabelText("Build for Seeed Studio Fusion PCB/PCBA"));
    // Seeed's PCB upload is the gerber zip, so its box shows ticked and fixed.
    const gerbers = screen.getByLabelText("Include gerbers as a .zip file") as HTMLInputElement;
    expect(gerbers.checked).toBe(true);
    expect(gerbers.disabled).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[1][0]).toBe("/api/projects/p/release?seeed=true");
  });

  it("asks for the 3D board files from their own checkbox, and says whether they are in the package", async () => {
    vi.spyOn(api, "getJSON").mockResolvedValue({ exists: false });
    const readSSE = vi.spyOn(api, "readSSE").mockResolvedValue();
    render(<ReleasePanel projectId="p" board={null} reloadToken={0} />);
    await userEvent.click(screen.getByLabelText("3D board files (STEP)"));
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    expect(readSSE.mock.calls[0][0]).toBe("/api/projects/p/release?step=true");

    const opts = { lcsc: false, odb: false, circuithub: false, gerber_zip: false, seeed: false };
    expect(builtWith({ exists: true, options: { ...opts, step: true },
      steps: [{ step: "step", ok: true, detail: "", outputs: ["p.step"] }] }))
      .toMatch(/, 3D board file included\.$/);
    expect(builtWith({ exists: true, options: { ...opts, step: true },
      steps: [{ step: "step", ok: false, detail: "boom", outputs: [] }] }))
      .toMatch(/3D board file requested but not produced/);
    expect(builtWith({ exists: true, options: { ...opts, step: false } })).toMatch(/, no 3D board files\.$/);
    // A package from before the option existed says nothing about it.
    expect(builtWith({ exists: true, options: opts })).not.toMatch(/3D board file/);
  });

  it("says which of the two 3D files a package holds when only one was produced", () => {
    const opts = { lcsc: false, odb: false, circuithub: false, gerber_zip: false, seeed: false, step: true };
    const built = (plain: boolean, detailed: boolean) =>
      builtWith({ exists: true, options: opts, steps: [
        { step: "step", ok: plain, detail: "", outputs: plain ? ["p.step"] : [] },
        { step: "step-detailed", ok: detailed, detail: "", outputs: detailed ? ["p-detailed.step"] : [] },
      ] });
    expect(built(true, true)).toMatch(/, 3D board files included\.$/);
    // The plain file is in the package and the one with the copper is not:
    // "3D board files included" would send someone looking for a file that is not there.
    expect(built(true, false)).toMatch(/3D board file included, the detailed one requested but not produced/);
    expect(built(false, true)).toMatch(/detailed 3D board file included, the plain one requested but not produced/);
    expect(built(false, false)).toMatch(/3D board files requested but not produced/);
  });

  it("names the Seeed Fusion package and the gerber zip in what the package was built with", () => {
    expect(builtWith({ exists: true,
      options: { lcsc: false, odb: false, circuithub: false, gerber_zip: true, seeed: true },
      steps: [{ step: "gerber-zip", ok: true, detail: "", outputs: [] },
        { step: "seeed-bom", ok: true, detail: "", outputs: [] }] }))
      .toBe("Built with no LCSC part number lookup, no ODB++ package, no CircuitHub design package, "
        + "gerber zip included, Seeed Fusion package included.");
  });

  it("says what the package was built with, and never claims an ODB++ job that failed", () => {
    expect(builtWith({ exists: true, options: { lcsc: false, odb: true },
      steps: [{ step: "odb", ok: true, detail: "", outputs: ["p-odb.zip"] }] }))
      .toBe("Built with no LCSC part number lookup, ODB++ package included.");
    expect(builtWith({ exists: true, options: { lcsc: true, odb: true },
      steps: [{ step: "odb", ok: false, detail: "boom", outputs: [] }] }))
      .toBe("Built with LCSC part numbers looked up, ODB++ package requested but not produced (see below).");
    expect(builtWith({ exists: true, options: { lcsc: false, odb: false, circuithub: true },
      steps: [{ step: "circuithub", ok: true, detail: "", outputs: ["p-circuithub.zip"] }] }))
      .toBe("Built with no LCSC part number lookup, no ODB++ package, CircuitHub design package included.");
    // A package from before the options were recorded is not guessed about.
    expect(builtWith({ exists: true })).toMatch(/before its options were recorded/);
  });

  it("follows the build log to its newest line", async () => {
    vi.spyOn(api, "getJSON").mockResolvedValue({ exists: false });
    // jsdom lays nothing out, so the log's height is given.
    const height = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(900);
    let emit: (event: string, payload: { line?: string }) => void = () => {};
    let finish: () => void = () => {};
    vi.spyOn(api, "readSSE").mockImplementation((_url, _init, onEvent) => {
      emit = onEvent as typeof emit;
      return new Promise<void>((resolve) => (finish = resolve));
    });
    render(<ReleasePanel projectId="p" board={null} reloadToken={0} />);
    await userEvent.click(screen.getByRole("button", { name: "Build release package" }));
    act(() => emit("log", { line: "gerbers: ok" }));
    act(() => emit("log", { line: "drill: ok" }));
    const log = screen.getByText(/drill: ok/);
    expect(log.scrollTop).toBe(900);
    act(() => finish());
    height.mockRestore();
  });

  it("keeps the build log at ten lines or more inside the scrolling panel", () => {
    // The panel's sections shrank to fit it, and the log, whose own overflow
    // lets it, came down to less than one line with nothing to scroll.
    expect(css).toMatch(/\.release > \* \{ flex-shrink: 0; \}/);
    expect(css).toMatch(/\.release \.log \{ min-height: calc\(10 \* 1\.45em/);
  });
});
