import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { Reports } from "./Reports";

function serve(files: Record<string, unknown>) {
  globalThis.fetch = vi.fn(async (url: string) => {
    const name = url.split("/artifacts/")[1];
    const body = url.endsWith("/rules-review")
      ? { state: "missing", path: "design-notes/rules-review.json", rules: [] }
      : name !== undefined && name in files
        ? files[name]
        : null;
    return {
      ok: body !== null,
      status: body !== null ? 200 : 404,
      statusText: "x",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => body ?? { detail: "no artifact" },
      text: async () => JSON.stringify(body ?? { detail: "no artifact" }),
    };
  }) as unknown as typeof fetch;
}

describe("Reports", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("shows what the project accepted with the reason for each, and why an expected finding is expected", async () => {
    serve({
      "review_report.json": {
        ok: true, skipped: false,
        summary: { emitter: 0, design: 0, expected: 1, placeholders: 0 },
        accepted: [
          { rule_id: "PM-002", severity: "error", summary: "BT_NEG is -1.29mm from board edge",
            accepted_reason: "The contacts sit at the board's ends by the enclosure's design." },
          { rule_id: "placed_off_board", severity: "error", summary: "1 part sits outside the outline" },
        ],
        expected: [{ rule_id: "lib_footprint_mismatch", count: 4 }],
        expected_reasons: { lib_footprint_mismatch: "BLPL edits pad nets after placing the footprint." },
        autoroute: { ok: true, attempted: true, unrouted: 0 },
      },
    });
    render(<Reports projectId="p" board={null} reloadToken={0} />);
    expect(await screen.findByText("Accepted by the project (2)")).toBeTruthy();
    expect(screen.getByText("BLPL edits pad nets after placing the footprint.")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Autoroute/ }).textContent).toContain("fully routed");
    await userEvent.click(screen.getByTitle(/Show each accepted finding/));
    expect(screen.getByText("BT_NEG is -1.29mm from board edge")).toBeTruthy();
    expect(screen.getByText(/Accepted because: The contacts sit at the board's ends/)).toBeTruthy();
    expect(screen.getByText("Accepted because: no reason recorded")).toBeTruthy();
  });
});
