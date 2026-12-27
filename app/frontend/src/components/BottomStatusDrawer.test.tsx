import userEvent from "@testing-library/user-event";
import { fireEvent, render, screen } from "@testing-library/react";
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

  it("offers the view that is open in a browser tab of its own", async () => {
    const user = userEvent.setup();
    render(
      <BottomStatusDrawer
        projectId="demo"
        board="core"
        reloadToken={0}
        onOpenPreflightTab={() => {}}
        onOpenReportsTab={() => {}}
      />,
    );
    // Closed, there is no view to open elsewhere.
    expect(screen.queryByRole("link", { name: "Open this status view in a separate tab" })).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Preflight diagnostics" }));
    const link = screen.getByRole("link", { name: "Open this status view in a separate tab" });
    expect(link.getAttribute("href")).toBe("/view/demo/preflight?board=core");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(link.getAttribute("title")).toBeTruthy();

    await user.click(screen.getByRole("tab", { name: "Pipeline logs" }));
    expect(screen.getByRole("link", { name: "Open this status view in a separate tab" }).getAttribute("href")).toBe(
      "/view/demo/runs",
    );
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

  it("does not mount a second copy of a view that is already on screen", async () => {
    const user = userEvent.setup();
    const props = { projectId: "demo", board: "core", reloadToken: 0, onOpenPreflightTab: () => {}, onOpenReportsTab: () => {} };
    const { rerender } = render(<BottomStatusDrawer {...props} preflightShowing />);
    await user.click(screen.getByRole("tab", { name: "Preflight diagnostics" }));
    expect(screen.queryByText(/preflight-drawer/)).toBeNull();
    expect(screen.getByText("Preflight is open in the tab above.")).toBeInTheDocument();
    // Leave the Preflight tab and the drawer's copy is the only one: shown.
    rerender(<BottomStatusDrawer {...props} />);
    expect(screen.getByText("preflight-drawer demo core")).toBeInTheDocument();

    rerender(<BottomStatusDrawer {...props} runsShowing />);
    await user.click(screen.getByRole("tab", { name: "Pipeline logs" }));
    expect(screen.queryByText(/logs-drawer/)).toBeNull();
    expect(screen.getByText("Run history is open in the tab above.")).toBeInTheDocument();
  });

  it("is resized from a grip on its top edge, by drag or keyboard, and remembers the height", async () => {
    const user = userEvent.setup();
    const props = { projectId: "demo", board: "core", reloadToken: 0, onOpenPreflightTab: () => {}, onOpenReportsTab: () => {} };
    const { container, unmount } = render(<BottomStatusDrawer {...props} />);
    // Collapsed, there is nothing to resize.
    expect(screen.queryByRole("separator")).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Pipeline logs" }));
    const grip = screen.getByRole("separator", { name: "Resize the status area" });
    const body = () => container.querySelector(".bottom-drawer-body") as HTMLElement;
    expect(body().style.height).toBe("185px");

    // It grows upward: dragging the grip 100px up the window adds 100px.
    fireEvent.mouseDown(grip, { clientY: 500 });
    fireEvent.mouseMove(window, { clientY: 400 });
    fireEvent.mouseUp(window);
    expect(body().style.height).toBe("285px");
    expect(localStorage.getItem("blpl.bottomDrawerHeight")).toBe("285");

    fireEvent.keyDown(grip, { key: "ArrowDown" });
    expect(body().style.height).toBe("261px");

    // A reload opens it at the height it was left at.
    unmount();
    const again = render(<BottomStatusDrawer {...props} />);
    expect((again.container.querySelector(".bottom-drawer-body") as HTMLElement).style.height).toBe("261px");

    fireEvent.doubleClick(screen.getByRole("separator", { name: "Resize the status area" }));
    expect((again.container.querySelector(".bottom-drawer-body") as HTMLElement).style.height).toBe("185px");
  });
});
