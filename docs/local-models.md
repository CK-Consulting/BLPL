# Running models on your own hardware

Two machines, serving different jobs, for a reason that is about size rather
than preference: a 32 GB card holds several small specialised models at once, a
128 GB unified-memory box holds one large one, and those are different kinds of
useful.

| | x6 (RTX 5090, 32 GB) | AGX Thor (122 GB unified) |
|---|---|---|
| serves | several small models at once | one large model |
| via | Ollama, in the compose stack | vLLM, over the LAN |
| kinds | GGUF fine-tunes, a VLM | NVFP4 120B MoE |

## x6 — several models at once

Ollama rather than vLLM or NIM on this box, for reasons specific to it:

* It keeps several models resident and swaps on demand
  (`OLLAMA_MAX_LOADED_MODELS`). vLLM and NIM are one model per process, so three
  specialised models would mean three servers splitting 32 GB with every set of
  weights pinned whether or not anything is asking for them.
* Most community fine-tunes in this domain ship as GGUF, which is what
  llama.cpp reads and what neither of the others will load.
* It speaks the OpenAI API, which is what BLPL already routes to.

```
docker compose -f docker-compose.yml -f docker-compose.local-models.yml up -d ollama
```

Three models fit comfortably and stay resident together — measured, all on GPU:

| model | VRAM | generation |
|---|---|---|
| `qwen2.5vl:7b` | 9.6 GB | reads datasheet tables |
| `hf.co/21world/KiCAD-MCP-Qwen3.5-4B-GGUF` | 9.7 GB | 157 tok/s |
| `hf.co/Spidey106/electronics-assistant-gguf` | 4.8 GB | 426 tok/s |

26.1 GB of 32.6 GB with all three loaded.

**Model names are not guessable**, which is why Settings has a *list models*
button rather than a text box: Ollama serves everything it holds on one port, so
the port names the server and the string names the model, and the string is
`hf.co/21world/KiCAD-MCP-Qwen3.5-4B-GGUF:latest`.

**Two of the linked models are not what their names say.** Worth checking any
community fine-tune the same way before building on it:

* `Ornith-1.0-9B-Hardware-Expert-fp16` is **not fp16** — its `config.json`
  declares bitsandbytes NF4 4-bit. Ollama cannot load it at all.
* `Spidey106/electronics-assistant-gguf` ships a file named
  `Qwen2.5-3B-Instruct.Q4_K_M.gguf` — the stock base model's filename.

**None of them read images.** Vision is a separate model (`qwen2.5vl`), routed
through the `vision` task.

## Thor — one large model

Thor is **not** a DGX Spark: Thor is compute capability **11.0** (sm_110),
Spark's GB10 is **12.1** (sm_121), and NVFP4 kernels compile per-arch. That
looked like the risk. It is not — `vllm/vllm-openai:v0.20.0` (arm64) reports

```
archs: ['sm_80', 'sm_90', 'sm_100', 'sm_110', 'sm_120']
NVIDIA Thor sm_110 — 28.9 TFLOP/s bf16 (4096³ matmul)
```

so the stock image already carries kernels for this chip and needs no
Jetson-specific build.

**Two L4T differences do stand in the way, and both masquerade as the
architecture problem.**

*`--gpus` is rejected.* The hook answers "invoking the NVIDIA Container Runtime
Hook directly is not supported. Please use the NVIDIA Container Runtime". Use
`--runtime=nvidia`. The cookbook says `--gpus all` because it targets Spark.

*No driver library is injected.* Neither
`/etc/nvidia-container-runtime/host-files-for-container.d/drivers.csv` nor the
CDI spec at `/var/run/cdi/nvidia.yaml` mentions `libcuda` — `grep -c` returns 0
for both. The container therefore resolves `libcuda` to the CUDA **compat** stub
baked into the image, which is built for discrete GPUs (driver 580.95.05) and
cannot drive Tegra.

The symptom is what makes this expensive: there is no error. Torch reports

```
cuda available: False
archs: []
```

An empty arch list reads exactly like "this image has no kernels for your GPU",
which points at rebuilding for sm_110 — the one thing that was never wrong. The
fix is a bind mount:

```
-v $(readlink -f /usr/lib/aarch64-linux-gnu/libcuda.so.1):/usr/lib/aarch64-linux-gnu/libcuda.so.1:ro
-e LD_LIBRARY_PATH=/usr/lib/aarch64-linux-gnu:/usr/local/cuda/lib64
```

On this machine that symlink resolves to
`/opt/nvidia/l4t-gpu-libs/openrm/libcuda.so.1.1`.

Memory is not the constraint people expect. Only 8 of 88 layers are attention
(the rest are Mamba and MoE) with 2 KV heads, so the KV cache is **4 KB/token**
at fp8 — 16.4 GB for 1M tokens across 4 sequences, against roughly 67 GB of
weights.

Context defaults to 262144 here rather than 1M. The card supports 1M, but only
with `VLLM_ALLOW_LONG_MAX_MODEL_LEN=1` overriding the model's own declared
limit, and NVIDIA's published RULER numbers stop at 256k. Get it serving, then
raise `CTX`.

`--gpu-memory-utilization` is 0.80, not the cookbook's 0.90: Thor's memory is
*unified*, so that fraction is taken from the pool the OS is also living in.

vLLM authenticates natively (`--api-key`), so nothing needs to sit in front of
it for that.

## A model server that has no login of its own

Not every server does what vLLM does. Several accept any request that reaches
their port, and "reaches the port" then has to mean "is allowed": a private
network, or a proxy in front that has a login. A proxy of that kind lets a
request through only when it carries the proxy's own credential, in headers of
the proxy's naming, and an endpoint's key cannot say that. A key goes out as
`Authorization: Bearer …`, which is the server's to read.

So an endpoint can carry **request headers** beside its key. In Settings, on
the endpoint's row, **+ header** takes a name and a value; the endpoint then
sends it on every request: chat, pipeline stages, the review panel, datasheet
extraction, **list models**, and the request that asks a server how large its
context is. A value is kept the way a key is. It is sealed under your
passphrase, it is write-only, and the row afterwards shows the name alone. To
replace one, add it again under the same name.

The form that adds an endpoint has the same **+ header**, because that is
where **list models** is first wanted and a proxy refuses it without them.
Headers typed there go with that listing and are stored when the endpoint is
added. Before then nothing is kept: there is no endpoint yet to keep them
under.

Cloudflare Access is the worked example. An Access application in front of the
server's hostname, with a Service Auth policy, admits a service token, and the
token is two headers:

| header | value |
|---|---|
| `CF-Access-Client-Id` | the token's client id, which ends `.access` |
| `CF-Access-Client-Secret` | the token's client secret |

The endpoint is then kind `openai-compatible` (or whichever the server
speaks), base URL `https://<the hostname>/v1`, auth `none` if the server
itself wants no key, with those two headers. That choice matters: the form
starts at **needs a key**, and an endpoint that needs a key and has none is
passed over by every task, although it will still list its models. Its row
says so, and the choice can be changed there. Access can instead be told to
read both from one header; that header holds a small JSON object and no
`Bearer` prefix, and a header named `Authorization` stored here replaces the
one the key would have produced, which is what that form needs.

Four things about the arrangement, none of them BLPL's doing:

- **The proxy sees the traffic.** It ends the TLS connection, so prompts and
  replies pass through it in the clear. A private network between the two
  machines does not have that property.
- **A proxy has its own patience.** Cloudflare gives up on a response that
  says nothing for about two minutes. BLPL asks an OpenAI-compatible endpoint
  to stream, so a server that sends tokens or keep-alives as it works stays
  inside that; one that computes in silence for longer does not.
- **A refusal comes from the proxy, not the server.** A 403 from **list
  models** on such an endpoint is the proxy saying it did not see its
  headers. The message says to check them. A proxy may also not refuse at
  all: depending on its settings, Cloudflare Access sends a request it does
  not recognise on to a sign-in page, and **list models** then says where the
  request was sent on to. Access has a setting, strict service token
  authentication, that makes it refuse instead.
- **A proxy may judge the client as well as the credential.** Cloudflare's
  Browser Integrity Check, on unless a zone turns it off, refuses a client
  that goes by the default name of the library it was written with, and it
  does so with a 403 that has nothing to do with the headers above. BLPL's
  requests say what is asking: **list models** and the request for a
  server's context size go out as `BLPL/<version>`, and the model clients
  name themselves. For a proxy with a rule of its own, a `User-Agent` stored
  as a request header replaces that name.

A run reaches the endpoint the way it reaches a hosted provider: the hosts of
the endpoints in a run's own chain are the ones its workspace may call, over
HTTPS, and a hostname behind a proxy is one of those. Nothing needs to forward
a port into the compose network for it.

## A model name the server does not list

An endpoint's model is whatever is sent as `model`, and some servers answer to
names their listing does not hold: an alias that means the same model with
thinking turned off, for instance. Settings shows such a name as
**(not offered)** beside what the server does list. That describes the
listing and refuses nothing; the name is sent as stored.

How large a window the endpoint has is still learned from the server. BLPL
asks about the endpoint's own model first, and when the server names no such
model but lists exactly one, that one describes it: a server that serves one
model has one window however it is asked for. A server that lists several is
not guessed from, and the window then falls to an estimate from the model's
name, which can be larger than the window the server was started with.

The window matters most to a review panel. Its evidence is one pack shown to
every reviewer, sized so that the pack and the answer fit the smallest window
on the panel. A local server started with a small context therefore decides
how much of the evidence the hosted reviewers beside it see, and the panel's
report says when it did.

The design rules a panel also asks are the other way round. What they are
answered from, the rules and the design documents, is shown whole or not at
all, so a reviewer whose window does not hold it is left out of that question
and nobody else's copy is cut. `needs_tokens` in `rules_panel.json` is the
window it takes.

## How much reply a model is asked for

Every request says the most tokens the model may write, and a model that
thinks before it answers spends that budget on thinking first. Each endpoint
has its own figure, **Output limit** on its row in Settings.

- **Set**, it is the most any request to that endpoint asks for, in the chat
  and in a pipeline run, and nothing raises it.
- **Not set**, a pipeline request asks for what the endpoint's server states
  for the model, which a router such as OpenRouter does. A server that states
  nothing, or gives its whole window as the figure, is asked for 16,384, and
  for twice as much when a reply is cut short at that, as far as its window
  has room beside the question.

Two kinds differ in a pipeline run. An `ollama` endpoint is sent no limit
there, so the server's own setting decides. An `anthropic` endpoint is asked
for 16,384 at most, whatever it gives: its reply is read whole, which holds
it to that. A lower limit is honoured.

There are two reasons to set it for a server of your own. A model that thinks
and runs out needs more, or its thinking turned off (a model name can do
that; see above). And a slow one is worth holding to less: a model that
writes five tokens a second takes most of an hour to spend 16,384, and as
long again when it is asked a second time.

## Getting large files onto the Thor

Two facts measured on this network, both worth knowing before waiting hours:

**Hugging Face shapes per connection.** One stream gets 3.5 MB/s; six get
60 MB/s aggregate. An 80 GB checkpoint is 6 hours single-threaded and about 25
minutes across six. Concurrency is the lever, not patience.

**The Thor's route to the internet corrupts data.** Repeated pulls die with
`tls: bad record MAC` — bytes altered in flight, caught only because TLS
authenticates them. Its LAN path to x6 runs at 195 MB/s cleanly. So large
artifacts are fetched on x6 and moved over the LAN:

```
# image (33 GB): about 3 minutes
docker save vllm/vllm-openai:v0.20.0 | ssh thor 'docker load'

# weights (80 GB): about 7 minutes
rsync -a --info=progress2 ~/nemotron-weights/ thor:~/nemotron/model/
```

Anything that must cross that link should be verified by size or checksum
afterwards. A truncated safetensors shard loads as a corrupt model rather than
failing loudly, which is the worst way for a bad download to present.
