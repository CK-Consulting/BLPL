import userEvent from "@testing-library/user-event";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { IncomingFiles, type Ledger } from "./IncomingFiles";

let ignored: { path: string; added_by?: string; added_at?: string }[];
let puts: unknown[];

function serve(ledger: Ledger | null) {
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = null;
    if (url.endsWith("/quarantine")) body = ledger;
    else if (url.endsWith("/llm-ignore") && init?.method === "PUT") {
      const sent = JSON.parse(String(init.body));
      puts.push(sent);
      ignored = ignored.filter((f) => f.path !== sent.path);
      body = { ...sent, changed: true };
    } else if (url.endsWith("/llm-ignore")) body = { files: ignored };
    return {
      ok: body !== null,
      status: body !== null ? 200 : 500,
      statusText: "x",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => body ?? { detail: "boom" },
      text: async () => JSON.stringify(body ?? { detail: "boom" }),
    };
  }) as unknown as typeof fetch;
}

const ledger: Ledger = {
  summary: { retrieved: 2, released: 1, held: 1, unscanned: 1 },
  entries: [
    {
      sha256: "aa11", filename: "aa11-model.step", original_name: "model.step", bytes: 890178,
      state: "released", released_to: "libraries/3dmodels", released_as: "X.3dshapes/model.step",
      origin: "upload", uploaded_by: "a member", kind: "3d_model", retrieved_at: "2026-12-05T02:03:46Z",
      inspection: { state: "not_inspected" }, scan: { state: "unscanned" }, reasons: [],
    },
    {
      sha256: "bb22", filename: "bb22-ant.pdf", original_name: "ant.pdf", bytes: 4237089,
      state: "held", origin: "upload", uploaded_by: "a member", kind: "datasheet",
      inspection: { state: "inspected", findings: [{ name: "JS", severity: "active", detail: "carries JavaScript" }] },
      scan: { state: "clean", scanner: "clamav" }, reasons: ["it carries JavaScript"],
    },
  ],
};

describe("IncomingFiles", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    ignored = [];
    puts = [];
  });

  it("says nothing has come in, and that no file is on the list", async () => {
    serve({ summary: { retrieved: 0, released: 0, held: 0, unscanned: 0 }, entries: [] });
    render(<IncomingFiles projectId="p" reloadToken={0} />);
    expect(await screen.findByText(/Nothing has come in yet/)).toBeTruthy();
    expect(await screen.findByText("No file is on the list.")).toBeTruthy();
  });

  it("says the record could not be loaded rather than that it is empty", async () => {
    serve(null);
    render(<IncomingFiles projectId="p" reloadToken={0} />);
    expect(await screen.findByText(/record could not be loaded/)).toBeTruthy();
    expect(screen.queryByText(/Nothing has come in yet/)).toBeNull();
  });

  it("shows a held file as held with the reason, and does not call an unscanned file clean", async () => {
    serve(ledger);
    render(<IncomingFiles projectId="p" reloadToken={0} />);
    expect(await screen.findByText("1 released")).toBeTruthy();
    expect(screen.getByText("1 held")).toBeTruthy();
    expect(screen.getByText("1 not virus-scanned")).toBeTruthy();

    const held = screen.getByRole("button", { name: /ant\.pdf/ });
    expect(held.closest(".check-card")?.className).toContain("fail");
    await userEvent.click(held);
    expect(screen.getByText(/Held because it carries JavaScript\./)).toBeTruthy();
    expect(screen.getByText("retrieved/bb22-ant.pdf")).toBeTruthy();
    expect(screen.getByText("(can act when opened)")).toBeTruthy();
    expect(screen.getByText("clean (clamav)")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: /model\.step/ }));
    expect(screen.getByText("libraries/3dmodels/X.3dshapes/model.step")).toBeTruthy();
    expect(screen.getByText("not scanned: no scanner is running")).toBeTruthy();
    expect(screen.getByText("not inspected: only PDFs are opened and looked into")).toBeTruthy();

    await userEvent.click(screen.getByLabelText(/only the held ones/));
    expect(screen.queryByRole("button", { name: /model\.step/ })).toBeNull();
  });

  it("does not call a release whose files were deleted released", async () => {
    serve({ summary: { retrieved: 1, released: 0, held: 0, unscanned: 0 },
      entries: [{ sha256: "cc33", filename: "cc33-old.kicad_sym", original_name: "old.kicad_sym",
        state: "removed", released_to: "libraries/symbols", released_as: "", reasons: [] }] });
    render(<IncomingFiles projectId="p" reloadToken={0} />);
    const row = await screen.findByRole("button", { name: /old\.kicad_sym/ });
    expect(row.textContent).toContain("removed");
    expect(row.closest(".check-card")?.className).toContain("skip");
    await userEvent.click(row);
    expect(screen.getByText(/has since been deleted/)).toBeTruthy();
    expect(screen.queryByText(/Released to/)).toBeNull();
  });

  it("takes a file off the assistant's ignore list and shows the list as it then is", async () => {
    ignored = [{ path: "references/vendor.pdf", added_by: "a member", added_at: "2026-12-01T10:00:00Z" }];
    serve(ledger);
    render(<IncomingFiles projectId="p" reloadToken={0} />);
    expect(await screen.findByText("references/vendor.pdf")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Let the assistant read it" }));
    await waitFor(() => expect(screen.getByText("No file is on the list.")).toBeTruthy());
    expect(puts).toEqual([{ path: "references/vendor.pdf", ignored: false }]);
  });
});
