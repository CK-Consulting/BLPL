import { useEffect, useState } from "react";
import { DocLink } from "./Help";
import {
  LibraryPolicy,
  LibraryPolicyChoices,
  LibraryPolicyDefaults,
  LibraryPolicyValues,
  getJSON,
  putJSON,
} from "../api";

/**
 * "Project permissions for component library" — the declaration every project
 * makes, shown at creation and editable afterwards.
 *
 * The same section renders in two places on purpose: the New Project dialog
 * (all three tabs share it, because how a project arrives says nothing about
 * what it shares) and the Project settings dialog. One component means the
 * wording and the choices cannot drift between the moment of consent and the
 * screen that shows what was consented to.
 *
 * Nothing here is a blind default. The server closes everything when a field is
 * absent, but the form's job is to make sure fields are never absent — each
 * choice is on screen, stated in words rather than as a checkbox implying one.
 */

const CONTRIBUTE_LABELS: Record<string, string> = {
  never: "Never — this project contributes nothing to the shared library",
  enrich_existing:
    "Enrich existing parts only — add files to parts the library already holds, never add a new part",
  ask: "Ask me each time before contributing anything",
};

const CONSUME_LABELS: Record<string, string> = {
  ask: "Confirm with me before using anything from the shared library",
  freely: "Use the shared library freely",
};

const UNIQUE_LABELS: Record<string, string> = {
  never_contribute:
    "Never contribute components that are unique to this project — a part nobody else has is identifying by its presence",
  allow: "Unique components may be contributed (subject to the setting above)",
};

// The file, as opposed to what was read from it. Each choice says what still
// leaves the project, because "documents stay" on its own reads as though the
// part carried no trace of where it came from.
const DOCUMENTS_LABELS: Record<string, string> = {
  keep_in_project:
    "Documents stay in this project — data sheets and other files are never copied to the shared library; a contributed part names its document by title, revision and checksum only",
  share:
    "Documents may be shared — data sheets and other files this project holds may be copied to the shared library with the parts they describe",
};

export function PolicyFields({
  value,
  onChange,
  choices,
  consentText,
}: {
  value: LibraryPolicyValues;
  onChange: (v: LibraryPolicyValues) => void;
  choices: LibraryPolicyChoices;
  consentText: string;
}) {
  const shares = value.contribute !== "never";
  // Switching documents on takes the tick off. An agreement given while they
  // stayed in the project is not an agreement to hand them on, so it is made
  // again with that choice on screen. Switching them off shares less and asks
  // nothing.
  const set = (patch: Partial<LibraryPolicyValues>) =>
    onChange({
      ...value,
      ...patch,
      ...(patch.documents === "share" && value.documents !== "share" ? { consented: false } : {}),
    });
  // The radiogroups were named by their field ("contribute"), which is what a
  // screen reader announced.
  const GROUP_LABELS: Partial<Record<keyof LibraryPolicyValues, string>> = {
    contribute: "Contributing to the component library",
    documents: "Documents",
    unique_components: "Unique components",
    consume: "Using the component library",
  };

  const radios = (
    name: keyof LibraryPolicyValues,
    options: string[],
    labels: Record<string, string>,
  ) => (
    <div className="policy-group" role="radiogroup" aria-label={GROUP_LABELS[name] ?? String(name)}>
      {options.map((opt) => (
        <label key={opt} className="policy-option">
          <input
            type="radio"
            name={name}
            checked={value[name] === opt}
            onChange={() => set({ [name]: opt } as Partial<LibraryPolicyValues>)}
          />
          <span>{labels[opt] ?? opt}</span>
        </label>
      ))}
    </div>
  );

  return (
    <fieldset className="policy-fields">
      <legend>Project permissions for component library</legend>
      <p className="muted small">
        What this project gives to the shared component library and what it takes from it. Nothing
        is shared until you say so here. <DocLink doc="libraryPolicy">Who is responsible for what</DocLink>
      </p>
      <h4>Contributing</h4>
      {radios("contribute", choices.contribute, CONTRIBUTE_LABELS)}
      <h4>Documents</h4>
      {radios("documents", choices.documents, DOCUMENTS_LABELS)}
      <h4>Unique components</h4>
      {radios("unique_components", choices.unique_components, UNIQUE_LABELS)}
      <h4>Consuming</h4>
      {radios("consume", choices.consume, CONSUME_LABELS)}
      {shares && (
        <label className="policy-consent" title="Contribution stays off until this is ticked">
          <input
            type="checkbox"
            checked={value.consented}
            onChange={(e) => set({ consented: e.target.checked })}
          />
          <span>{consentText}</span>
        </label>
      )}
      {shares && !value.consented && (
        <p className="muted">
          Contribution stays off until the statement above is agreed to — the settings alone are
          not consent.
        </p>
      )}
    </fieldset>
  );
}

const CLOSED: LibraryPolicyValues = {
  contribute: "never",
  consume: "ask",
  unique_components: "never_contribute",
  documents: "keep_in_project",
  consented: false,
};

/**
 * The New Project dialog's copy: server defaults until the user changes them.
 *
 * `reset()` exists because the dialog component stays mounted between uses —
 * closing it hides a modal, it does not unmount state. Without the reset, a
 * declaration made for one project greeted the next one already filled in,
 * consent tick included: the next board would have shared under a statement
 * its creator never read. Consent is per-project or it is not consent, so the
 * dialog calls reset() every time it opens.
 */
export function useNewProjectPolicy() {
  const [meta, setMeta] = useState<LibraryPolicyDefaults | null>(null);
  const [value, setValue] = useState<LibraryPolicyValues>(CLOSED);
  useEffect(() => {
    getJSON<LibraryPolicyDefaults>("/api/library-policy")
      .then((m) => {
        setMeta(m);
        setValue((v) => ({ ...v, ...m.defaults }));
      })
      .catch(() => {
        /* the server still closes everything when fields are absent */
      });
  }, []);
  const reset = () =>
    setValue(meta ? { ...CLOSED, ...meta.defaults, consented: false } : CLOSED);
  return { meta, value, setValue, reset };
}

/**
 * The Project settings dialog: the same declaration, after creation.
 *
 * Saving is owner-only on the server; a member sees the current state and a
 * refusal that says so rather than a form that silently does nothing.
 */
export function ProjectPolicyPanel({ projectId }: { projectId: string }) {
  const [policy, setPolicy] = useState<LibraryPolicy | null>(null);
  const [value, setValue] = useState<LibraryPolicyValues | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setPolicy(null);
    setValue(null);
    getJSON<LibraryPolicy>(`/api/projects/${projectId}/policy`)
      .then((p) => {
        setPolicy(p);
        setValue({
          contribute: p.contribute,
          consume: p.consume,
          unique_components: p.unique_components,
          documents: p.documents,
          consented: p.consented,
        });
      })
      .catch((e) => setNote(String((e as Error).message)));
  }, [projectId]);

  if (!policy || !value) return <p className="muted">{note ?? "Loading…"}</p>;

  const save = async () => {
    setBusy(true);
    setNote(null);
    try {
      const updated = await putJSON<LibraryPolicy>(`/api/projects/${projectId}/policy`, value);
      setPolicy(updated);
      setValue({
        contribute: updated.contribute,
        consume: updated.consume,
        unique_components: updated.unique_components,
        documents: updated.documents,
        consented: updated.consented,
      });
      setNote("Saved.");
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="policy-panel">
      <PolicyFields
        value={value}
        onChange={setValue}
        choices={policy.choices}
        consentText={policy.consent_text}
      />
      {/* What is on file, not what is being edited: the statement is one
          person saying the project's contributions are theirs to share, and
          everyone on the board can see whose word that is. */}
      {policy.consented && policy.consent_by && policy.consent_at && (
        <p className="muted small">
          Agreed by {policy.consent_by} on {policy.consent_at.slice(0, 10)}.
        </p>
      )}
      {policy.consent_lapsed && (
        <p className="muted">
          This project's earlier agreement no longer stands: the statement has changed since, or
          the person who made it is no longer here. Contribution is off until the wording above is
          agreed to.
        </p>
      )}
      <div className="row">
        {/* Named for what it saves. A bare "Save" at the foot of project
            settings was taken for the whole dialog's. */}
        <button onClick={save} disabled={busy} title="Save these library permissions for this project">
          {busy ? "…" : "Save library policy"}
        </button>
        {note && <span className="muted note">{note}</span>}
      </div>
    </div>
  );
}
