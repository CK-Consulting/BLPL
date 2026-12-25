/** The id a new endpoint is given before it is first saved.
 *
 *  An endpoint is known by an id and only shown by its name, so that a name
 *  can change without a route or a key noticing. The id is made here, not by
 *  the server, because the same click that adds an endpoint goes on to store
 *  its key, and a key is stored under the id.
 *
 *  `crypto.randomUUID` exists only in a secure context. Reached over plain
 *  http on a LAN address it is undefined, and Add would throw there, so the
 *  same value is built from `getRandomValues`, which has no such limit.
 */
export function newEndpointId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40; // version 4
  b[8] = (b[8] & 0x3f) | 0x80; // RFC 4122 variant
  const hex = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

/** Why a name cannot be used for an endpoint, or null when it can. The server
 *  holds the same rules; saying it here names the problem beside the box. */
export function endpointNameProblem(name: string, others: string[]): string | null {
  if (!name.trim()) return "give the endpoint a name";
  if (name !== name.trim()) return "a name cannot start or end with a space";
  if (name.length > 128) return "a name is at most 128 characters";
  if (others.includes(name)) return `an endpoint named ${name} already exists`;
  return null;
}
