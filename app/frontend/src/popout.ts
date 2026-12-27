// A view in a browser tab of its own.
//
// The workspace is one page with no addresses in it: which project is open and
// which tab is showing are state, so a view could not be put beside another
// one, or on a second screen, without opening the whole workspace again and
// clicking back to it. A view that can stand alone gets an address that names
// the project and the view, and App renders just that view for it, behind the
// same sign-in as everything else.
//
// A path, like /invite/<id>, and not a query or a fragment: the server already
// answers any path with the app, and the sign-in screens keep their own state
// in the fragment.

/** The views that can stand alone. */
export const POPOUT_VIEWS = ["git"] as const;
export type PopoutView = (typeof POPOUT_VIEWS)[number];
export type Popout = { project: string; view: PopoutView };

/** What each is called: on its own page, and on the control that opens it. */
export const POPOUT_TITLES: Record<PopoutView, string> = {
  git: "Commit history and git info",
};

export function popoutPath(project: string, view: PopoutView): string {
  return `/view/${encodeURIComponent(project)}/${view}`;
}

/** The view an address names, or null for every other address. */
export function parsePopout(pathname: string): Popout | null {
  const m = /^\/view\/([^/]+)\/([^/]+)\/?$/.exec(pathname);
  if (!m || !(POPOUT_VIEWS as readonly string[]).includes(m[2])) return null;
  try {
    return { project: decodeURIComponent(m[1]), view: m[2] as PopoutView };
  } catch {
    // Not an address this app wrote: a stray % does not decode.
    return null;
  }
}
