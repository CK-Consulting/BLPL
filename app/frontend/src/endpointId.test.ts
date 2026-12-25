import { afterEach, describe, expect, it, vi } from "vitest";

import { endpointNameProblem, newEndpointId } from "./endpointId";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

describe("newEndpointId", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is a UUID in the one spelling the server accepts", () => {
    expect(newEndpointId()).toMatch(UUID);
    expect(newEndpointId()).not.toBe(newEndpointId());
  });

  it("still makes one where randomUUID does not exist", () => {
    // Plain http on a LAN address is not a secure context, and there
    // crypto.randomUUID is undefined: Add threw and nothing was saved.
    vi.stubGlobal("crypto", {
      getRandomValues: (a: Uint8Array) => {
        for (let i = 0; i < a.length; i++) a[i] = (i * 37 + 11) & 0xff;
        return a;
      },
    });
    expect(newEndpointId()).toMatch(UUID);
  });
});

describe("endpointNameProblem", () => {
  it("accepts a name no other endpoint has", () => {
    expect(endpointNameProblem("local qwen", ["work"])).toBeNull();
  });

  it("says what is wrong with one that cannot be used", () => {
    expect(endpointNameProblem("", [])).toMatch(/give the endpoint a name/);
    expect(endpointNameProblem("   ", [])).toMatch(/give the endpoint a name/);
    expect(endpointNameProblem(" work", [])).toMatch(/start or end with a space/);
    expect(endpointNameProblem("x".repeat(129), [])).toMatch(/at most 128/);
    expect(endpointNameProblem("work", ["work"])).toMatch(/already exists/);
  });
});
