import { useEffect, useState } from "react";
import {
  PROJECT_PRIVILEGES,
  ProjectMembers,
  ProjectPrivilege,
  del,
  getJSON,
  postJSON,
  putJSON,
} from "../api";

/**
 * Who else can open this project, and what each of them may do in it.
 *
 * Shown to every member, not only the owner — you are entitled to know who can
 * read what you are working on. Only the owner gets the controls, which matches
 * what the server enforces rather than hiding a button that would 403 anyway.
 *
 * Being on a project is being able to read it. Everything else is a separate
 * tick, off until the creator turns it on, so nobody is handed more than was
 * meant by a default.
 */

const PRIVILEGE_LABELS: Record<ProjectPrivilege, { label: string; title: string }> = {
  write: {
    label: "Write",
    title: "Change files, commit and push, start runs, and use the chat assistant",
  },
  archive: { label: "Archive", title: "Send the project to the archive" },
  delete: { label: "Delete", title: "Delete the project" },
  settings: {
    label: "Settings",
    title: "Change the project's remote, push policy, idle limit and library sharing",
  },
};

/** The four ticks. Read-only when there is no onChange: a collaborator sees
 *  what everyone has, and only the creator can change it. */
function Privileges({
  who,
  value,
  onChange,
  busy = false,
}: {
  who: string;
  value: ProjectPrivilege[];
  onChange?: (next: ProjectPrivilege[]) => void;
  busy?: boolean;
}) {
  return (
    <span className="privileges" role="group" aria-label={`What ${who} may do`}>
      <span className="chip" title="Everyone on a project can read it">Read</span>
      {PROJECT_PRIVILEGES.map((p) => (
        <label key={p} className="privilege" title={PRIVILEGE_LABELS[p].title}>
          <input
            type="checkbox"
            checked={value.includes(p)}
            disabled={!onChange || busy}
            aria-label={`${PRIVILEGE_LABELS[p].label} for ${who}`}
            onChange={(e) =>
              onChange?.(
                PROJECT_PRIVILEGES.filter((q) => (q === p ? e.target.checked : value.includes(q))),
              )
            }
          />
          {PRIVILEGE_LABELS[p].label}
        </label>
      ))}
    </span>
  );
}

export function Sharing({ projectId }: { projectId: string }) {
  const [data, setData] = useState<ProjectMembers | null>(null);
  const [email, setEmail] = useState("");
  // What the next invitation will grant. Starts empty: read-only is the
  // baseline, and anything more is something the creator chose.
  const [granting, setGranting] = useState<ProjectPrivilege[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The address the server said has no account, and the re-typed confirmation.
  // Deliberately a separate field: re-typing is the point, so pre-filling it
  // would turn a decision into a click-through.
  const [needsAccount, setNeedsAccount] = useState<string | null>(null);
  const [confirmEmail, setConfirmEmail] = useState("");

  const refresh = () =>
    getJSON<ProjectMembers>(`/api/projects/${projectId}/members`)
      .then(setData)
      .catch((e) => setError((e as Error).message));

  useEffect(() => {
    setError(null);
    refresh();
  }, [projectId]);

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await postJSON(`/api/projects/${projectId}/members`, { email, privileges: granting });
      setEmail("");
      setGranting([]);
      await refresh();
    } catch (err) {
      const message = (err as Error).message;
      // The server refuses an unknown address rather than quietly taking the
      // weaker path, so this is the branch into the confirmation screen.
      if (message.includes("no account here yet")) {
        setNeedsAccount(email.trim().toLowerCase());
        setConfirmEmail("");
      } else {
        setError(message);
      }
    } finally {
      setBusy(false);
    }
  };

  const sendToNewAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      await postJSON(`/api/projects/${projectId}/members`, {
        email: confirmEmail,
        confirmed_new_account: true,
        privileges: granting,
      });
      setNeedsAccount(null);
      setEmail("");
      setGranting([]);
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (invitationId: number) => {
    setError(null);
    try {
      await del(`/api/projects/${projectId}/invitations/${invitationId}`);
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  // Whose ticks are being saved. Each save sends the whole set, worked out
  // from what is on screen, so a second tick made before the first has come
  // back would be worked out from stale ticks and undo it. Their row waits.
  const [saving, setSaving] = useState<number | null>(null);

  const regrant = async (userId: number, privileges: ProjectPrivilege[]) => {
    setError(null);
    setSaving(userId);
    try {
      await putJSON(`/api/projects/${projectId}/members/${userId}`, { privileges });
    } catch (err) {
      setError((err as Error).message);
    }
    // Either way: on a refusal the ticks must go back to what the server holds.
    await refresh();
    setSaving(null);
  };

  const remove = async (userId: number) => {
    setError(null);
    try {
      await del(`/api/projects/${projectId}/members/${userId}`);
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  if (!data) return <section>{error ?? "Loading…"}</section>;

  if (needsAccount !== null) {
    return (
      <section className="invite-confirm">
        <h3>That address has no account here</h3>
        <p>
          The email address you entered does not have an account on this system.{" "}
          <strong>Please enter the email address again.</strong> After you press{" "}
          <strong>Send invitation</strong>, the invited person will get an email with a secure
          link and directions on how to register and accept the project invitation.
        </p>
        <p className="invite-warn">
          It is important to note that <strong>ANYONE WHO HAS THE LINK CAN USE IT</strong>, but
          account creation will be limited to that specific email address, because they will have
          to enter a verification code to register.{" "}
          <strong>THE LINK WILL BE ACTIVE FOR 24 HOURS ONLY</strong>, so it is a good idea to let
          the invited person know to accept it.
        </p>
        <form className="row" onSubmit={sendToNewAccount}>
          <input
            type="email"
            autoFocus
            placeholder="type the email address again"
            aria-label="Confirm email address"
            title="Type the address again, so a typo does not send a working link to a stranger"
            value={confirmEmail}
            onChange={(e) => setConfirmEmail(e.target.value)}
          />
          <button
            type="submit"
            disabled={busy || confirmEmail.trim().toLowerCase() !== needsAccount}
            title="Email a one-time link, valid for 24 hours"
          >
            {busy ? "Sending…" : "Send invitation"}
          </button>
        </form>
        {confirmEmail && confirmEmail.trim().toLowerCase() !== needsAccount && (
          <div className="gate-hint">
            That does not match <span className="mono">{needsAccount}</span>.
          </div>
        )}
        {error && <div className="gate-error">{error}</div>}
        <button className="link" title="Back to the member list without sending anything" onClick={() => setNeedsAccount(null)}>
          ← Back
        </button>
      </section>
    );
  }

  return (
    <section>
      <h3>Who can open this</h3>
      <p className="muted">
        {data.owned_by_me
          ? "You created this project. Anyone you add can read it; tick what else each collaborator may do."
          : "This project was shared with you. Only its creator can change who has access and what they may do."}
      </p>

      <ul className="member-list">
        {data.members.map((m) => (
          <li key={m.id}>
            <span className="mono">{m.email || `user ${m.id}`}</span>
            {m.role === "owner" ? (
              <span className="badge ok" title="Has every privilege, always">creator</span>
            ) : (
              <span className="chip">collaborator</span>
            )}
            {m.is_you && <span className="chip">you</span>}
            <span className="spacer" />
            {m.role !== "owner" && (
              <Privileges
                who={m.email || `user ${m.id}`}
                value={m.privileges}
                onChange={data.owned_by_me ? (next) => regrant(m.id, next) : undefined}
                busy={saving !== null}
              />
            )}
            {/* The owner's row has no remove control: a project with no owner
                has nobody who can share it, delete it, or grant access, so the
                server refuses it and offering the button would only mislead. */}
            {data.owned_by_me && m.role !== "owner" && (
              <button
                className="link"
                title="Stop their future access. It cannot take back what they have already seen."
                onClick={() => remove(m.id)}
              >
                Remove
              </button>
            )}
          </li>
        ))}
      </ul>

      {data.invited.length > 0 && (
        <>
          <h3>Invited, not yet accepted</h3>
          <ul className="member-list">
            {data.invited.map((inv) => (
              <li key={inv.id}>
                <span className="mono">{inv.email}</span>
                <span className="chip">pending</span>
                <span className="spacer" />
                <Privileges who={inv.email} value={inv.privileges} />
                {data.owned_by_me && (
                  <button className="link" title="Cancel the invitation; the link stops working" onClick={() => revoke(inv.id)}>
                    Withdraw
                  </button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}

      {data.owned_by_me && (
        <form className="row" onSubmit={add}>
          <input
            type="email"
            placeholder="their sign-in email"
            aria-label="Their sign-in email"
            title="The address they sign in with. With no account here yet, you get a 24-hour invitation link instead."
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
          <button type="submit" disabled={busy || !email} title="Give this person access to the project">
            {busy ? "…" : "Share"}
          </button>
        </form>
      )}
      {data.owned_by_me && (
        <div className="row">
          <span className="muted">They will be able to:</span>
          <Privileges who="the person you invite" value={granting} onChange={setGranting} />
        </div>
      )}
      {data.owned_by_me && (
        <div className="gate-hint">
          They must have signed in here at least once, and they have to accept before they get
          access. An invitation to an address nobody holds would attach to whoever claims it later.
        </div>
      )}
      {error && <div className="gate-error">{error}</div>}
    </section>
  );
}
