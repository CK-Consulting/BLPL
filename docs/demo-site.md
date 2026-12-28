# The public demo

demo.blpl.app is BLPL with a project already in it, open to anyone. It is the app itself, started with `BLPL_DEMO=1`, and not a copy or a recording: a visitor edits the design, runs the real pipeline and downloads real fabrication files. It is kept in a repository of its own, [BLPL-demo](https://git.c-k.io/shaun-adm/BLPL-demo), which is BLPL plus the demo. How to deploy it is in [app/demo/README.md](../app/demo/README.md).

## What a visitor gets

- **Their own copy.** The Start button makes a user, a project and a signed cookie. There is no account and nothing to type. After two hours the reaper deletes all of it.
- **A finished board to begin with.** The image is built by running the demo project through the pipeline, so the board, schematic, BOM and reports are there at once.
- **The pipeline, the editor, the reports and the release package**, working as they do anywhere else.
- **A scripted assistant.** `app/backend/app/demo_llm.py` speaks a model provider's protocol and has no model behind it. It knows six requests. The tools it calls are BLPL's own, so the edit it proposes is a real diff and the check it runs is a real check. The page says it is scripted, in the bar at the top and in the chat, and so does the assistant when asked for something else.

## What is off

Uploads, git remotes, sharing, account and model settings, library policy, the review panel, the KiCad desktop, and everything that looks something up online (distributor part numbers, lifecycle, datasheets). A model-written finding assessment is off too: the stand-in declines, and the dialog asks the visitor to write one.

`app/backend/app/demo.py` holds the list of what is on. It is an allowlist of methods and route templates, checked before routing, so a route added to the app later is off in the demo until someone adds it. The page leaves out the controls for what is off (`VITE_BLPL_DEMO=1` at build time), but that is for the visitor's sake. The server is what refuses.

## What contains it

The pipeline runs KiCad on input that a stranger wrote. The design assumes that one day this goes wrong, and arranges for there to be little to reach.

| Layer | What it does |
|---|---|
| Networks | Only the tunnel has a route to the internet. Every other container is on internal networks and cannot open a connection out, nor one to the server they run on. No port is published. |
| Containers | No root, no capabilities, `no-new-privileges`, a read-only root filesystem, and limits on memory, CPU and processes. No Docker socket. |
| The image | No compiler, no pip, nothing installed with apt beyond KiCad's own image. |
| Secrets | Two: the database password and the key that signs cookies. Neither opens anything outside the demo. The pipeline's processes are started without them, and the worker's own memory and environment are closed to them. |
| Runs | One at a time per project, a deadline, a limit on the size of any file written, and the whole process group killed at the end. |
| Visitors | A limit on copies at once, on fresh copies per address, on the size of a copy, on the queue, and on requests per second. |
| The page | A content security policy that lets it load from and talk to its own origin only. |

What this does not claim: visitors' copies are files owned by one Unix user in one volume, so code execution in a worker would reach the other copies that exist at that moment. That is acceptable because every copy is of a public project and lives for two hours, and because the page tells people it is a demo. It would not be acceptable for private work, which is why `BLPL_DEMO=1` is not a way to run BLPL without sign-in.

## What it records

One log line per request, without the visitor's address, and the app's own log. Browser error reports are switched off. The start limit keeps addresses in memory for an hour and never writes them down. Cloudflare sees what it sees for any site behind it.
