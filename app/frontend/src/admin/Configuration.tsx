import { useEffect, useState } from "react";
import { AdminConfig, AdminState, getJSON, putJSON } from "../api";

/**
 * The settings in force, by category, and where each value came from.
 *
 * Most are read from the server's environment when it starts, and those have
 * no field: one that looked editable and did nothing until a restart nobody
 * knew was needed would be worse than none. The few the server re-reads as
 * it runs can be changed here, by an admin who holds the setting's category,
 * and each change is a commit in the history.
 */

type Row = AdminConfig["settings"][number];

/** Whether this administrator may change a setting of this category. The
 *  server decides; this only avoids offering a field it would refuse. A
 *  category nobody can be granted (access) is the super admin's alone. */
export function mayChange(me: AdminState, category: string): boolean {
  return me.role === "super_admin" || me.privileges.includes(category);
}

function Editor({ row, onSaved, onError }: { row: Row; onSaved: () => void; onError: (m: string) => void }) {
  const [text, setText] = useState(row.value);
  const [busy, setBusy] = useState(false);
  useEffect(() => setText(row.value), [row.value]);

  const n = Number(text);
  const valid =
    /^\d+$/.test(text.trim()) && n >= (row.min ?? -Infinity) && n <= (row.max ?? Infinity);
  const save = async (value: number | null) => {
    setBusy(true);
    try {
      await putJSON(`/api/admin/config/${row.name}`, { value });
      onSaved();
    } catch (e) {
      onError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="row admin-setting-edit">
      <input
        type="number"
        min={row.min}
        max={row.max}
        value={text}
        aria-label={`${row.name}, ${row.min} to ${row.max}`}
        aria-invalid={!valid}
        onChange={(e) => setText(e.target.value)}
      />
      <button
        disabled={busy || !valid || text.trim() === row.value}
        title={valid ? "Takes effect at once and is recorded in the history" : `A whole number from ${row.min} to ${row.max}`}
        onClick={() => save(n)}
      >
        Save
      </button>
      {row.source === "admin" && (
        <button
          className="link"
          disabled={busy}
          title={`Remove this and go back to ${row.deployment_value}, the deployment's value`}
          onClick={() => save(null)}
        >
          Use the deployment's value
        </button>
      )}
    </span>
  );
}

const CATEGORY_LABELS: Record<string, string> = {
  network: "Network",
  storage: "Uploads and storage",
  llm: "Models",
  sandbox: "Workspaces",
  quarantine: "Scanning and inspection",
  access: "Access",
  deployment: "Deployment",
};

export function Configuration({ me, onError }: { me: AdminState; onError: (m: string) => void }) {
  const [data, setData] = useState<AdminConfig | null>(null);

  const refresh = () =>
    getJSON<AdminConfig>("/api/admin/config")
      .then(setData)
      .catch((e) => onError(String((e as Error).message)));
  useEffect(() => {
    refresh();
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  return (
    <section>
      <p className="muted">
        Most of these are set in the server's environment and read when it starts: to change one,
        change it there and restart the server. Those with a field can be changed here, take
        effect at once, and are recorded in the history. Secrets are never listed here.
      </p>
      {data.categories
        .map((c) => ({ c, rows: data.settings.filter((s) => s.category === c) }))
        .filter(({ rows }) => rows.length > 0)
        .map(({ c, rows }) => (
          <div key={c}>
            <h3>{CATEGORY_LABELS[c] ?? c}</h3>
            <table className="admin-table">
              <tbody>
                {rows.map((s) => (
                  <tr key={s.name}>
                    <th className="mono" title={s.about}>{s.name}</th>
                    <td>
                      {s.applies === "now" && mayChange(me, s.category) ? (
                        <Editor row={s} onSaved={refresh} onError={onError} />
                      ) : s.value === "" ? (
                        <span className="muted">not set</span>
                      ) : (
                        <span className="mono">{s.value}</span>
                      )}{" "}
                      {s.source === "admin" && (
                        <span className="chip" title={`Set from the admin interface. The deployment's value is ${s.deployment_value}`}>
                          set here
                        </span>
                      )}
                      {s.applies === "now" && !mayChange(me, s.category) && (
                        <span className="chip" title={`Can be changed here by an admin with the ${s.category} privilege`}>
                          changeable
                        </span>
                      )}
                      {s.source === "default" && s.value !== "" && (
                        <span className="chip" title="Nothing is set, so this is what the server uses">
                          default
                        </span>
                      )}
                      <div className="muted">{s.about}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </section>
  );
}
