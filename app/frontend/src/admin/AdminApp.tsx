import { ClerkLoaded, ClerkLoading, Show, SignIn, UserButton, useAuth } from "@clerk/react";
import { useEffect, useState } from "react";
import {
  AdminState,
  getJSON,
  postJSON,
  setAdminEnterHandler,
  setLockedHandler,
  setTokenGetter,
} from "../api";
import { Logo } from "../components/Logo";
import { NetworkAccess } from "../components/NetworkAccess";
import { ThemeSwitcher } from "../components/ThemeSwitcher";
import { enterAdminWithPasskey, passkeysAvailable } from "../passkey";
import { Configuration } from "./Configuration";
import { History } from "./History";
import { Overview } from "./Overview";
import { Roles } from "./Roles";

/**
 * The admin interface.
 *
 * Three things have to be true to be in here, and each has its own screen
 * when it is not. You are signed in (Clerk, shared with the workspace). Your
 * account administers this installation (a role; anyone else is told there is
 * nothing here, which is also what the server tells them). And you have just
 * proved it is you, with a passkey, for this visit: the door. Unlocking the
 * workspace does not open it and opening it does not unlock the workspace.
 */

const PAGES = [
  { id: "overview", label: "Overview", hint: "What this installation is and what it is doing" },
  { id: "roles", label: "Users and roles", hint: "Who has an account and who administers" },
  { id: "network", label: "Network access", hint: "The hosts every run may reach" },
  { id: "config", label: "Configuration", hint: "The settings in force and where each came from" },
  { id: "history", label: "History", hint: "Every change made from here, with its diff" },
] as const;
type PageId = (typeof PAGES)[number]["id"];

type Door =
  | { at: "checking" }
  | { at: "nothing-here" }
  | { at: "unreachable"; why: string }
  | { at: "closed"; state: AdminState }
  | { at: "open"; state: AdminState };

export function AdminApp() {
  const { isSignedIn, getToken } = useAuth();
  const [door, setDoor] = useState<Door>({ at: "checking" });

  const check = () =>
    getJSON<AdminState>("/api/admin/auth/state")
      .then((state) => setDoor({ at: state.entered ? "open" : "closed", state }))
      .catch((e) => {
        const message = String((e as Error).message);
        // The server answers a non-admin exactly as it answers a path that
        // does not exist, so that is all this page can say too.
        if (/not found/i.test(message)) setDoor({ at: "nothing-here" });
        else setDoor({ at: "unreachable", why: message });
      });

  useEffect(() => {
    setTokenGetter(() => getToken());
    setLockedHandler(() => setDoor({ at: "checking" }));
    // A request found the door shut: idle too long, or the server restarted.
    setAdminEnterHandler(() => void check());
  }, [getToken]);

  useEffect(() => {
    if (isSignedIn) void check();
  }, [isSignedIn]);

  return (
    <>
      <ClerkLoading>
        <div className="gate">Checking…</div>
      </ClerkLoading>
      <ClerkLoaded>
        <Show when="signed-out">
          <div className="gate gate-column">
            <Logo size={64} withText />
            <p className="gate-sub">Sign in to reach the admin interface.</p>
            <SignIn />
          </div>
        </Show>
        <Show when="signed-in">
          {door.at === "checking" && <div className="gate">Checking…</div>}
          {door.at === "nothing-here" && (
            <Card>
              <p className="gate-sub">There is nothing here for this account.</p>
              <a className="gate-sso" href="/">Go to the workspace</a>
            </Card>
          )}
          {door.at === "unreachable" && (
            <Card>
              <p className="gate-sub">The admin interface could not be reached.</p>
              <div className="gate-error">{door.why}</div>
              <button onClick={() => void check()}>Try again</button>
              <a className="gate-sso" href="/">Go to the workspace</a>
            </Card>
          )}
          {door.at === "closed" && <Enter state={door.state} onEntered={() => void check()} />}
          {door.at === "open" && <Shell state={door.state} onLeft={() => void check()} />}
        </Show>
      </ClerkLoaded>
    </>
  );
}

function Card({ children }: { children: React.ReactNode }) {
  return (
    <div className="gate">
      <div className="gate-card">
        <Logo size={48} withText />
        {children}
      </div>
    </div>
  );
}

/** The door. One button, because there is one way in. */
export function Enter({ state, onEntered }: { state: AdminState; onEntered: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const enter = async () => {
    setBusy(true);
    setError(null);
    try {
      await enterAdminWithPasskey();
      onEntered();
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <h1>Admin interface</h1>
      <p className="gate-sub">
        Signed in as <span className="mono">{state.email}</span>. Entering takes your passkey,
        every time, and it closes again after {state.idle_minutes} minutes without use.
      </p>
      {!state.has_passkey ? (
        <div className="gate-error">
          This account has no passkey, and a passkey is the only way in. Add one in the workspace
          under Account settings, Security, then come back.
        </div>
      ) : !passkeysAvailable() ? (
        <div className="gate-error">This browser cannot use passkeys.</div>
      ) : (
        <button onClick={enter} disabled={busy} title="Prove it is you with your passkey">
          {busy ? "Waiting for your passkey…" : "Enter with passkey"}
        </button>
      )}
      {error && <div className="gate-error" role="alert">{error}</div>}
      <a className="gate-sso" href="/">Go to the workspace instead</a>
    </Card>
  );
}

function Shell({ state, onLeft }: { state: AdminState; onLeft: () => void }) {
  const [page, setPage] = useState<PageId>("overview");
  const [error, setError] = useState<string | null>(null);

  const leave = async () => {
    await postJSON("/api/admin/auth/leave").catch(() => undefined);
    onLeft();
  };

  return (
    <div className="admin">
      <header className="admin-head">
        <Logo size={28} withText />
        <strong>Admin</strong>
        <span className="chip" title={`May change: ${state.privileges.join(", ") || "nothing"}`}>
          {state.role === "super_admin" ? "super admin" : "admin"}
        </span>
        <nav className="seg small" aria-label="Admin pages">
          {PAGES.map((p) => (
            <button
              key={p.id}
              className={page === p.id ? "on" : ""}
              aria-current={page === p.id ? "page" : undefined}
              title={p.hint}
              onClick={() => {
                setError(null);
                setPage(p.id);
              }}
            >
              {p.label}
            </button>
          ))}
        </nav>
        <span className="spacer" />
        <ThemeSwitcher compact />
        <a className="link" href="/" title="Leave this page open and go to the workspace">
          Workspace
        </a>
        <button className="link" onClick={leave} title="Close the admin interface for this session">
          Leave admin
        </button>
        <UserButton />
      </header>
      {error && (
        <div className="modal-notice error" role="alert">
          <span>{error}</span>
          <span className="spacer" />
          <button className="link" onClick={() => setError(null)} title="Dismiss">
            ×
          </button>
        </div>
      )}
      <main className="admin-body">
        {page === "overview" && <Overview onError={setError} />}
        {page === "roles" && <Roles me={state} onError={setError} />}
        {page === "network" && (
          <>
            {!state.privileges.includes("network") && <ReadOnly category="network" />}
            <NetworkAccess onError={setError} />
          </>
        )}
        {page === "config" && <Configuration me={state} onError={setError} />}
        {page === "history" && <History onError={setError} />}
      </main>
    </div>
  );
}

/** Said before anything is tried, as the project picker does for a project
 *  you cannot write to. */
export function ReadOnly({ category }: { category: string }) {
  return (
    <p className="muted admin-readonly">
      You can read this. Changing it needs the <span className="mono">{category}</span> privilege,
      which the super admin can grant you.
    </p>
  );
}
