import { LOCKUP_WIDTH, MARK, SMALL_MARK, WORD } from "./logoPaths";

/** Below this height the # and the lower layer blur, so the simpler drawing
    takes over. */
const SMALL_BELOW = 40;

/**
 * The BLPL mark: a design document that becomes a board, with one trace
 * running through both. `size` is the height in pixels; with the word it is
 * about three times as wide.
 *
 * Inline SVG rather than an image file, for two reasons that both matter on the
 * screens it appears on. It takes its colours from the theme (`--logo-*` in
 * styles.css, and `currentColor` for the word), so the same component works on
 * dark and light chrome without a second asset; and it needs no network
 * request, for an image or for a font, so it is present on the very first paint
 * of the unlock screen, which is exactly the screen where not knowing what app
 * you are looking at is the problem.
 */
export function Logo({ size = 32, withText = false }: { size?: number; withText?: boolean }) {
  const small = size < SMALL_BELOW;
  // The small drawing starts 6 units further left, so its box does too.
  const left = small ? -6 : 0;
  const width = (withText ? LOCKUP_WIDTH : 96) - left;
  return (
    <svg
      className="logo"
      width={Math.round((size * width) / 96)}
      height={size}
      viewBox={`${left} 0 ${width} 96`}
      role="img"
      aria-label="BLPL"
      xmlns="http://www.w3.org/2000/svg"
    >
      {small ? (
        <>
          <path className="logo-copper" d={SMALL_MARK.doc} />
          <path className="logo-top" d={SMALL_MARK.top} />
          <path className="logo-copper" d={SMALL_MARK.trace} />
        </>
      ) : (
        <>
          <path className="logo-copper" d={MARK.doc} />
          <path className="logo-top" d={MARK.top} />
          <path className="logo-low" d={MARK.low} />
          <path className="logo-copper" d={MARK.trace} />
        </>
      )}
      {withText && <path fill="currentColor" d={WORD} />}
    </svg>
  );
}
