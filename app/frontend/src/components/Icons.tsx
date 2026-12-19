/**
 * Inline SVG icons for the navigation bar.
 *
 * Inline rather than a font or a sprite so an icon cannot arrive after the
 * text it replaces — a navbar that reflows once the webfont lands is the
 * jitter this was meant to remove.
 *
 * Every icon is `aria-hidden`. The accessible name belongs to the control, not
 * the drawing: a button that says "Project Settings" is understandable whether
 * or not its icon renders, and an icon that announces itself alongside a label
 * says everything twice.
 */

type IconProps = { size?: number; className?: string };

function svg(path: React.ReactNode, { size = 16, className = "" }: IconProps) {
  return (
    <svg
      className={`icon ${className}`.trim()}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {path}
    </svg>
  );
}

/**
 * A glyph from the Private Use Area, drawn by whatever font supplies it.
 *
 * Separate from the SVG icons because it depends on something this app does
 * not ship: the codepoint is a Nerd Font one, so it renders on a machine that
 * has a Nerd Font and shows a replacement box on one that does not. That is an
 * acceptable trade only because the *label* lives on the control, never on the
 * drawing — a missing glyph costs recognisability, not the ability to use the
 * button.
 */
export function Glyph({
  codepoint,
  size = 16,
  className = "",
}: {
  codepoint: string;
  size?: number;
  className?: string;
}) {
  return (
    <span
      className={`icon glyph ${className}`.trim()}
      style={{ fontSize: size, lineHeight: 1 }}
      aria-hidden="true"
    >
      {codepoint}
    </span>
  );
}

/** nf-cod-circuit_board. A board is what a project here *is*. */
export const CIRCUIT_BOARD = "\ueabe";

/**
 * Circuit board — project settings.
 *
 * Distinct from the cog on purpose. A cog is the universal mark for "the
 * application's own preferences", and using it for both meant the only thing
 * separating *this project's* settings from *your account's* was position in a
 * crowded bar.
 *
 * The first attempt at this was a hand-written SVG path meant to read as a
 * crossed wrench and screwdriver. It was invented rather than taken from an
 * icon set, and it rendered as a tangle — which is a good argument for using a
 * glyph somebody else drew.
 */
export const ProjectIcon = ({ size = 16, className = "" }: IconProps = {}) => (
  <Glyph codepoint={CIRCUIT_BOARD} size={size} className={className} />
);

/** Cog — the account's and the application's own settings. */
export const Cog = (p: IconProps = {}) =>
  svg(
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1A1.7 1.7 0 0 0 9 19.4a1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1A1.7 1.7 0 0 0 4.6 9a1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z" />
    </>,
    p,
  );

/** Plus in a square — start or clone a project. */
export const PlusSquare = (p: IconProps = {}) =>
  svg(
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M12 8v8M8 12h8" />
    </>,
    p,
  );

/** Speech bubble — the chat panel. */
export const Chat = (p: IconProps = {}) =>
  svg(<path d="M21 11.5a8.4 8.4 0 0 1-9 8.4 8.4 8.4 0 0 1-3.8-.9L3 21l2-4.1A8.4 8.4 0 0 1 12 3a8.4 8.4 0 0 1 9 8.5Z" />, p);

/** Share — invite someone to this project. */
export const Share = (p: IconProps = {}) =>
  svg(
    <>
      <circle cx="18" cy="5" r="3" />
      <circle cx="6" cy="12" r="3" />
      <circle cx="18" cy="19" r="3" />
      <path d="m8.6 13.5 6.8 4M15.4 6.5l-6.8 4" />
    </>,
    p,
  );

/** Open in a new tab. */
export const ExternalLink = (p: IconProps = {}) =>
  svg(
    <>
      <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
      <path d="M15 3h6v6M10 14 21 3" />
    </>,
    p,
  );

/** Folder — the files and runs pane, on a phone. Feather's "folder". */
export const Folder = (p: IconProps = {}) =>
  svg(<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />, p);

/** Panels — the centre pane and its tabs, on a phone. Feather's "layout". */
export const Panels = (p: IconProps = {}) =>
  svg(
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
      <path d="M3 9h18M9 21V9" />
    </>,
    p,
  );

/** Overflow — the rest of the bar, when the bar has run out of room. */
export const Ellipsis = (p: IconProps = {}) =>
  svg(
    <>
      <circle cx="5" cy="12" r="1" />
      <circle cx="12" cy="12" r="1" />
      <circle cx="19" cy="12" r="1" />
    </>,
    p,
  );

/** Sun — light color scheme indicator. */
export const Sun = (p: IconProps = {}) =>
  svg(
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" />
    </>,
    p,
  );

/** Moon — dark color scheme indicator. */
export const Moon = (p: IconProps = {}) =>
  svg(<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z" />, p);

/** Boards & mates — multi-board hierarchy icon. */
export const BoardsIcon = (p: IconProps = {}) =>
  svg(
    <>
      <rect x="9" y="3" width="6" height="6" rx="1" />
      <rect x="3" y="15" width="6" height="6" rx="1" />
      <rect x="15" y="15" width="6" height="6" rx="1" />
      <path d="M12 9v3M6 15v-2a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v2" />
    </>,
    p,
  );

/** Pipeline runner — lightning bolt. */
export const PipelineIcon = (p: IconProps = {}) =>
  svg(<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />, p);

/** Run history — clock with counterclockwise arrow. */
export const HistoryIcon = (p: IconProps = {}) =>
  svg(
    <>
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5" />
      <path d="M12 7v5l3 2" />
    </>,
    p,
  );

/** Modules / layers — stacked planes. */
export const LayersIcon = (p: IconProps = {}) =>
  svg(
    <>
      <polygon points="12 2 2 7 12 12 22 7 12 2" />
      <polyline points="2 12 12 17 22 12" />
      <polyline points="2 17 12 22 22 17" />
    </>,
    p,
  );

/** Release package — download tray. */
export const ReleaseIcon = (p: IconProps = {}) =>
  svg(
    <>
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="7 10 12 15 17 10" />
      <line x1="12" y1="15" x2="12" y2="3" />
    </>,
    p,
  );

/** Design mode — document with code brackets. */
export const DesignIcon = (p: IconProps = {}) =>
  svg(
    <>
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z" />
      <polyline points="14 2 14 8 20 8" />
      <path d="M9 13h6M9 17h4" />
    </>,
    p,
  );

/** Verify mode — shield with check. */
export const VerifyIcon = (p: IconProps = {}) =>
  svg(
    <>
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z" />
      <path d="m9 12 2 2 4-4" />
    </>,
    p,
  );

/** Bottom status drawer icon. */
export const PanelBottom = (p: IconProps = {}) =>
  svg(
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M3 15h18" />
    </>,
    p,
  );

/** Search / command jump icon. */
export const SearchIcon = (p: IconProps = {}) =>
  svg(
    <>
      <circle cx="11" cy="11" r="7" />
      <path d="m21 21-4.3-4.3" />
    </>,
    p,
  );
