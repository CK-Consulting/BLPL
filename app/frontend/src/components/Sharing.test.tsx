import userEvent from "@testing-library/user-event";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProjectMembers } from "../api";
import { Sharing } from "./Sharing";

function serve(state: ProjectMembers) {
  const calls: { url: string; init?: RequestInit }[] = [];
  globalThis.fetch = vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    let json: unknown = { ...state };
    if (init?.method === "PUT") {
      const id = Number(url.split("/").pop());
      const { privileges } = JSON.parse(String(init.body));
      state.members = state.members.map((m) => (m.id === id ? { ...m, privileges } : m));
      json = { ok: true, privileges };
    } else if (init?.method === "POST") {
      json = { ok: true };
    }
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      headers: new Headers({ "content-type": "application/json" }),
      json: async () => json,
      text: async () => JSON.stringify(json),
    };
  }) as unknown as typeof fetch;
  return calls;
}

const project = (owned: boolean): ProjectMembers => ({
  owned_by_me: owned,
  members: [
    { id: 1, email: "me@example.com", role: "owner", is_you: owned, privileges: ["write", "archive", "delete", "settings"] },
    { id: 2, email: "other@example.com", role: "member", is_you: !owned, privileges: [] },
  ],
  invited: [],
});

const tick = (name: string) => screen.getByRole("checkbox", { name }) as HTMLInputElement;

describe("what a collaborator may do", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("invites read-only unless the creator ticks more", async () => {
    const calls = serve(project(true));
    render(<Sharing projectId="p" />);
    await screen.findByText("other@example.com");

    expect(tick("Write for the person you invite").checked).toBe(false);
    await userEvent.type(screen.getByLabelText("Their sign-in email"), "third@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Share" }));

    const post = calls.find((c) => c.init?.method === "POST");
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      email: "third@example.com",
      privileges: [],
    });
  });

  it("sends the ticked privileges with the invitation", async () => {
    const calls = serve(project(true));
    render(<Sharing projectId="p" />);
    await screen.findByText("other@example.com");

    await userEvent.click(tick("Settings for the person you invite"));
    await userEvent.click(tick("Write for the person you invite"));
    await userEvent.type(screen.getByLabelText("Their sign-in email"), "third@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Share" }));

    const post = calls.find((c) => c.init?.method === "POST");
    // In the server's order, whatever order they were ticked in.
    expect(JSON.parse(String(post?.init?.body)).privileges).toEqual(["write", "settings"]);
  });

  it("lets the creator change a collaborator's privileges", async () => {
    const calls = serve(project(true));
    render(<Sharing projectId="p" />);
    await screen.findByText("other@example.com");

    await userEvent.click(tick("Write for other@example.com"));

    await waitFor(() => expect(tick("Write for other@example.com").checked).toBe(true));
    const put = calls.find((c) => c.init?.method === "PUT");
    expect(put?.url).toBe("/api/projects/p/members/2");
    expect(JSON.parse(String(put?.init?.body))).toEqual({ privileges: ["write"] });
  });

  it("holds the ticks while a change is being saved", async () => {
    // Each save sends the whole set. A second tick made from the ticks as
    // they were before the first came back would send ["settings"] and take
    // Write away again (Codex, PR #147).
    const calls = serve(project(true));
    const real = globalThis.fetch;
    let release: () => void = () => {};
    const held = new Promise<void>((r) => (release = r));
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") await held;
      return real(url, init);
    }) as unknown as typeof fetch;
    render(<Sharing projectId="p" />);
    await screen.findByText("other@example.com");

    await userEvent.click(tick("Write for other@example.com"));
    expect(tick("Settings for other@example.com").disabled).toBe(true);
    await userEvent.click(tick("Settings for other@example.com"));
    release();

    await waitFor(() => expect(tick("Settings for other@example.com").disabled).toBe(false));
    expect(calls.filter((c) => c.init?.method === "PUT").length).toBe(1);
    await userEvent.click(tick("Settings for other@example.com"));
    await waitFor(() => expect(calls.filter((c) => c.init?.method === "PUT").length).toBe(2));
    const second = calls.filter((c) => c.init?.method === "PUT")[1];
    expect(JSON.parse(String(second.init?.body))).toEqual({ privileges: ["write", "settings"] });
  });

  it("shows a collaborator the privileges without letting them change any", async () => {
    serve(project(false));
    render(<Sharing projectId="p" />);
    await screen.findByText("other@example.com");

    expect(tick("Write for other@example.com").disabled).toBe(true);
    expect(screen.queryByLabelText("Their sign-in email")).toBeNull();
    // The creator's row has no ticks at all: theirs are not grants.
    expect(screen.queryByRole("checkbox", { name: "Write for me@example.com" })).toBeNull();
  });
});
