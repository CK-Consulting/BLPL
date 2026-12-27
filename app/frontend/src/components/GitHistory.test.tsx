import userEvent from "@testing-library/user-event";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GitHistory, GitHistoryButton } from "./GitHistory";

const status = {
  branch: "main", ahead: 2, behind: 1, dirty: true, has_remote: true,
  remote_name: "origin", remote_url: "https://git.example/acme/widget.git",
};
const log = {
  branch: "main",
  more: true,
  commits: [
    { sha: "a".repeat(40), short: "aaaaaaa", subject: "edit: power.md", author: "Ana", date: "2027-01-03T10:12:00+00:00", pushed: false },
    { sha: "b".repeat(40), short: "bbbbbbb", subject: "pipeline outputs", author: "Ben", date: "2027-01-02T09:00:00+00:00", pushed: false },
    { sha: "c".repeat(40), short: "ccccccc", subject: "initial", author: "Ana", date: "2027-01-01T08:00:00+00:00", pushed: true },
  ],
};

/** Answers by the end of the path; a string in place of a body is that route
 *  refusing with it. */
function serve(answers: Record<string, unknown>) {
  const asked: string[] = [];
  globalThis.fetch = vi.fn(async (url: string) => {
    asked.push(url);
    const key = Object.keys(answers).find((k) => url.split("?")[0].endsWith(k));
    const body = key === undefined ? undefined : answers[key];
    const refused = typeof body === "string";
    // A real Response: the client reads a refusal's reason from a clone of it.
    return new Response(JSON.stringify(refused ? { detail: body } : body ?? { detail: "Not Found" }), {
      status: body === undefined ? 404 : refused ? 503 : 200,
      headers: { "content-type": "application/json" },
    });
  }) as unknown as typeof fetch;
  return asked;
}

describe("commit history and git info", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("says the branch, where it pushes, and how far it is from there", async () => {
    const asked = serve({ "/git/status": status, "/git/log": log });
    render(<GitHistory projectId="widget" />);

    const facts = await screen.findByRole("list", { name: "Git info" });
    expect(within(facts).getByText("main")).toBeInTheDocument();
    expect(within(facts).getByText("https://git.example/acme/widget.git")).toBeInTheDocument();
    expect(within(facts).getByText(/2 commits not pushed/)).toBeInTheDocument();
    expect(within(facts).getByText(/1 commit to pull/)).toBeInTheDocument();
    expect(within(facts).getByText(/uncommitted changes/)).toBeInTheDocument();
    expect(asked).toContain("/api/projects/widget/git/status");
    expect(asked.some((u) => u.startsWith("/api/projects/widget/git/log"))).toBe(true);
  });

  it("lists the commits newest first, each with who, when and whether it has been pushed", async () => {
    serve({ "/git/status": status, "/git/log": log });
    render(<GitHistory projectId="widget" />);

    const rows = within(await screen.findByRole("list", { name: "Recent commits" })).getAllByRole("listitem");
    expect(rows.map((r) => r.querySelector(".git-commit-subject")?.textContent)).toEqual([
      "edit: power.md", "pipeline outputs", "initial"]);
    expect(within(rows[0]).getByText("aaaaaaa")).toBeInTheDocument();
    expect(within(rows[0]).getByText("Ana")).toBeInTheDocument();
    // The time as written, for a machine and for a hover; said in the reader's own zone.
    expect(rows[0].querySelector("time")?.getAttribute("datetime")).toBe("2027-01-03T10:12:00+00:00");
    expect(within(rows[0]).getByText("not pushed")).toBeInTheDocument();
    expect(within(rows[1]).getByText("not pushed")).toBeInTheDocument();
    expect(within(rows[2]).queryByText("not pushed")).toBeNull();
    // There are older commits than these, and it says so.
    expect(screen.getByText(/The latest 3 commits/)).toBeInTheDocument();
  });

  it("says nothing about pushing where there is nowhere to push", async () => {
    serve({
      "/git/status": { ...status, has_remote: false, remote_name: "", remote_url: "", ahead: 0, behind: 0, dirty: false },
      "/git/log": { branch: "main", more: false, commits: [{ ...log.commits[0], pushed: null }] },
    });
    render(<GitHistory projectId="widget" />);

    const facts = await screen.findByRole("list", { name: "Git info" });
    expect(within(facts).getByText(/No remote/)).toBeInTheDocument();
    expect(within(facts).getByText(/No uncommitted changes/)).toBeInTheDocument();
    expect(screen.queryByText("not pushed")).toBeNull();
    expect(screen.queryByText(/The latest/)).toBeNull();
  });

  it("keeps the git info when the commits cannot be read, and says why they cannot", async () => {
    serve({ "/git/status": status, "/git/log": "This project's workspace was started before commit history could be read." });
    render(<GitHistory projectId="widget" />);

    expect(await screen.findByText(/workspace was started before commit history/)).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Git info" })).getByText("main")).toBeInTheDocument();
  });

  it("reads again when asked, for a tab that nothing tells of a change", async () => {
    const asked = serve({ "/git/status": status, "/git/log": log });
    render(<GitHistory projectId="widget" />);
    await screen.findByText("edit: power.md");
    const before = asked.length;
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(asked.slice(before).sort()).toEqual([
      "/api/projects/widget/git/log?limit=30",
      "/api/projects/widget/git/status",
    ]);
    // What was on the page stays there while the answer is on its way.
    expect(screen.getByText("edit: power.md")).toBeInTheDocument();
  });

  it("never shows one project's commits under another", async () => {
    serve({ "/git/status": status, "/git/log": log });
    const { rerender } = render(<GitHistory projectId="widget" />);
    await screen.findByText("edit: power.md");

    // The next project's history cannot be read. What was on the page was the
    // last project's, and left there it would be read as this one's.
    serve({ "/git/status": "The remote is not answering.", "/git/log": "The remote is not answering." });
    rerender(<GitHistory projectId="gadget" />);
    expect(screen.queryByText("edit: power.md")).toBeNull();
    expect(screen.queryByText("https://git.example/acme/widget.git")).toBeNull();
    expect((await screen.findAllByText("The remote is not answering.")).length).toBe(2);
    expect(screen.queryByText("edit: power.md")).toBeNull();
  });

  it("says so when a project has no commit yet", async () => {
    serve({ "/git/status": { ...status, ahead: 0, behind: 0 }, "/git/log": { branch: "main", more: false, commits: [] } });
    render(<GitHistory projectId="widget" />);
    expect(await screen.findByText("No commits yet.")).toBeInTheDocument();
  });
});

describe("the git row's history button", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("opens a panel under it, with a way to have it in a tab of its own", async () => {
    serve({ "/git/status": status, "/git/log": log });
    render(<GitHistoryButton projectId="widget" />);

    const button = screen.getByRole("button", { name: "Commit history and git info" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(button.getAttribute("title")).toBeTruthy();
    // Nothing is asked for until somebody wants it.
    expect(globalThis.fetch).not.toHaveBeenCalled();

    await userEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    const panel = screen.getByRole("dialog", { name: "Commit history and git info" });
    expect(await within(panel).findByText("edit: power.md")).toBeInTheDocument();

    const out = within(panel).getByRole("link", { name: "Open in a separate tab" });
    expect(out.getAttribute("href")).toBe("/view/widget/git");
    expect(out.getAttribute("target")).toBe("_blank");
    expect(out.getAttribute("rel")).toContain("noopener");
    expect(out.getAttribute("title")).toBeTruthy();
  });

  it("closes on Escape, on its own button, on a second click, and on a click elsewhere", async () => {
    serve({ "/git/status": status, "/git/log": log });
    render(
      <div>
        <GitHistoryButton projectId="widget" />
        <p>elsewhere</p>
      </div>,
    );
    const button = screen.getByRole("button", { name: "Commit history and git info" });
    const open = () => screen.queryByRole("dialog", { name: "Commit history and git info" });

    await userEvent.click(button);
    expect(open()).not.toBeNull();
    await userEvent.keyboard("{Escape}");
    expect(open()).toBeNull();
    // Focus goes back to where it came from, not to the top of the page.
    expect(document.activeElement).toBe(button);

    await userEvent.click(button);
    await userEvent.click(within(open()!).getByRole("button", { name: "Close" }));
    expect(open()).toBeNull();

    await userEvent.click(button);
    await userEvent.click(button);
    expect(open()).toBeNull();

    await userEvent.click(button);
    await userEvent.click(screen.getByText("elsewhere"));
    expect(open()).toBeNull();
  });
});
