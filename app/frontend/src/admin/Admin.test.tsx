import userEvent from "@testing-library/user-event";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  getJSON: vi.fn(),
  postJSON: vi.fn(),
  putJSON: vi.fn(),
  del: vi.fn(),
  setTokenGetter: vi.fn(),
  setLockedHandler: vi.fn(),
  setAdminEnterHandler: vi.fn(),
}));
vi.mock("../api", () => api);
const passkey = vi.hoisted(() => ({
  enterAdminWithPasskey: vi.fn(),
  passkeysAvailable: vi.fn(() => true),
}));
vi.mock("../passkey", () => passkey);
// The door and the pages are tested here; signing in is Clerk's.
vi.mock("@clerk/react", () => ({
  ClerkLoaded: ({ children }: { children: React.ReactNode }) => children,
  ClerkLoading: () => null,
  Show: ({ when, children }: { when: string; children: React.ReactNode }) =>
    when === "signed-in" ? children : null,
  SignIn: () => null,
  UserButton: () => null,
  useAuth: () => ({ isSignedIn: true, getToken: async () => "t" }),
}));

import { AdminState } from "../api";
import { AdminApp, Enter } from "./AdminApp";
import { Configuration } from "./Configuration";
import { History, lineKind } from "./History";
import { Overview } from "./Overview";
import { Roles } from "./Roles";

const me = (over: Partial<AdminState> = {}): AdminState => ({
  email: "boss@example.com",
  role: "super_admin",
  privileges: ["network", "storage", "llm", "sandbox", "quarantine"],
  entered: false,
  has_passkey: true,
  idle_minutes: 15,
  ...over,
});

const USERS = {
  users: [
    { id: 1, email: "boss@example.com", created_at: "", last_seen_at: "", onboarded: true, projects: 8, role: "super_admin", privileges: ["network", "storage", "llm", "sandbox", "quarantine"] },
    { id: 2, email: "ada@example.com", created_at: "", last_seen_at: "", onboarded: true, projects: 1, role: "admin", privileges: ["network"] },
    { id: 3, email: "bob@example.com", created_at: "", last_seen_at: "", onboarded: true, projects: 0, role: null, privileges: [] },
  ],
};
const ROLES = {
  super_admin: "boss@example.com",
  categories: ["network", "storage", "llm", "sandbox", "quarantine"],
  admins: [{ id: 2, email: "ada@example.com", role: "admin", privileges: ["network"], granted: true, from_environment: false }],
  events: [{ by: "boss@example.com", who: "ada@example.com", action: "granted", detail: "read, network", at: "" }],
};

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  passkey.enterAdminWithPasskey.mockReset();
  passkey.passkeysAvailable.mockReturnValue(true);
});

describe("the door", () => {
  it("tells someone who does not administer that there is nothing here", async () => {
    api.getJSON.mockRejectedValue(new Error("Not Found"));
    render(<AdminApp />);
    expect(await screen.findByText("There is nothing here for this account.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Enter with passkey" })).toBeNull();
  });

  it("asks an admin for a passkey before showing anything", async () => {
    api.getJSON.mockImplementation(async (path: string) => {
      if (path === "/api/admin/auth/state") return me();
      throw new Error(`asked for ${path} before entering`);
    });
    render(<AdminApp />);
    expect(await screen.findByRole("button", { name: "Enter with passkey" })).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Admin pages" })).toBeNull();
  });

  it("opens after the touch and shows the pages", async () => {
    let entered = false;
    passkey.enterAdminWithPasskey.mockImplementation(async () => {
      entered = true;
    });
    api.getJSON.mockImplementation(async (path: string) => {
      if (path === "/api/admin/auth/state") return me({ entered });
      return { version: "0.5.0", schema: "0026", accounts: 3, invited: 0, projects: 8, sealed: 4, open_workspaces: 4, runs: {}, disk: null, services: {} };
    });
    render(<AdminApp />);
    await userEvent.click(await screen.findByRole("button", { name: "Enter with passkey" }));
    expect(await screen.findByRole("navigation", { name: "Admin pages" })).toBeTruthy();
    expect(screen.getByText("super admin")).toBeTruthy();
    // The admin page is themed with the workspace and can change the theme.
    expect(screen.getByRole("button", { name: /Color scheme:/i })).toBeTruthy();
  });

  it("says where to add a passkey when the account has none", () => {
    render(<Enter state={me({ has_passkey: false })} onEntered={() => {}} />);
    expect(screen.getByText(/has no passkey, and a passkey is the only way in/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Enter with passkey" })).toBeNull();
  });

  it("shows why the touch was refused and stays shut", async () => {
    passkey.enterAdminWithPasskey.mockRejectedValue(new Error("that passkey could not be verified"));
    const onEntered = vi.fn();
    render(<Enter state={me()} onEntered={onEntered} />);
    await userEvent.click(screen.getByRole("button", { name: "Enter with passkey" }));
    expect((await screen.findByRole("alert")).textContent).toContain("could not be verified");
    expect(onEntered).not.toHaveBeenCalled();
  });
});

describe("users and roles", () => {
  const serve = () =>
    api.getJSON.mockImplementation(async (path: string) =>
      path === "/api/admin/users" ? USERS : ROLES,
    );

  it("lets the super admin make an admin, read-only to start with", async () => {
    serve();
    api.putJSON.mockResolvedValue({ ok: true });
    render(<Roles me={me({ entered: true })} onError={() => {}} />);
    await screen.findByText("bob@example.com");

    const makes = screen.getAllByRole("button", { name: "Make admin" });
    expect(makes.length).toBe(1);
    await userEvent.click(makes[0]);
    expect(api.putJSON).toHaveBeenCalledWith("/api/admin/roles/3", { privileges: [] });
  });

  it("sends an admin's whole set when one category is ticked", async () => {
    serve();
    api.putJSON.mockResolvedValue({ ok: true });
    render(<Roles me={me({ entered: true })} onError={() => {}} />);
    await userEvent.click(await screen.findByRole("checkbox", { name: "storage for ada@example.com" }));
    expect(api.putJSON).toHaveBeenCalledWith("/api/admin/roles/2", {
      privileges: ["network", "storage"],
    });
  });

  it("gives the super admin's own row no controls", async () => {
    serve();
    render(<Roles me={me({ entered: true })} onError={() => {}} />);
    await screen.findByText("bob@example.com");
    expect(screen.queryByRole("checkbox", { name: "network for boss@example.com" })).toBeNull();
    expect(screen.getByText("everything")).toBeTruthy();
  });

  it("shows an admin who is not the super admin the roles without controls", async () => {
    serve();
    render(<Roles me={me({ role: "admin", privileges: ["network"], entered: true })} onError={() => {}} />);
    const box = (await screen.findByRole("checkbox", { name: "network for ada@example.com" })) as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect(box.disabled).toBe(true);
    expect(screen.queryByRole("button", { name: "Make admin" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove admin" })).toBeNull();
    // Someone who is not an admin has no ticks to read.
    expect(screen.queryByRole("checkbox", { name: "network for bob@example.com" })).toBeNull();
  });

  it("removes an admin and reports a refusal", async () => {
    serve();
    api.del.mockRejectedValue(new Error("only the super admin can do that"));
    const onError = vi.fn();
    render(<Roles me={me({ entered: true })} onError={onError} />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove admin" }));
    expect(api.del).toHaveBeenCalledWith("/api/admin/roles/2");
    await waitFor(() => expect(onError).toHaveBeenCalledWith("only the super admin can do that"));
  });
});

describe("overview and configuration", () => {
  it("says unknown, not zero, for what the server could not read", async () => {
    api.getJSON.mockResolvedValue({
      version: "0.5.0", schema: null, accounts: 3, invited: 0, projects: null, sealed: null,
      open_workspaces: 4, runs: null, disk: null,
      services: { sign_in: true, mail: false, blob_storage: null },
    });
    render(<Overview onError={() => {}} />);
    expect(await screen.findByText("unknown, of which unknown sealed")).toBeTruthy();
    expect(screen.getByText("no invitation email is sent")).toBeTruthy();
    expect(screen.getAllByText("configured").length).toBe(1);
  });

  it("groups settings and marks a default as one", async () => {
    api.getJSON.mockResolvedValue({
      categories: ["network", "storage", "access"],
      settings: [
        { name: "BLPL_UPLOAD_MAX_MB", category: "storage", about: "Largest upload.", value: "250", source: "environment", applies: "restart" },
        { name: "BLPL_FETCH_MAX_MB", category: "storage", about: "Largest fetch.", value: "50", source: "default", applies: "restart" },
        { name: "BLPL_SUPER_ADMIN", category: "access", about: "The super admin.", value: "", source: "default", applies: "restart" },
      ],
    });
    render(<Configuration me={me({ entered: true })} onError={() => {}} />);
    expect(await screen.findByText("Uploads and storage")).toBeTruthy();
    expect(screen.getByText("250")).toBeTruthy();
    expect(screen.getAllByText("default").length).toBe(1);
    expect(screen.getByText("not set")).toBeTruthy();
    // A category with nothing in it is not drawn as an empty heading.
    expect(screen.queryByText("Network")).toBeNull();
  });
});

describe("changing a live setting", () => {
  const LIVE = {
    name: "BLPL_UPLOAD_MAX_MB", category: "storage", about: "Largest upload.", value: "100",
    source: "default", applies: "now", min: 1, max: 500, deployment_value: "100",
  };
  const serve = (row: object) =>
    api.getJSON.mockResolvedValue({ categories: ["storage", "access"], settings: [row] });

  it("saves a new value and reads the page again", async () => {
    serve(LIVE);
    api.putJSON.mockResolvedValue({ ok: true, changed: true });
    render(<Configuration me={me({ entered: true })} onError={() => {}} />);
    const box = await screen.findByRole("spinbutton", { name: "BLPL_UPLOAD_MAX_MB, 1 to 500" });
    // Nothing to save until it differs.
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.clear(box);
    await userEvent.type(box, "250");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(api.putJSON).toHaveBeenCalledWith("/api/admin/config/BLPL_UPLOAD_MAX_MB", { value: 250 });
    await waitFor(() => expect(api.getJSON).toHaveBeenCalledTimes(2));
  });

  it("will not send a value out of range", async () => {
    serve(LIVE);
    render(<Configuration me={me({ entered: true })} onError={() => {}} />);
    const box = await screen.findByRole("spinbutton", { name: "BLPL_UPLOAD_MAX_MB, 1 to 500" });
    await userEvent.clear(box);
    await userEvent.type(box, "501");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(api.putJSON).not.toHaveBeenCalled();
  });

  it("offers the way back only for a value set here", async () => {
    serve({ ...LIVE, value: "250", source: "admin" });
    api.putJSON.mockResolvedValue({ ok: true, changed: true });
    render(<Configuration me={me({ entered: true })} onError={() => {}} />);
    expect(await screen.findByText("set here")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Use the deployment's value" }));
    expect(api.putJSON).toHaveBeenCalledWith("/api/admin/config/BLPL_UPLOAD_MAX_MB", { value: null });
  });

  it("gives an admin without the category the value and no field", async () => {
    serve(LIVE);
    render(
      <Configuration me={me({ role: "admin", privileges: ["network"], entered: true })} onError={() => {}} />,
    );
    expect(await screen.findByText("changeable")).toBeTruthy();
    expect(screen.queryByRole("spinbutton")).toBeNull();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });
});

describe("history", () => {
  const COMMIT = {
    sha: "abc1234def", by: "boss@example.com", at: "", summary: "BLPL_UPLOAD_MAX_MB: 100 to 250",
    made_here: true, files: ["settings.json"],
  };

  it("lists changes and shows a diff when one is opened", async () => {
    api.getJSON.mockImplementation(async (path: string) =>
      path === "/api/admin/history"
        ? { commits: [COMMIT, { ...COMMIT, sha: "ffff000aaa", summary: "pulled in", made_here: false }],
            files: [{ name: "settings.json", text: "{}" }] }
        : { diff: "@@ -1 +1 @@\n-old\n+new" },
    );
    render(<History onError={() => {}} />);
    await userEvent.click(await screen.findByRole("button", { name: /BLPL_UPLOAD_MAX_MB: 100 to 250/ }));
    expect(api.getJSON).toHaveBeenCalledWith("/api/admin/history/abc1234def");
    expect((await screen.findByText("+new")).className).toContain("add-line");
    expect(screen.getByText("-old").className).toContain("del-line");
    // A commit that did not come from this interface is marked as such.
    expect(screen.getAllByText("from outside").length).toBe(1);
    expect(screen.getByText("settings.json")).toBeTruthy();
  });

  it("says so when nothing has been changed", async () => {
    api.getJSON.mockResolvedValue({ commits: [], files: [] });
    render(<History onError={() => {}} />);
    expect(await screen.findByText("Nothing has been changed from here yet.")).toBeTruthy();
    expect(screen.queryByText("As it stands")).toBeNull();
  });

  it("tells a file header from a removed line", () => {
    expect(lineKind("--- a/settings.json")).toBe("meta");
    expect(lineKind("-  x")).toBe("del-line");
    expect(lineKind("@@ -1 +1 @@")).toBe("hunk");
  });
});

