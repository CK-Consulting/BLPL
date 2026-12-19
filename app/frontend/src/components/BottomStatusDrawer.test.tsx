import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./Preflight", () => ({
  Preflight: ({ projectId, board }: { projectId: string; board: string | null }) => (
    <div>preflight-drawer {projectId} {board ?? "none"}</div>
  ),
}));
vi.mock("./RunHistory", () => ({
  RunHistory: ({ projectId }: { projectId: string }) => <div>logs-drawer {projectId}</div>,
}));

import { BottomStatusDrawer } from "./BottomStatusDrawer";

describe("BottomStatusDrawer", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("starts collapsed and expands to show Pipeline logs or Preflight diagnostics", async () => {
    const user = userEvent.setup();
    const onPreflight = vi.fn();
    const onReports = vi.fn();
    render(
      <BottomStatusDrawer
        projectId="demo"
        board="core"
        reloadToken={0}
        onOpenPreflightTab={onPreflight}
        onOpenReportsTab={onReports}
      />,
    );

    expect(screen.queryByText(/preflight-drawer/)).toBeNull();
    expect(screen.queryByText(/logs-drawer/)).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Pipeline logs" }));
    expect(screen.getByText("logs-drawer demo")).toBeInTheDocument();
    expect(localStorage.getItem("blpl.bottomDrawerOpen")).toBe("1");

    await user.click(screen.getByRole("tab", { name: "Preflight diagnostics" }));
    expect(screen.getByText("preflight-drawer demo core")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Full Preflight/i }));
    expect(onPreflight).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Collapse status drawer" }));
    expect(screen.queryByText(/preflight-drawer/)).toBeNull();
    expect(localStorage.getItem("blpl.bottomDrawerOpen")).toBe("0");
  });
});
