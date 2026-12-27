import userEvent from "@testing-library/user-event";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { plainName } from "./Artifacts";
import { JsonTree } from "./JsonTree";
import { Outputs } from "./Outputs";

function file(path: string, extra: Record<string, unknown> = {}) {
  return {
    path, size: 120, disk_size: 120, modified: "2027-01-02T00:00:00Z", state: "current", stage: "stage7",
    title: "", what: "", shown_in: "", board: null, known: true, ...extra,
  };
}

const listing = {
  runs: [
    {
      run_id: "9", source: "app", command: "run", board: "core",
      started: "2027-01-02T00:00:00Z", ended: "2027-01-02T00:05:00Z", exit_code: 1,
      kind: "pipeline stage7→stage8 (core)", status: "failed", by: "ana@example.com",
      steps: [
        {
          step: "stage7", board: "core", exit_code: 1, work: { count: 0, bytes: 0 },
          files: [
            file("drc_report.core.json", {
              title: "DRC report", board: "core",
              what: "KiCad's design rules check of the board.",
            }),
          ],
        },
        {
          step: "stage8", board: "core", exit_code: 0, work: { count: 12, bytes: 4096 },
          files: [file("review.core.md", { title: "Design review (to read)", board: "core", stage: "stage8" })],
        },
      ],
    },
    {
      run_id: "cli-1", source: "cli", command: "stage7", board: null,
      started: "2027-01-01T00:00:00Z", ended: "2027-01-01T00:01:00Z", exit_code: 0,
      kind: null, status: null, by: null,
      steps: [
        {
          step: "stage7", board: null, exit_code: 0, work: { count: 0, bytes: 0 },
          files: [
            file("drc_report.core.json", { title: "DRC report (old)", state: "replaced", disk_size: 9_000_000 }),
            file("erc_report.core.json", { title: "ERC report", state: "gone", size: null, disk_size: null }),
          ],
        },
      ],
    },
  ],
  unrecorded: [
    { stage: "stage1", work: { count: 0, bytes: 0 }, older: { count: 3, bytes: 3072 }, files: [file("bom.core.json", { title: "Bill of materials", stage: "stage1" })] },
  ],
};

function serve(files: Record<string, string>) {
  const asked: string[] = [];
  globalThis.fetch = vi.fn(async (url: string) => {
    asked.push(url);
    const isList = url.includes("/outputs");
    const name = url.split("/artifacts/")[1];
    const body = isList ? JSON.stringify(listing) : files[name];
    const ok = body !== undefined;
    return {
      ok, status: ok ? 200 : 404, statusText: ok ? "OK" : "Not Found",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => JSON.parse(body),
      text: async () => body ?? "",
    };
  }) as unknown as typeof fetch;
  return asked;
}

describe("the Outputs tab", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("lists runs as cards, the newest open to its stages and described files", async () => {
    const asked = serve({});
    render(<Outputs projectId="p" board="core" reloadToken={0} />);

    const newest = await screen.findByRole("button", { name: /pipeline stage7→stage8/ });
    expect(newest.getAttribute("aria-expanded")).toBe("true");
    expect(within(newest).getByText("ana@example.com")).toBeTruthy();
    expect(within(newest).getByText("exit 1")).toBeTruthy();
    expect(asked[0]).toBe("/api/projects/p/outputs?board=core");

    // A title and a sentence, not only a filename.
    expect(screen.getByText("DRC report")).toBeTruthy();
    expect(screen.getByText("KiCad's design rules check of the board.")).toBeTruthy();
    expect(screen.getByText(/drc_report\.core\.json · 120 B/)).toBeTruthy();
    // Working files are counted, not listed.
    expect(screen.getByText("+ 12 working files (4.0 KB), not listed")).toBeTruthy();

    // The older run is closed until asked for.
    const older = screen.getByRole("button", { name: /blpl stage7/ });
    expect(older.getAttribute("aria-expanded")).toBe("false");
    expect(within(older).getByText("command line")).toBeTruthy();
  });

  it("an older run says which of its files were overwritten or are gone", async () => {
    serve({});
    render(<Outputs projectId="p" board="core" reloadToken={0} />);
    await userEvent.click(await screen.findByRole("button", { name: /blpl stage7/ }));
    expect(screen.getByText("overwritten since")).toBeTruthy();
    const gone = screen.getByRole("button", { name: /ERC report/ });
    expect((gone as HTMLButtonElement).disabled).toBe(true);
    expect(within(gone).getByText("no longer on disk")).toBeTruthy();
  });

  it("judges an overwritten file by its size on disk now, not the size the old run left", async () => {
    const asked = serve({ "drc_report.core.json": "{}" });
    render(<Outputs projectId="p" board="core" reloadToken={0} />);
    await userEvent.click(await screen.findByRole("button", { name: /blpl stage7/ }));
    await userEvent.click(screen.getByRole("button", { name: /DRC report \(old\)/ }));
    // 120 B when that run wrote it; 9 MB today, so it is not fetched and drawn.
    expect(await screen.findByText(/too large to show here/)).toBeTruthy();
    expect(asked.filter((u) => u.includes("/artifacts/"))).toEqual([]);
  });

  it("opens markdown rendered, with the text one click away", async () => {
    serve({ "review.core.md": "# Review of core\n\nAll **good**.\n" });
    render(<Outputs projectId="p" board="core" reloadToken={0} />);
    await userEvent.click(await screen.findByRole("button", { name: /Design review \(to read\)/ }));
    expect(await screen.findByRole("heading", { name: "Review of core" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Text" }));
    expect(screen.queryByRole("heading", { name: "Review of core" })).toBeNull();
    expect(screen.getByText("# Review of core")).toBeTruthy();
  });

  it("opens JSON as a tree and keeps files from before runs were recorded", async () => {
    serve({ "bom.core.json": JSON.stringify({ project_id: "p", rows: [{ local_id: "R1" }, { local_id: "R2" }] }) });
    render(<Outputs projectId="p" board="core" reloadToken={0} />);
    await userEvent.click(await screen.findByRole("button", { name: /Earlier outputs/ }));
    await userEvent.click(screen.getByRole("button", { name: /Bill of materials/ }));
    expect(screen.getByText(/\+ 3 files from older compiles/)).toBeTruthy();
    expect(await screen.findByText('"p"')).toBeTruthy();
    // The list is folded, showing its size, until opened.
    expect(screen.getByText("[ 2 ]")).toBeTruthy();
    expect(screen.queryByText('"R1"')).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: /rows/ }));
    await userEvent.click(screen.getByRole("button", { name: /^▸ 0/ }));
    expect(screen.getByText('"R1"')).toBeTruthy();
  });
});

describe("the Outputs tab before any run", () => {
  it("says where a run is started, by the name that place has", async () => {
    globalThis.fetch = vi.fn(async () => ({
      ok: true, status: 200, statusText: "OK",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => ({ runs: [], unrecorded: [] }),
      text: async () => "",
    })) as unknown as typeof fetch;
    render(<Outputs projectId="p" board={null} reloadToken={0} />);

    // The run controls are a tab of the centre, not a section on the left.
    const empty = await screen.findByText(/Nothing yet/);
    expect(empty.textContent).toMatch(/Run pipeline/);
    expect(empty.textContent).not.toMatch(/on the left/);
  });
});

describe("JsonTree", () => {
  it("pages a long list instead of drawing all of it", async () => {
    render(<JsonTree data={Array.from({ length: 450 }, (_, i) => `v${i}`)} />);
    expect(screen.getByText('"v199"')).toBeTruthy();
    expect(screen.queryByText('"v200"')).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Show 200 more of 250" }));
    expect(screen.getByText('"v399"')).toBeTruthy();
  });
});

describe("plainName", () => {
  it("takes the board out wherever the pipeline writes it", () => {
    expect(plainName("nets.core.json", "core")).toBe("nets.json");
    expect(plainName("nets.json", null)).toBe("nets.json");
    expect(plainName("review.core/spice.json", "core")).toBe("review/spice.json");
    expect(plainName("fp-lib-table.core", "core")).toBe("fp-lib-table");
    expect(plainName("design_artifact.deterministic.core.json", "core")).toBe("design_artifact.deterministic.json");
    expect(plainName("crossboard.json", null)).toBe("crossboard.json");
  });
});
