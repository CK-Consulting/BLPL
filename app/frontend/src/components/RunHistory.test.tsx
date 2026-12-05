import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RunHistory } from "./RunHistory";

const RUNS = [
  { id: "run_q", project: "p", kind: "stage6 (core)", status: "queued", running: true,
    exit_code: null, started_at: null, ended_at: null, by: "ana@example.com" },
  { id: "run_c", project: "p", kind: "stage7", status: "cancelling", running: true,
    exit_code: null, started_at: "2026-12-01 10:00:00", ended_at: null, by: "" },
  { id: "run_d", project: "p", kind: "stage8", status: "done", running: false,
    exit_code: 0, started_at: "2026-12-01 09:00:00", ended_at: "2026-12-01 09:00:05", by: "ben@example.com" },
];

beforeEach(() => {
  vi.unstubAllGlobals();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (String(url).includes("/stream"))
      return new Response('event: log\ndata: {"line":"hello"}\n\nevent: done\ndata: {}\n\n',
        { status: 200, headers: { "content-type": "text/event-stream" } });
    return new Response(JSON.stringify(RUNS), { status: 200, headers: { "content-type": "application/json" } });
  }));
});

describe("run history", () => {
  it("says who started a run, and tells queued and stopping from running", async () => {
    render(<RunHistory projectId="p" reloadToken={0} />);
    expect(await screen.findByText("queued")).toBeTruthy();
    expect(screen.getByText("stopping")).toBeTruthy();
    expect(screen.queryByText("running")).toBeNull();
    expect(screen.getByTitle("Started by ana@example.com").textContent).toBe("ana");
    expect(screen.getByTitle("Started by ben@example.com")).toBeTruthy();
    // A run nobody started names nobody.
    expect(screen.getAllByTitle(/^Started by/)).toHaveLength(2);
  });

  it("links the whole log of the run that is open", async () => {
    render(<RunHistory projectId="p" reloadToken={0} />);
    expect(screen.queryByText("open the full log")).toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: /stage8/ }));
    const link = await screen.findByText("open the full log");
    expect(link.getAttribute("href")).toBe("/api/runs/run_d/log");
  });
});
