/**
 * The public demo (demo.blpl.app) is this app built with VITE_BLPL_DEMO=1,
 * against a backend running with BLPL_DEMO=1.
 *
 * The server is what enforces it: anything the demo does not offer is refused
 * there whatever this build shows (app/backend/app/demo.py). What the browser
 * does with the flag is leave out the controls that would only be refused,
 * and say on screen what is real and what is not.
 */
export const isDemo = (): boolean => import.meta.env.VITE_BLPL_DEMO === "1";

export type DemoState = {
  active: boolean;
  project: string | null;
  /** The design document of the demo project, by its path in the project. */
  document: string;
  expires_at: string | null;
  /** How long a copy lasts. */
  minutes: number;
};

export const REPO_URL = "https://github.com/CK-Consulting/BLPL";

/** Pipeline options that need a real model or the internet (demo._OPTIONS_OFF). */
export const OPTIONS_OFF: ReadonlySet<string> = new Set(["stage0_llm", "stage0_both", "lifecycle"]);

/** Views with nothing to show here: a lifecycle check asks distributors, and
 *  files only come in from outside by an upload or a fetch. */
const VIEWS_OFF: ReadonlySet<string> = new Set(["lifecycle", "incoming"]);
export const viewShown = (item: { id: string }): boolean => !isDemo() || !VIEWS_OFF.has(item.id);

/** What the scripted assistant knows (demo_llm._SCRIPTS). */
export const CHAT_PROMPTS = [
  "Add a power LED",
  "Round the board's corners",
  "What's on this board?",
  "Check my design",
  "Break it and show me what catches it",
  "Is it ready to order?",
];

/** "2 hours", "90 minutes". */
export function howLong(minutes: number): string {
  if (minutes % 60) return `${minutes} minutes`;
  return minutes === 60 ? "1 hour" : `${minutes / 60} hours`;
}
