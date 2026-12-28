// Prints the nginx line for the page's Content-Security-Policy.
//
// The page has one inline script, the import map ecad-viewer needs, and naming
// it by its hash is what lets every other inline script be refused. The hash is
// taken from the built page, so editing the import map cannot leave the policy
// behind.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const html = readFileSync(process.argv[2], "utf8");
const inline = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/g)].map(
  (m) => `'sha256-${createHash("sha256").update(m[1]).digest("base64")}'`,
);
if (inline.length === 0) throw new Error("no import map in the built page: has index.html changed?");

const policy = [
  "default-src 'self'",
  // wasm: the 3D viewer. blob: the workers it and the diagrams start.
  `script-src 'self' 'wasm-unsafe-eval' blob: ${inline.join(" ")}`,
  "worker-src 'self' blob:",
  // Diagrams and the board viewer write their styles in place.
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  // Nothing typed into the demo can be sent anywhere else by the page.
  "connect-src 'self' blob: data:",
  "frame-src 'self' blob:",
  "object-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-ancestors 'none'",
];
console.log(`add_header Content-Security-Policy "${policy.join("; ")}" always;`);
