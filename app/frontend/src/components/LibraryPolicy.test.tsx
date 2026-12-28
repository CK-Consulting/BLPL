import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PolicyFields, ProjectPolicyPanel } from "./LibraryPolicy";

const CHOICES = {
  contribute: ["never", "enrich_existing", "ask"],
  consume: ["ask", "freely"],
  unique_components: ["never_contribute", "allow"],
  documents: ["keep_in_project", "share"],
};

const CLOSED = {
  contribute: "never",
  consume: "ask",
  unique_components: "never_contribute",
  documents: "keep_in_project",
  consented: false,
};

describe("the component-library declaration", () => {
  it("keeps the consent statement out of sight while nothing is shared", () => {
    // A checkbox for a statement that does not apply invites ticking it "to be
    // safe" — which would leave agreement on file that nobody acted on.
    render(
      <PolicyFields value={CLOSED} onChange={() => {}} choices={CHOICES} consentText="I agree." />,
    );
    expect(screen.queryByRole("checkbox", { name: "The statement." })).toBeNull();
  });

  it("shows the exact consent wording once sharing is chosen", () => {
    render(
      <PolicyFields
        value={{ ...CLOSED, contribute: "enrich_existing" }}
        onChange={() => {}}
        choices={CHOICES}
        consentText="The wording someone is held to."
      />,
    );
    expect(screen.getByText("The wording someone is held to.")).toBeTruthy();
    // And says plainly that settings alone are not consent.
    expect(screen.getByText(/settings alone are\s+not consent/)).toBeTruthy();
  });

  it("reports a choice as a whole value, not a mutation", () => {
    const onChange = vi.fn();
    render(
      <PolicyFields value={CLOSED} onChange={onChange} choices={CHOICES} consentText="t" />,
    );
    fireEvent.click(
      screen.getByLabelText(/Enrich existing parts only/, { exact: false }),
    );
    expect(onChange).toHaveBeenCalledWith({ ...CLOSED, contribute: "enrich_existing" });
  });

  it("spells out why unique components are special", () => {
    // The reasoning is the setting: without "identifying by its presence" on
    // screen, the option reads as bureaucracy and gets flipped without thought.
    render(
      <PolicyFields value={CLOSED} onChange={() => {}} choices={CHOICES} consentText="t" />,
    );
    expect(screen.getByText(/identifying by its presence/)).toBeTruthy();
  });

  it("says in words what happens to a document either way", () => {
    // A data sheet may be under terms that a pinout read from it is not, so
    // the file is its own answer, and the closed one says what still goes.
    render(
      <PolicyFields value={CLOSED} onChange={() => {}} choices={CHOICES} consentText="t" />,
    );
    const keep = screen.getByLabelText(/Documents stay in this project/, { exact: false });
    expect((keep as HTMLInputElement).checked).toBe(true);
    expect(screen.getByText(/by title, revision and checksum only/)).toBeTruthy();
    expect(screen.getByLabelText(/Documents may be shared/, { exact: false })).toBeTruthy();
  });

  it("asks for the statement again when documents are switched on", () => {
    // An agreement given while documents stayed in the project is not an
    // agreement to hand them on. The tick has to be made with the choice it
    // covers on screen.
    const onChange = vi.fn();
    render(
      <PolicyFields
        value={{ ...CLOSED, contribute: "enrich_existing", consented: true }}
        onChange={onChange}
        choices={CHOICES}
        consentText="t"
      />,
    );
    fireEvent.click(screen.getByLabelText(/Documents may be shared/, { exact: false }));
    expect(onChange).toHaveBeenCalledWith({
      ...CLOSED,
      contribute: "enrich_existing",
      documents: "share",
      consented: false,
    });
  });

  it("keeps the statement ticked when documents are switched back off", () => {
    // Sharing less needs no new agreement, and unticking it would turn a
    // project's contribution off behind a change that only narrowed it.
    const onChange = vi.fn();
    render(
      <PolicyFields
        value={{ ...CLOSED, contribute: "enrich_existing", documents: "share", consented: true }}
        onChange={onChange}
        choices={CHOICES}
        consentText="t"
      />,
    );
    fireEvent.click(screen.getByLabelText(/Documents stay in this project/, { exact: false }));
    expect(onChange).toHaveBeenCalledWith({
      ...CLOSED,
      contribute: "enrich_existing",
      documents: "keep_in_project",
      consented: true,
    });
  });
});

// -- whose word a project shares on -------------------------------------------

function stubPolicy(over: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      new Response(
        JSON.stringify({
          contribute: "enrich_existing",
          consume: "ask",
          unique_components: "never_contribute",
          documents: "keep_in_project",
          consented: false,
          consent_text: "The statement.",
          consent_by: null,
          consent_at: null,
          consent_lapsed: false,
          declared: true,
          choices: CHOICES,
          ...over,
        }),
        { status: 200 },
      ),
    ),
  );
}

describe("the agreement on file", () => {
  it("names who agreed and when", async () => {
    // The statement is one person saying it is theirs to share. Everyone on
    // the board should be able to see whose word that is.
    stubPolicy({ consented: true, consent_by: "owner@example.com", consent_at: "2026-12-28T06:00:00+00:00" });
    render(<ProjectPolicyPanel projectId="p" />);
    expect(await screen.findByText(/Agreed by owner@example.com on 2026-12-28/)).toBeTruthy();
  });

  it("says so when an earlier agreement no longer stands", async () => {
    // Without this an owner who agreed last month finds the box unticked and
    // contribution off, and nothing on screen says why.
    stubPolicy({ consent_lapsed: true });
    render(<ProjectPolicyPanel projectId="p" />);
    expect(await screen.findByText(/earlier agreement no longer stands/)).toBeTruthy();
  });

  it("says neither when nobody has agreed to anything", async () => {
    stubPolicy({});
    render(<ProjectPolicyPanel projectId="p" />);
    await screen.findByText("The statement.");
    expect(screen.queryByText(/Agreed by/)).toBeNull();
    expect(screen.queryByText(/no longer stands/)).toBeNull();
  });
});

// -- the dialog forgets between projects --------------------------------------

import { NewProjectButton } from "./ProjectControls";
import { afterEach } from "vitest";

afterEach(() => vi.unstubAllGlobals());

function stubDefaults() {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (String(url).includes("/api/library-policy")) {
        return new Response(
          JSON.stringify({
            defaults: {
              contribute: "never",
              consume: "ask",
              unique_components: "never_contribute",
              documents: "keep_in_project",
            },
            choices: CHOICES,
            consent_text: "The statement.",
          }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 200 });
    }),
  );
}

describe("a fresh declaration per project", () => {
  it("reopening the dialog resets a consent given for the previous project", async () => {
    // The declaration made for one project must never greet the next one
    // already filled in, consent tick included — that would share the next
    // board under a statement its creator never read.
    //
    // This used to be enforced by an explicit reset, because the dialog stayed
    // mounted while closed and closing only hid it. The navbar now opens it and
    // NewProjectButton mounts it only while open, so the stale instance the
    // reset defended against no longer exists. The guarantee is the same and is
    // still worth asserting; what changed is that it is now structural.
    stubDefaults();
    render(<NewProjectButton onCreated={() => {}} />);
    fireEvent.click(screen.getByText("+ Project"));
    await screen.findByText(/Project permissions/);

    fireEvent.click(screen.getByLabelText(/Enrich existing parts only/, { exact: false }));
    // By name: the dialog has other checkboxes now (the commit identity's
    // "also use as my default"), and this is about the consent one.
    fireEvent.click(await screen.findByRole("checkbox", { name: "The statement." }));
    expect((screen.getByRole("checkbox", { name: "The statement." }) as HTMLInputElement).checked).toBe(true);

    fireEvent.click(screen.getByText("Close"));
    fireEvent.click(screen.getByText("+ Project"));
    await screen.findByText(/Project permissions/);

    expect(
      (screen.getByLabelText(/Never — this project contributes nothing/, { exact: false }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    // Nothing shared means no consent statement on screen at all.
    expect(screen.queryByRole("checkbox", { name: "The statement." })).toBeNull();
  });

  it("the dialog is gone from the document once closed", async () => {
    // The structural version of the guarantee above: no mounted instance means
    // no state to carry over, whatever a future edit does to the reset.
    stubDefaults();
    render(<NewProjectButton onCreated={() => {}} />);
    fireEvent.click(screen.getByText("+ Project"));
    await screen.findByText(/Project permissions/);
    fireEvent.click(screen.getByText("Close"));
    expect(screen.queryByText(/Project permissions/)).toBeNull();
  });
});
