// One place for every API call, so authentication is attached in exactly one
// place and a 401 means exactly one thing everywhere: the Clerk session is no
// longer valid here.
//
// The token is fetched per request rather than cached. Clerk session tokens are
// short-lived by design and getToken() refreshes them transparently, so holding
// one in a module variable would work right up until it quietly expired
// mid-session — the failure mode being "the app stops working after a while",
// which is miserable to diagnose.

import type { ShapeSpec as BoardShape } from "./boardShape";

let getToken: () => Promise<string | null> = async () => null;
let onLocked: () => void = () => {};
let onNeedsUnlock: () => void = () => {};

/** Installed once by AuthGate from Clerk's useAuth(). */
export function setTokenGetter(fn: () => Promise<string | null>) {
  getToken = fn;
}

export function setLockedHandler(fn: () => void) {
  onLocked = fn;
}

/**
 * Installed by AuthGate. Called when a route answers 423 without naming a
 * project to open — the session holds no key, and only the user can supply it.
 *
 * Separate from setLockedHandler because the two need opposite screens: that
 * one means the server rejected the token entirely, this one means the token is
 * fine and the key derived from a passphrase is gone. The server keeps that key
 * in memory only, so this arrives on every restart — routine, not an error.
 */
export function setUnlockNeededHandler(fn: () => void) {
  onNeedsUnlock = fn;
}

let onAdminEnterNeeded: () => void = () => {};
/** Called when an admin route says the passkey step is needed (again). Only
 *  the admin interface sets this; the workspace never calls an admin route. */
export function setAdminEnterHandler(fn: () => void) {
  onAdminEnterNeeded = fn;
}

/**
 * An HTTP failure that still knows what the server said.
 *
 * `throw new Error(detail)` flattened every response to a sentence, which is
 * fine for showing and useless for acting on: the 409 that means "your own turn
 * is still running, here is its id" arrived as prose the caller could only
 * print. FastAPI's `detail` is allowed to be an object, so this keeps it.
 */
export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  const token = await getToken();
  return fetch(path, {
    ...init,
    // Same-origin in prod (nginx) and dev (Vite proxy). The __session cookie
    // rides along too and the backend accepts either, but the explicit header
    // is what this client intends to send.
    credentials: "same-origin",
    // Only a string body is JSON; a FormData body must NOT get a Content-Type
    // here, or the browser's multipart boundary never makes it onto the wire.
    headers: {
      ...(typeof init?.body === "string" ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init?.headers,
    },
  });
}

// One open per sealed project, however many requests discover it is sealed.
// A page load asks a project for several things at once, every one of them got
// its own 423, and every one of them sent its own open: six in 75 ms on the day
// that raced the server's unseal into restoring a repository without its HEAD.
// The server now serialises opens, and this stops the storm at the source.
const opening = new Map<string, Promise<boolean>>();

function openOnce(project: string): Promise<boolean> {
  let p = opening.get(project);
  if (!p) {
    p = send(`/api/projects/${project}/open`, { method: "POST" })
      .then((r) => r.ok)
      .catch(() => false)
      .finally(() => opening.delete(project));
    opening.set(project, p);
  }
  return p;
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  let res = await send(path, init);

  // 423: the project's files are encrypted at rest and nobody has them open.
  // Decrypt and retry, rather than showing an error or a "decrypt" button.
  //
  // This is not skipping a check. A 423 only ever arrives in response to a
  // request the user just made *to that project*, so the intent is already
  // established, and the key that opens it is in their session either way — a
  // second click would add friction and no security. Sealing protects a stolen
  // disk, not a signed-in user asking for their own files, and the UI should
  // say the same thing the threat model does.
  //
  // The header, not the status: these routes also answer 423 for "your session
  // has no key", which needs the opposite response — send the user to unlock,
  // do not retry. Only the sealed case names a project to open.
  const sealed = res.status === 423 ? res.headers.get("X-BLPL-Sealed") : null;
  if (sealed) {
    // Once. A second 423 means opening did not work, and retrying in a loop
    // would turn one bad state into a request storm.
    if (await openOnce(sealed)) res = await send(path, init);
  } else if (res.status === 423) {
    // The other 423: the session has no key. Nothing to retry — a passphrase
    // has to be typed — so ask for it instead of letting the status reach a
    // component, which rendered it as the bare number "423" in whichever pane
    // happened to make the request.
    onNeedsUnlock();
  }

  // The admin interface's door has closed (idle too long, or never opened).
  // The header, not the status: a 403 is also what an admin without the right
  // privilege gets, and that one is an answer to show, not a door to reopen.
  if (res.status === 403 && res.headers.get("X-BLPL-Admin") === "enter") onAdminEnterNeeded();

  // 401 anywhere means the session is gone — surface it once, centrally, and
  // let the gate show the sign-in.
  if (res.status === 401) onLocked();
  return res;
}

/**
 * A project file path, made safe to put in a URL path.
 *
 * Each segment is encoded and the `/` between them kept, because the routes
 * take `{name:path}` and the server decodes each `%xx` back. Interpolated raw,
 * a valid filename stopped being one: `victim.md#draft.md` was sent as
 * `victim.md` with a fragment the browser never transmits, so saving the
 * renamed file overwrote an unrelated one (Codex, PR #17). `?` and `%` break
 * the same way. Every URL that carries a project path goes through here.
 */
export function encodePath(path: string): string {
  return path.split("/").map(encodeURIComponent).join("/");
}

export async function getJSON<T>(path: string): Promise<T> {
  const res = await request(path);
  if (!res.ok) await fail(res);
  return res.json();
}

export async function postJSON<T>(path: string, body?: unknown): Promise<T> {
  const res = await request(path, {
    method: "POST",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) await fail(res);
  return res.json();
}

export async function putJSON<T>(path: string, body: unknown): Promise<T> {
  const res = await request(path, { method: "PUT", body: JSON.stringify(body) });
  if (!res.ok) await fail(res);
  return res.json();
}

export async function postForm<T>(path: string, form: FormData): Promise<T> {
  const res = await request(path, { method: "POST", body: form });
  if (!res.ok) await fail(res);
  return res.json();
}

export async function del(path: string): Promise<void> {
  const res = await request(path, { method: "DELETE" });
  if (!res.ok) await fail(res);
}

/**
 * Fetch a file the server offers as a download and hand it to the browser.
 *
 * A plain link cannot carry the bearer token, so the file is fetched like any
 * other request and saved from a blob, under the name the server gives in
 * Content-Disposition (or `fallback`).
 */
export async function download(path: string, fallback: string): Promise<void> {
  const res = await request(path);
  if (!res.ok) await fail(res);
  const blob = await res.blob();
  const named = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = named ? named[1] : fallback;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** A DELETE whose answer matters — the body when there is one, else null. */
export async function delJSON<T>(path: string): Promise<T | null> {
  const res = await request(path, { method: "DELETE" });
  if (!res.ok) await fail(res);
  const text = await res.text();
  return text ? (JSON.parse(text) as T) : null;
}

// Read an SSE body and dispatch each frame. Used for run streams, which are
// POST/GET fetches (EventSource is GET-only and can't carry our session
// semantics through the Vite proxy identically). Resolves when the stream
// ends; aborting the signal just stops reading — since runs became durable,
// disconnecting a reader no longer stops anything server-side.
export async function readSSE(
  url: string,
  init: RequestInit,
  onEvent: (event: string, payload: any) => void,
): Promise<void> {
  const res = await request(url, init);
  if (!res.ok || !res.body) {
    const { message, detail } = await errorParts(res);
    throw new ApiError(
      message || `stream failed to start: ${res.status}`,
      res.status,
      detail,
    );
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n"); // SSE frames are blank-line separated
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      let event = "message";
      let data = "";
      for (const ln of frame.split("\n")) {
        if (ln.startsWith("event:")) event = ln.slice(6).trim();
        else if (ln.startsWith("data:")) data += ln.slice(5).trim();
      }
      if (data) onEvent(event, JSON.parse(data));
    }
  }
}

/** The detail as sent, plus the best sentence available for a human. */
async function errorParts(res: Response): Promise<{ message: string; detail: unknown }> {
  try {
    const body = await res.clone().json();
    const detail = body?.detail;
    if (typeof detail === "string") return { message: detail, detail };
    // A structured detail still owes the user a sentence; `message` is the
    // field this codebase puts it in.
    if (detail && typeof detail === "object") {
      const msg = (detail as any).message;
      return { message: typeof msg === "string" ? msg : "", detail };
    }
    return { message: "", detail: undefined };
  } catch {
    return { message: "", detail: undefined };
  }
}

async function fail(res: Response): Promise<never> {
  const { message, detail } = await errorParts(res);
  // statusText is empty over HTTP/2, and an unhandled server error has no
  // JSON detail, so without the status fallback the message was "" — and every
  // `{error && ...}` in the UI rendered nothing at all for a failed request.
  throw new ApiError(
    message || res.statusText || `Request failed (HTTP ${res.status})`,
    res.status,
    detail,
  );
}

// --- typed shapes the UI consumes ---

/** Unauthenticated probe: can this deployment accept sign-ins at all?
 *  Distinguishes "you are signed out" from "this server has no Clerk issuer
 *  configured", which look identical in the browser and have entirely
 *  different remedies. */
export type AuthConfig = { clerk_configured: boolean };

/** One choice in the setup screen's provider picker. Sourced from
 *  app/backend/app/providers.py, whose facts come from hermes-agent (MIT). */
export type ProviderInfo = {
  id: string;
  label: string;
  kind: string;
  description: string;
  signup_url: string;
  base_url: string;
  default_model: string;
  suggested_models: string[];
  needs_key: boolean;
  needs_base_url: boolean;
  vision: boolean;
  key_hint: string;
  /** Which inputs to render. Varies by provider: Ollama needs no key, a
   *  self-hosted endpoint needs a base URL, Anthropic needs neither. */
  fields: string[];
};

/** Where the user is in setup, and whether this session can decrypt anything. */
export type OnboardingState = {
  complete: boolean;
  has_passphrase: boolean;
  endpoints_with_keys: string[];
};

export type LockState = { unlocked: boolean; has_passphrase: boolean };

/** Who the *backend* thinks you are. Clerk telling the browser it is signed in
 *  and the backend agreeing are two different facts, and they can disagree — a
 *  token from another Clerk instance, or a misconfigured issuer. */
export type Me = { id: number; clerk_user_id: string; email: string };

/** A stored key: which endpoint it is for, by the endpoint's id, and when it
 *  last changed. Never the key. */
export type SecretMeta = { endpoint: string; updated_at: string };

/** A named place to send an LLM request. Several of one kind is normal — each
 *  keeps its own key. */
export type EndpointConfig = {
  /** What the endpoint is. Routes, keys and every request about it use this;
   *  it never changes. */
  id: string;
  /** What its owner calls it. Shown, and nothing more: it can be changed
   *  without touching a route or a key. Unique among one person's endpoints. */
  name: string;
  kind: string;
  model: string;
  base_url: string;
  auth: string;
  vision: boolean;
  needs_key: boolean;
  /** Whether *you* can run on this endpoint. Per-user: another user having a key
   *  for the same endpoint says nothing about whether yours will run. True for
   *  a keyless endpoint. */
  has_key: boolean;
  /** The names of the headers your requests to this endpoint carry beside its
   *  key, for a server behind a proxy that asks for a credential of its own.
   *  Names only: a value is stored write-only, like a key. */
  headers?: string[];
  /** The most tokens it is asked to write in one reply, where its owner said.
   *  Null or absent is "work it out": what its server states for the model,
   *  else a usual amount that is raised when a reply is cut short. */
  max_output_tokens?: number | null;
};

export type Settings = {
  endpoints: EndpointConfig[];
  /**
   * Routes that are actually *stored*. A task absent here has no route of its
   * own and inherits `default` — which is a different statement from routing it
   * explicitly, and the distinction is load-bearing: echoing an inherited value
   * back as an explicit route is what deadlocked this screen.
   *
   * A chain is a list of endpoint ids, here and in `effective`.
   */
  tasks: Record<string, string[]>;
  /** What each task resolves to today, fallbacks applied. For display. */
  effective: Record<string, string[]>;
  /** Configurations that are legal but will fail at request time. */
  warnings: string[];
  /** endpoint id → what its chosen model can do, where the server will say. */
  endpoint_capabilities: Record<string, string[]>;
  known_kinds: string[];
  known_tasks: string[];
  vision_tasks: string[];
  secrets: SecretMeta[];
  /** Shows Settings → Admin. The admin routes check for themselves. */
  is_admin?: boolean;
  /** Which administrator this account is, and the categories of configuration
   *  it may change. An admin with none reads the admin side and no more. */
  admin?: { role: "super_admin" | "admin" | null; privileges: string[] };
};

/** Settings → Admin → Network access (GET /api/admin/egress). */
/** Whether this account administers the installation, and whether it has
 *  gone through the passkey step into the admin interface in this session. */
export type AdminState = {
  email: string;
  role: "super_admin" | "admin";
  privileges: string[];
  entered: boolean;
  has_passkey: boolean;
  idle_minutes: number;
};

export type AdminRoles = {
  super_admin: string | null;
  categories: string[];
  admins: {
    id: number;
    email: string;
    role: "admin";
    privileges: string[];
    /** Granted here, so changeable here. */
    granted: boolean;
    /** Named in the deployment's BLPL_ADMIN_EMAILS, which this page cannot edit. */
    from_environment: boolean;
  }[];
  events: { by: string; who: string; action: string; detail: string; at: string }[];
};

export type AdminUser = {
  id: number;
  email: string;
  created_at: string;
  last_seen_at: string;
  onboarded: boolean;
  projects: number;
  role: "super_admin" | "admin" | null;
  privileges: string[];
};

export type AdminDiagnostics = {
  version: string;
  schema: string | null;
  accounts: number | null;
  invited: number | null;
  projects: number | null;
  sealed: number | null;
  open_workspaces: number | null;
  runs: Record<string, number> | null;
  disk: { path: string; total: number; used: number; free: number } | null;
  services: Record<string, boolean | null>;
};

export type AdminConfig = {
  categories: string[];
  settings: {
    name: string;
    category: string;
    about: string;
    value: string;
    /** `admin`: set from the admin interface, over the deployment's value. */
    source: "environment" | "default" | "admin";
    /** `now`: can be changed here and takes effect at once. */
    applies: "now" | "restart";
    min?: number;
    max?: number;
    /** What it goes back to when the admin's value is removed. */
    deployment_value?: string;
  }[];
};

export type AdminCommit = {
  sha: string;
  by: string;
  at: string;
  summary: string;
  /** False for a commit that did not come from the admin interface. */
  made_here: boolean;
  files: string[];
};

export type AdminHistory = {
  commits: AdminCommit[];
  files: { name: string; text: string }[];
};

export type AdminEgress = {
  /** Whether runs go through the egress proxy at all. */
  enforced: boolean;
  /** Shipped with BLPL: every run may reach these over HTTPS. Read only. */
  defaults: string[];
  /** Shipped: git over ssh (port 22). Read only. */
  git_ssh_hosts: string[];
  /** Added by administrators, for every run: HTTPS always, and git over ssh
   *  (port 22) only where `ssh` is set for that entry. */
  hosts: { host: string; ssh: boolean; added_by: string; added_at: string }[];
  /** Who added, removed or changed what, newest first. `ssh` is the entry's
   *  setting after the change. */
  events: { host: string; action: "added" | "removed" | "changed"; ssh: boolean; by: string; at: string }[];
};

export type FabReadiness = {
  placeholders: number;
  emitter_defects: number;
  blocked: boolean;
};

export type Project = {
  id: string;
  /** Encrypted at rest, with nobody in it. */
  sealed: boolean;
  /** Null while sealed, and typed that way on purpose: answering these would
   *  mean decrypting the project, which is precisely what has not happened.
   *  Typing them as numbers and sending zeroes would describe every sealed
   *  project as an empty one. */
  markdown_files: number | null;
  has_schematic: boolean | null;
  has_pcb: boolean | null;
  is_git: boolean | null;
  fab: FabReadiness | null;
  /** You own it, as opposed to it having been shared with you. Only the owner
   *  can change who has access. */
  owned: boolean;
  /** What you may do here beyond reading. Empty is read-only. */
  privileges: ProjectPrivilege[];
  /** How many people besides the owner can open it. */
  shared_with: number;
};

export type ActivityEntry = {
  id: number;
  project: string;
  kind: string;
  /** How to read the kind aloud. Comes from the server so a new kind cannot
   *  surface here as a raw enum nobody recognises. */
  verb: string;
  detail: string;
  who: string;
  at: string;
};

export type DashboardProject = {
  id: string;
  owned: boolean;
  members: number;
  /** Encrypted at rest with nobody in it. The counts below are what the server
   *  could see without decrypting, so they are zeroes rather than truth while
   *  this is set — the card must not present them as a description. */
  sealed: boolean;
  markdown_files: number;
  has_schematic: boolean;
  has_pcb: boolean;
  is_git: boolean;
  fab: FabReadiness | null;
  /** Where you left off. Personal — a colleague's busy afternoon must not
   *  reorder your list. */
  last_touched_by_me: string | null;
  /** What moved while you were away. The useful one for a shared project. */
  last_activity: string | null;
};

export type Dashboard = {
  projects: DashboardProject[];
  activity: ActivityEntry[];
  invitations: Invitation[];
};

/** What a project's creator can grant a collaborator beyond reading it. The
 *  names are the server's; a membership with none of them is read-only. */
export const PROJECT_PRIVILEGES = ["write", "archive", "delete", "settings"] as const;
export type ProjectPrivilege = (typeof PROJECT_PRIVILEGES)[number];

export type ProjectMember = {
  id: number;
  email: string;
  role: string;
  is_you: boolean;
  privileges: ProjectPrivilege[];
};

export type PendingInvite = {
  id: number;
  email: string;
  expires_at: string;
  /** What they will be able to do once they accept. */
  privileges: ProjectPrivilege[];
};

export type ProjectMembers = {
  owned_by_me: boolean;
  members: ProjectMember[];
  /** Offers not yet answered. Shown to every member: someone about to be able
   *  to read this is worth seeing before they arrive, not after. */
  invited: PendingInvite[];
};

/** An offer of access waiting for you. Not nested under a project, because you
 *  cannot reach that project yet — a route beneath it would 404. */
export type Invitation = {
  id: number;
  project: string;
  invited_by: string;
  expires_at: string;
};

export type ImportResult = {
  ok: boolean;
  id: string;
  imported: number;
  files: string[];
  skipped: { name: string; reason: string }[];
};

export type GitStatus = {
  branch: string;
  ahead: number;
  behind: number;
  dirty: boolean;
  has_remote: boolean;
  /** Which remote the Push button acts on. "origin" for a clone, but a
   *  hand-made repository need not have one. */
  remote_name: string;
  /** Where it points. Any credential embedded in the URL is replaced
   *  server-side, so this is safe to display and to screenshot. */
  remote_url: string;
  /** Has a remote but has never been pushed to it. `ahead` then counts what
   *  the remote lacks, and pushing is allowed with a clean tree. */
  unpublished?: boolean;
  /** Why pull and push would refuse the remote as configured (several URLs,
   *  or a fetch URL and a different push URL), else empty. When set, `ahead`
   *  and `unpublished` are not measured and say nothing. */
  remote_problem?: string;
  /** auto | manual, or null for a project created before anyone was asked
   *  (it behaves as manual). */
  push_policy?: "auto" | "manual" | null;
  /** Minutes idle before the project is sealed again; null is the default. */
  idle_seal_minutes?: number | null;
  idle_seal_default?: number;
  /** This member's last push, automatic or by hand. A failure stays here
   *  until a later push succeeds. Null when they have never pushed. */
  last_push?: { at: string; ok: boolean; error: string; seq?: number } | null;
  /** False when a commit by this user would be refused for want of a commit
   *  identity — neither one for this project nor an account default. */
  has_identity?: boolean;
};

export type RemoteCheck = {
  status: "ok" | "auth_failed" | "not_found" | "read_only" | "error";
  ok: boolean;
  /** Only meaningful when ok. A new project needs an empty repository. */
  empty: boolean | null;
  message: string;
  /** git's own explanation, redacted server-side. */
  detail: string;
  /** The saved credential that was used, when one matched the host. */
  credential: string | null;
  /** The write check's own answer, separate from readability and emptiness:
   *  true, false, or null when it did not run. */
  writable?: boolean | null;
};

export type NewProjectDefaults = {
  identity: { name: string; email: string };
  identity_is_default: boolean;
  manual_push_warning: string;
};

export type LibraryPolicyValues = {
  contribute: string;
  consume: string;
  unique_components: string;
  /** Whether the files themselves go with what is contributed. */
  documents: string;
  consented: boolean;
};

export type LibraryPolicyChoices = {
  contribute: string[];
  consume: string[];
  unique_components: string[];
  documents: string[];
};

export type LibraryPolicy = LibraryPolicyValues & {
  consent_text: string;
  /** Who agreed to the wording in force, and when. Null when nobody has. */
  consent_by: string | null;
  consent_at: string | null;
  /** An agreement is on file and no longer stands: the wording changed, or
   *  whoever made it is gone. */
  consent_lapsed: boolean;
  declared: boolean;
  choices: LibraryPolicyChoices;
};

export type LibraryPolicyDefaults = {
  defaults: { contribute: string; consume: string; unique_components: string; documents: string };
  choices: LibraryPolicyChoices;
  consent_text: string;
};

export type GitEndpointMeta = {
  name: string;
  host: string;
  method: string;
  username: string | null;
  updated_at: string;
  /** Other rows matching the same host — only a pre-upgrade database has any,
   *  and clone, pull and push refuse to choose until one is removed. */
  conflicts_with?: string[];
};

export type GitEndpoints = {
  endpoints: GitEndpointMeta[];
  presets: { name: string; host: string; method: string; username: string }[];
  methods: string[];
};

export type ConversationMeta = {
  slug: string;
  filename: string;
  started_at: string;
  message_count: number;
  last_message_at: string | null;
  /** Off the picker, but kept — a transcript is a record, so nothing deletes it. */
  archived: boolean;
};

/** One persisted line of a conversation. `role` is free-form by design: user,
 *  assistant, tool_results, error. */
export type ChatMessage = {
  role: string;
  content: string;
  timestamp: string;
  metadata?: {
    blocks?: {
      type: string;
      name?: string;
      input?: unknown;
      is_error?: boolean;
      /** Set on image/document blocks: the id the attachment store filed it under. */
      attachment?: string;
      media_type?: string;
    }[];
    model?: string;
    usage?: { input_tokens: number; output_tokens: number };
  };
};

export type Proposal = {
  id: string;
  path: string;
  rationale: string;
  base_sha: string | null;
  status: string;
  created_at: string;
  conversation: string;
  creates_file: boolean;
  new_content: string;
};

export type Run = {
  id: string;
  project: string;
  kind: string;
  started_at: string; // UTC "YYYY-MM-DD HH:MM:SS" from SQLite
  ended_at: string | null;
  exit_code: number | null;
  running: boolean;
  /** queued | running | cancelling | done …, as the run queue records it. */
  status?: string;
  /** The email of whoever started it; "" for a run nobody started. */
  by?: string;
};

/** One board's project.yaml, plus whether it currently validates. */
/** A cutout or keepout: a shape, optionally following a part, plus what it forbids. */
export type BoardFeature = BoardShape & {
  name?: string;
  anchor?: string;
  layers?: string[];
  forbid?: string[];
};

export type ImpedanceMode = "single_ended" | "differential" | "coplanar";

/** A class's impedance as project.yaml may spell it: true is 50 ohms
 *  single-ended, a number is ohms, a mapping says all three. */
export type Impedance =
  | true
  | number
  | {
      ohms?: number;
      mode?: ImpedanceMode;
      tolerance_pct?: number;
      layers?: string[];
      reference?: string[];
    };

export type NetClass = {
  trace_width?: number;
  clearance?: number;
  via_dia?: number;
  via_drill?: number;
  diff_pair_width?: number;
  diff_pair_gap?: number;
  coplanar_gap?: number;
  impedance?: Impedance | false;
  [k: string]: unknown;
};

export type ImpedanceTag = {
  nets: string;
  ohms?: number;
  mode?: ImpedanceMode;
  tolerance_pct?: number;
  class?: string;
};

/** The `fabrication:` block of project.yaml. Every key is optional: one left
 *  out is printed in board-specs.md as not specified, so the fab's standard
 *  applies. `false` is an answer ("no gold fingers"), not an absence. */
export type Fabrication = {
  copper_oz?: { outer?: number; inner?: number };
  material?: string;
  tg_c?: number;
  mask_color?: string;
  silk_color?: string;
  gold_fingers?: false | { bevel_deg?: number };
  via_protection?: string;
  castellated?: boolean;
  /** The fab whose published limits routing holds the board to. */
  design_rules?: string;
};

export type BoardConfig = {
  board: string;
  exists: boolean;
  valid: boolean;
  /** Field-qualified messages from the schema, e.g. "project.dimensions: ...". */
  errors: string[];
  config: {
    project?: {
      name?: string;
      board_id?: string;
      dimensions?: [number, number];
      stackup?: { layers?: number; thickness?: number; finish?: string };
    };
    /** Outline, cutouts and keepouts; shapes as in src/boardShape.ts. */
    boundaries?: {
      board_outline?: BoardShape & { type?: string; start?: unknown; end?: unknown };
      cutouts?: BoardFeature[];
      keepouts?: BoardFeature[];
      [k: string]: unknown;
    };
    net_classes?: Record<string, NetClass>;
    /** Which nets need controlled impedance, by name. */
    controlled_impedance?: ImpedanceTag[];
    /** What the fab builds the bare board from; printed in board-specs.md. */
    fabrication?: Fabrication;
    [k: string]: unknown;
  };
  /** The pipeline's own schema, so the form's fields cannot drift from it. */
  schema: Record<string, unknown>;
  /** Each setting's name, help and hint, by path (project_config.help.v1.json). */
  help?: Record<string, { label: string; help: string; hint?: string; unit?: string; default?: string }>;
};

/** One switch a pipeline run accepts (GET /api/pipeline/options). */
export type RunOption = {
  id: string;
  /** The stages it acts on; offered when the run reaches one of them. */
  stages: string[];
  label: string;
  help: string;
  hint: string;
  /** Options sharing a group exclude one another. */
  group: string;
};

/** One project's task routing: the account default, and what overrides it. */
export type ProjectRouting = {
  project_id: string;
  tasks: string[];
  /** Your endpoints: the id a chain holds, and the name to show for it. */
  endpoints: { id: string; name: string }[];
  /** task -> chain of endpoint ids, from the account settings. */
  defaults: Record<string, string[]>;
  /** task -> chain of endpoint ids, for this project only. A task absent here
   *  is not overridden. */
  overrides: Record<string, string[]>;
};
