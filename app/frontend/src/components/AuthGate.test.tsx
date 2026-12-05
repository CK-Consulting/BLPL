import userEvent from "@testing-library/user-event";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getJSON = vi.hoisted(() => vi.fn());
vi.mock("../api", async (original) => ({
  ...(await original<typeof import("../api")>()),
  getJSON,
}));
vi.mock("@clerk/react", () => ({
  ClerkLoaded: ({ children }: { children: React.ReactNode }) => children,
  ClerkLoading: () => null,
  Show: ({ when, children }: { when: string; children: React.ReactNode }) =>
    when === "signed-in" ? children : null,
  SignIn: () => null,
  UserButton: () => null,
  useAuth: () => ({ isSignedIn: true, getToken: async () => "t" }),
}));
vi.mock("./UnlockScreen", () => ({ UnlockScreen: () => <div>unlock screen</div> }));

import { AuthGate } from "./AuthGate";

function serve({ admin, unlocked }: { admin: boolean; unlocked: boolean }) {
  getJSON.mockImplementation(async (path: string) => {
    if (path === "/api/auth/config") return { clerk_configured: true };
    if (path === "/api/onboarding") return { complete: true };
    if (path === "/api/auth/lock-state") return { unlocked };
    if (path === "/api/admin/auth/state") {
      if (!admin) throw new Error("Not Found");
      return { role: "admin", entered: false };
    }
    return {};
  });
}

describe("after signing in", () => {
  beforeEach(() => getJSON.mockReset());

  it("asks an administrator where they are going before asking them to unlock", async () => {
    serve({ admin: true, unlocked: false });
    render(<AuthGate>the workspace</AuthGate>);

    expect(await screen.findByRole("button", { name: "Admin interface" })).toBeTruthy();
    expect(screen.queryByText("unlock screen")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Workspace" }));
    expect(await screen.findByText("unlock screen")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Admin interface" })).toBeNull();
  });

  it("takes anyone else straight to the unlock screen", async () => {
    serve({ admin: false, unlocked: false });
    render(<AuthGate>the workspace</AuthGate>);

    expect(await screen.findByText("unlock screen")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Admin interface" })).toBeNull();
  });

  it("does not stand between an administrator and a workspace that is already unlocked", async () => {
    serve({ admin: true, unlocked: true });
    render(<AuthGate>the workspace</AuthGate>);

    expect(await screen.findByText("the workspace")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Admin interface" })).toBeNull();
  });
});
