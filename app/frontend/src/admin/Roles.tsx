import { useEffect, useState } from "react";
import { AdminRoles, AdminState, AdminUser, del, getJSON, putJSON } from "../api";
import { stamp } from "../time";

/**
 * Who has an account, who administers, and what each admin may change.
 *
 * Any admin can read this: who else can change the server is something an
 * administrator is entitled to know. Only the super admin gets the controls,
 * which is what the server enforces. The super admin's own row has none:
 * that account is named in the deployment's environment, not here.
 */

export function Roles({ me, onError }: { me: AdminState; onError: (m: string) => void }) {
  const [roles, setRoles] = useState<AdminRoles | null>(null);
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  // Whose ticks are being saved. Each save sends the whole set worked out
  // from the ticks on screen, so a second tick made before the first came
  // back would undo it (the same trap as a project's collaborators).
  const [saving, setSaving] = useState(false);

  const refresh = () =>
    Promise.all([
      getJSON<AdminRoles>("/api/admin/roles"),
      getJSON<{ users: AdminUser[] }>("/api/admin/users"),
    ])
      .then(([r, u]) => {
        setRoles(r);
        setUsers(u.users);
      })
      .catch((e) => onError(String((e as Error).message)));
  useEffect(() => {
    refresh();
  }, []);

  if (!roles || !users) return <p className="muted">Loading…</p>;

  const boss = me.role === "super_admin";
  const grantedIds = new Set(roles.admins.filter((a) => a.granted).map((a) => a.id));
  const fromEnv = new Set(roles.admins.filter((a) => a.from_environment).map((a) => a.id));

  const change = async (action: () => Promise<unknown>) => {
    setSaving(true);
    try {
      await action();
    } catch (e) {
      onError(String((e as Error).message));
    }
    await refresh();
    setSaving(false);
  };
  const set = (u: AdminUser, privileges: string[]) =>
    change(() => putJSON(`/api/admin/roles/${u.id}`, { privileges }));
  const remove = (u: AdminUser) => change(() => del(`/api/admin/roles/${u.id}`));

  return (
    <section>
      <p className="muted">
        The super admin is <span className="mono">{roles.super_admin ?? "not set"}</span>, named by{" "}
        <span className="mono">BLPL_SUPER_ADMIN</span> in the server's environment.{" "}
        {boss
          ? "Make an account an admin to let it read this interface, then tick what it may change."
          : "Only the super admin can change who administers."}
      </p>
      <table className="admin-table admin-users">
        <thead>
          <tr>
            <th>Account</th>
            <th>Role</th>
            <th>May change</th>
            <th>Projects</th>
            <th>Last seen</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {users.map((u) => {
            const granted = grantedIds.has(u.id);
            // Editable only where there is a granted row to edit, or none yet.
            const editable = boss && u.role !== "super_admin" && !saving;
            return (
              <tr key={u.id}>
                <td className="mono">
                  {u.email || `user ${u.id}`}
                  {!u.onboarded && <span className="chip" title="Signed in, has not finished setting up">not set up</span>}
                </td>
                <td>
                  {u.role === "super_admin" ? (
                    <span className="badge ok">super admin</span>
                  ) : u.role === "admin" ? (
                    <span className="chip">admin</span>
                  ) : (
                    <span className="muted">user</span>
                  )}
                  {fromEnv.has(u.id) && (
                    <span className="chip" title="Named in BLPL_ADMIN_EMAILS, which is set in the server's environment and cannot be changed here">
                      from the deployment
                    </span>
                  )}
                </td>
                <td>
                  {u.role === "super_admin" ? (
                    <span className="muted">everything</span>
                  ) : u.role === "admin" || boss ? (
                    <span className="privileges" role="group" aria-label={`What ${u.email} may change`}>
                      {roles.categories.map((c) => (
                        <label key={c} className="privilege">
                          <input
                            type="checkbox"
                            checked={u.privileges.includes(c)}
                            // One that comes from the deployment's list cannot
                            // be taken away here, so it is not offered.
                            disabled={!editable || (fromEnv.has(u.id) && !granted && u.privileges.includes(c))}
                            aria-label={`${c} for ${u.email}`}
                            onChange={(e) =>
                              set(
                                u,
                                roles.categories.filter((q) =>
                                  q === c ? e.target.checked : u.privileges.includes(q),
                                ),
                              )
                            }
                          />
                          {c}
                        </label>
                      ))}
                    </span>
                  ) : null}
                </td>
                <td>{u.projects}</td>
                <td>{stamp(u.last_seen_at)}</td>
                <td>
                  {boss && u.role === null && (
                    <button className="link" disabled={saving} title="Let this account read the admin interface" onClick={() => set(u, [])}>
                      Make admin
                    </button>
                  )}
                  {boss && granted && (
                    <button className="link" disabled={saving} title="Take the admin role away; they are put out at once" onClick={() => remove(u)}>
                      Remove admin
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>

      <h3>Changes to who administers</h3>
      {roles.events.length === 0 ? (
        <p className="muted">None yet.</p>
      ) : (
        <ul className="member-list">
          {roles.events.map((e, i) => (
            <li key={i}>
              <span className="mono">{e.by}</span> {e.action} <span className="mono">{e.who}</span>
              {e.detail && <span className="muted">({e.detail})</span>}
              <span className="spacer" />
              <span className="muted">{stamp(e.at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
