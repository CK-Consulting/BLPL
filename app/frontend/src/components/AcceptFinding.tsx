import { type FormEvent, useEffect, useState } from "react";

import { postJSON } from "../api";
import { withBoard } from "../board";
import { Modal } from "./Dialog";

// Accepting one ERC or DRC finding, from the card that shows it.
//
// A finding that is true and intended used to be accepted by writing YAML:
// the rule's type, the parts and nets the violation names, a reason. The entry
// is the same one (project.yaml review.accept); this builds it from the
// violation in front of the person and puts their name and the date beside the
// reason, the way the lifecycle table records who acknowledged a part.
//
// Two bars. A warning asks for a reason. An error is a board KiCad says is
// wrong, so it asks for more: an assessment of why it is there and what
// leaving it risks against fixing it, read before each confirmation can be
// ticked. The server holds both bars; this only makes them visible.

export type FindingRef = { check: "erc" | "drc"; type: string; items: string[] };

type Preview = {
  rule: string;
  parts: string[];
  nets: string[];
  severity: "warning" | "error";
  description: string;
  covers: number;
  reason_min: number;
  confirmations: Record<string, string>;
  assessment_min_own: number;
  accepted_by: string;
};

type Assessment =
  | { available: true; assessment: string; assessed_by: string; token?: string }
  | { available: false; reason: string };

export function AcceptFindingDialog<V>({
  projectId,
  board,
  finding,
  onAccepted,
  onClose,
}: {
  projectId: string;
  board: string | null;
  finding: FindingRef;
  /** The validation report with its new verdict, or null when it could not be recomputed. */
  onAccepted: (validation: V | null) => void;
  onClose: () => void;
}) {
  const base = `/api/projects/${projectId}/acceptance`;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [own, setOwn] = useState("");
  const [reason, setReason] = useState("");
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    postJSON<Preview>(withBoard(`${base}/preview`, board), finding)
      .then((p) => {
        if (!live) return;
        setPreview(p);
        if (p.severity !== "error") return;
        // Asked for as the dialog opens: the assessment is what the person
        // reads before deciding, not a box to fill on the way out.
        postJSON<Assessment>(withBoard(`${base}/assess`, board), finding)
          .then((a) => live && setAssessment(a))
          .catch((e) => live && setAssessment({ available: false, reason: (e as Error).message }));
      })
      .catch((e) => live && setError((e as Error).message));
    return () => {
      live = false;
    };
    // The dialog is opened for one finding and closed; it never changes under it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const isError = preview?.severity === "error";
  const confirmations = Object.entries(preview?.confirmations ?? {});
  const text = reason.trim().replace(/\s+/g, " ");
  const assessed =
    !isError ||
    (assessment?.available === true
      ? true
      : assessment !== null && own.trim().length >= (preview?.assessment_min_own ?? 0));
  const ready =
    preview !== null &&
    text.length >= preview.reason_min &&
    assessed &&
    confirmations.every(([k]) => ticked[k]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!ready || busy || !preview) return;
    setBusy(true);
    setError(null);
    try {
      const out = await postJSON<{ validation: V | null }>(withBoard(base, board), {
        ...finding,
        reason: text,
        confirmations: confirmations.filter(([k]) => ticked[k]).map(([k]) => k),
        assessment: !isError ? null : assessment?.available ? assessment.assessment : own.trim(),
        assessed_by: isError && assessment?.available ? assessment.assessed_by : null,
        // What the server issued with the assessment: without it the text is
        // recorded as the person's own.
        assessment_token: isError && assessment?.available ? (assessment.token ?? null) : null,
      });
      onAccepted(out.validation);
      onClose();
    } catch (err) {
      setError((err as Error).message || "That did not work.");
      setBusy(false);
    }
  };

  const scope = preview
    ? [
        preview.parts.length ? `parts ${preview.parts.join(", ")}` : "",
        preview.nets.length ? `nets ${preview.nets.join(", ")}` : "",
      ].filter(Boolean)
    : [];

  return (
    <Modal onClose={onClose} busy={busy}>
      {(titleId) => (
        <form onSubmit={submit} className="accept-finding">
          <div className="modal-head">
            <h2 id={titleId}>{isError ? "Accept an error" : "Accept this finding"}</h2>
            <button type="button" className="link" aria-label="Close" onClick={onClose} disabled={busy}>
              ✕
            </button>
          </div>
          {error && (
            <div className="modal-notice error" role="alert">
              {error}
            </div>
          )}
          <div className="modal-body">
            {preview === null && !error && <p className="muted">Reading the finding…</p>}
            {preview && (
              <>
                <section>
                  <div>
                    <span className={`sev ${preview.severity}`} /> <code>{finding.type}</code>{" "}
                    <span className="muted small">{preview.description}</span>
                  </div>
                  {finding.items.map((d, i) => (
                    <div key={i} className="small">
                      {d}
                    </div>
                  ))}
                  <p className="muted small">
                    Writes <code>{preview.rule}</code> to <code>review.accept</code> in project.yaml
                    {scope.length > 0 ? `, for ${scope.join(" and ")}` : ""}.{" "}
                    {scope.length === 0
                      ? `This finding names no part and no net, so the entry accepts every ${finding.type} finding on the board, now and after later runs.`
                      : "A later finding of this rule that names only these is accepted too."}{" "}
                    It covers {preview.covers} finding{preview.covers === 1 ? "" : "s"} in the current
                    report. The finding stays listed, under accepted.
                  </p>
                </section>

                {isError && (
                  <section>
                    <h3>Assessment</h3>
                    <p className="muted small">
                      KiCad rates this an error. Read why it is there and what leaving it risks
                      before you accept it.
                    </p>
                    {assessment === null && <p className="muted">Asking the model for an assessment…</p>}
                    {assessment?.available === true && (
                      <>
                        <div className="assessment">{assessment.assessment}</div>
                        <div className="muted small">Written by {assessment.assessed_by}; it saw the finding, not the board.</div>
                      </>
                    )}
                    {assessment?.available === false && (
                      <label className="dialog-field">
                        <span>
                          No model could be asked ({assessment.reason}). Write the assessment yourself: why
                          the error is there, and the risk of leaving it against fixing it (
                          {preview.assessment_min_own} characters at least).
                        </span>
                        <textarea
                          aria-label="Your assessment"
                          rows={5}
                          value={own}
                          onChange={(e) => setOwn(e.target.value)}
                        />
                      </label>
                    )}
                  </section>
                )}

                <section>
                  <label className="dialog-field">
                    <span>
                      Why it is acceptable ({preview.reason_min} characters at least): what was checked
                      and why it is not a problem.
                    </span>
                    <textarea
                      aria-label="Why it is acceptable"
                      rows={3}
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                  </label>
                  {confirmations.map(([key, words]) => (
                    <label key={key} className="check-line">
                      <input
                        type="checkbox"
                        checked={!!ticked[key]}
                        // Not before there is an assessment to have read.
                        disabled={assessment === null}
                        onChange={(e) => setTicked((t) => ({ ...t, [key]: e.target.checked }))}
                      />{" "}
                      {words}
                    </label>
                  ))}
                  <p className="muted small">
                    Recorded as accepted by <strong>{preview.accepted_by}</strong>, today.
                  </p>
                </section>
              </>
            )}
            <div className="dialog-actions">
              <button type="button" onClick={onClose} disabled={busy}>
                Cancel
              </button>
              <button type="submit" className="primary" disabled={!ready || busy}>
                {busy ? "Accepting…" : isError ? "Accept the error" : "Accept"}
              </button>
            </div>
          </div>
        </form>
      )}
    </Modal>
  );
}
