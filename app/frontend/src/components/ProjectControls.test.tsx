import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProjectSync } from "./ProjectControls";

/** Git status for any project, and a record of every other request. */
function mockGit(commitReply: Record<string, unknown> = {}) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      if (method === "GET" && url.endsWith("/git/status")) {
        return new Response(
          JSON.stringify({ branch: "main", dirty: true, ahead: 0, behind: 0, has_remote: true }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const reply = url.endsWith("/git/commit") ? commitReply : {};
      return new Response(JSON.stringify(reply), { status: 200, headers: { "content-type": "application/json" } });
    }),
  );
  return calls;
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

describe("the commit dialog belongs to one project", () => {
  it("closes when the project changes, and commits nothing to the new one", async () => {
    // Codex, PR #17. The dialog stayed open across a project switch, and its
    // submit committed and pushed the newly selected project with the message
    // typed for the previous one.
    const user = userEvent.setup();
    const calls = mockGit();
    const { rerender } = render(<ProjectSync projectId="a" onChanged={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Commit + Push" }));
    await user.type(screen.getByLabelText("Commit message"), " for a");
    expect(screen.getByRole("dialog", { name: "Commit and push" })).toBeInTheDocument();

    rerender(<ProjectSync projectId="b" onChanged={() => {}} />);
    expect(screen.queryByRole("dialog")).toBeNull();
    // Nothing reaches the server for either project.
    await new Promise((r) => setTimeout(r, 20));
    expect(calls).toEqual([]);
  });

  it("commits and pushes the project it was opened for", async () => {
    const user = userEvent.setup();
    const calls = mockGit();
    render(<ProjectSync projectId="a" onChanged={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Commit + Push" }));
    const dialog = screen.getByRole("dialog", { name: "Commit and push" });
    await user.click(within(dialog).getByRole("button", { name: "Commit + Push" }));
    await waitFor(() => expect(calls.length).toBe(2));
    expect(calls.map((c) => c.url)).toEqual(["/api/projects/a/git/commit", "/api/projects/a/git/push"]);
  });
});

describe("Commit + Push on a project that pushes by itself", () => {
  it("does not push a second time when the commit's push is already on its way", async () => {
    // Codex P2 on #19: the dialog pushed again after the server had
    // scheduled the automatic push of the same commit.
    const user = userEvent.setup();
    const calls = mockGit({ ok: true, committed: true, auto_push: true });
    render(<ProjectSync projectId="a" onChanged={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Commit + Push" }));
    const dialog = screen.getByRole("dialog", { name: "Commit and push" });
    await user.click(within(dialog).getByRole("button", { name: "Commit + Push" }));
    expect(await screen.findByText("committed; pushing automatically")).toBeInTheDocument();
    expect(calls.map((c) => c.url)).toEqual(["/api/projects/a/git/commit"]);
  });

  it("still pushes when the project pushes manually", async () => {
    const user = userEvent.setup();
    const calls = mockGit({ ok: true, committed: true, auto_push: false });
    render(<ProjectSync projectId="a" onChanged={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Commit + Push" }));
    const dialog = screen.getByRole("dialog", { name: "Commit and push" });
    await user.click(within(dialog).getByRole("button", { name: "Commit + Push" }));
    await waitFor(() => expect(calls.length).toBe(2));
    expect(calls.map((c) => c.url)).toEqual(["/api/projects/a/git/commit", "/api/projects/a/git/push"]);
  });
});

describe("the git row, folded with the side panel", () => {
  it("is one button that names the branch and what wants attention, and brings the panel back", async () => {
    // The row sits above the side panel and folds with it. Folded to nothing,
    // "uncommitted changes" and a failed push were out of sight exactly while
    // someone was working with the panel closed.
    const user = userEvent.setup();
    mockGit();
    const onExpand = vi.fn();
    render(<ProjectSync projectId="a" onChanged={() => {}} compact onExpand={onExpand} />);
    const mark = await screen.findByRole("button", { name: "Git: main, uncommitted changes. Open the side panel." });
    expect(screen.queryByRole("button", { name: "Commit + Push" })).toBeNull();
    expect(screen.queryByText("uncommitted changes")).toBeNull();
    await user.click(mark);
    expect(onExpand).toHaveBeenCalledTimes(1);
  });

  it("is the same row unfolded: nothing it had is lost", async () => {
    const user = userEvent.setup();
    mockGit();
    const { rerender } = render(<ProjectSync projectId="a" onChanged={() => {}} />);
    await user.click(await screen.findByRole("button", { name: "Commit + Push" }));
    await user.type(screen.getByLabelText("Commit message"), " for a");
    rerender(<ProjectSync projectId="a" onChanged={() => {}} compact />);
    // A dialog that was open stays open, with what was typed in it.
    expect(screen.getByLabelText("Commit message")).toHaveValue("update from BLPL for a");
    rerender(<ProjectSync projectId="a" onChanged={() => {}} />);
    expect(screen.getByLabelText("Commit message")).toHaveValue("update from BLPL for a");
    expect(screen.getByText("uncommitted changes")).toBeInTheDocument();
  });
});

