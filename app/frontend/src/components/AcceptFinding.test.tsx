import userEvent from "@testing-library/user-event";
import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AcceptFindingDialog, type FindingRef } from "./AcceptFinding";
import { ValidationCards, type Validation } from "./CheckCards";

type Call = { url: string; body: unknown };

/** Answer each POST by the end of its path; record what was sent. */
function serve(routes: Record<string, unknown | ((body: unknown) => unknown)>, files: Record<string, unknown> = {}) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0];
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    if (init?.method === "POST") calls.push({ url, body });
    const artifact = url.split("/artifacts/")[1];
    const key = Object.keys(routes).find((k) => path.endsWith(k));
    let json: unknown = { detail: "not found" };
    let status = 404;
    if (artifact !== undefined && artifact in files) [json, status] = [files[artifact], 200];
    else if (key !== undefined && init?.method === "POST") {
      const r = routes[key];
      json = typeof r === "function" ? (r as (b: unknown) => unknown)(body) : r;
      status = (json as { __status?: number }).__status ?? 200;
    }
    const res = {
      ok: status < 400,
      status,
      statusText: "",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => json,
      text: async () => JSON.stringify(json),
      clone: () => res,
    };
    return res;
  }) as unknown as typeof fetch;
  return calls;
}

const SILK: FindingRef = {
  check: "drc",
  type: "silk_edge_clearance",
  items: ["Segment on Edge.Cuts", "PCB text 'NFC' on F.Silkscreen"],
};
const CLEARANCE: FindingRef = {
  check: "drc",
  type: "clearance",
  items: ["Pad 1 [GND] of C3 on F.Cu", "Track [VDD_3V3] on F.Cu, length 1.0 mm"],
};

const warningPreview = {
  rule: "drc:silk_edge_clearance",
  parts: [],
  nets: [],
  severity: "warning",
  description: "Silkscreen clipped by board edge",
  covers: 1,
  reason_min: 20,
  confirmations: {},
  assessment_min_own: 80,
  accepted_by: "Sam Tester <sam@example.com>",
};
const errorPreview = {
  ...warningPreview,
  rule: "drc:clearance",
  parts: ["C3"],
  nets: ["GND", "VDD_3V3"],
  severity: "error",
  description: "Clearance violation",
  reason_min: 40,
  confirmations: { read_assessment: "I have read the assessment above.", owns_decision: "My name goes on the record." },
};

describe("AcceptFindingDialog", () => {
  it("accepts a warning once there is a real reason, under the person's name", async () => {
    const calls = serve({
      "/acceptance/preview": warningPreview,
      "/acceptance": { ok: true, entry: {}, validation: { ok: true, state: "pass" } },
    });
    const onAccepted = vi.fn();
    const onClose = vi.fn();
    render(<AcceptFindingDialog projectId="p" board="core" finding={SILK} onAccepted={onAccepted} onClose={onClose} />);

    expect(await screen.findByText(/accepts every silk_edge_clearance finding on the board/)).toBeInTheDocument();
    expect(screen.getByText("Sam Tester <sam@example.com>")).toBeInTheDocument();
    const accept = screen.getByRole("button", { name: "Accept" });
    expect(accept).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Why it is acceptable"), "too short");
    expect(accept).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Why it is acceptable"), " — clipped beside its pads, still legible");
    expect(accept).toBeEnabled();
    await userEvent.click(accept);

    await waitFor(() => expect(onAccepted).toHaveBeenCalledWith({ ok: true, state: "pass" }));
    expect(onClose).toHaveBeenCalled();
    const sent = calls.find((c) => c.url.split("?")[0].endsWith("/acceptance"))!;
    expect(sent.url).toContain("board=core");
    expect(sent.body).toMatchObject({ ...SILK, confirmations: [], assessment: null, assessed_by: null });
    // A warning asks no model anything.
    expect(calls.some((c) => c.url.includes("/assess"))).toBe(false);
  });

  it("asks more for an error: the assessment is read, every box ticked", async () => {
    const calls = serve({
      "/acceptance/preview": errorPreview,
      "/acceptance/assess": { available: true, assessment: "Why it is there: too close.", assessed_by: "a-model", token: "t0ken" },
      "/acceptance": { ok: true, entry: {}, validation: null },
    });
    const onAccepted = vi.fn();
    render(<AcceptFindingDialog projectId="p" board={null} finding={CLEARANCE} onAccepted={onAccepted} onClose={() => {}} />);

    expect(await screen.findByText("Why it is there: too close.")).toBeInTheDocument();
    expect(screen.getByText(/for parts C3 and nets GND, VDD_3V3/)).toBeInTheDocument();
    const accept = screen.getByRole("button", { name: "Accept the error" });
    await userEvent.type(
      screen.getByLabelText("Why it is acceptable"),
      "The fab confirmed in writing that it builds this pad pair at 0.09 mm.",
    );
    expect(accept).toBeDisabled();
    const boxes = screen.getAllByRole("checkbox");
    expect(boxes).toHaveLength(2);
    await userEvent.click(boxes[0]);
    expect(accept).toBeDisabled();
    await userEvent.click(boxes[1]);
    expect(accept).toBeEnabled();
    await userEvent.click(accept);

    await waitFor(() => expect(onAccepted).toHaveBeenCalledWith(null));
    const sent = calls.find((c) => c.url.endsWith("/acceptance"))!;
    expect(sent.body).toMatchObject({
      confirmations: ["read_assessment", "owns_decision"],
      assessment: "Why it is there: too close.",
      assessed_by: "a-model",
      assessment_token: "t0ken",
    });
  });

  it("has the person write the assessment when no model can be asked", async () => {
    const calls = serve({
      "/acceptance/preview": errorPreview,
      "/acceptance/assess": { available: false, reason: "no model is set up for chat in this project" },
      "/acceptance": { ok: true, entry: {}, validation: null },
    });
    render(<AcceptFindingDialog projectId="p" board={null} finding={CLEARANCE} onAccepted={() => {}} onClose={() => {}} />);

    const own = await screen.findByLabelText("Your assessment");
    expect(screen.getByText(/no model is set up for chat/)).toBeInTheDocument();
    await userEvent.type(
      screen.getByLabelText("Why it is acceptable"),
      "The fab confirmed in writing that it builds this pad pair at 0.09 mm.",
    );
    for (const box of screen.getAllByRole("checkbox")) await userEvent.click(box);
    const accept = screen.getByRole("button", { name: "Accept the error" });
    expect(accept).toBeDisabled();
    await userEvent.type(own, "The pad and the track sit 0.09 mm apart; the risk is a solder bridge; fixing means a reroute.");
    expect(accept).toBeEnabled();
    await userEvent.click(accept);
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/acceptance"))).toBe(true));
    expect(calls.find((c) => c.url.endsWith("/acceptance"))!.body).toMatchObject({ assessed_by: null });
  });

  it("keeps the dialog open and says why when the server refuses", async () => {
    serve({
      "/acceptance/preview": warningPreview,
      "/acceptance": { __status: 409, detail: "that finding is not in the current report" },
    });
    const onClose = vi.fn();
    render(<AcceptFindingDialog projectId="p" board={null} finding={SILK} onAccepted={() => {}} onClose={onClose} />);
    await userEvent.type(await screen.findByLabelText("Why it is acceptable"), "Clipped beside its pads, still legible.");
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not in the current report");
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("the DRC card with three verdicts", () => {
  const item = (type: string, severity: "warning" | "error", ...descs: string[]) => ({
    type,
    severity,
    description: type,
    items: descs.map((description) => ({ description })),
  });
  const silk = item("silk_edge_clearance", "warning", ...SILK.items);
  const via = item("via_dangling", "warning", "Via [GND] on F.Cu - B.Cu");
  const open = item("unconnected_items", "error", "Pad A2 [VDD_3V3] of U5 on F.Cu");
  const report = { violations: [silk, via], unconnected_items: [], schematic_parity: [] };

  const validation: Validation = {
    ok: true,
    state: "warning",
    drc: {
      ok: true,
      state: "warning",
      skipped: false,
      violation_count: 2,
      warning_count: 1,
      error_count: 0,
      accepted_count: 1,
      accepted: [
        {
          ...via,
          rule_id: "drc:via_dangling",
          accepted_reason: "Left by the router; joins nothing.",
          accepted_by: "Sam Tester <sam@example.com>",
          accepted_on: "2026-12-22",
        },
      ],
    },
  };

  it("says warning, counts what is left, and offers accepting only what is still open", async () => {
    serve({}, { "drc_report.json": report });
    const onValidation = vi.fn();
    render(<ValidationCards validation={validation} projectId="p" board={null} onValidation={onValidation} />);

    const head = screen.getByRole("button", { name: /DRC/ });
    expect(head).toHaveTextContent("warning");
    expect(head).toHaveTextContent("1 warning · 1 accepted");
    await userEvent.click(head);
    expect(await screen.findByText(/warnings only, which do not fail the check/)).toBeInTheDocument();
    // The accepted via is under accepted, with who and when, and has no button.
    expect(screen.getAllByRole("button", { name: "Accept…" })).toHaveLength(1);
    expect(screen.getByText(/Accepted by Sam Tester <sam@example.com> on 2026-12-22/)).toBeInTheDocument();
  });

  it("offers no accepting for an open connection, or where nothing can take the result", async () => {
    serve({}, { "drc_report.json": { ...report, unconnected_items: [open] } });
    const failing: Validation = {
      ok: false,
      state: "fail",
      drc: { ok: false, state: "fail", skipped: false, violation_count: 2, warning_count: 2, error_count: 1, unconnected_count: 1 },
    };
    const { unmount } = render(<ValidationCards validation={failing} projectId="p" board={null} onValidation={() => {}} />);
    const head = screen.getByRole("button", { name: /DRC/ });
    expect(head).toHaveTextContent("fail");
    expect(head).toHaveTextContent("2 warnings · 1 unconnected");
    await userEvent.click(head);
    await screen.findByText(/Open connections \(1\)/);
    expect(screen.getAllByRole("button", { name: "Accept…" })).toHaveLength(2);
    unmount();

    render(<ValidationCards validation={failing} projectId="p" board={null} />);
    await userEvent.click(screen.getByRole("button", { name: /DRC/ }));
    await screen.findByText(/Open connections \(1\)/);
    expect(screen.queryByRole("button", { name: "Accept…" })).toBeNull();
  });
});
