import { useEffect, useState } from "react";
import {
  ApiError,
  EndpointConfig,
  GitEndpoints as GitEndpointsData,
  Settings as SettingsData,
  del,
  getJSON,
  postJSON,
  putJSON,
} from "../api";
import { endpointNameProblem, newEndpointId } from "../endpointId";
import { PasskeyInfo, enrolPasskey, passkeysAvailable } from "../passkey";
import { CommitIdentitySettings } from "./GitSetup";
import { HelpHeading } from "./Help";

/**
 * Where you declare *where* requests go and *which job* each endpoint serves.
 *
 * An endpoint is a named place to send a request — a kind, a model, optionally
 * a base URL. Names exist because there can be several of the same kind: two
 * Anthropic accounts, three local servers on different ports. Each carries its
 * own key, stored write-only: you can add or replace one and see that it exists,
 * but the value never comes back from the server.
 *
 * Task routing is the other half. One global priority list cannot say "the
 * mechanical re-read runs locally, footprint resolution gets the expensive
 * model, and datasheet extraction must be able to see."
 */

type SectionId = "endpoints" | "routing" | "git" | "identity" | "security" | "admin";

// Labels say what the section holds, not the mechanism inside it — "Data
// security" rather than "Passkeys" because you go looking for where the lock
// lives, and "AI model providers/endpoints" because "Endpoints" alone stopped
// meaning one thing the day git endpoints arrived.
const SECTIONS: { id: SectionId; label: string; hint?: string }[] = [
  { id: "endpoints", label: "AI model providers/endpoints", hint: "Named model connections, with their keys" },
  { id: "routing", label: "Task routing", hint: "Which endpoints handle each task, in order of preference" },
  { id: "git", label: "Git endpoints/accounts", hint: "Saved tokens and SSH keys for your git hosts" },
  { id: "identity", label: "Commit identity", hint: "The name and email your commits carry by default" },
  { id: "security", label: "Data security", hint: "Passkeys that unlock your data instead of the passphrase" },
];

const ADMIN_SECTION: { id: SectionId; label: string; hint?: string } = {
  id: "admin",
  label: "Admin",
  hint: "Administering this installation happens in its own interface",
};

export function SettingsPanel({ onClose }: { onClose: () => void }) {
  const [data, setData] = useState<SettingsData | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = () =>
    getJSON<SettingsData>("/api/settings")
      .then(setData)
      .catch((e) => setError(String(e.message)));
  const [tab, setTab] = useState<SectionId>("endpoints");
  useEffect(() => {
    refresh();
  }, []);

  if (!data) return <div className="modal-body">{error ?? "Loading…"}</div>;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      {/* Its own width: the tab row is wider than the 640px every other
          dialog is, and a modal clips what overflows it. */}
      <div className="modal settings" onClick={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <h2>Settings</h2>
          {/* Tabs, not one long scroll. Everything here was reachable before,
              but "reachable by scrolling past two unrelated sections" is how
              passkeys went unnoticed by the person who most wanted them —
              settings are looked up by name, and a name you cannot see is a
              feature you do not have. */}
          <div className="seg small settings-tabs">
            {/* Admin appears only for an administrator (BLPL_ADMIN_EMAILS).
                Hiding it is presentation; the routes refuse anyone else. */}
            {[...SECTIONS, ...(data.is_admin ? [ADMIN_SECTION] : [])].map((s) => (
              <button
                key={s.id}
                className={tab === s.id ? "on" : ""}
                onClick={() => setTab(s.id)}
                title={s.hint}
              >
                {s.label}
              </button>
            ))}
          </div>
          <span className="spacer" />
          <button className="link" onClick={onClose}>
            Close
          </button>
        </header>
        {/* Outside the scrolling body on purpose. This sat at the top of the
            body, which scrolls: a save rejected while you were looking at the
            third task put its explanation somewhere you had no reason to look
            and no indication existed. You could then press Close believing the
            change had been saved. It is now pinned under the header, announced,
            and dismissible only by fixing or acknowledging it. */}
        {error && (
          <div className="modal-notice error" role="alert">
            <span>{error}</span>
            <span className="spacer" />
            <button className="link" onClick={() => setError(null)} title="Dismiss">
              ×
            </button>
          </div>
        )}
        <div className="modal-body">
          {tab === "endpoints" && (
            <Endpoints data={data} onChanged={refresh} onError={setError} />
          )}
          {tab === "routing" && (
            <Routing data={data} onChanged={refresh} onError={setError} />
          )}
          {tab === "git" && <GitEndpoints onError={setError} />}
          {tab === "identity" && <CommitIdentitySettings onError={setError} />}
          {tab === "security" && <Passkeys onError={setError} />}
          {tab === "admin" && data.is_admin && (
            // A way there, and nothing administrative here. Network access
            // used to be edited from this tab; it is now behind the admin
            // interface's own passkey step with the rest.
            <section>
              <p className="muted">
                Network access, users and roles, diagnostics and configuration are in the admin
                interface. Entering it takes your passkey, every time.
              </p>
              <p>
                <a className="link" href="/admin">Open the admin interface</a>
              </p>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}

// -- endpoints ---------------------------------------------------------------

function Endpoints({
  data,
  onChanged,
  onError,
}: {
  data: SettingsData;
  onChanged: () => void;
  onError: (m: string) => void;
}) {
  const [adding, setAdding] = useState(false);

  // Whether it was saved, for the callers that go on to do something that
  // only makes sense if it was.
  const save = async (endpoints: EndpointConfig[]): Promise<boolean> => {
    try {
      await putJSON("/api/settings/llm", { endpoints });
      onChanged();
      return true;
    } catch (e) {
      onError((e as Error).message);
      return false;
    }
  };

  // Every one of these names its endpoint by id. The name is what is shown,
  // and the one thing here that can be edited without anything else moving.
  const setModel = async (id: string, model: string) => {
    if (!model) return;
    await save(data.endpoints.map((e) => (e.id === id ? { ...e, model } : e)));
  };

  // The same endpoint under a new name: its key and every route to it stay,
  // because neither was ever filed under the name.
  const rename = (id: string, name: string) =>
    save(data.endpoints.map((e) => (e.id === id ? { ...e, name } : e)));

  // Whether it wants a key. This was chosen when the endpoint was added and
  // fixed from then on, so a server that wants none, saved as needing one, was
  // skipped by every task until it was removed and added again.
  const setAuth = async (id: string, auth: string) => {
    await save(data.endpoints.map((e) => (e.id === id ? { ...e, auth } : e)));
  };

  // How much reply it is asked for. Null takes the limit away, and the amount
  // is worked out again.
  const setLimit = (id: string, max_output_tokens: number | null) =>
    save(data.endpoints.map((e) => (e.id === id ? { ...e, max_output_tokens } : e)));

  const setVision = async (id: string, vision: boolean) => {
    // Clearing the flag on an endpoint a vision task still routes to would be
    // refused server-side; drop it from those routes here so the message is
    // about what you did rather than a reference you cannot see.
    const endpoints = data.endpoints.map((e) => (e.id === id ? { ...e, vision } : e));
    if (!vision) {
      const tasks = Object.fromEntries(
        Object.entries(data.tasks)
          .filter(([t]) => data.vision_tasks.includes(t))
          .map(([t, chain]) => [t, chain.filter((i) => i !== id)]),
      );
      try {
        await putJSON("/api/settings/llm", { endpoints, tasks });
        onChanged();
      } catch (e) {
        onError((e as Error).message);
      }
      return;
    }
    await save(endpoints);
  };

  const remove = async (id: string) => {
    // Dropping an endpoint that a task still routes to would fail validation
    // server-side; clear it from the routes here so the message is about what
    // you did, not about a stale reference you cannot see. Its stored key and
    // its place in any project's routes go with it, on the server: neither is
    // something this screen holds to send.
    const endpoints = data.endpoints.filter((e) => e.id !== id);
    const tasks = Object.fromEntries(
      Object.entries(data.tasks).map(([t, chain]) => [t, chain.filter((i) => i !== id)]),
    );
    try {
      await putJSON("/api/settings/llm", { endpoints, tasks });
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return (
    <section>
      <HelpHeading title="Endpoints" doc="localModels">
        An endpoint is a model provider or a model server of your own, with its address and key.
        Task routing, the next tab, decides which endpoint each kind of work goes to.
      </HelpHeading>
      <p className="muted">
        Named places to send a request. Several of the same kind is normal — each keeps its own key.
      </p>
      {data.endpoints.map((ep) => (
        <EndpointRow
          key={ep.id}
          endpoint={ep}
          otherNames={data.endpoints.filter((e) => e.id !== ep.id).map((e) => e.name)}
          keyedAt={data.secrets.find((s) => s.endpoint === ep.id)?.updated_at}
          onRemove={() => remove(ep.id)}
          onChanged={onChanged}
          onError={onError}
          onModel={setModel}
          onVision={setVision}
          onAuth={setAuth}
          onRename={rename}
          onLimit={setLimit}
        />
      ))}
      {adding ? (
        <NewEndpoint
          kinds={data.known_kinds}
          existing={data.endpoints.map((e) => e.name)}
          onCancel={() => setAdding(false)}
          onAdd={async (ep, apiKey, headers) => {
            // A refused save has said why, and the form stays as it was typed.
            // Going on to send the key would have it refused too, for an
            // endpoint that does not exist, and that second message would
            // replace the one that explains what to change.
            if (!(await save([...data.endpoints, ep]))) return;
            // Saved after the endpoint exists, because the secret is stored
            // under the endpoint's id and refused for one that is not saved.
            // A key typed to list models would otherwise be discarded on Add,
            // and the endpoint would arrive unusable for the same reason it
            // was unusable before.
            if (apiKey) {
              try {
                await putJSON(`/api/settings/secrets/${ep.id}`, { value: apiKey });
                onChanged();
              } catch (e) {
                onError((e as Error).message);
              }
            }
            // The headers typed while adding, for the same reason and at the
            // same moment. One that is refused says why and does not stop the
            // rest: the endpoint is saved, and its row is where to add it again.
            for (const h of headers) {
              try {
                await putJSON(
                  `/api/settings/secrets/${ep.id}/headers/${encodeURIComponent(h.name)}`,
                  { value: h.value },
                );
              } catch (e) {
                onError((e as Error).message);
              }
            }
            if (headers.length) onChanged();
            setAdding(false);
          }}
        />
      ) : (
        <button className="link" onClick={() => setAdding(true)} title="Add a named model connection; task routing chooses among your endpoints">
          + Endpoint
        </button>
      )}
    </section>
  );
}

// The headers an endpoint's requests carry beside its key: the ones it has, by
// name, and a form for one more. A saved endpoint's row stores a header the
// moment it is added. The add form holds what is typed until the endpoint
// exists, because a header is filed under an endpoint's id. In both a value is
// typed unseen and is never shown again.
function HeaderEditor({
  of,
  names,
  busy = false,
  onAdd,
  onRemove,
}: {
  // What the headers belong to, as the controls name it: an endpoint's name.
  of: string;
  names: string[];
  busy?: boolean;
  // True when the header was taken, and the form closes. Refused, the form
  // stays as it was typed, under the reason.
  onAdd: (name: string, value: string) => boolean | Promise<boolean>;
  onRemove: (name: string) => void;
}) {
  // null while no header is being added; what has been typed while one is.
  const [draft, setDraft] = useState<{ name: string; value: string } | null>(null);

  const add = async () => {
    if (!draft) return;
    if (await onAdd(draft.name.trim(), draft.value)) setDraft(null);
  };

  return (
    <div className="row wrap">
      {names.length > 0 && <span className="muted small">Request headers:</span>}
      {names.map((h) => (
        <span
          className="chip"
          key={h}
          title="Sent with every request to this endpoint. Its value is stored encrypted and is never shown again; add it again to replace it."
        >
          <span className="mono">{h}</span>{" "}
          <button
            className="link"
            aria-label={`Remove header ${h} from ${of}`}
            title="Stop sending this header and forget its value"
            onClick={() => onRemove(h)}
          >
            remove
          </button>
        </span>
      ))}
      {draft === null ? (
        <button
          className="link"
          aria-label={`Add a request header to ${of}`}
          title="Send an extra header with every request to this endpoint, beside its key. For a model server behind a proxy that asks for a credential of its own, such as a Cloudflare Access service token."
          onClick={() => setDraft({ name: "", value: "" })}
        >
          + header
        </button>
      ) : (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            void add();
          }}
        >
          <input
            autoFocus
            placeholder="Header name"
            aria-label={`Header name for ${of}`}
            title="The header's name, as the proxy documents it: CF-Access-Client-Id, for example"
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
          />
          <input
            type="password"
            placeholder="value"
            aria-label={`Header value for ${of}`}
            title="Stored encrypted under your passphrase; never shown again"
            value={draft.value}
            onChange={(e) => setDraft({ ...draft, value: e.target.value })}
          />
          <button
            type="submit"
            disabled={busy || !draft.name.trim() || !draft.value}
            title="Save this header for the endpoint"
          >
            Add header
          </button>
          <button type="button" className="link" onClick={() => setDraft(null)}>
            Cancel
          </button>
        </form>
      )}
    </div>
  );
}

// The most tokens an endpoint is asked to write in one reply: shown, and a box
// to change it. The endpoint could always state one and nothing here said so,
// so a model that thinks before it answers was asked for the amount every
// endpoint was, spent it thinking, and there was no setting to give it more.
function OutputLimit({
  of,
  limit,
  onSave,
}: {
  // What the limit belongs to, as the controls name it: an endpoint's name.
  of: string;
  limit: number | null;
  /** Resolves to whether it was saved. Null takes the limit away. */
  onSave: (limit: number | null) => Promise<boolean>;
}) {
  // null while the limit is only being shown; the text of the box while it is
  // being changed.
  const [draft, setDraft] = useState<string | null>(null);
  const typed = (draft ?? "").trim();
  const amount = /^[1-9][0-9]*$/.test(typed) ? Number(typed) : null;
  // Empty is a thing to save: it takes the limit away.
  const usable = typed === "" || amount !== null;
  const help =
    "The most tokens this endpoint is asked to write in one reply, thinking included. " +
    "Not set, it is what the endpoint's server states for its model, or 16,384 to start with " +
    "and more when a reply is cut short. Set it for a model that thinks before it answers and " +
    "runs out, or to hold a slow model to less.";

  if (draft === null) {
    return (
      <div className="row wrap muted small">
        <span title={help}>
          Output limit: {limit ? `${limit.toLocaleString("en-US")} tokens` : "not set"}
        </span>
        <button
          className="link"
          aria-label={`${limit ? "Change" : "Set"} the output limit of ${of}`}
          title={help}
          onClick={() => setDraft(limit ? String(limit) : "")}
        >
          {limit ? "change" : "set"}
        </button>
      </div>
    );
  }
  return (
    <form
      className="row"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!usable) return;
        // Refused, the box stays open with what was typed, under the reason
        // the save gave.
        if (await onSave(amount)) setDraft(null);
      }}
    >
      <input
        autoFocus
        inputMode="numeric"
        placeholder="tokens, or empty for none"
        aria-label={`Output limit for ${of}, in tokens`}
        title={help}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
      />
      <button
        type="submit"
        disabled={!usable}
        title={usable ? "Save this endpoint's output limit" : "A whole number of tokens above zero"}
      >
        Save limit
      </button>
      <button type="button" className="link" onClick={() => setDraft(null)}>
        Cancel
      </button>
    </form>
  );
}

function EndpointRow({
  endpoint,
  otherNames,
  keyedAt,
  onRemove,
  onChanged,
  onError,
  onModel,
  onVision,
  onAuth,
  onRename,
  onLimit,
}: {
  endpoint: EndpointConfig;
  /** The names of this person's other endpoints, which a new name may not repeat. */
  otherNames: string[];
  keyedAt?: string;
  onRemove: () => void;
  onChanged: () => void;
  onError: (m: string) => void;
  onModel: (id: string, model: string) => Promise<void>;
  onVision: (id: string, vision: boolean) => Promise<void>;
  onAuth: (id: string, auth: string) => Promise<void>;
  /** Resolves to whether the new name was saved. */
  onRename: (id: string, name: string) => Promise<boolean>;
  /** Resolves to whether the limit was saved. Null takes it away. */
  onLimit: (id: string, limit: number | null) => Promise<boolean>;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  // null while the name is only being shown; the text of the box while it is
  // being changed.
  const [newName, setNewName] = useState<string | null>(null);
  const nameProblem = newName === null ? null : endpointNameProblem(newName, otherNames);
  const [models, setModels] = useState<string[]>([]);
  // id → human label. Shown in the list; never what gets stored. A router
  // publishes "Google: Gemini 3.7 Flash" beside "google/gemini-3.7-flash", and
  // only one of those is a thing you can send.
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [caps, setCaps] = useState<Record<string, string[]> | null>(null);
  const [probing, setProbing] = useState(false);
  const headers = endpoint.headers ?? [];
  // A hosted provider always wants a key and Ollama never does. A server of
  // one's own is the kind where it is a choice, and one that can be got wrong.
  const choosesAuth = endpoint.kind === "openai-compatible";
  const authChoice = choosesAuth && (
    <select
      value={endpoint.auth === "none" ? "none" : "vault"}
      disabled={busy}
      aria-label={`Authentication for ${endpoint.name}`}
      title="Whether this server wants an API key. One that wants none is not skipped for having none."
      onChange={async (e) => {
        setBusy(true);
        try {
          await onAuth(endpoint.id, e.target.value);
        } finally {
          setBusy(false);
        }
      }}
    >
      <option value="vault">needs a key</option>
      <option value="none">no auth</option>
    </select>
  );

  // A header is filed under the endpoint's id and its own name. Its value is
  // write-only, like a key: it can be set, replaced by setting it again, and
  // removed, and it never comes back from the server.
  const headerUrl = (name: string) =>
    `/api/settings/secrets/${endpoint.id}/headers/${encodeURIComponent(name)}`;

  const addHeader = async (name: string, value: string) => {
    setBusy(true);
    try {
      await putJSON(headerUrl(name), { value });
      onChanged();
      return true;
    } catch (e) {
      // Refused, the form stays as it was typed, under the reason.
      onError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const removeHeader = async (name: string) => {
    try {
      await del(headerUrl(name));
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  // A saved endpoint could not have its model corrected at all: the row showed
  // the name and offered no way to change it, so a guessed or stale model meant
  // deleting the endpoint and its key and starting again.
  const listModels = async () => {
    setProbing(true);
    try {
      const r = await postJSON<{
        models: string[];
        labels?: Record<string, string>;
        capabilities: Record<string, string[]>;
        detail?: string;
      }>("/api/settings/llm/models", {
        kind: endpoint.kind,
        base_url: endpoint.base_url,
        // A saved endpoint is asked with its stored key, found by its id.
        id: endpoint.id,
      });
      setModels(r.models);
      setLabels(r.labels ?? {});
      setCaps(r.capabilities ?? {});
      if (!r.models.length) onError(r.detail ?? "no models listed");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setProbing(false);
    }
  };

  const setKey = async () => {
    setBusy(true);
    try {
      await putJSON(`/api/settings/secrets/${endpoint.id}`, { value });
      setValue("");
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="endpoint-row">
      <div className="endpoint-top">
        {newName === null ? (
          <>
            <strong className="mono">{endpoint.name}</strong>
            <button
              className="link"
              onClick={() => setNewName(endpoint.name)}
              title="Change what this endpoint is called. Its key and the tasks routed to it stay as they are."
            >
              rename
            </button>
          </>
        ) : (
          <form
            className="row"
            onSubmit={async (e) => {
              e.preventDefault();
              if (nameProblem) return;
              // Refused, the box stays open with what was typed, under the
              // reason the save gave.
              if (newName !== endpoint.name && !(await onRename(endpoint.id, newName))) return;
              setNewName(null);
            }}
          >
            <input
              autoFocus
              aria-label={`New name for ${endpoint.name}`}
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
            />
            <button type="submit" disabled={Boolean(nameProblem)} title={nameProblem ?? "Save the new name"}>
              Save name
            </button>
            <button type="button" className="link" onClick={() => setNewName(null)}>
              Cancel
            </button>
          </form>
        )}
        <span className="chip">
          <span className="mono">{endpoint.kind}</span>
        </span>
        {models.length ? (
          <select
            title="The model this endpoint uses"
            value={models.includes(endpoint.model) ? endpoint.model : ""}
            onChange={(e) => onModel(endpoint.id, e.target.value)}
          >
            <option value="">
              {endpoint.model ? `${endpoint.model} (not offered)` : "choose a model…"}
            </option>
            {models.map((m) => (
              // The value is always the wire id. The label is decoration, and
              // conflating the two is how an endpoint got saved with a string
              // no provider would answer to.
              <option key={m} value={m}>
                {labels[m] ? `${labels[m]}  ·  ${m}` : m}
                {caps?.[m]?.length ? `  —  ${caps[m].join(", ")}` : ""}
              </option>
            ))}
          </select>
        ) : (
          <span className="muted mono small">{endpoint.model}</span>
        )}
        <button className="link" onClick={listModels} disabled={probing} title="Ask this endpoint which models it offers">
          {probing ? "asking…" : models.length ? "refresh" : "list models"}
        </button>
        <label className="muted small" title="whether this endpoint's model can read images and PDF pages">
          <input
            type="checkbox"
            checked={endpoint.vision}
            onChange={(e) => onVision(endpoint.id, e.target.checked)}
          />{" "}
          reads images
        </label>
        <span className="spacer" />
        <button
          className="link"
          onClick={onRemove}
          title="Remove this endpoint, its stored key and its request headers. Tasks routed only to it will need another."
        >
          Remove
        </button>
      </div>
      {newName !== null && nameProblem && newName !== endpoint.name && (
        <div className="gate-error">{nameProblem}</div>
      )}
      {endpoint.base_url && (
        // Shown prominently on purpose: a custom base URL is where your design
        // documents actually go, and that is worth seeing at a glance.
        <div className="muted small mono">→ {endpoint.base_url}</div>
      )}
      {caps?.[endpoint.model]?.length ? (
        // Visible because the differences matter and are otherwise invisible:
        // a `thinking` model emits chain-of-thought a caller has to strip, and
        // one without `tools` will not call a tool however the prompt is
        // written. Both look like the model misbehaving.
        <div className="cap-row">
          {caps[endpoint.model].map((c) => (
            <span className={`cap ${CAP_CLASS[c] ?? ""}`} key={c} title={CAP_HELP[c] ?? c}>
              {c}
            </span>
          ))}
        </div>
      ) : null}
      {caps !== null && (() => {
        const known = models.includes(endpoint.model);
        const seen = caps[endpoint.model];
        if (!known || !seen) return null;      // unknown is not incapable
        const canSee = seen.includes("vision");
        if (canSee === endpoint.vision) return null;
        // The flag is a claim about the model; the server just answered the
        // same question directly. Where they disagree, say so and offer the
        // correction rather than leaving a route that fails at request time.
        return (
          <div className="muted small">
            {endpoint.model} {canSee ? "can" : "cannot"} read images, but this
            endpoint is marked {endpoint.vision ? "vision-capable" : "text-only"}.{" "}
            <button className="link" onClick={() => onVision(endpoint.id, canSee)}>
              mark it {canSee ? "vision-capable" : "text-only"}
            </button>
          </div>
        );
      })()}
      {endpoint.needs_key ? (
        <div className="row wrap">
          <input
            type="password"
            placeholder={keyedAt ? `key set ${keyedAt} — replace` : "paste your API key"}
            aria-label={`API key for ${endpoint.name}`}
            title="Stored encrypted under your passphrase; never shown again"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <button disabled={busy || !value} onClick={setKey} title="Save this key for the endpoint">
            {keyedAt ? "Replace" : "Set"}
          </button>
          {keyedAt && <span className="badge ok">set</span>}
          {authChoice}
        </div>
      ) : (
        <div className="row wrap muted small">No key needed. {authChoice}</div>
      )}
      {endpoint.needs_key && !keyedAt && (
        // Not an error anywhere else: a chain passes over an endpoint with no
        // key and goes on to the next, so this is the only place it is said.
        <div className="muted small">
          No key set, so every task skips this endpoint.
          {choosesAuth && (
            <>
              {" "}
              If its server wants none, choose <b>no auth</b>.
            </>
          )}
        </div>
      )}
      <HeaderEditor
        of={endpoint.name}
        names={headers}
        busy={busy}
        onAdd={addHeader}
        onRemove={removeHeader}
      />
      <OutputLimit
        of={endpoint.name}
        limit={endpoint.max_output_tokens ?? null}
        onSave={(limit) => onLimit(endpoint.id, limit)}
      />
    </div>
  );
}

type ListingSuggestion = { kind: string; base_url: string };

// A header typed into the add form, before there is an endpoint to store it under.
type TypedHeader = { name: string; value: string };

/** The kind and base URL a refused model listing said would work, if it said.
 *
 *  The server sends them beside its message when the same host lists its
 *  models at another address. One naming a kind this form does not offer is
 *  dropped: the button could not select it. */
function listingSuggestion(e: unknown, kinds: string[]): ListingSuggestion | null {
  if (!(e instanceof ApiError)) return null;
  const s = (e.detail as { suggest?: unknown } | null)?.suggest as
    | Partial<ListingSuggestion>
    | undefined;
  if (!s || typeof s.kind !== "string" || typeof s.base_url !== "string") return null;
  return kinds.includes(s.kind) ? { kind: s.kind, base_url: s.base_url } : null;
}

function NewEndpoint({
  kinds,
  existing,
  onAdd,
  onCancel,
}: {
  kinds: string[];
  existing: string[];
  onAdd: (ep: EndpointConfig, apiKey: string, headers: TypedHeader[]) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState(kinds[0] ?? "anthropic");
  const [model, setModel] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [auth, setAuth] = useState("vault");
  const [vision, setVision] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  // id → human label. Shown in the list; never what gets stored. A router
  // publishes "Google: Gemini 3.7 Flash" beside "google/gemini-3.7-flash", and
  // only one of those is a thing you can send.
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [probing, setProbing] = useState(false);
  const [probeNote, setProbeNote] = useState<string | null>(null);
  // The kind and base URL the server said it does answer at, when what was
  // asked was wrong for it. Offered as a button: the message names both, and
  // retyping them is where the next mistake comes from.
  const [suggest, setSuggest] = useState<ListingSuggestion | null>(null);
  const [apiKey, setApiKey] = useState("");
  // The headers typed for it, held here until it is saved: a header is filed
  // under an endpoint's id and this one has none yet. Meanwhile they go with
  // "list models", so a server behind a proxy can be listed before it is added.
  const [headers, setHeaders] = useState<TypedHeader[]>([]);
  const takeHeader = (name: string, value: string) => {
    // One name is one header however it is capitalised, as it is once stored.
    setHeaders((held) => [
      ...held.filter((h) => h.name.toLowerCase() !== name.toLowerCase()),
      { name, value },
    ]);
    return true;
  };

  const compatible = kind === "openai-compatible";
  // Said only once something has been typed: an empty box is not yet a mistake.
  const nameProblem = name ? endpointNameProblem(name, existing) : null;
  const ok = name && !nameProblem && (!compatible || baseUrl);

  // Ollama needs no key, so it is the one kind that cannot be locked out of
  // its own model list by an auth setting that does not apply to it.
  const keyless = kind === "ollama";

  // Asked with what the form holds, or with what a suggestion just put there:
  // state set in the same click has not reached this closure yet.
  const probe = async (asKind = kind, asBaseUrl = baseUrl) => {
    setProbing(true);
    setProbeNote(null);
    setSuggest(null);
    try {
      // POSTed, not queried: a key in a URL ends up in access logs, proxy logs
      // and browser history. It is used for this one request and not stored —
      // saving it is a separate, deliberate step below.
      const r = await postJSON<{
        models: string[];
        labels?: Record<string, string>;
        asked: boolean;
        detail?: string;
      }>(
        "/api/settings/llm/models",
        {
          kind: asKind,
          base_url: asBaseUrl,
          api_key: apiKey,
          // Like the key: used for this one request and not stored.
          ...(headers.length
            ? { headers: Object.fromEntries(headers.map((h) => [h.name, h.value])) }
            : {}),
        },
      );
      setModels(r.models);
      setLabels(r.labels ?? {});
      if (!r.models.length) {
        // "None" and "could not ask" are different answers and must not look
        // the same in a dropdown.
        setProbeNote(r.detail ?? "the server answered, but listed no models");
      }
    } catch (e) {
      setModels([]);
      setProbeNote((e as Error).message);
      setSuggest(listingSuggestion(e, kinds));
    } finally {
      setProbing(false);
    }
  };

  const takeSuggestion = (to: ListingSuggestion) => {
    // A kind with no key box was chosen, and the server listed its models
    // without one. Left at "needs a key", the endpoint would save and then be
    // skipped by every task for having none.
    if (keyless && !apiKey) setAuth("none");
    setKind(to.kind);
    setBaseUrl(to.base_url);
    probe(to.kind, to.base_url);
  };

  return (
    <div className="endpoint-row new">
      <div className="row wrap">
        <input
          placeholder="name (e.g. local-qwen)"
          aria-label="Endpoint name"
          title="A name of your choosing, shown wherever this endpoint is listed. It can be changed later."
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <select
          value={kind}
          onChange={(e) => setKind(e.target.value)}
          aria-label="Endpoint kind"
          title="The API this endpoint speaks"
        >
          {kinds.map((k) => (
            <option key={k} value={k}>
              {k}
            </option>
          ))}
        </select>
        {models.length ? (
          <select value={model} onChange={(e) => setModel(e.target.value)} aria-label="Model" title="The model this endpoint uses">
            <option value="">choose a model…</option>
            {models.map((m) => (
              <option key={m} value={m}>
                {labels[m] ? `${labels[m]}  ·  ${m}` : m}
              </option>
            ))}
          </select>
        ) : (
          <input
            placeholder="model"
            aria-label="Model"
            title="A model id the endpoint offers; list models fills this in"
            value={model}
            onChange={(e) => setModel(e.target.value)}
          />
        )}
        <button
          className="link"
          onClick={() => probe()}
          disabled={probing || (compatible && !baseUrl)}
          title={compatible && !baseUrl ? "Give the base URL first" : "Ask the endpoint which models it offers"}
        >
          {probing ? "asking…" : models.length ? "refresh list" : "list models"}
        </button>
      </div>
      {probeNote && <div className="muted small">{probeNote}</div>}
      {suggest && (
        <div className="row">
          <button
            className="link"
            disabled={probing}
            title="Change this form to the kind and base URL the server answers at, and list its models"
            onClick={() => takeSuggestion(suggest)}
          >
            Use {suggest.kind} at {suggest.base_url}
          </button>
        </div>
      )}
      {!keyless && (
        <div className="row wrap">
          <input
            type="password"
            placeholder="API key — needed to list models, and saved with the endpoint"
            aria-label="API key"
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
          />
        </div>
      )}
      {(compatible || kind === "ollama") && (
        <div className="row wrap">
          <input
            placeholder={
              compatible
                ? "base URL (required, e.g. http://127.0.0.1:8080/v1)"
                : "base URL — leave blank to use OLLAMA_HOST (http://ollama:11434)"
            }
            aria-label="Base URL"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
          />
          {keyless ? (
            <span className="muted small">no key — Ollama does not authenticate</span>
          ) : (
            <select
              value={auth}
              onChange={(e) => setAuth(e.target.value)}
              aria-label="Authentication"
              title="Whether this server wants an API key"
            >
              <option value="vault">needs a key</option>
              <option value="none">no auth</option>
            </select>
          )}
        </div>
      )}
      {compatible && baseUrl && auth !== "none" && !apiKey && (
        // "needs a key" is what the form starts with, and a server of one's
        // own often wants none. Saved that way it lists its models and is then
        // passed over by every task for having no key, which says nothing.
        <div className="muted small">
          No key typed. If this server wants none, choose <b>no auth</b>: an endpoint that needs a
          key and has none is skipped by every task until one is set.
        </div>
      )}
      <HeaderEditor
        of="the new endpoint"
        names={headers.map((h) => h.name)}
        onAdd={takeHeader}
        onRemove={(name) => setHeaders((held) => held.filter((h) => h.name !== name))}
      />
      <label className="muted small" title="Tasks that read images or scanned PDFs skip endpoints that cannot">
        <input type="checkbox" checked={vision} onChange={(e) => setVision(e.target.checked)} /> can read
        images and PDF pages
      </label>
      {nameProblem && <div className="gate-error">{nameProblem}</div>}
      <div className="row">
        <button
          disabled={!ok}
          title={ok ? "Save this endpoint" : "Give it a unique name, a model, and whatever key or URL its kind needs"}
          onClick={() =>
            onAdd(
              {
                id: newEndpointId(),
                name,
                kind,
                model,
                base_url: baseUrl,
                auth: keyless ? "none" : auth,
                vision,
                needs_key: !keyless && auth !== "none",
                // The reload after Add replaces this with the server's answer.
                has_key: keyless || Boolean(apiKey),
              },
              apiKey,
              headers,
            )
          }
        >
          Add
        </button>
        <button className="link" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

// What each capability means for how a model behaves here. Written out because
// the consequences are concrete and none of them are guessable from the name.
const CAP_HELP: Record<string, string> = {
  vision: "can read images and PDF pages — needed only for scanned documents, since one with a text layer is read as text",
  tools: "can call tools; without this it will not, however the prompt is written",
  thinking: "emits chain-of-thought that has to be parsed out of the reply",
  completion: "ordinary text generation",
  embedding: "produces embeddings rather than replies",
  insert: "supports fill-in-the-middle",
};
const CAP_CLASS: Record<string, string> = { vision: "cap-vision", thinking: "cap-thinking" };

// -- task routing ------------------------------------------------------------

const TASK_HELP: Record<string, string> = {
  default: "Anything without its own route.",
  chat: "The design chat in the workbench. A model with the thinking capability reasons before answering, which suits open-ended design questions.",
  stage0: "Markdown re-read — mechanical, a cheap model is fine.",
  stage1: "MPN → package → library hints. Hallucinated footprints are expensive here.",
  vision: "Anything that has to be looked at rather than read: a scanned datasheet, an image. A datasheet with a text layer never comes here — it is read as text by whatever serves chat.",
  review_panel: "Every endpoint listed runs, and their findings are merged with attribution — so its value comes from listing models that differ, not several of the same one.",
};

function Routing({
  data,
  onChanged,
  onError,
}: {
  data: SettingsData;
  onChanged: () => void;
  onError: (m: string) => void;
}) {
  const save = async (tasks: Record<string, string[]>) => {
    try {
      await putJSON("/api/settings/llm", { tasks });
      onChanged();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const chainOf = (task: string) => data.tasks[task] ?? data.effective[task] ?? [];

  // Order is set as a value rather than performed as a sequence. Expressing
  // priority as "click them in the order you want" made the current order hard
  // to read and reordering a matter of deselecting everything and starting
  // again — and it put "revert this task to the default" one accidental click
  // away, since removing the last endpoint is indistinguishable from clearing
  // the route.
  // A chain is a list of endpoint ids; the names are looked up to show them.
  const setRank = (task: string, id: string, rank: number) => {
    const chain = chainOf(task).filter((i) => i !== id);
    if (rank <= 0) {
      // Explicit removal, and never silently a reset: a task keeps its own
      // route until the last endpoint is taken out of it, and that case is
      // spelled out rather than inferred.
      if (!chain.length) {
        onError(
          `${task} would have no endpoint. Use "reset to default" if that is what you meant.`,
        );
        return;
      }
      save({ [task]: chain });
      return;
    }
    chain.splice(Math.min(rank, chain.length + 1) - 1, 0, id);
    save({ [task]: chain });
  };

  const reset = (task: string) => save({ [task]: [] });

  return (
    <section>
      <h3>Task routing</h3>
      <p className="routing-help">
        Each job is tried against its endpoints in priority order: 1 first, then 2 if that
        fails, and so on. Set a number to use an endpoint, or “not used” to drop it. A job
        with no numbers of its own inherits whatever <span className="mono">default</span>
        is set to.
      </p>
      {data.warnings?.map((w) => (
        <p className="gate-hint" key={w}>
          {w}
        </p>
      ))}
      {data.known_tasks.map((task) => {
        const stored = data.tasks[task];
        const chain = chainOf(task);
        const inherited = stored === undefined;
        const visionTask = data.vision_tasks.includes(task);
        // A task that reads images is best served by an endpoint that can see,
        // so the others are not offered — but anything already *in* the chain
        // is always shown, whether or not it would be offered today.
        //
        // That second half was missing, and it closed the only exit. Three
        // text-only endpoints were routed to vision; the filter hid
        // them, so they had no row and no way to be taken out, while the same
        // condition made every save fail validation. The screen was reporting
        // an error whose only fix was an edit the screen had removed.
        const inChain = new Set(chain);
        const offered = data.endpoints.filter(
          (e) => !visionTask || e.vision || inChain.has(e.id),
        );
        const hidden = data.endpoints.length - offered.length;
        return (
          <div className="task-row" key={task}>
            <div className="task-name">
              <span className="mono">{task}</span>
              {task === "review_panel" && <span className="status-tag renamed">all run</span>}
              {visionTask && <span className="status-tag modified">vision</span>}
              {inherited && task !== "default" && (
                <span className="status-tag renamed">inherits default</span>
              )}
            </div>
            <div className="muted small">{TASK_HELP[task]}</div>
            <div className="rank-list">
              {offered.map((ep) => {
                const at = chain.indexOf(ep.id);
                const used = at >= 0;
                return (
                  <div className={`rank-row ${used ? "on" : ""}`} key={ep.id}>
                    <select
                      aria-label={`priority of ${ep.name} for ${task}`}
                      value={used ? String(at + 1) : "0"}
                      onChange={(e) => setRank(task, ep.id, Number(e.target.value))}
                    >
                      <option value="0">not used</option>
                      {Array.from({ length: used ? chain.length : chain.length + 1 }, (_, i) => (
                        <option key={i + 1} value={i + 1}>
                          {i + 1}
                        </option>
                      ))}
                    </select>
                    <span className="mono">{ep.name}</span>
                    {/* Named, not just implied by being unusable: this is the
                        row you are looking for when the task will not run. */}
                    {visionTask && !ep.vision && (
                      <span className="status-tag deleted" title="This task will skip past it">
                        cannot see
                      </span>
                    )}
                    {(data.endpoint_capabilities?.[ep.id] ?? []).map((c) => (
                      <span
                        className={`cap ${CAP_CLASS[c] ?? ""}`}
                        key={c}
                        title={CAP_HELP[c] ?? c}
                      >
                        {c}
                      </span>
                    ))}
                    <span className="spacer" />
                    {used && at === 0 && <span className="muted small">tried first</span>}
                    {used && at > 0 && (
                      <span className="muted small">fallback {at}</span>
                    )}
                  </div>
                );
              })}
              {!offered.length && (
                <span className="muted small">
                  no vision-capable endpoint is declared — add one, or mark an existing
                  endpoint <code>vision</code> if its model really can see
                </span>
              )}
            </div>
            {stored && (
              <button className="link" onClick={() => reset(task)} title="Restore this task's endpoint order to the default">
                reset to default
              </button>
            )}
            {hidden > 0 && (
              <div className="muted small">
                {hidden} endpoint{hidden > 1 ? "s" : ""} not offered here: this task reads
                images and they cannot. One already routed to this task is still shown, so
                it can be taken out.
              </div>
            )}
          </div>
        );
      })}
    </section>
  );
}


// -- passkeys ----------------------------------------------------------------

/**
 * A second way to unlock, so the passphrase stops being a thing you type daily.
 *
 * The key material comes from the authenticator's PRF extension rather than
 * from the signature — see app/backend/app/passkeys.py. What matters in this
 * screen is what the copy tells the user: adding one is additive, and losing
 * one costs nothing, because both slots open the same key.
 */
function Passkeys({ onError }: { onError: (msg: string | null) => void }) {
  const [keys, setKeys] = useState<PasskeyInfo[] | null>(null);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = () => getJSON<PasskeyInfo[]>("/api/passkeys").then(setKeys).catch(() => {});
  useEffect(() => {
    refresh();
  }, []);

  const add = async () => {
    onError(null);
    setBusy(true);
    try {
      await enrolPasskey(label.trim() || "Passkey");
      setLabel("");
      await refresh();
    } catch (err) {
      // Pressing Escape on the browser prompt is not an error worth shouting.
      if ((err as Error).name !== "NotAllowedError") {
        onError((err as Error).message || "Could not add that passkey.");
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: number) => {
    onError(null);
    try {
      await del(`/api/passkeys/${id}`);
      await refresh();
    } catch (err) {
      onError((err as Error).message);
    }
  };

  if (!passkeysAvailable()) {
    return (
      <section>
        <h3>Passkeys</h3>
        <p className="muted small">
          This browser does not support passkeys, so unlocking here uses your passphrase.
        </p>
      </section>
    );
  }

  return (
    <section>
      <h3>Passkeys</h3>
      <p className="muted small">
        Unlock with Touch ID, Windows Hello or a security key instead of typing your
        passphrase. Your passphrase keeps working either way — both open the same key, so
        adding a passkey is safe and losing one locks you out of nothing.
      </p>
      {keys && keys.length > 0 && (
        <ul className="chip-row passkey-list">
          {keys.map((k) => (
            <li key={k.id} className="chip">
              🔑 {k.label}
              <button className="link" onClick={() => remove(k.id)} title="Remove this passkey">
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="row">
        <input
          placeholder="Name this device (optional)"
          aria-label="Passkey name"
          title="A label for this passkey, so you can tell devices apart when removing one"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
        />
        <button
          disabled={busy}
          onClick={add}
          title="Unlock with Touch ID, Windows Hello or a security key; a second way in if you forget your passphrase"
        >
          {busy ? "Waiting for your key…" : "Add a passkey"}
        </button>
      </div>
    </section>
  );
}


// -- git endpoints -----------------------------------------------------------

/**
 * Per-user git credentials, one row per host. The clone dialog used to promise
 * "the deploy's git credentials" — credentials that had nowhere to exist. These
 * are theirs: sealed like provider keys, matched by the host in a remote URL,
 * and never echoed back once stored.
 */
function GitEndpoints({ onError }: { onError: (m: string) => void }) {
  const [data, setData] = useState<GitEndpointsData | null>(null);
  const [name, setName] = useState("");
  const [host, setHost] = useState("");
  const [method, setMethod] = useState("https_token");
  const [username, setUsername] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = () =>
    getJSON<GitEndpointsData>("/api/settings/git")
      .then(setData)
      .catch((e) => onError(String((e as Error).message)));
  useEffect(() => {
    refresh();
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  const preset = (p: GitEndpointsData["presets"][number]) => {
    setName(p.name);
    setHost(p.host);
    setMethod(p.method);
    setUsername(p.username);
  };

  const save = async () => {
    setBusy(true);
    try {
      await putJSON(`/api/settings/git/${encodeURIComponent(name)}`, {
        host,
        method,
        username: username || null,
        secret,
      });
      setName("");
      setHost("");
      setUsername("");
      setSecret("");
      await refresh();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <p className="muted">
        A credential is matched by the host and port in a remote URL — paste a GitHub remote and the
        github row answers. The secret is a personal access token (HTTPS) or a private key
        (SSH), stored sealed under your master key; it is used during clone, pull and push and
        never shown again.
      </p>
      {data.endpoints.length > 0 && (
        <table className="kv">
          <thead>
            <tr>
              <th>Name</th>
              <th>Host</th>
              <th>Access</th>
              <th>Username</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {data.endpoints.map((e) => (
              <tr key={e.name}>
                <td>{e.name}</td>
                <td>
                  {e.host}
                  {/* Two legacy spellings of one host: clone, pull and push
                      refuse to pick one, so say which pair it is here. */}
                  {e.conflicts_with && e.conflicts_with.length > 0 && (
                    <p className="gate-error small">
                      Same host as {e.conflicts_with.join(", ")} — remove one; clone, pull and
                      push refuse to choose between them.
                    </p>
                  )}
                </td>
                <td>{e.method === "ssh_key" ? "SSH key" : "HTTPS token"}</td>
                <td>{e.username ?? "—"}</td>
                <td>
                  <button
                    className="link"
                    title="Remove this saved credential; pushes to its host need another"
                    onClick={() =>
                      del(`/api/settings/git/${encodeURIComponent(e.name)}`).then(refresh)
                    }
                  >
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h4>Add an endpoint</h4>
      <div className="row">
        {data.presets.map((p) => (
          <button key={p.name} className="link" onClick={() => preset(p)} title="Fill in the host for this service">
            {p.name === "github" ? "GitHub" : p.name === "gitlab" ? "GitLab" : p.name}
          </button>
        ))}
        <span className="muted">— or define your own below</span>
      </div>
      <input
        placeholder="name (e.g. github, work-gitlab)"
        aria-label="Git endpoint name"
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <input
        placeholder="host, :port if not the default (e.g. github.com)"
        aria-label="Git host"
        value={host}
        onChange={(e) => setHost(e.target.value)}
      />
      <select value={method} onChange={(e) => setMethod(e.target.value)} aria-label="Authentication method">
        <option value="https_token">HTTPS with access token</option>
        <option value="ssh_key">SSH with private key</option>
      </select>
      {method === "https_token" && (
        <input
          placeholder="username the token belongs to (GitLab tokens use oauth2)"
          aria-label="Token username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
        />
      )}
      {method === "https_token" ? (
        <input
          type="password"
          placeholder="access token"
          aria-label="Access token"
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      ) : (
        <textarea
          placeholder="private key (PEM/OpenSSH). Use a deploy key scoped to the repositories this server should reach."
          rows={5}
          aria-label="Private key"
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      )}
      <button
        onClick={save}
        disabled={busy || !name || !host || !secret}
        title="Stored encrypted under your passphrase"
      >
        {busy ? "…" : "Save endpoint"}
      </button>
    </section>
  );
}
