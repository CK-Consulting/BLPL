import { useEffect, useState } from "react";
import { AdminConfig, getJSON } from "../api";

/**
 * The settings in force, by category, and where each value came from.
 *
 * Read only, and it says why: every setting here is read from the server's
 * environment when it starts. A field that looked editable and did nothing
 * until a restart nobody knew was needed would be worse than no field.
 */

const CATEGORY_LABELS: Record<string, string> = {
  network: "Network",
  storage: "Uploads and storage",
  llm: "Models",
  sandbox: "Workspaces",
  quarantine: "Scanning and inspection",
  access: "Access",
  deployment: "Deployment",
};

export function Configuration({ onError }: { onError: (m: string) => void }) {
  const [data, setData] = useState<AdminConfig | null>(null);

  useEffect(() => {
    getJSON<AdminConfig>("/api/admin/config")
      .then(setData)
      .catch((e) => onError(String((e as Error).message)));
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  return (
    <section>
      <p className="muted">
        These are set in the server's environment and read when it starts. To change one, change
        it there and restart the server. Secrets are never listed here.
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
                      {s.value === "" ? (
                        <span className="muted">not set</span>
                      ) : (
                        <span className="mono">{s.value}</span>
                      )}{" "}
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
