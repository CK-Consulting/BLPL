// A view in a browser tab of its own.
//
// The workspace is one page with no addresses in it: which project is open and
// which tab is showing are state, so a view could not be put beside another
// one, or on a second screen, without opening the whole workspace again and
// clicking back to it. A view that can stand alone gets an address that names
// the project and the view, and App renders just that view for it, behind the
// same sign-in as everything else.
//
// A path, like /invite/<id>, and not a fragment: the server already answers
// any path with the app, and the sign-in screens keep their own state in the
// fragment. What the view is about (the board, or the file) is in the query.

/**
 * The views that can stand alone: the centre's, by the names its tabs have in
 * the code, a file (whichever viewer it opens in), and the git row's history.
 *
 * Not the run controls. A run's live output belongs to the window that
 * started it, and a second set of controls in another window would show a
 * run under way as nothing happening. The run history stands alone, and it
 * has every run and its log.
 */
export const POPOUT_VIEWS = [
  "git",
  "preflight",
  "file",
  "bom",
  "lifecycle",
  "modules",
  "board",
  "schematic",
  "runs",
  "artifacts",
  "reports",
  "release",
  "incoming",
  "changes",
] as const;
export type PopoutView = (typeof POPOUT_VIEWS)[number];
export type Popout = {
  project: string;
  view: PopoutView;
  /** The board the view is about; null is the project's own choice, as in the workspace. */
  board: string | null;
  /** The file, for the view that shows one. */
  path: string | null;
};

/** What each is called on its own page. The tabs' own names (a test holds the
 *  two together); a file's page is named by the file. */
export const POPOUT_TITLES: Record<PopoutView, string> = {
  git: "Commit history and git info",
  preflight: "Preflight",
  file: "File",
  bom: "BOM",
  lifecycle: "Lifecycle",
  modules: "Modules",
  board: "Board",
  schematic: "Schematic",
  runs: "Run history",
  artifacts: "Pipeline Outputs",
  reports: "Reports",
  release: "Release",
  incoming: "Incoming files",
  changes: "Changes",
};

/** The views that are about one board of the project. */
const ABOUT_A_BOARD: ReadonlySet<string> = new Set([
  "preflight", "bom", "board", "schematic", "artifacts", "reports", "release",
]);
export const aboutABoard = (view: PopoutView): boolean => ABOUT_A_BOARD.has(view);

const isView = (v: string): v is PopoutView => (POPOUT_VIEWS as readonly string[]).includes(v);

export function popoutPath(
  project: string,
  view: PopoutView,
  about: { board?: string | null; path?: string | null } = {},
): string {
  const q = new URLSearchParams();
  if (about.board) q.set("board", about.board);
  if (about.path) q.set("path", about.path);
  const query = q.toString();
  return `/view/${encodeURIComponent(project)}/${view}${query ? `?${query}` : ""}`;
}

/** The view an address names (its path and query), or null for every other address. */
export function parsePopout(address: string): Popout | null {
  const cut = address.indexOf("?");
  const pathname = cut < 0 ? address : address.slice(0, cut);
  const m = /^\/view\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (!m || !isView(m[2])) return null;
  const q = new URLSearchParams(cut < 0 ? "" : address.slice(cut + 1));
  let project: string;
  try {
    project = decodeURIComponent(m[1]);
  } catch {
    // Not an address this app wrote: a stray % does not decode.
    return null;
  }
  if (!oneSegment(project)) return null;
  return { project, view: m[2], board: q.get("board") || null, path: q.get("path") || null };
}

/**
 * Whether a project name can be what an address says it is. The page puts it
 * in the path of every request it makes, and an address is something a
 * stranger can write: a name with a separator, a query or a fragment in it
 * would turn "read this project" into a request to some other route, and
 * with the editor on the page, a write to one. The server refuses a
 * separator and a leading dot in a project's name (Projects.project_dir);
 * a `?` or `#` could not have been addressed by the workspace either.
 */
function oneSegment(name: string): boolean {
  return name !== "" && !name.startsWith(".") && !/[/\\?#]/.test(name);
}

/**
 * The address of what a tab of the centre is showing, or null where there is
 * no such page: the run controls, and a file tab with no file open.
 *
 * The board goes only to a view that is about one. The others would carry a
 * name that changes nothing, and two addresses for one page.
 */
export function popoutOfTab(
  project: string,
  tab: string,
  showing: { board: string | null; path: string | null },
): string | null {
  if (tab === "edit" || tab === "kicad") {
    return showing.path ? popoutPath(project, "file", { path: showing.path }) : null;
  }
  // A file's page and the history's are reached by their own controls.
  if (!isView(tab) || tab === "file" || tab === "git") return null;
  return popoutPath(project, tab, { board: ABOUT_A_BOARD.has(tab) ? showing.board : null });
}
