import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// The address decides what the page is; the views themselves are stubs.
vi.mock("./AuthGate", () => ({
  UserControl: () => <span>user</span>,
  AuthGate: ({ children }: { children: React.ReactNode }) => <div data-testid="gate">{children}</div>,
}));
vi.mock("./Dashboard", () => ({ Dashboard: () => <div>project list</div> }));
vi.mock("./GitHistory", () => ({
  GitHistory: ({ projectId }: { projectId: string }) => <div>git history of {projectId}</div>,
  GitHistoryButton: () => null,
}));

import App from "../App";

describe("a view opened in a tab of its own", () => {
  afterEach(() => window.history.replaceState({}, "", "/"));

  it("is that one view for that project, without the shell around it", () => {
    window.history.replaceState({}, "", "/view/widget/git");
    render(<App />);

    expect(screen.getByText("git history of widget")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Commit history and git info" })).toBeInTheDocument();
    // Which project it is about, in words: there is no project picker to say it.
    expect(screen.getByText("widget")).toBeInTheDocument();
    expect(document.title).toContain("widget");
    expect(screen.queryByText("project list")).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Workflow" })).toBeNull();
    expect(screen.queryByRole("navigation", { name: "Side panel" })).toBeNull();
    // Behind the same gate as everything else.
    expect(screen.getByTestId("gate")).toContainElement(screen.getByText("git history of widget"));
  });

  it("leaves every other address to the app as it was", () => {
    window.history.replaceState({}, "", "/");
    render(<App />);
    expect(screen.getByText("project list")).toBeInTheDocument();
    expect(screen.queryByText(/git history of/)).toBeNull();
  });
});
