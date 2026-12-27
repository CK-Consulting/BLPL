import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SettingsPanel } from "./Settings";

// An endpoint is its id. The name is what its owner calls it, and was once
// also how its key was filed and how a route referred to it, so renaming one
// lost both. These tests hold the screen to the id.
const WORK = "0a0a0a0a-0000-4000-8000-00000000000a";
const LOCAL = "0d0d0d0d-0000-4000-8000-00000000000d";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function settings() {
  return {
    endpoints: [
      { id: WORK, name: "work", kind: "anthropic", model: "m", base_url: "", auth: "vault",
        vision: true, needs_key: true, has_key: true },
      { id: LOCAL, name: "local", kind: "ollama", model: "qwen", base_url: "", auth: "none",
        vision: false, needs_key: false, has_key: true, headers: ["CF-Access-Client-Id"] },
    ],
    tasks: { default: [WORK, LOCAL] },
    effective: { default: [WORK, LOCAL], chat: [WORK, LOCAL] },
    warnings: [],
    endpoint_capabilities: { [LOCAL]: ["tools"] },
    known_kinds: ["anthropic", "openai", "ollama", "openai-compatible"],
    known_tasks: ["default", "chat"],
    vision_tasks: [],
    secrets: [{ endpoint: WORK, updated_at: "2027-01-01" }],
  };
}

type Call = { method: string; path: string; body: any };
let calls: Call[];
// Set by a test to have the server refuse a settings save with this reason.
let refuseSave: string | null;
// Set by a test to answer a model-list request, given what was asked.
let listModels: ((body: any) => Response) | null;
// What the server holds. A test that needs an endpoint the others do not sets this.
let served: () => ReturnType<typeof settings>;

beforeEach(() => {
  calls = [];
  refuseSave = null;
  listModels = null;
  served = settings;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const path = String(url);
      if (method !== "GET") {
        calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null });
        if (refuseSave && path.endsWith("/api/settings/llm")) {
          return new Response(JSON.stringify({ detail: refuseSave }), { status: 400 });
        }
        if (listModels && path.endsWith("/api/settings/llm/models")) {
          return listModels(calls[calls.length - 1].body);
        }
        return new Response(JSON.stringify({ ok: true, warnings: [] }), { status: 200 });
      }
      if (path.endsWith("/api/settings")) {
        return new Response(JSON.stringify(served()), { status: 200 });
      }
      return new Response("{}", { status: 200 });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const sent = (method: string, ending: string) =>
  calls.filter((c) => c.method === method && c.path.endsWith(ending));

async function open() {
  render(<SettingsPanel onClose={() => {}} />);
  await screen.findByText("work");
}

describe("the endpoints tab knows an endpoint by its id", () => {
  it("stores a key under the endpoint's id, not its name", async () => {
    await open();
    fireEvent.change(screen.getByLabelText("API key for work"), { target: { value: "sk-new" } });
    fireEvent.click(screen.getByText("Replace"));
    await waitFor(() => expect(sent("PUT", `/api/settings/secrets/${WORK}`)).toHaveLength(1));
    expect(calls.some((c) => c.path.endsWith("/secrets/work"))).toBe(false);
  });

  it("shows that a key is set from the key listed against the id", async () => {
    await open();
    expect(screen.getByLabelText("API key for work")).toHaveAttribute(
      "placeholder",
      "key set 2027-01-01 — replace",
    );
  });

  it("renames an endpoint by sending the same id with the new name", async () => {
    // The key and the routes are filed under the id, so there is nothing to
    // move: no key is stored or deleted, and no chain is sent.
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "office" } });
    fireEvent.click(screen.getByText("Save name"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const body = sent("PUT", "/api/settings/llm")[0].body;
    expect(body.endpoints.map((e: any) => [e.id, e.name])).toEqual([
      [WORK, "office"],
      [LOCAL, "local"],
    ]);
    expect(body).not.toHaveProperty("tasks");
    expect(calls.some((c) => c.path.includes("/secrets/"))).toBe(false);
  });

  it("will not rename an endpoint to a name another one has", async () => {
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "local" } });
    expect(screen.getByText("an endpoint named local already exists")).toBeInTheDocument();
    expect(screen.getByText("Save name")).toBeDisabled();
    // Its own name is not a clash: saving it unchanged closes the box.
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "work" } });
    fireEvent.click(screen.getByText("Save name"));
    await waitFor(() => expect(screen.queryByLabelText("New name for work")).toBeNull());
    expect(calls).toHaveLength(0);
  });

  it("gives a new endpoint an id and stores its key under that id", async () => {
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "second" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-second" } });
    fireEvent.click(screen.getByText("Add"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const added = sent("PUT", "/api/settings/llm")[0].body.endpoints[2];
    expect(added.name).toBe("second");
    expect(added.id).toMatch(UUID);
    expect([WORK, LOCAL]).not.toContain(added.id);
    // The key typed while adding goes to that same id, after the endpoint
    // is saved: the server refuses a key for an endpoint it does not have.
    await waitFor(() => expect(sent("PUT", `/api/settings/secrets/${added.id}`)).toHaveLength(1));
    expect(sent("PUT", `/api/settings/secrets/${added.id}`)[0].body).toEqual({ value: "sk-second" });
    const order = calls.map((c) => c.path.replace(/.*\/api\/settings\//, ""));
    expect(order).toEqual(["llm", `secrets/${added.id}`]);
  });

  it("does not send a key for an endpoint the server refused to save", async () => {
    // The key went out regardless, was refused for an endpoint that did not
    // exist, and that message replaced the one saying why the save failed.
    refuseSave = "that base URL is not on the allowed list";
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "second" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-second" } });
    fireEvent.click(screen.getByText("Add"));
    expect(await screen.findByText(/not on the allowed list/)).toBeInTheDocument();
    expect(calls.map((c) => c.path.replace(/.*\/api\/settings\//, ""))).toEqual(["llm"]);
    // And what was typed is still there to correct.
    expect(screen.getByLabelText("Endpoint name")).toHaveValue("second");
  });

  it("keeps the rename box open when the new name is refused", async () => {
    refuseSave = "endpoint name is taken";
    await open();
    fireEvent.click(screen.getAllByText("rename")[0]);
    fireEvent.change(screen.getByLabelText("New name for work"), { target: { value: "office" } });
    fireEvent.click(screen.getByText("Save name"));
    expect(await screen.findByText(/endpoint name is taken/)).toBeInTheDocument();
    expect(screen.getByLabelText("New name for work")).toHaveValue("office");
  });

  it("removes an endpoint by id and leaves its key to the server", async () => {
    await open();
    const row = screen.getByText("work").closest(".endpoint-row") as HTMLElement;
    fireEvent.click(within(row).getByText("Remove"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const body = sent("PUT", "/api/settings/llm")[0].body;
    expect(body.endpoints.map((e: any) => e.id)).toEqual([LOCAL]);
    expect(body.tasks).toEqual({ default: [LOCAL] });
    // The server deletes the key with the endpoint. A second request to do
    // it from here could fail after the first had succeeded, and say nothing.
    expect(calls.filter((c) => c.method === "DELETE")).toHaveLength(0);
  });
});

// A model server with no login of its own is put behind a proxy that has one,
// and the proxy wants its own credential in headers of its own naming. A header
// is kept the way a key is: filed under the endpoint's id, write-only, and
// shown afterwards by name alone.
describe("the headers an endpoint's requests carry beside its key", () => {
  it("lists the headers that are set, by name", async () => {
    await open();
    expect(screen.getByText("CF-Access-Client-Id")).toBeInTheDocument();
    // An endpoint with none says nothing about headers but how to add one.
    expect(screen.getAllByText("Request headers:")).toHaveLength(1);
    expect(screen.getAllByText("+ header")).toHaveLength(2);
  });

  it("stores a header under the endpoint's id and the header's own name", async () => {
    await open();
    fireEvent.click(screen.getByLabelText("Add a request header to local"));
    fireEvent.change(screen.getByLabelText("Header name for local"), {
      target: { value: " CF-Access-Client-Secret " },
    });
    const value = screen.getByLabelText("Header value for local");
    // A credential: typed unseen, as a key is.
    expect(value).toHaveAttribute("type", "password");
    fireEvent.change(value, { target: { value: "s3cret-value" } });
    fireEvent.click(screen.getByText("Add header"));

    const path = `/api/settings/secrets/${LOCAL}/headers/CF-Access-Client-Secret`;
    await waitFor(() => expect(sent("PUT", path)).toHaveLength(1));
    expect(sent("PUT", path)[0].body).toEqual({ value: "s3cret-value" });
    // Stored, the form closes; the list is read again from the server.
    await waitFor(() => expect(screen.queryByText("Add header")).toBeNull());
  });

  it("will not send a header that has no name or no value", async () => {
    await open();
    fireEvent.click(screen.getByLabelText("Add a request header to work"));
    expect(screen.getByText("Add header")).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Header name for work"), { target: { value: "X-Token" } });
    expect(screen.getByText("Add header")).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Header value for work"), { target: { value: "v" } });
    expect(screen.getByText("Add header")).toBeEnabled();
  });

  it("removes a header by the endpoint's id and the header's name", async () => {
    await open();
    fireEvent.click(screen.getByLabelText("Remove header CF-Access-Client-Id from local"));
    await waitFor(() =>
      expect(sent("DELETE", `/api/settings/secrets/${LOCAL}/headers/CF-Access-Client-Id`)).toHaveLength(1),
    );
  });
});

describe("a new endpoint behind a proxy", () => {
  // A header could be added only to an endpoint already saved. So the add form
  // showed a key box and nothing for headers, and could not list the models of
  // a server whose proxy wants one: the listing was refused for an endpoint
  // that would have worked.
  async function start() {
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "box" } });
    fireEvent.change(screen.getByLabelText("Endpoint kind"), {
      target: { value: "openai-compatible" },
    });
    fireEvent.change(screen.getByLabelText("Base URL"), {
      target: { value: "https://box.example/v1" },
    });
  }

  async function typeHeader(name: string, value: string) {
    // Found, not got: the form of the header before closes a moment after it is taken.
    fireEvent.click(await screen.findByLabelText("Add a request header to the new endpoint"));
    fireEvent.change(screen.getByLabelText("Header name for the new endpoint"), {
      target: { value: name },
    });
    const box = screen.getByLabelText("Header value for the new endpoint");
    expect(box).toHaveAttribute("type", "password");
    fireEvent.change(box, { target: { value } });
    fireEvent.click(screen.getByText("Add header"));
  }

  const headerCalls = () => calls.filter((c) => c.path.includes("/headers/"));
  // Saved endpoints have a "list models" and headers of their own; this is the form.
  const form = () => within(document.querySelector(".endpoint-row.new") as HTMLElement);

  it("lists its models with the headers typed so far", async () => {
    listModels = () => new Response(JSON.stringify({ models: ["m"], asked: true }), { status: 200 });
    await start();
    await typeHeader("CF-Access-Client-Id", "abc.access");
    await typeHeader(" CF-Access-Client-Secret ", "s3cret-value");
    fireEvent.click(form().getByText("list models"));
    await waitFor(() => expect(sent("POST", "/api/settings/llm/models")).toHaveLength(1));
    expect(sent("POST", "/api/settings/llm/models")[0].body.headers).toEqual({
      "CF-Access-Client-Id": "abc.access",
      "CF-Access-Client-Secret": "s3cret-value",
    });
    // Typed, not stored: there is no endpoint yet to store them under.
    expect(headerCalls()).toEqual([]);
  });

  it("stores them under the new endpoint's id once it is saved", async () => {
    await start();
    fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "none" } });
    await typeHeader("CF-Access-Client-Id", "abc.access");
    await typeHeader("CF-Access-Client-Secret", "s3cret-value");
    fireEvent.click(screen.getByText("Add"));

    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const added = sent("PUT", "/api/settings/llm")[0].body.endpoints[2];
    await waitFor(() => expect(headerCalls()).toHaveLength(2));
    // After the endpoint, since a header is refused for one that is not saved.
    expect(calls.map((c) => c.path.replace(/.*\/api\/settings\//, ""))).toEqual([
      "llm",
      `secrets/${added.id}/headers/CF-Access-Client-Id`,
      `secrets/${added.id}/headers/CF-Access-Client-Secret`,
    ]);
    expect(headerCalls().map((c) => [c.method, c.body])).toEqual([
      ["PUT", { value: "abc.access" }],
      ["PUT", { value: "s3cret-value" }],
    ]);
  });

  it("does not send them for an endpoint the server refused to save", async () => {
    refuseSave = "that base URL is not on the allowed list";
    await start();
    await typeHeader("CF-Access-Client-Id", "abc.access");
    fireEvent.click(screen.getByText("Add"));
    expect(await screen.findByText(/not on the allowed list/)).toBeInTheDocument();
    expect(headerCalls()).toEqual([]);
    // What was typed is still there, the header included.
    expect(form().getByText("CF-Access-Client-Id")).toBeInTheDocument();
  });

  it("keeps one header per name however it is capitalised, and lets one go", async () => {
    listModels = () => new Response(JSON.stringify({ models: ["m"], asked: true }), { status: 200 });
    await start();
    await typeHeader("X-Token", "one");
    await typeHeader("x-token", "two");
    await typeHeader("X-Other", "three");
    fireEvent.click(await screen.findByLabelText("Remove header X-Other from the new endpoint"));
    fireEvent.click(form().getByText("list models"));
    await waitFor(() => expect(sent("POST", "/api/settings/llm/models")).toHaveLength(1));
    expect(sent("POST", "/api/settings/llm/models")[0].body.headers).toEqual({ "x-token": "two" });
  });

  it("says when it is about to be saved in a state every task will skip", async () => {
    // "needs a key" is what the form starts with, and a server of one's own
    // often wants none. Saved that way with no key, the endpoint lists its
    // models and is then passed over by every task, which says nothing.
    await start();
    expect(screen.getByText(/skipped by every task/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "none" } });
    expect(screen.queryByText(/skipped by every task/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "vault" } });
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-box" } });
    expect(screen.queryByText(/skipped by every task/)).toBeNull();
  });
});

describe("whether a saved endpoint wants a key", () => {
  // Chosen when the endpoint was added and fixed from then on. "needs a key" is
  // what the form starts with, so a server that wants none was saved that way,
  // listed its models, and was then passed over by every task without a word.
  // The way out was to remove it and add it again, headers and all.
  const BOX = "0b0b0b0b-0000-4000-8000-00000000000b";
  const withBox = (auth: "vault" | "none") => () => {
    const held = settings();
    return {
      ...held,
      endpoints: [
        ...held.endpoints,
        { id: BOX, name: "box", kind: "openai-compatible", model: "m",
          base_url: "https://box.example/v1", auth, vision: false,
          needs_key: auth === "vault", has_key: auth === "none" },
      ],
    };
  };

  it("says that an endpoint with no key is one no task will use", async () => {
    served = withBox("vault");
    await open();
    // Once, for the one that has none: "work" has its key and "local" wants none.
    expect(screen.getAllByText(/every task skips this endpoint/)).toHaveLength(1);
  });

  it("can be changed to no auth, by id, with nothing else moving", async () => {
    served = withBox("vault");
    await open();
    fireEvent.change(screen.getByLabelText("Authentication for box"), { target: { value: "none" } });
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const saved = sent("PUT", "/api/settings/llm")[0].body.endpoints;
    expect(saved.map((e: any) => [e.id, e.name, e.auth])).toEqual([
      [WORK, "work", "vault"],
      [LOCAL, "local", "none"],
      [BOX, "box", "none"],
    ]);
  });

  it("and back, for a server that turns out to want one", async () => {
    served = withBox("none");
    await open();
    expect(screen.queryByText(/every task skips this endpoint/)).toBeNull();
    const choice = screen.getByLabelText("Authentication for box");
    expect(choice).toHaveValue("none");
    fireEvent.change(choice, { target: { value: "vault" } });
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    expect(sent("PUT", "/api/settings/llm")[0].body.endpoints[2].auth).toBe("vault");
  });

  it("is not offered where there is no choice", async () => {
    // A hosted provider always wants a key and Ollama never does.
    served = withBox("vault");
    await open();
    expect(screen.queryByLabelText("Authentication for work")).toBeNull();
    expect(screen.queryByLabelText("Authentication for local")).toBeNull();
  });
});

describe("how much reply an endpoint is asked for", () => {
  // An endpoint could state the most tokens its model writes in one reply, and
  // nothing on this screen said so or let it be changed. Every pipeline request
  // asked for 16,384, and a model that thinks before it answers spent all of it
  // thinking: a review that was never begun, and no setting to give it more.
  const withLimit = () => {
    const held = settings();
    held.endpoints[1] = { ...held.endpoints[1], max_output_tokens: 64000 } as any;
    return held;
  };

  it("shows the limit that is set, and says where none is", async () => {
    served = withLimit;
    await open();
    expect(screen.getByText("Output limit: 64,000 tokens")).toBeInTheDocument();
    expect(screen.getByText("Output limit: not set")).toBeInTheDocument();
  });

  it("is set by id, with nothing else moving", async () => {
    served = withLimit;
    await open();
    fireEvent.click(screen.getByLabelText("Set the output limit of work"));
    fireEvent.change(screen.getByLabelText("Output limit for work, in tokens"), {
      target: { value: "40000" },
    });
    fireEvent.click(screen.getByText("Save limit"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const body = sent("PUT", "/api/settings/llm")[0].body;
    expect(body.endpoints.map((e: any) => [e.id, e.name, e.max_output_tokens])).toEqual([
      [WORK, "work", 40000],
      [LOCAL, "local", 64000],
    ]);
    expect(body).not.toHaveProperty("tasks");
    await waitFor(() => expect(screen.queryByText("Save limit")).toBeNull());
  });

  it("is taken away by saving the box empty", async () => {
    served = withLimit;
    await open();
    fireEvent.click(screen.getByLabelText("Change the output limit of local"));
    const box = screen.getByLabelText("Output limit for local, in tokens");
    expect(box).toHaveValue("64000");
    fireEvent.change(box, { target: { value: "" } });
    fireEvent.click(screen.getByText("Save limit"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    expect(sent("PUT", "/api/settings/llm")[0].body.endpoints[1].max_output_tokens).toBeNull();
  });

  it.each(["0", "-5", "1.5", "64k", "sixty"])("will not send %s as a number of tokens", async (typed) => {
    await open();
    fireEvent.click(screen.getByLabelText("Set the output limit of work"));
    fireEvent.change(screen.getByLabelText("Output limit for work, in tokens"), {
      target: { value: typed },
    });
    expect(screen.getByText("Save limit")).toBeDisabled();
    fireEvent.submit(screen.getByLabelText("Output limit for work, in tokens"));
    expect(calls).toHaveLength(0);
  });

  it("keeps the box open when the save is refused", async () => {
    refuseSave = "endpoint 'work': max_output_tokens is not an amount";
    await open();
    fireEvent.click(screen.getByLabelText("Set the output limit of work"));
    fireEvent.change(screen.getByLabelText("Output limit for work, in tokens"), {
      target: { value: "40000" },
    });
    fireEvent.click(screen.getByText("Save limit"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    expect(screen.getByLabelText("Output limit for work, in tokens")).toHaveValue("40000");
  });
});

describe("a new endpoint whose kind is wrong for its server", () => {
  // A server that speaks only the OpenAI API, added as kind ollama because it
  // is reached at a host of that name. It was asked for Ollama's list, said
  // 404, and the form showed that as a failure to reach it.
  const RIGHT = { kind: "openai-compatible", base_url: "http://ollama:8000/v1" };
  const refusal = {
    detail: {
      message:
        "http://ollama:8000/v1/api/tags answered HTTP 404 (Not Found), so there is no " +
        "ollama model list at that address. The same server lists its models at " +
        "http://ollama:8000/v1/models: use kind openai-compatible with base URL " +
        "http://ollama:8000/v1.",
      suggest: RIGHT,
    },
  };
  const answerAsTheServerDoes = () => {
    listModels = (body) =>
      body.kind === RIGHT.kind && body.base_url === RIGHT.base_url
        ? new Response(JSON.stringify({ models: ["deepseek-v4.1-flash"], asked: true }), { status: 200 })
        : new Response(JSON.stringify(refusal), { status: 502 });
  };
  const askAsOllama = async () => {
    await open();
    fireEvent.click(screen.getByText("+ Endpoint"));
    fireEvent.change(screen.getByLabelText("Endpoint name"), { target: { value: "thor" } });
    fireEvent.change(screen.getByLabelText("Endpoint kind"), { target: { value: "ollama" } });
    fireEvent.change(screen.getByLabelText("Base URL"), {
      target: { value: "http://ollama:8000/v1/" },
    });
    // Saved endpoints have a "list models" of their own; this is the form's.
    const form = within(document.querySelector(".endpoint-row.new") as HTMLElement);
    fireEvent.click(form.getByText("list models"));
  };

  it("says what the server said and offers the kind and base URL that work", async () => {
    answerAsTheServerDoes();
    await askAsOllama();
    expect(await screen.findByText(/use kind openai-compatible with base URL/)).toBeInTheDocument();
    fireEvent.click(await screen.findByText("Use openai-compatible at http://ollama:8000/v1"));

    // The form now holds what was offered, and asked again with it.
    await waitFor(() => expect(sent("POST", "/api/settings/llm/models")).toHaveLength(2));
    const second = sent("POST", "/api/settings/llm/models")[1].body;
    expect(second.kind).toBe("openai-compatible");
    expect(second.base_url).toBe("http://ollama:8000/v1");
    expect(screen.getByLabelText("Endpoint kind")).toHaveValue("openai-compatible");
    expect(screen.getByLabelText("Base URL")).toHaveValue("http://ollama:8000/v1");
    // The models are listed, and the refusal and its button are gone.
    expect(await screen.findByRole("option", { name: "deepseek-v4.1-flash" })).toBeInTheDocument();
    expect(screen.queryByText(/answered HTTP 404/)).toBeNull();
    expect(screen.queryByText(/^Use openai-compatible at/)).toBeNull();
  });

  it("saves it as needing no key, since it came from a kind that has none", async () => {
    answerAsTheServerDoes();
    await askAsOllama();
    fireEvent.click(await screen.findByText("Use openai-compatible at http://ollama:8000/v1"));
    const model = await screen.findByRole("option", { name: "deepseek-v4.1-flash" });
    expect(screen.getByLabelText("Authentication")).toHaveValue("none");
    fireEvent.change(model.closest("select")!, { target: { value: "deepseek-v4.1-flash" } });
    fireEvent.click(screen.getByText("Add"));
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    const added = sent("PUT", "/api/settings/llm")[0].body.endpoints[2];
    expect(added).toMatchObject({
      name: "thor", kind: "openai-compatible", base_url: "http://ollama:8000/v1",
      model: "deepseek-v4.1-flash", auth: "none",
    });
    // No key was typed, so none is sent.
    expect(calls.some((c) => c.path.includes("/api/settings/secrets/"))).toBe(false);
  });

  it("offers nothing when the refusal names no other address", async () => {
    listModels = () =>
      new Response(
        JSON.stringify({ detail: "http://ollama:8000/v1/api/tags answered HTTP 404 (Not Found). The server is there, but it has no model list at that address: check the kind and the base URL." }),
        { status: 502 },
      );
    await askAsOllama();
    expect(await screen.findByText(/has no model list at that address/)).toBeInTheDocument();
    expect(screen.queryByText(/^Use /)).toBeNull();
  });
});

describe("the routing tab routes to ids and shows names", () => {
  it("sends a chain of ids when a priority is changed", async () => {
    await open();
    fireEvent.click(screen.getByText("Task routing"));
    fireEvent.change(await screen.findByLabelText("priority of local for default"), {
      target: { value: "1" },
    });
    await waitFor(() => expect(sent("PUT", "/api/settings/llm")).toHaveLength(1));
    expect(sent("PUT", "/api/settings/llm")[0].body).toEqual({ tasks: { default: [LOCAL, WORK] } });
  });

  it("shows where each endpoint is in a chain, and what it can do, by id", async () => {
    await open();
    fireEvent.click(screen.getByText("Task routing"));
    expect(await screen.findByLabelText("priority of work for default")).toHaveValue("1");
    expect(screen.getByLabelText("priority of local for default")).toHaveValue("2");
    expect(screen.getAllByText("tools").length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toContain(WORK);
  });
});
