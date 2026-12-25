import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsPanel } from "./Settings";

// An endpoint is its id. The name is what its owner calls it, and was once
// also how its key was filed and how a route referred to it, so renaming one
// lost both. These tests hold the screen to the id.
const WORK = "0a0a0a0a-0000-4000-8000-00000000000a";
const LOCAL = "0d0d0d0d-0000-4000-8000-00000000000d";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function settings() {
  return {
    endpoints: [
      { id: WORK, name: "work", kind: "anthropic", model: "m", base_url: "", auth: "vault",
        vision: true, needs_key: true, has_key: true },
      { id: LOCAL, name: "local", kind: "ollama", model: "qwen", base_url: "", auth: "none",
        vision: false, needs_key: false, has_key: true },
    ],
    tasks: { default: [WORK, LOCAL] },
    effective: { default: [WORK, LOCAL], chat: [WORK, LOCAL] },
    warnings: [],
    endpoint_capabilities: { [LOCAL]: ["tools"] },
    known_kinds: ["anthropic", "openai", "ollama", "openai-compatible"],
    known_tasks: ["default", "chat"],
    vision_tasks: [],
    secrets: [{ endpoint: WORK, updated_at: "2027-01-01" }],
  };
}

type Call = { method: string; path: string; body: any };
let calls: Call[];
// Set by a test to have the server refuse a settings save with this reason.
let refuseSave: string | null;

beforeEach(() => {
  calls = [];
  refuseSave = null;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const path = String(url);
      if (method !== "GET") {
        calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null });
        if (refuseSave && path.endsWith("/api/settings/llm")) {
          return new Response(JSON.stringify({ detail: refuseSave }), { status: 400 });
        }
        return new Response(JSON.stringify({ ok: true, warnings: [] }), { status: 200 });
      }
      if (path.endsWith("/api/settings")) {
        return new Response(JSON.stringify(settings()), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const sent = (method: string, ending: string) =>
  calls.filter((c) => c.method === method && c.path.endsWith(ending));

async function open() {
  render(<SettingsPanel onClose={() => {}} />);
  await screen.findByText("work");
}

describe("the endpoints tab knows an endpoint by its id", () => {
  it("stores a key under the endpoint's id, not its name", async () => {
    await open();
    fireEvent.change(screen.getByLabelText("API key for work"), { target: { value: "sk-new" } });
    fireEvent.click(screen.getByText("Replace"));
    await waitFor(() => expect(sent("PUT", `/api/settings/secrets/${WORK}`)).toHaveLength(1));
    expect(calls.some((c) => c.path.endsWith("/secrets/work"))).toBe(false);
  });

  it("shows that a key is set from the key listed against the id", async () => {
    await open();
    expect(screen.getByLabelText("API key for work")).toHaveAttribute(
      "placeholder",
      "key set 2027-01-01 — replace",
    );
  });

  it("renames an endpoint by sending the same id with the new name", async () => {
    // The key and the routes are filed under the id, so there is nothing to
    // move: no key is stored or deleted, and no chain is sent.
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "office" } });
    fireEvent.click(screen.getByText("Save name"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const body = sent("PUT", "/api/settings/llm")[0].body;
    expect(body.endpoints.map((e: any) => [e.id, e.name])).toEqual([
      [WORK, "office"],
      [LOCAL, "local"],
    ]);
    expect(body).not.toHaveProperty("tasks");
    expect(calls.some((c) => c.path.includes("/secrets/"))).toBe(false);
  });

  it("will not rename an endpoint to a name another one has", async () => {
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "local" } });
    expect(screen.getByText("an endpoint named local already exists")).toBeInTheDocument();
    expect(screen.getByText("Save name")).toBeDisabled();
    // Its own name is not a clash: saving it unchanged closes the box.
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "work" } });
    fireEvent.click(screen.getByText("Save name"));
    await waitFor(() => expect(screen.queryByLabelText("New name for work")).toBeNull());
    expect(calls).toHaveLength(0);
  });

  it("gives a new endpoint an id and stores its key under that id", async () => {
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "second" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-second" } });
    fireEvent.click(screen.getByText("Add"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const added = sent("PUT", "/api/settings/llm")[0].body.endpoints[2];
    expect(added.name).toBe("second");
    expect(added.id).toMatch(UUID);
    expect([WORK, LOCAL]).not.toContain(added.id);
    // The key typed while adding goes to that same id, after the endpoint
    // is saved: the server refuses a key for an endpoint it does not have.
    await waitFor(() => expect(sent("PUT", `/api/settings/secrets/${added.id}`)).toHaveLength(1));
    expect(sent("PUT", `/api/settings/secrets/${added.id}`)[0].body).toEqual({ value: "sk-second" });
    const order = calls.map((c) => c.path.replace(/.*\/api\/settings\//, ""));
    expect(order).toEqual(["llm", `secrets/${added.id}`]);
  });

  it("does not send a key for an endpoint the server refused to save", async () => {
    // The key went out regardless, was refused for an endpoint that did not
    // exist, and that message replaced the one saying why the save failed.
    refuseSave = "that base URL is not on the allowed list";
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "second" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-second" } });
    fireEvent.click(screen.getByText("Add"));
    expect(await screen.findByText(/not on the allowed list/)).toBeInTheDocument();
    expect(calls.map((c) => c.path.replace(/.*\/api\/settings\//, ""))).toEqual(["llm"]);
    // And what was typed is still there to correct.
    expect(screen.getByLabelText("Endpoint name")).toHaveValue("second");
  });

  it("keeps the rename box open when the new name is refused", async () => {
    refuseSave = "endpoint name is taken";
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "office" } });
    fireEvent.click(screen.getByText("Save name"));
    expect(await screen.findByText(/endpoint name is taken/)).toBeInTheDocument();
    expect(screen.getByLabelText("New name for work")).toHaveValue("office");
  });

  it("removes an endpoint by id and leaves its key to the server", async () => {
    await open();
    const row = screen.getByText("work").closest(".endpoint-row") as HTMLElement;
    fireEvent.click(within(row).getByText("Remove"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const body = sent("PUT", "/api/settings/llm")[0].body;
    expect(body.endpoints.map((e: any) => e.id)).toEqual([LOCAL]);
    expect(body.tasks).toEqual({ default: [LOCAL] });
    // The server deletes the key with the endpoint. A second request to do
    // it from here could fail after the first had succeeded, and say nothing.
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
  });
});

describe("the routing tab routes to ids and shows names", () => {
  it("sends a chain of ids when a priority is changed", async () => {
    await open();
    fireEvent.click(screen.getByText("Task routing"));
    fireEvent.change(await screen.findByLabelText("priority of local for default"), {
      target: { value: "1" },
    });
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    expect(sent("PUT", "/api/settings/llm")[0].body).toEqual({ tasks: { default: [LOCAL, WORK] } });
  });

  it("shows where each endpoint is in a chain, and what it can do, by id", async () => {
    await open();
    fireEvent.click(screen.getByText("Task routing"));
    expect(await screen.findByLabelText("priority of work for default")).toHaveValue("1");
    expect(screen.getByLabelText("priority of local for default")).toHaveValue("2");
    expect(screen.getAllByText("tools").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain(WORK);
  });
});
