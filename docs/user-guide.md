# BLPL user guide

Version: v2, 2026-10-30. Covers `main` as of commit `933ce00` (2026-10-29).

This guide is for a person who wants to **use** BLPL to get from a hardware idea to a board a fab can quote, in the web app or on the command line. It does not assume you have read the rest of `docs/`. Where a topic has a deeper page, this guide says what you need to know and links to it.

New here? Start with the [Quick start](#quick-start). If you only read one section after that, read [The five rules that save the most time](#the-five-rules-that-save-the-most-time).

## Quick start

From nothing to a reviewed board in the web app. Each step links to the full section.

1. **Get in.** Open the invitation link you were sent and sign up with that email, or [host your own server](#hosting-your-own-server).
2. **Set up your account.** Choose an encryption passphrase (it cannot be reset, so store it) and one model provider with its key. Add a passkey under Settings > Data security later, as a second way in. [More](#1-set-up-your-account-once)
3. **Create a project.** **+ Project** > **New** needs an empty git repository and an access token; **Import files** needs neither. [More](#3-create-or-open-a-project)
4. **Write the design** in a `.md` file: a BOM table, one pinout table per IC and connector with the refdes in its heading, and a Connections table for the passives. The chat can draft it with you, starting from a block diagram. [Template](#start-from-this-template)
5. **Check it.** Open **Preflight** and fix every error. Read every warning.
6. **Describe the board.** Wrench > **Board**: outline, layers, net classes. **Save board config** writes `project.yaml`. [More](#projectyaml-everything-that-is-not-markdown)
7. **Run it.** **Run** in the header > **Pipeline**, `stage0` to `stage8`, **Run pipeline**. If Stage 3 stops, give the named IC a pinout. [More](#running-the-pipeline)
8. **Read the result.** **Board** shows the board; **Reports** shows the review. Fix `design` findings in your markdown, report `emitter` findings, and enable whatever an `expected` finding says is missing. [More](#reading-the-results)
9. **Release.** When Reports says no blockers, **Release** > **Build release package** (tick **Look up LCSC part numbers** for JLCPCB, **Include ODB++ package as a .zip file** if your fab takes ODB++, and **Export CircuitHub design package** for a CircuitHub quote) and download `release_<date-time>.zip`. [More](#from-a-reviewed-board-to-a-fab-order)

On the command line instead:

```bash
uv venv --python 3.13 .venv && uv pip install -e "./core[dev,all-llm]"
git submodule update --init --depth 1 core/kicad-symbols core/kicad-footprints core/kicad-library-utils core/kicad-happy
export ANTHROPIC_API_KEY=...            # or OPENAI_API_KEY, or OLLAMA_HOST
blpl doctor --project-dir myboard       # fix every error first
blpl init   --project-dir myboard       # writes project.yaml from your markdown
blpl run    --project-dir myboard       # stages 0 to 8
# open myboard/kicad/*.kicad_pro in KiCad; read myboard/.pipeline/review.md
```

## Contents

1. [Quick start](#quick-start)
2. [What BLPL is, in one page](#what-blpl-is-in-one-page)
3. [The five rules that save the most time](#the-five-rules-that-save-the-most-time)
4. [Vocabulary](#vocabulary)
5. [Getting access](#getting-access)
6. [First session in the web app](#first-session-in-the-web-app)
7. [A tour of the web app](#a-tour-of-the-web-app)
8. [Writing design markdown that the pipeline reads](#writing-design-markdown-that-the-pipeline-reads)
9. [project.yaml: everything that is not markdown](#projectyaml-everything-that-is-not-markdown)
10. [Running the pipeline](#running-the-pipeline)
11. [Reading the results](#reading-the-results)
12. [From a reviewed board to a fab order](#from-a-reviewed-board-to-a-fab-order)
13. [Working with the design chat](#working-with-the-design-chat)
14. [Multi-board projects](#multi-board-projects)
15. [Modules, the component library and references](#modules-the-component-library-and-references)
16. [Security and sharing, from the user's side](#security-and-sharing-from-the-users-side)
17. [The command line](#the-command-line)
18. [Troubleshooting](#troubleshooting)
19. [Message and code reference](#message-and-code-reference)
20. [Where to go next](#where-to-go-next)

---

## What BLPL is, in one page

BLPL (Board Layer Pipe Line) turns hardware design documents written in Markdown into KiCad projects: a schematic, a board, a project file, and a release package of gerbers, drill files, placement files and BOMs.

You write what you already would in a design doc: a block diagram, a BOM table, a pinout table per IC and connector, a table of how the passives connect. BLPL reads those tables, resolves each part to a KiCad symbol and footprint, builds the nets, places the parts, writes the KiCad files, routes the board if a router is available, checks it, and reviews it.

```
design markdown (*.md)  +  project.yaml (board size, stackup, net classes)
        │
        │  Preflight / blpl doctor: what would the pipeline silently lose?
        ▼
Stage 0  parse tables            → design_artifact.json
Stage 1  resolve parts (LLM)     → bom.json
Stage 2  library lookup          → coverage_report.json
Stage 3  fill gaps, pin maps     → gaps.md        (may stop and ask you)
Stage 4  build nets              → nets.json
Stage 5  manifest + placement    → hdm.yaml       (needs project.yaml)
Stage 6  write KiCad files       → .kicad_sch / .kicad_pcb / .kicad_pro, and kicad/
Stage 6a autoroute               → routed board, or a report saying why not
Stage 7  ERC / DRC / KLC         → validation_report.json
Stage 8  design review           → review.md
        │
        ▼
Release: fab gate, gerbers, drill, placement, BOMs per assembly house
```

Three properties shape how you work with it:

- **Text is the source of truth.** Your markdown, `project.yaml`, the manifest (`hdm.yaml`) and the KiCad files are all text and all live in git. You review a change to a board the way you review a change to code: as a diff.
- **Most of it is deterministic.** Only Stage 1 (and optionally Stage 0) uses a language model. Everything else is ordinary code that does exactly what the tables say. That is good news (the same input gives the same board) and a constraint: the pipeline cannot guess what you meant. A table in the wrong shape is not "interpreted generously"; it is dropped.
- **It tells you what it did not do.** Every stage reports what it skipped and why. A report that says "nothing verified" is not a pass. Learning to read those reasons is most of learning BLPL.

There are two ways to drive it:

- **The web app** (hosted, usually at `http://<host>:1800`): projects in git on the server, KiCad in the server image, a design chat, a board viewer, run history and the release builder. Most users should start here.
- **The `blpl` command line**: the same pipeline on your own machine. Useful for scripting, CI and debugging a single stage.

---

## The five rules that save the most time

1. **Run Preflight (`blpl doctor`) before anything else, every time you edit the markdown.** Stage 0 silently discards any table it cannot classify. Preflight tells you what would vanish before you spend a run on it. Fix every error; read every warning.
2. **Every pinout heading must contain the part's refdes, starting with `U` or `J`.** `## U1 pinout` and `## Connector J_USB_C, USB-C receptacle` work. `## USB-C pinout` anchors to nothing and its pins disappear from the board.
3. **Signal names are net names.** Two pins anywhere on the board with the same signal name are joined. Great for `GND` and `VCC_3V3`; a short circuit for `Reserved`, `RESET` or `P0.00` on two different chips. Qualify them (`BLE_RESET`, `CELL_RESET`) and write open pins as `NC_<ref>_<pin>` or plain `NC`.
4. **Never put a placeholder in a table cell, including `TBD`.** A `TBD` footprint becomes a silent placeholder footprint; a `TBD` trace width becomes the default width. If a value is unknown, leave the row out and note in prose that the design is not ready.
5. **Board size, stackup and net-class values live in `project.yaml`, not in markdown.** A net-class table in your doc is reference only. Use the Board tab in the app, or `blpl init`, to create `project.yaml` from what your markdown already says.

---

## Vocabulary

| Term | Meaning |
|---|---|
| **Project** | A git repository holding one product's design: its markdown, `project.yaml`, generated `kicad/` folder, and `.pipeline/` build output. |
| **Board** | One PCB. A simple project is one board. A multi-board project declares its boards in `project.md`. |
| **Design markdown** | The `*.md` files at the project root (or in each board's folder) that the pipeline reads. Prose is for people; only tables are parsed. |
| **Refdes** | Reference designator: `U1`, `J_USB_C`, `R8`. The anchor for every table. |
| **BOM table** | A table with `Ref`, `MPN` and `Package` columns. One row per physical part. |
| **Pinout table** | A table with `Pin` and `Signal` columns under a heading that names a `U` or `J` refdes. |
| **Connections table** | A table keyed by `Ref` that wires parts with no pinout table (passives, diodes, transistors). |
| **GPIO map** | A `GPIO / Signal / Destination` table under a heading naming the host IC; re-homes MCU pins onto named nets. |
| **pin_map** | For one part: which symbol pin number carries which signal. Generic parts get one automatically; specific ICs need one from you. |
| **Net class** | A named set of trace width, clearance and via sizes (`Default`, `Power_Bulk`, `USB2_Diff_90Ohm`). Nets land in classes by name pattern. |
| **HDM / `hdm.yaml`** | Hardware Description Manifest. The single YAML file describing the whole board after Stage 5; Stage 6 writes exactly what it says. Readable and editable. |
| **`.pipeline/`** | The build directory. Every stage's output. Gitignored. |
| **`kicad/`** | The tracked copy of the latest emitted board, at fixed file names, with its own libraries. Opens in a stock KiCad. This is the folder you share. |
| **Provenance** | Stage 8's label on each finding: `emitter` (BLPL's bug), `design` (a problem in your design) or `expected` (something did not run, and why). |
| **Placeholder** | A generic stand-in symbol or footprint for a part BLPL could not resolve. The board opens and looks fine; it is wrong. Placeholders block release. |
| **Proposal** | How the design chat edits files: a diff you accept or reject. The chat never writes a file directly. |
| **Module** | A proven circuit block lifted off a finished board, reusable on a new one. Its cut nets become its ports. |
| **Release package** | The zip a contract fab quotes from: gerbers, drill, placement, BOMs, the KiCad project, checksums, and the gate's verdict. |
| **Endpoint** | A named model connection (Anthropic, OpenAI, OpenAI-compatible, Ollama) that tasks such as chat, Stage 1 or the review panel are routed to. |

---

## Getting access

There are two ways in. Most people join a server someone else runs; the rest host their own. Either way you then need the same two things to work: a model to use, and a git repository for each new project (see [What you need for any server](#what-you-need-for-any-server)).

### Joining an existing server

You need an **invitation**, or an account on that server and someone who will share a project with you.

1. **Get the address** from whoever runs the server, usually `http://<host>:1800`, `https://<host>:1443`, or a domain they have put in front of it.
2. **Open the invitation link** if you were sent one. It works once and expires after 24 hours. Sign up with the same email address it was sent to; a different address will not accept it. If it has expired, ask for a new one: re-inviting sends a fresh link.
3. **No link?** Sign up at the address anyway, then tell a project owner the email you signed in with. Once you have signed in at least once, they can share a project with you directly; it appears on your dashboard under **Waiting for you**, with **Accept** and **Decline**.
4. **Set up your account** (passphrase and a model provider) and you are in. See [First session in the web app](#first-session-in-the-web-app).

The operator runs the server and can read any project while it is open on that server; see [Security and sharing](#security-and-sharing-from-the-users-side). If the page says "The server is not answering", the backend is down or still starting; that is not a sign-in problem and the page retries by itself. If you can sign in but then see "this server rejected the session", the server's configuration is wrong; tell the operator.

### Hosting your own server

The hosted app is a Docker Compose stack: Postgres, the backend and a worker, the web frontend, a KiCad desktop, and a ClamAV scanner for downloaded datasheets. KiCad lives in the image, so nobody needs it installed locally. The full reference is [app/README.md](../app/README.md); the short version:

1. **A machine.** A Linux VM with Docker and Docker Compose, git, and room for the KiCad 3D models (the `app/kicad-packages3D` submodule alone is several gigabytes).
2. **A Clerk instance** for sign-in. Create one at [clerk.com](https://clerk.com) and note its **publishable key** and **issuer URL**. They must come from the same instance: if they do not match, people can sign in but every page then fails with "this server rejected the session".
3. **The code**, with the app's submodules: `git clone` the repository, then `git submodule update --init --depth 1` for `core/` and `app/`.
4. **`app/.env`**, copied from `.env.example` at the repository root. The settings that matter:

   | Setting | Why |
   |---|---|
   | `BLPL_UID`, `BLPL_GID` | **Required.** The owner of `app/data` on the host (`id -u`, `id -g`). Compose refuses to start without them. |
   | `BLPL_CLERK_ISSUER`, `VITE_CLERK_PUBLISHABLE_KEY` | Sign-in. The publishable key is baked in at build time, so changing it needs a rebuild. |
   | `BLPL_SUPER_ADMIN` | The super admin: one verified email. It holds every admin privilege and is the only account that can make other accounts admins. Nobody when empty. See [Administrators](#administrators). |
   | `BLPL_ADMIN_IDLE_MINUTES` | How long the admin interface stays open without use. 15 when unset; 5 to 120. |
   | `BLPL_ADMIN_EMAILS` | The older setting, still honoured: each address is an admin who may change network access and blob storage. Nobody when empty. |
   | `BLPL_WEBAUTHN_RP_ID`, `BLPL_WEBAUTHN_ORIGIN` | Passkeys. Set them to your domain, once: changing the RP ID later breaks every enrolled passkey. |
   | `POSTGRES_PASSWORD` | Change it on anything reachable from outside. |
   | `BLPL_SERVER_KEY` | Optional; generated into `app/data/server.key` on first boot if empty. |
   | `SMTP_RELAY`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_SENDER_ADDR`, `SMTP_SENDER_NAME` | Mail, for invitations. Without a relay and a sender address, no invitation email is sent at all. Not in `.env.example`; the compose file reads them. |
   | `BLPL_PUBLIC_URL` | The address people reach the server at, such as `https://blpl.example.com`. Invitation emails build their links from it; unset, the link reads "your BLPL server/invite/…" and goes nowhere. |

   Provider API keys do **not** go here. Each user adds their own in Settings, and the app deliberately ignores `ANTHROPIC_API_KEY` and its kind.
5. **TLS.** The frontend serves `1800` (http) and `1443` (https), and its nginx expects a certificate at `app/certs/cloudflare_origin.crt` and `.key` (a Cloudflare Origin CA pair in the reference setup). It refuses to start without them rather than quietly serving http only.
6. **Create the Docker network** the stack joins, once: `docker network create blpl`. The compose file declares it `external`, so compose will not create it and refuses to start without it.
7. **Start it:** run `app/fix-data-ownership.sh` once, then `docker compose -f app/docker-compose.yml up -d --build`. Open the address and sign up; the first person in is you.
8. **Invite people** from a project's **Share** button. Anyone who has signed in once can be added by email and accepts on their dashboard; that works with or without mail. Someone with no account yet gets a 24-hour invitation link, but **only by email**: the link is not shown anywhere in the app, so without the SMTP settings and `BLPL_PUBLIC_URL` it never arrives. Without mail, ask them to sign up first (your Clerk allowlist must let them), then share by email.

Worth doing before anyone relies on it:

- **Back up both `app/blpl-db` (the database) and `app/data` (the files).** Neither is useful without the other. Keep `server.key` in a **different** backup from the database: together they are the lock and its key.
- **Decide who can sign up.** BLPL keeps no allowlist of its own: anyone your Clerk instance lets sign up gets an account. A new account sees no projects it was not shared, but it can still run models on its own keys on your hardware. On a server reachable from the internet, restrict sign-ups in the Clerk dashboard. A Clerk application set up in testing (development) mode, the kind whose publishable key starts `pk_test_`, has an allowlist under its restrictions settings: list the email addresses or domains allowed to sign up, and nobody else can create an account.
- Encrypt the disk the deployment sits on (LUKS or your host's equivalent).
- Optional extras: a local model server with `docker compose -f docker-compose.yml -f docker-compose.local-models.yml up -d` (ollama has a compose file of its own); an SSH deploy key in `app/data/ssh/` for SSH git remotes; a kicad-ai-assistant server (`BLPL_KICAD_MCP`) so the chat can route and place on real boards.

Just for yourself, on one machine? `blpl serve` runs the same backend on `127.0.0.1:7878` with KiCad from your own PATH; see [install.md](install.md).

### What you need for any server

- **A model to use.** Your own API key (Anthropic, OpenAI or an OpenAI-compatible service), or the address of a local model server (Ollama, or an OpenAI-compatible server that needs no key). There is no shared server key.
- **An empty git repository and an access token** for each new project (GitHub, GitLab, Gitea, Forgejo or Codeberg). Importing files needs neither.

---

## First session in the web app

### 1. Set up your account (once)

After the first sign-in you see **"Two things before you start"**, then **Set up your account**. Everything on that page is required:

- **Passphrase** (at least 10 characters, typed twice). This is not your sign-in password. It derives the key that encrypts your API keys and git credentials. **The server keeps no copy and cannot reset it.** Write it down somewhere safe, and add a passkey as a second way in (see below). **If you forget it and have no passkey, there is no recovery.** The same key also holds the private key that opens your encrypted projects, so you lose your provider keys, your git credentials and your access to every project at once, and the account cannot be set up again with a new passphrase. What survives is what was pushed to a git remote, which can be cloned again, and projects another member can still open.
- **Provider, model, API key, base URL.** Pick the provider, paste the key (or the base URL of a local server), and choose a model from the suggestions. A "Need a key?" link takes you to the provider's sign-up page.

Press **Finish setup**.

### 2. Unlock (after every server restart)

When the server restarts, your data is locked again and you see **Unlock your data**. Type the passphrase, or press **Unlock with a passkey**. Being signed in to Clerk and being unlocked are two different things: Clerk says who you are, the passphrase opens what only you can read. If this happens mid-session, the unlock screen appears on top of your work and nothing unsaved is lost.

Tip: add a passkey (Touch ID, Windows Hello, or a recent security key) under **Settings > Data security** so you do not have to type the passphrase each time. A passkey is a second door to the same key; removing one never locks you out of your data.

### 3. Create or open a project

From the dashboard, press **+ Project**. Three ways in:

| Mode | Use it when |
|---|---|
| **New** | Starting a design. **Requires an empty remote repository**: create one first (on GitHub, GitLab, Gitea, Forgejo or Codeberg), then give its URL and an access token. **Test connection** checks both before anything is created. "How do I set this up?" explains the tokens for each host. |
| **Clone git remote** | The design already lives in git. Give the clone URL and branch. |
| **Import files** | You have markdown (or a .zip of a project) on your machine. No remote is needed; you can add one later under Project settings > Git. |
| **Folder on server** | Super admin only, and shown only when there is one: a git working copy that is already in the server's projects folder (copied in or cloned from a shell) but is not a project. Adopting it makes it a project where it is, owned by you, with its history, remote and branch as they are. A folder that cannot be adopted is listed with the reason (not a git repository, not on a branch). Automatic pushing needs a remote and a saved credential that may push the folder's branch. A folder with no remote is adopted all the same: pushing is manual, and automatic pushing can be turned on in the project's settings once a remote is added there. |

For New, Clone and Folder on server you also set:

- **Commit name and email** for this project ("Also use as my default" saves it for every project). Commits are refused until an identity is set.
- **Push policy**: push automatically after every commit (recommended), or push manually. Manual means commits stay only on the server until you push.
- **Library policy**: whether this project may contribute parts to the library shared with other users, whether its documents go with them (they stay in the project unless you say so), and whether it may use parts from that library without asking. Contributing needs your agreement to a statement that what the project shares is yours to share.

### 4. Write or import the design, then run Preflight

Open the **Preflight** tab. It reads your markdown and reports what the pipeline would lose. "Nothing blocking" plus "No findings" means the markdown parses exactly as written.

### 5. Set the board up

Open **Project settings** (the wrench next to the project name) > **Board**. Set the outline, stackup and net classes, and press **Save board config**. This writes `project.yaml`. The page predicts which `ZC-*` impedance findings Stage 8 will report, before you run anything.

The panel has two views of the same file. **Common** has the outline, stackup, net classes, impedance and fabrication. **All settings** has a field for every key `project.yaml` can hold: copper planes, via sizes, placement hints, test points, assembly, silkscreen, routing and accepted findings. Each field shows the setting's name, the key as it is written in the file, what it does, a hint on when to change it, and its unit and default. Use **Find a setting** to search by name or by what a setting does. A field left empty is not written, so the pipeline uses its default. Both views are saved by the one **Save board config** button, and saving keeps the comments in the file.

### 6. Run the pipeline

Press **Run** in the header (it opens the **Run pipeline** tab), choose **Pipeline**, from `stage0` to `stage8`, and press **Run pipeline**. Watch the progress bar and log. Then open **Board** to see the result and **Reports** to read the review.

---

## A tour of the web app

### The layout

On a wide screen the workspace has a header that carries the workflow, a left column (the git row over the side panel), the viewer and the chat:

```
┌───────────────────────────────────────────────────────────────────────┐
│ ← ▣ / project ⚙ │ Design Build Run History Verify Ship │ Jump ⌘K   …  │
├───────────────┬──────────────────────────────────────┬────────────────┤
│ ⎇ main  Pull  │  Viewer tabs, grouped by stage       │  Chat          │
│ Commit + Push │  Preflight View/Edit │ BOM ... │ Run │                │
│ Incoming Chgs │                                      │                │
├──┬────────────┤                                      │                │
│▣ │ Side panel │                                      │                │
│▣ │ (Explorer  ├──────────────────────────────────────┤                │
│  │ or Boards) │  Status: Pipeline logs | Preflight   │                │
└──┴────────────┴──────────────────────────────────────┴────────────────┘
```

- **Workflow, in the header.** **Design**, **Build**, **Run**, **History**, **Verify** and **Ship**, in the order the work goes. Design, Build, Verify and Ship open that stage's tabs on the tab you last used there (the first time: Preflight, BOM, Reports, Release). **Run** opens the run controls and **History** the run history. On a narrower window the labels fold away and the icons stay; hover one for its name and what it holds.
- **Tabs, grouped by stage.** The tabs stay in one order, with a line where one stage's tabs end and the next begin: Design (Preflight, View/Edit), Build (BOM, Lifecycle, Modules, Board, Schematic, and KiCad while a KiCad file is open), Run (Run pipeline, Run history, Pipeline Outputs), Verify (Pipeline Outputs, Reports), Ship (Release). The tabs of the stage you are in are at full strength with an accent line under them, the same line that marks that stage's button in the header; the others are dimmed and still one click away, and clicking one moves you to its stage. Pipeline Outputs belongs to Run and to Verify, and stays under the one you reached it from.
- **Left column.** The git row (see [The git strip](#the-git-strip)) and under it the side panel, which says which board and which file. Two icons choose what the side panel shows: **Explorer** (the board list and the files) and **Boards & mates**. Clicking the icon of the panel that is showing collapses the column; clicking either icon, or the git mark the row folds to, brings it back.
- **A run keeps going when you look elsewhere.** The Run pipeline tab keeps its live output while another tab is showing, so you can open a file in the middle of a run and come back to the log.
- **Jump to view** (Ctrl+K, or ⌘K on a Mac) opens a list of every view to type into, Incoming files and Changes included.
- **Status drawer.** Under the viewer, collapsed until you open it: the run history or Preflight, without leaving the tab you are on. If that view is already open elsewhere the drawer says where, not a second copy. The arrow at its right opens the view that is showing in a browser tab of its own.
- **Colour scheme.** The menu in the header (also on the project list and in the admin interface) offers five: Solder Mask Dark, Graphite Dark, Drafting Daylight, Warm Lab Light, and Classic, the look the app had before the others. The choice is remembered in your browser. Diagrams keep their own dark background in a light scheme.
- Drag the borders between panes to resize them; double-click a border to reset it. **Chat agent panel**, at the right above the view, shows or hides the chat. These choices are remembered in your browser.
- Tabs that do not fit fold into **More ▾**.
- Above every tab, **Ask chat agent about this** puts a reference to what you are looking at into the chat box (it never sends by itself).
- Beside it, **New tab** opens the view you are looking at in a browser tab of its own, to keep next to the workspace or on a second screen. See [A view in a tab of its own](#a-view-in-a-tab-of-its-own).
- On a phone the app shows one pane at a time behind four bottom tabs: **Files**, **View**, **Chat**, **More**. Opening a file jumps to View; "Ask chat" jumps to Chat. The header has no workflow buttons there: the run controls and the run history are tabs of View like the rest. Settings, sharing, new project, the KiCad link, the git row, **Commit history**, **Incoming files** and **Changes** live under More.

### A view in a tab of its own

Comparing two views by going back and forth between tabs is slow. **New tab**, above every view, opens that one view in a separate browser tab: no project picker, no side panel, no chat, just the view, with the project, the board (where the view is about one) and the view's name in its header and in the tab's title. Drag the tab out to make it a window.

- It is the view as it was when you pressed the button: the same board, and for View/Edit and KiCad the same file. The address says so (`/view/<project>/<view>?board=<board>`, or `/view/<project>/file?path=<file>`), so it can be bookmarked or pasted to someone who can open the project. It asks for sign-in and the passphrase like the rest of the app.
- Every tab has one except **Run pipeline**: a run's live output belongs to the window that started it. **Run history** has every run and its log, and opens in its own tab like the others. View/Edit and KiCad have one once a file is open.
- The page is not told when the project changes (a run ending, an edit accepted in the chat). Press **Refresh** in its header to read the view again. Run history follows a run that is under way by itself, but a run started after the page was opened shows only after **Refresh**.
- A file opens in the viewer the workspace would use, editor included, and closing the tab with an unsaved edit asks first. A file with no viewer is offered as a download.
- A link inside a view that the workspace answers by changing tab (a report naming the file it read, Pipeline Outputs pointing at Reports) goes to that view's own page in the same browser tab; Back returns.
- There is no **Ask chat agent** button there. The chat is in the workspace.
- The git row's **Commit history** panel opens in a tab of its own the same way (see [The git strip](#the-git-strip)).

### Header

| Control | What it does |
|---|---|
| `←` and logo | Back to all projects (asks first if you have unsaved edits). |
| Project picker | Switch project. A `⚠` marks a project with a problem. |
| Wrench | **Project settings**: Board, Task routing, Git, Library policy, Auto-lock. |
| Active board (multi-board projects) | The board every tab and run is about. Next to it: **fabricable**, or **not fabricable** with the count of placeholder parts and emitter defects. |
| **Design**, **Build**, **Run**, **History**, **Verify**, **Ship** | The workflow: each opens that stage's tabs (see [The layout](#the-layout)). |
| **Jump to view** | A list of every view to type into (Ctrl+K, or ⌘K on a Mac). |
| Colour scheme | See [The layout](#the-layout). |
| **Open KiCad in New Tab** | A full KiCad desktop running on the server, for drawing a symbol or footprint the libraries do not have. It opens the current board. |
| New project, Share, Settings | As named. On narrower screens they fold into `⋯`. The chat has its own button, **Chat agent panel**, at the right above the view. |
| Your avatar | Account menu and sign-out. |

### The git strip

At the top of the left column, above the side panel, a strip shows the project's git state:

| Badge | Meaning |
|---|---|
| `⎇ main` | Current branch. |
| **uncommitted changes** | Files changed since the last commit, usually pipeline outputs or a dropped-in datasheet. (Editor saves and accepted chat edits commit themselves.) |
| **N commits not pushed** | Saved on the server only. Pushing keeps a copy off the server. |
| **N to pull** | Someone pushed to the remote. |
| **no commit identity** | Commits are refused until you set a name and email (Project settings > Git, or Settings > Commit identity). |
| **local only** | No remote. History lives on this server only. |
| **push failed**, **remote needs fixing** | Hover for the reason. |

**Pull** and **Commit + Push** do what they say; Commit asks for a message.

Under them, three buttons about the repository:

- **Commit history** opens a small panel over the view, without leaving the tab you are on: the branch, the remote and its address, how the branch stands against the remote (commits not pushed, commits to pull, never pushed, or the reason the remote could not be asked), whether there are uncommitted changes, and the latest 30 commits, newest first. Each commit shows its short hash (hover for the full one), its subject, who wrote it and when, in your own time zone. A commit the remote does not have yet is marked **not pushed**. **Refresh** reads it all again. Escape, the `×`, or a click anywhere else closes it.
- The arrow in the panel's corner opens the same thing **in a browser tab of its own**, at an address you can keep or put on a second screen (`/view/<project>/git`). That tab is not told when the repository changes, so use its **Refresh**. It asks for sign-in and the passphrase like the rest of the app.
- **Incoming files** and **Changes** open those views in the centre. They are about the repository, not a stage of the work, so no stage is lit in the header while one is showing.

If a project's workspace was started before this version, the panel shows the branch and remote and says the commits cannot be read yet. The workspace is replaced once nothing is running in it, and the commits appear then.

When the left column is collapsed the strip folds to a single `⎇` mark. A dot on it means something in the table above wants attention (uncommitted changes, commits not pushed, a failed push, a remote that needs fixing, no commit identity), and its tooltip says what. Clicking it opens the column again.

### Side panel: Files

Files are grouped: Design, Diagrams, KiCad, Datasheets, References, Pipeline, Notes, Other, Quarantine.

- **+ File** creates a `.md`, `.yaml` or `.yml` file (the types the workbench edits). **+ Folder** creates a folder. **+ Upload** opens the upload dialog.
- Type in **Filter…** to search. **Show hidden** reveals dotfiles.
- Keyboard: Enter opens, F2 renames, Delete deletes, arrows move, typing jumps. Drag to move. Right-click for Open, New file here, New folder here, Rename, Delete, and (on a symbol library) Remove a symbol.
- Deleting asks first, and says whether the file is in git history (recoverable) or not (permanent).
- A KiCad file opens in the KiCad tab, a PDF in the PDF viewer, text in View/Edit, anything else downloads.
- The **LLM ignore** badge marks files the assistant will not read.

**Upload** takes up to 20 files at a time. For each, choose a kind:

| Kind | Lands in | Notes |
|---|---|---|
| Datasheet | `datasheets/` | Optionally give the MPN; the file is named after it. |
| Reference | `references/` | |
| KiCad symbol (`.kicad_sym`), footprint (`.kicad_mod`), 3D model (`.step`, `.wrl`), library bundle (`.zip`) | `libraries/` | Give the library name it belongs in. |

PDFs are inspected before the browser will open them. A file that fails inspection is **held** in `retrieved/` (quarantine) rather than added.

### Run pipeline

The **Run pipeline** tab, which **Run** in the header opens.

Three modes:

- **Single stage**: pick one of `doctor`, `init`, `stage0-det` ... `stage8`, `stage6a`, and press **Run**.
- **Pipeline**: pick **from** and **to**, and on a multi-board project the scope (one board, or all boards then the cross-board check). Press **Run pipeline**. **Options for this run** lists what the run can do differently, each with what it does and a hint: use a model's reading of the design in Stage 0, re-resolve every part, generate placeholder symbols, skip routing, skip the EMC checks, skip the simulations, skip or force the distributor audit. Only options for stages in the chosen range are shown. They apply to that run only.
- **Review panel**: run every reviewer routed to `review_panel` over the current board. Reviewers on different servers are asked at the same time, so a slow one does not hold up the rest; two reviewers on the same server are asked one after the other. The run's log says who is being asked and how each one ended, and says so when a reply could not be read and is being asked for again.

While a run is going you see the current stage, what it does (tick **Explain the active stage** for more), a progress bar, and each stage as waiting, running, done, skipped, or with errors. **Stop** stops it. Runs are durable: closing the tab does not stop a run, and you can come back to it from Run history on any machine. Only one run per project at a time.

The log has three levels: **Milestones** (stage headers, results, anything wrong), **Normal** (plus each stage's output), **Everything** (plus indented detail). It follows the end while you are scrolled to the bottom.

A failed run offers **Ask chat agent about this run**.

### Run history

The **Run history** tab, which **History** in the header opens.

Every run, newest first, with board, start time, duration and status (`running`, `ok`, `stopped`, `exit N`). Click a row to replay its log; a running row follows live and can be stopped.

### Viewer tabs

The tabs in the order they are shown, with the stage each belongs to. **Incoming files** and **Changes** are not tabs: they open from the git row.

| Stage | Tab | Shows | Key actions |
|---|---|---|---|
| Design | **Preflight** | The doctor report: what Stage 0 sees (tables used, tables discarded), findings grouped by code with file, line and fix. On multi-board projects, also "Where the boards meet". | Fix each error in the markdown, then check the tab again. |
| Design | **View/Edit** | Text files rendered (Markdown with math and diagrams, JSON, YAML, code). | **Source** shows line numbers, matching what doctor cites. **Edit** and **Save** (Ctrl/⌘+S) for design documents (`.md`, `.yaml`, `.mmd`). Others are read-only. An edit you have not saved stays in the editor while another tab is showing, so you can start a run or read a report and come back to it; opening another file or leaving the project asks first. |
| Build | **BOM** | `bom.json`: Ref, MPN, manufacturer, package, pins, symbol and footprint hints, Stage 1 confidence. | Filter. **Export BOM to CSV** (every part). **Export BOM for purchasing / quotes** for N **Boards** (MPN, MFG, QTY, attrition, order quantity; bought parts only). |
| Build | **Lifecycle** | Each part's lifecycle status from distributor data, and your own finding. | **edit** a row: what you found, when, a reference someone else can check, notes. **Acknowledge** accepts a part whose lifecycle could not be established. A finding without a reference is not counted. |
| Build | **Modules** | Modules available to this project, with their ports. | Ask the chat to read a KiCad design and plan an extraction. |
| Build | **Board** | The emitted board, in 2D and 3D, in the built-in viewer. Chat replies that name a part or net highlight it. | If Stage 6 has no current output, an archived board is shown with a banner. |
| Build | **Schematic** | The emitted schematic. One too large for a single A4 is an index sheet and a page per block. | Pick a page in the viewer. **Download as PDF** saves every page as one file. |
| Build | **KiCad** | A `.kicad_sch` or `.kicad_pcb` you opened from the file tree. | **Open the raw file**. |
| Run | **Run pipeline** | The run controls and the live log. See [Run pipeline](#run-pipeline). | **Run**, **Run pipeline**, **Stop**. |
| Run | **Run history** | Every run, newest first. See [Run history](#run-history). | Click a row to replay its log. |
| Run, Verify | **Pipeline Outputs** | The files each pipeline run wrote, grouped by run and by stage, each with what it is; files from before runs were recorded are listed under them. Markdown opens rendered and JSON as a tree you can fold. | Open a run, then a file. Files over 1.5 MB open raw. |
| Verify | **Reports** | Fab banner, Stage 7 pills (KLC, ERC, DRC, coverage), simulation, Stage 8 findings by provenance, the design rules (as the review panel answered them, and the written review) and the review panel, each with the run it is from. | Expand a design-issue group to read it. A part the board has been rebuilt since says so. |
| Ship | **Release** | The release builder and the latest package. | **Build release package**, **Look up LCSC part numbers**, **Include ODB++ package as a .zip file**, **Export CircuitHub design package**, and **Download latest package: release_<date-time>.zip**, with a line under it saying which options that package was built with. |
| (git row) | **Incoming files** | Every upload and fetched datasheet: what was checked, whether it was released or held and why. Below it, the files the assistant does not read. | Open a row for the detail. *Let the assistant read it* takes a file off the list. |
| (git row) | **Changes** | Everything changed since the last commit, as diffs. | Click a file to expand it. |

Mermaid diagrams (in files and in chat) can be panned by dragging and zoomed with Ctrl/⌘ + scroll, `−`, `+` and **Fit**.

### Chat

- **Model picker**: which endpoint answers this turn ("routed" uses your task routing). Not saved.
- **Session ▾**: switch conversation, start a **New session**, show archived ones, archive this one (kept, not deleted), and set message order.
- **Composer**: Enter sends, Shift+Enter is a new line. Paste, drop or use **+** to attach PNG, JPEG, GIF, WebP images or PDFs. Drag the grip above the box to resize it.
- **Slash commands** (type `/` in an empty box): `/files`, `/read`, `/artifact`, `/fab`, `/sourcing`, `/modules`, `/part`, `/datasheet`, `/review`. Each inserts editable text; nothing sends until you press Send.
- **While an answer is streaming**: keep typing and press **Queue**; queued messages send one per answer when it finishes cleanly. If the answer fails or you stop it, the queue is held with the reason, and you choose **Send now** or **Discard**. **Stop** cancels the answer.
- **Approval cards**: **Allow** or **Deny** a tool call that needs your say, such as changing a board. Some tools stay allowed for the rest of the conversation once allowed; others ask every time.
- **Proposal cards**: a diff with **Accept** or **Reject**. Accepting writes and commits the file.
- **Lost answers**: if the provider was busy or an answer was lost, a banner offers **Ask again**. A message that was never answered is marked and not sent with later messages; you can remove it.
- Long conversations are summarised to fit the model's context; the files and git history are untouched.

### Project settings (wrench)

| Tab | What you set |
|---|---|
| **Board** | Outline (rectangle, circle, polygon, trapezoid) with a live preview, cutouts and keepouts (optionally following a part), stackup, net classes with optional controlled impedance, impedance tags, test points on controlled nets, and fabrication details (copper weight, laminate, Tg, mask and silk colour, via protection, gold fingers, castellation). Saves `project.yaml`; re-run Stage 5 afterwards. |
| **Task routing** | Per-project overrides of which endpoint handles chat, stage0, stage1, vision and the review panel. |
| **Git** | Remote, your token for its host, commit identity, push policy. |
| **Library policy** | What the project contributes to the shared library, whether documents go with it, and what it takes from it. |
| **Auto-lock** | Minutes idle before the project is sealed (5 to 1440). |

### Account and app settings (cog)

| Tab | What you set |
|---|---|
| **AI model providers/endpoints** | Add named endpoints (kind, model, key or base URL, whether it reads images). **list models** asks the endpoint what it offers; if the kind or base URL is wrong for the server, it says which ones work. Capability chips show what each model can do (vision, tools, thinking). **rename** changes what an endpoint is called and nothing else: its key and the tasks routed to it stay, in every project. **+ header** adds a request header sent beside the key, for a model server behind a proxy that asks for a credential of its own (see [local-models.md](local-models.md)); its value is stored like a key and never shown again. It is on each endpoint's row and in the form that adds one, where the headers go with **list models** and are stored when the endpoint is added. For kind openai-compatible, **needs a key / no auth** says whether the server wants a key and can be changed afterwards; an endpoint that needs a key and has none is skipped by every task, and its row says so. **Output limit** is the most tokens an endpoint is asked to write in one reply, thinking included: **set** it for a model that thinks before it answers and runs out, or to hold a slow one to less, and save the box empty to take it away (see [local-models.md](local-models.md)). **Remove** deletes its key and headers and takes it out of every route. |
| **Task routing** | Your default endpoint order per task. The first is tried first; later ones are fallbacks. `review_panel` runs all of them. A task that needs vision skips endpoints that cannot see. |
| **Git endpoints/accounts** | Saved tokens or SSH keys per git host, with presets for GitHub, GitLab and others. |
| **Commit identity** | Your default commit name and email. |
| **Data security** | Passkeys: add one per device, remove with `×`. |
| **Admin** | (Administrators only.) A link to the [admin interface](#the-admin-interface), where network access, users and roles, diagnostics and configuration are. |

### Sharing

**Share** (header) lists who can open the project. The owner can invite by sign-in email; someone without an account gets a one-time link valid for 24 hours, sent only after you type the address twice. Pending invitations can be withdrawn and members removed. Invitations to you appear on the dashboard and in a banner, with **Accept** and **Decline**.

Being on a project means being able to **read** it, and nothing more unless its creator says so. Next to the email box, and on each collaborator's row afterwards, are four ticks:

| Privilege | What it allows |
|---|---|
| **Write** | Change files, commit and push, start runs, and use the chat assistant (its conversations are kept in the project, and it edits files). |
| **Settings** | Change the project's remote, push policy, idle limit and what it shares with the component library. |
| **Archive** | Send the project to the archive. Recorded now; there is no archive action in the app yet. |
| **Delete** | Delete the project. Recorded now; there is no delete action in the app yet. |

They are separate, not levels: Settings without Write is someone who may manage the project and not touch its content. The creator always has all four, and only the creator can invite, remove, or change a collaborator's ticks. A read-only collaborator can still open the project, pull, and set their own commit identity, credential and model routing for it. The project picker marks a project you cannot write to as **read-only**.

Every change to who is on a project, what they may do, and those four settings is written to the activity feed with who made it. They live in the database, so no commit shows them.

### Administrators

Administering the installation is separate from anything to do with a project, and has two roles.

- The **super admin** is the account whose verified email is in `BLPL_SUPER_ADMIN`. It is set in the server's environment and cannot be granted or changed from inside the app. There is one, it holds every privilege, and only it can make or unmake an admin.
- An **admin** is an account the super admin granted the role to. The role alone is the right to see the admin side. Changing something needs the privilege for that category of configuration:

| Category | Covers |
|---|---|
| `network` | The server-wide hosts runs may reach. |
| `storage` | Uploads and blob storage, including registering files already in the bucket. |
| `llm` | Models and the admin assistant. |
| `sandbox` | Workspaces and how runs are isolated. |
| `quarantine` | Scanning and inspection of files that arrive from outside. |

Who administers is not a category: an admin holding all five still cannot make another admin or add to their own privileges. Every grant, change and removal is recorded with who made it.

Today the categories that gate something are `network` and `storage`; the others are grantable ahead of the settings they will cover.

#### The admin interface

Administering happens at **`/admin`**, a separate page from the workspace with none of the design tools in it.

- **Getting there.** After signing in, an account that administers is asked **Workspace** or **Admin interface** before it is asked to unlock. From inside the workspace, Account settings has an **Admin** tab with a link.
- **Entering takes a passkey, every time.** Holding a role is being allowed in; the passkey touch is what lets you in for this visit. The passphrase does not work here, so an administrator needs a passkey enrolled (workspace, Account settings, Security). Entering does not unlock the workspace, and an unlocked workspace is not the admin interface.
- **It closes by itself.** After 15 minutes without use (`BLPL_ADMIN_IDLE_MINUTES`, 5 to 120), and after eight hours whatever happened in between. **Leave admin** closes it at once, as does locking your session or losing the role.

Its pages:

| Page | What it has |
|---|---|
| **Overview** | Version and database schema, counts of accounts, projects, open workspaces and runs, free disk, and which services are configured. Anything the server could not read says *unknown*. |
| **Users and roles** | Every account with its role. The super admin makes an account an admin, ticks the categories it may change, and removes the role. Every change is listed with who made it. |
| **Network access** | The hosts every run may reach. Needs `network` to change. |
| **Configuration** | The settings in force, by category, and whether each is set or a default. Most are read from the server's environment at start, so changing one is a change there and a restart. A few have a field and take effect at once (below). Secrets are never listed. |
| **History** | Every change made from the admin interface, newest first: what changed, who made it, when, and the diff when opened. Below it, the files as they stand. |

#### Settings that can be changed while the server runs

| Setting | Range | Who may change it |
|---|---|---|
| `BLPL_UPLOAD_MAX_MB` | 1 to 500 | an admin with `storage` |
| `BLPL_ATTACHMENT_BUDGET_BYTES` | 1 MiB to 256 MiB | an admin with `storage` |
| `BLPL_ADMIN_IDLE_MINUTES` | 5 to 120 | the super admin |

A value set here overrides the deployment's environment and is marked **set here**; **Use the deployment's value** removes it. The web server in front refuses any single request over 512 MB whatever the upload limit says, and a proxy in front of that (Cloudflare, for one) may have a lower limit of its own.

#### Limits set in the environment

The numeric limits have a range, and a value that is blank, not a number or outside the range is replaced by the default. The server starts either way: a typo in `.env` does not stop it.

| Setting | Default | Range |
|---|---|---|
| `BLPL_UPLOAD_MAX_MB` | 100 | 1 to 500 |
| `BLPL_ATTACHMENT_BUDGET_BYTES` | 16777216 (16 MB) | 1048576 to 268435456 (1 MB to 256 MB). In bytes, unlike the limits around it. |
| `BLPL_FETCH_MAX_MB` | 50 | 1 to 2048 |
| `BLPL_FETCH_HELD_MAX_MB` | 500 | 1 to 102400 |
| `BLPL_FETCH_MAX_PER_RUN` | 2 | 1 to 64 |
| `BLPL_FETCH_MAX_CONCURRENT` | 8 | 1 to 256 |
| `BLPL_FETCH_DEADLINE_S` | 120 | 1 to 3600 |
| `BLPL_SANDBOX_IDLE_S` | 3600 | 60 to 86400 |
| `BLPL_LOG_RETAIN_DAYS` | 30 | 1 to 3650 |

Each time the backend or the worker starts, it logs one line per setting with the value it started with and where the value came from:

```
setting BLPL_UPLOAD_MAX_MB=400 (supplied)
setting BLPL_FETCH_MAX_MB=50 (default)
setting BLPL_ATTACHMENT_BUDGET_BYTES=16777216 (default; the supplied value was refused: 256: below the lowest allowed, 1048576)
```

These need not be in `.env`: a compose override file may set any of them in the service's `environment`, and that wins over `.env`. **supplied** means the value was given in `.env` or the shell, or is a limit an override file set to something other than its default; **default** covers both the code's default and one the compose file fills in. A refused value is logged as a warning. The two admin addresses are logged as `(set)`, never in full. `docker compose logs backend` shows the lines, and so does the diagnostic log.

#### The record of changes

The admin interface keeps a git repository at `admin-config` under the data root. Each change is one commit whose author is the administrator who made it:

| File | What it holds |
|---|---|
| `settings.json` | The settings changed from the Configuration page. The server reads this file, so it is the setting, not a copy of it. A value in it that is out of range, or for a setting that cannot change while the server runs, is ignored and logged. |
| `network.json` | The hosts administrators allowed for every run. A snapshot written after each change; the database is what the server obeys. |
| `admins.json` | Who holds a granted admin role and what each may change. A snapshot, likewise. |

Nothing secret is written there. If a snapshot cannot be written the change itself still stands, and the server logs that its record is missing.

---

## Writing design markdown that the pipeline reads

The pipeline reads tables, not prose. This section is the contract. The same rules are in `core/blpl/skills/hardware-design/SKILL.md`, which the design chat follows.

### Start from this template

```markdown
# <Board name>

A paragraph on what the board is for. No stage reads prose; it is for people.

## Block diagram

(a ```mermaid flowchart, see below)

## BOM

| Ref | MPN | Manufacturer | Package | Pin Count | Role | Notes |
|-----|-----|--------------|---------|-----------|------|-------|
| U1 | STM32U5G9NJH6Q | STMicroelectronics | Package_BGA:TFBGA-216_13x13mm_Layout15x15_P0.8mm | 216 | Main MCU | |
| J_USB_C | 12401548E4-2A | Amphenol | Connector_USB:USB_C_Receptacle_Amphenol_12401548E4-2A | 24 | USB-C power and data | |
| R8 | RC0402FR-074K7L | Yageo | Resistor_SMD:R_0402_1005Metric | 2 | I2C pull-up, 4.7k | |

## U1 pinout

| Pin | Signal | Function |
|-----|--------|----------|
| A1 | VDDIO | power |
| ... every pin, one row each ... |

## Connector J_USB_C, USB-C receptacle

| Pin | Signal | Function | Voltage |
|-----|--------|----------|---------|
| A1 | GND | ground | 0V |

## Connections

| Ref | Pin 1 | Pin 2 | Purpose |
|-----|-------|-------|---------|
| R8 | I2C_SDA | VCC_3V3 | I2C pull-up, at U1 |
| C6 | VCC_3V3 | GND | U1 decoupling, at U1 pin 23 |
```

### BOM table

- Required columns: `Ref`, `MPN`, `Package`. Optional but helpful: `Manufacturer`, `Pin Count`, `Role`, `Notes`. Column names are case-insensitive.
- **One row per part that exists.** A part named only in a diagram or a summary table does not reach the board. A grouped row such as `C1, C2, C3` or `R1-R6` becomes one part per reference.
- **Package is a full KiCad library name** (`Library:Footprint`), never abbreviated and never `TBD`. Ask the chat's `suggest_footprint`, or check `kicad-footprints/<Library>.pretty/`. A package value that matches several footprints (`SOIC-8`) is a decision for you, not for BLPL. A vendor module with no stock footprint needs one drawn in the project's `libraries/footprints/`.

### Pinout tables

- One per IC or connector. Required columns: `Pin`, `Signal`. `Function` and `Voltage` help net classification.
- The heading must contain the refdes token (`U1`, `J2`, `J_USB_C`, `U_GNSS`) anywhere in it. Only `U` and `J` refdes anchor. Parts like `SPKR1` or `SW1` are wired through the Connections table instead.
- **Every pin gets its own row.** No `1-5` ranges, no `...` rows, no "remaining pins omitted". A 216-ball BGA gets 216 rows. Let the chat's `pinout_section` render the table from the extracted datasheet rather than typing it.
- A heading with no refdes does not lose the table, but its pins go to a placeholder part `UNKNOWN_n` with a `STAGE0-001` warning.

### Connections table

Every part without a pinout table (resistors, capacitors, inductors, ferrites, diodes, small transistors) must be wired here, or Stage 4 stops with `STAGE4-007` naming each unconnected part.

- Two-pin form: `| Ref | Pin 1 | Pin 2 | Purpose |`. Multi-pin form: `| Ref | Pin | Net |`, one row per pin.
- One part per row (`R8, R9` in one row is refused, `STAGE0-008`).
- Pin numbers follow the KiCad symbol: `Device:D` and Zener/Schottky variants are 1 = cathode, 2 = anode; `Device:LED` is 1 = cathode; `Device:C_Polarized` is 1 = +. A reversed diode is invisible to ERC.
- A series part splits a net: keep the driving side's name and suffix the far side (`SPI_SCK` to `SPI_SCK_R`), and update the far part's pinout row to match.
- Name the part a passive serves in `Purpose` ("U3 decoupling, at U3 pin 8"). Placement puts it next to that part and the schematic draws it in that part's block.
- If a Connections row and a pinout table disagree about a pin, Stage 0 fails with `STAGE0-007`. Fix whichever is wrong.

### Naming rules that change the board

| Rule | Why |
|---|---|
| Qualify any signal that is not truly shared: `BLE_P0.00`, `CELL_P0.00`, `LORA_SPI_MOSI`. | Same name, same net. Unqualified names short unrelated pins. |
| Open pins: `NC`, `DNC`, `-`, or per-pin `NC_J2_17`. Never `Reserved` on several pins. | `NC` forms are dropped and get no-connect flags; `Reserved` repeated becomes one big net. |
| Differential pairs end `_P`/`_N` (`USB3_TX_P`, `USB3_TX_N`). | The net-class rules key off the suffix. |
| Power rails: `GND`, `VBUS`, `VCC_3V3`, `VCC_1V8`, `3V3`, `1.5V`. Not `3.3V RAIL`. | Rails are classified into `Power_Bulk` by pattern. |
| Named connectors get named refdes: `J_USB_C`, `J_HALOW`, not `J4`. | Easier to anchor, easier to read in reviews. |

### Block diagrams

Draw the architecture as a Mermaid `flowchart TB` (or `LR`) in a fenced code block tagged `mermaid`, or as a separate `*.mmd` file. The app renders it in place with BLPL's own palette. Tag nodes with a class and do not write `classDef` or theme lines; the app adds them.

```mermaid
flowchart TB
    U1["U1<br/>STM32U5G9NJ"]:::mcu
    U2["U2<br/>TPS62840"]:::power
    J_USB_C{{"J_USB_C<br/>USB-C"}}:::connector
    J_USB_C --> U2 --> U1
```

Useful classes: `board`, `subboard`, `mcu`, `logic`, `rf`, `power`, `battery`, `memory`, `storage`, `connector`, `antenna`, `rfpassive`, `sensor`, `display`, `audio`, `haptic`, `passive`, `note`. Name nodes after the refdes the BOM uses so the diagram can be checked against the tables. Diagrams are not parsed into the netlist; they are how you and the chat agree on the structure before the tables are written.

---

## project.yaml: everything that is not markdown

`project.yaml` holds the board's physical and electrical settings. It is validated against `core/schemas/project_config.v1.json` when Stage 5 loads it, and an invalid file is refused rather than partly used. Create it with the app's **Board** tab or with `blpl init --project-dir <proj>`, which reads the identity, stackup and net-class tables already in your markdown. On a multi-board project each board has its own (`<board>/project.yaml`).

### The minimum

```yaml
project:
  name: USBC_Tap
  board_id: UT-1
  dimensions: [40, 30]          # mm, width and height; must equal the outline's bounding box
  stackup:
    layers: 2                   # 1, 2, 4, 6, 8 ...; odd counts are refused
    thickness: 1.6
    finish: ENIG

fabrication:                    # optional; every key left out is "not specified" in board-specs.md
  copper_oz: {outer: 1, inner: 0.5}
  material: FR-4
  tg_c: 150
  mask_color: green             # green, red, blue, purple, black, white, yellow, none
  silk_color: white             # white, black, yellow, none
  gold_fingers: false           # or {bevel_deg: 30}; 0, 20, 30 or 45
  via_protection: tented        # none, tented, plugged, filled, filled_capped
  castellated: false

net_classes:
  Default:                      # must exist
    trace_width: 0.2
    clearance: 0.15
    via_dia: 0.6
    via_drill: 0.3
  Power_Bulk:
    trace_width: 0.6
    clearance: 0.2
    via_dia: 0.8
    via_drill: 0.4

boundaries:
  board_outline:
    shape: rect                 # rect | circle | polygon | trapezoid
    size: [40, 30]
    corner_radius: 2
```

### Every section at a glance

| Section | What it controls | Notes |
|---|---|---|
| `project` | Name, board ID, dimensions, stackup (`layers`, `thickness`, `finish`, optional `prepreg`, `core`, `er`, or `dielectrics`, the fab's table row by row). | Prepreg and dielectric constant set outer-layer impedance; take them from the fab's stackup. |
| `fabrication` | What the fab builds the bare board from: copper weight (`copper_oz.outer`, `.inner`), laminate (`material`), `tg_c`, `mask_color`, `silk_color`, `gold_fingers` (with bevel), `via_protection` (IPC-4761), `castellated`, and `design_rules` (`jlcpcb`, `pcbway` or `generic`: the fab whose limits routing holds the board to, see [routing settings](routing-settings.md#the-fabs-rules)). | Written into the KiCad stackup where KiCad has a place for it, and into `board-specs.md` in every release package. Leave a key out and it is listed as not specified, so the fab's standard applies; `false` means no. A colour of `none` takes that layer off the board itself, so the KiCad project, the gerbers and the ODB++ job all leave it out. |
| `net_classes` | Width, clearance, via size per class; optional `impedance`, `diff_pair_gap`, `coplanar_gap`. | `Default` is mandatory. |
| `net_class_rules` | Name patterns that override Stage 4's guess. First match wins. | Use when a net lands in the wrong class. |
| `controlled_impedance` | Which nets need controlled impedance and at what target. | Regex over net names. 50 ohm single-ended by default. See below. |
| `boundaries.board_outline` | The board edge. | `rect` (size, corner_radius), `circle` (diameter), `polygon` (points), `trapezoid` (bottom, top, height). |
| `boundaries.cutouts` | Holes and slots inside the outline. | A notch in the edge belongs in the polygon instead. |
| `boundaries.keepouts` | Rule areas: what is forbidden where, on which layers. | Can be `anchor`ed to a part so it follows placement (antenna keepouts). |
| `boundaries.copper_zones` | Copper planes. | A list of `{net, layer}`; `none`; or `auto` (on 4+ layers: GND on In1.Cu, busiest supply on In2.Cu). Add `pour: true` to an entry for copper poured round the tracks after routing, which leaves its layer open to signals, and `clearance` / `min_thickness` (mm) for its gap to other nets and its narrowest strip, `pads: solid` to join its pads without spokes, and `via_mm` on a ground pour to fill its area with ground vias. |
| `placement.hints` | Per-part `x`, `y`, `rot`, `side`, `near`, `edge`. | Only those keys; anything else is refused. `x` and `y` go together. A hint is obeyed before automatic placement. |
| `placement.edge_margin` | Courtyard distance from the board edge, mm (default 1.0). | |
| `test_points` | `policy: none / power / all`, symbol, footprint, include and exclude lists. | Default `power`: one per power and ground net. |
| `assembly.dnp` | Footprint on the board, part not fitted. | Out of the BOM and placement file. |
| `assembly.footprint_only` | Copper only, nothing bought (Tag-Connect pads, test pads). | |
| `assembly.hand_fit` | Bought, but fitted by hand after assembly. | Stays in the BOM and purchase export; left out of the assembly houses' BOM and placement. Use for parts the house does not stock. |
| `assembly.attrition` | Extra parts to order per MPN for assembly losses. | Number = percent; or `{percent, min_extra}`. |
| `silkscreen.references` | `fit` (default) or `hidden`. | Hidden references stay on F.Fab. |
| `silkscreen.labels` | Readable labels by part (`{BT_POS: '+'}`). | A label sits where the part's reference would be. To move one, write it as `{text: NFC, offset: [0, 2.5]}`: mm from the part's position, x right and y down, not turned with the part. `rotation` turns the text. |
| `silkscreen.marking` | The board's name and revision text, and where. | Fabs' release checks look for it. |
| `routing.router` | `kicad-routing-tools` (default when installed) or `freerouting`. | |
| `routing.search` | KiCad Routing Tools search settings: `ordering`, `direction`, `mps_reverse_rounds`, `max_ripup`, `ripup_blocker_select`, `max_iterations`, `heuristic_weight`. | Steer the search only, never a size, clearance or layer. Freerouting ignores them and says so. |
| `routing.retry` | Settings to try in turn when a route leaves connections open, each from the unrouted board. | The first clean route is kept, else the one with fewest open. The report lists every attempt. Attempts run side by side, as many as the process has CPUs and memory for (a container's limits count); `BLPL_ROUTE_JOBS` sets the count (`1`: one after another). The board kept is the same either way. |
| `routing.fanout` | Parts to fan out before routing: `{ref, escape, pads, clearance, track_width, via_dia, via_drill}`, escape `dogbone` (default), `channel`, `underpad`, `auto` or `inpad`. | Not set: every `U` part whose pads fill a grid. `[]`: none. KiCad Routing Tools only. |
| `routing.ground_vias` | Ground vias added after routing: `{edge_mm, grid_mm, parts}`, along the board edge, across the board, and at the ground pads of the parts named. | None beyond those beside signal vias and capacitors. KiCad Routing Tools only. |
| `review.accept` | Findings that are true and intended, each with a reason. | Moves them to an accepted list; never hides them. Stage 7 ERC/DRC violations are named `erc:<type>` / `drc:<type>` (`erc:pin_to_pin`); DRC unconnected items cannot be accepted. |

### Placement hints

```yaml
placement:
  hints:
    C12: {near: U1}                  # decouples U1, whatever the netlist implies
    J3:  {x: 4.0, y: 22.5, rot: 90}  # x and y together
    U7:  {side: bottom}
    U3:  {edge: top}
```

Coordinates are board millimetres, origin top-left, y pointing down. A part the placer cannot fit is left unplaced and named in `hdm.yaml` (`synthesis.placement`) instead of being squeezed in.

### Routing retries

Every routing setting, with its default and when to use it, is in [routing-settings.md](routing-settings.md).

A dense board can route clean, then leave a net open after a change somewhere else, because the router's choices depend on everything already on the board. Rather than moving parts until it routes again, give it other ways to search:

```yaml
routing:
  retry:
  - {ordering: inside_out}
  - {direction: backward}
  - {mps_reverse_rounds: true}
  - {ripup_blocker_select: near-target}
```

If the first route leaves anything open, the board goes back to how it was before routing and is routed again with each entry in turn. The first route with nothing open is kept, or else the one with the fewest open. Each attempt is a full route, so a long list makes a failing run slower. `autoroute_report.json` records each attempt's settings and result under `attempts`, and which one was kept.

### Fanning out a dense part

The router lays track from pad to pad, and from the middle of a grid of pads, such as a BGA or an LGA module, there is often no way out: every gap is narrower than a track and its clearance, and no via fits. Name such a part under `routing.fanout` and each of its signal pads gets a short escape and a via first, with KiCad Routing Tools' `bga_fanout.py`, so the router starts from outside the grid:

```yaml
routing:
  fanout:
  - {ref: U1}                    # escape: dogbone, the default
  - {ref: U4, escape: channel}
```

Left out of `project.yaml`, every part whose reference starts with `U` and whose pads fill a grid (a pad with others on every side, as on a BGA or an LGA module) is fanned out, with `dogbone` escapes. A part with its pads round its outline, such as a SOIC, a QFN or a module's castellations, is reached from outside already and is left alone: fanning it out only puts a via on every pin. On one board, fanning out every `U` part took it from 6 open connections to 15, with a short. No pad on an impedance-controlled net is fanned out, whichever way the part was chosen: a stub and a via on a 50 ohm feed is the discontinuity the class is there to prevent. A part the fan-out cannot handle is put back as it was, named under `fanout_skipped` in `autoroute_report.json`, and the route goes on. A part you name yourself is held to it: if its fan-out fails, the route fails. `fanout: []` turns fanning out off.

Those four escapes need a regular grid. A module whose pads are staggered is not one to `bga_fanout.py`, which then escapes nothing and still finishes normally; the routing report (`fanout`, `escaped: 0`), the run log and the review (`FO-001`) say so. For such a part use `{ref: U1, escape: inpad}`: a via in the centre of each enclosed signal pad and no escape track, so the router picks its own way out. `pads: [J3, J5]` names the pads instead of taking every one inside the outermost row and column. Vias in pads have to be filled and capped by the fab, and the order has to say so: set `fabrication.via_protection: filled_capped`, or the review raises `FO-002`.

A part whose pads are too close together for the Default class's rules can have its own, on its entry: `clearance` (how close other copper may come to its pads), `track_width` (the width needed to pass between them; the board is routed at it and widened back wherever there is room) and, with `inpad`, `via_dia` and `via_drill` for the vias in its pads. The rest of the board keeps the class's rules, and the routing stage writes a `.kicad_dru` beside the board so KiCad's check agrees. See [routing-settings.md](routing-settings.md) for the worked example.

The escapes use the Default net class's track, clearance and via, and stay off the plane layers. `dogbone` puts each via in the gap between pads. `underpad` and `auto` may put a via in a pad, which the fab then has to fill and cap (IPC-4761 Type VII, stated on the order), or solder wicks into the barrel. A ref that is not on the board is named under `refused` in `autoroute_report.json`, and the rest of the board still routes. Every retry fans out again, since each starts from the unrouted board.

The Default via has to fit between the pads: on a 0.9 mm grid of 0.4 mm pads, a 0.5 mm via clears its four neighbours by 0.19 mm, and a 0.6 mm one by 0.14.

### Controlled impedance

```yaml
net_classes:
  RF_50Ohm:
    trace_width: 0.35          # from the fab's impedance calculator, for this stackup
    clearance: 0.2
    impedance: 50
  USB2_Diff_90Ohm:
    trace_width: 0.18
    diff_pair_gap: 0.15
    clearance: 0.15
    impedance: {ohms: 90, mode: differential}
controlled_impedance:
  - nets: "_RF_(IN|OUT)$|^ANT_"
  - nets: "_USB\\d*_D[PMN]$"
    ohms: 90
    mode: differential
```

Never invent a width: it comes from the fab's calculator for the stackup you will order. If no class matches a target, Stage 5 creates one with Default geometry so the board still builds, and Stage 8 reports `ZC-001` until you declare a real width. The release package is not quotable while any `ZC-*` error stands, and the release also measures the routed copper (width, layer, pair coupling, reference plane). The `ZC-*` codes are listed in [pipeline-stages.md](pipeline-stages.md#controlled-impedance).

---

## Running the pipeline

### The normal loop

1. Edit the markdown (yourself, or by accepting a chat proposal).
2. **Preflight.** Fix errors; decide on each warning.
3. Run **Stage 0 to Stage 4** and read what Stage 3 asks for in `gaps.md`. Resolve any specific IC that has no pin map.
4. Make sure `project.yaml` exists and says what you mean (Board tab).
5. Run **Stage 5 to Stage 8**, or the whole range at once once the inputs are settled.
6. Read `review.md` (the Reports tab). Fix design findings in the markdown or `project.yaml`, accept intended ones with a reason, report emitter findings as BLPL bugs.
7. Repeat until Stage 8 is clean of emitter defects and placeholders and the design findings are triaged. Then build a release.

Stages are idempotent: re-running one with the same inputs gives the same output. To narrow a problem, run one stage and inspect its artifact rather than re-running everything.

### When Stage 3 stops and asks

Stage 3 auto-resolves passives, generic connectors (USB, barrel, FFC, M.2, headers) and three-pin transistors. Anything specific (MCU, FPGA, PMIC, radio, custom IC) needs a pin map from you, and `gaps.md` names each one with the exact command. Two ways to give it:

- Point at a KiCad symbol whose pins match: `blpl resolve-pin-map --project-dir <proj> --local-id U1 --lib-symbol Regulator_Linear:AP2127K`.
- Give the datasheet pinout as a two-column CSV (`signal,pin`): `blpl resolve-pin-map --project-dir <proj> --local-id U1 --csv u1_pinout.csv`. Add `--dry-run` to preview.

Better still, put a full pinout table for the part in the markdown; then Stage 3 has nothing to ask.

### What needs a model, and what does not

| Step | Model? |
|---|---|
| Preflight, Stages 2 to 8, release | No. Deterministic. |
| Stage 0 | No by default (`det`). `llm` mode and `both` (compare) are optional. |
| Stage 1 | Yes. Resolves each BOM row to MPN, package, symbol and footprint hints. |
| Design chat, datasheet extraction, review panel | Yes. Routed per task to your endpoints. |

In the app, keys are per user (Settings). On the command line, keys come from your environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OLLAMA_HOST`).

### Optional tools and what happens without them

Missing tools never fail silently; they produce a named skip.

| Tool | Used by | Without it |
|---|---|---|
| KiCad 10 (`kicad-cli`, `pcbnew`) | Stage 6 plugin path, Stage 7, autoroute, release | Stage 6 uses the built-in emitter; Stage 7 checks are skipped with a reason. The hosted app always has it. |
| Router (KiCad Routing Tools or Freerouting + Java) | Stage 6a | Board ships unrouted; `autoroute_report.json` says why; Stage 8 excuses unrouted nets as `expected`. |
| ngspice | Stage 8 simulation, `blpl spice` | Simulation reports `skipped`. LTspice and Xyce run but return no measurements. |
| Distributor credentials (DigiKey, Mouser, element14) | Lifecycle audit, parts search | Lifecycle audit is skipped (`LC-007`, expected). |
| Network access to LCSC | JLCPCB BOM's LCSC part numbers | The JLCPCB BOM uploads but cannot be built; the release says so. |

---

## Reading the results

### Preflight (doctor)

Eighteen checks, `DOC-000` to `DOC-017`. Errors mean data will be lost or misread; warnings mean a later stage will stop or guess. The full list is in [Message and code reference](#message-and-code-reference). Preflight only reads; it never changes a file.

### Stage 7: is it a legal KiCad project?

ERC on the schematic, DRC on the board, KLC on any symbol BLPL generated, and library coverage. On an unrouted board, expect unrouted-net DRC entries. They are not a pipeline bug.

DRC has three verdicts:

| Verdict | Meaning | The run |
|---|---|---|
| pass | Nothing left: no violations, or every one accepted. | Passes. |
| warning | Only findings KiCad rates a warning are left (a silk label clipped at the edge, a via that joins nothing). The board works and can be made. | Passes, and says so: `PASS with warnings`. |
| fail | An error is left, or an open connection, or the board and schematic disagree. | Fails. |

A warning is still listed and still counted. Fix it, or accept it in `review.accept` with a reason, who accepted it and when (`accepted_by`, and `accepted_on` as a quoted `"YYYY-MM-DD"`); an accepted error also carries an `assessment` of why it is there and what leaving it risks. Open connections and schematic mismatches cannot be accepted. ERC has no middle verdict: a schematic warning fails until it is fixed or accepted.

**Accepting a finding in the app.** On the Reports tab, open the ERC or DRC card: each violation still open has an **Accept…** link. It writes the `review.accept` entry for you, with the rule, the parts and nets the violation names, your reason, your name and the date, and the card's verdict updates at once, without another run. The dialog says what the entry will cover before you confirm: a finding that names no part and no net (a clipped silk label) is accepted for the whole board.

- **A warning** needs a reason of at least 20 characters.
- **An error** needs more: a reason of at least 40 characters, an assessment of why it is there and what leaving it risks against fixing it, and three confirmations. The assessment is written by the model on your chat route, from the finding alone; where no model is set up you write it yourself (80 characters at least), and the record says who wrote it.

An accepted finding stays on the card under "accepted", with who accepted it and when. To withdraw one, remove its entry under Review in the board settings. Open connections and schematic mismatches have no Accept link.

### Stage 8: is it a good board, and did BLPL emit what you asked for?

Read `review.md`, or the Reports tab. Every finding carries a provenance:

| Provenance | Meaning | What you do |
|---|---|---|
| `emitter` | BLPL lost or mangled something you gave it. | Report it. These gate the release. Do not "fix" the board by hand. |
| `design` | A real electrical issue in your design. | Fix it in the markdown or `project.yaml`, or accept it in `review.accept` with a reason. |
| `expected` | Something did not run this time; the line says why. | Enable the missing tool if you need that check. |

Stage 8 also cross-checks things the analyzers cannot see: parts lost between Stage 0 and Stage 1, BOM rows missing from the emitted schematic or board, footprints under an unassigned reference (`REF**`), and **placeholder parts**, which block fabrication at any severity.

`ok: false` means emitter defects or placeholders exist. Design issues never gate on their own; they are yours to triage.

### Simulation: four outcomes, only one is verification

| Outcome | Meaning |
|---|---|
| skipped | No simulator installed. |
| nothing to simulate | No testbench was built (for example, a crystal drawn without load caps: a design gap). |
| nothing measured | Testbenches ran, no numbers came back (normal for LTspice). |
| measured | Real pass, warn and fail counts. On an unrouted board, parasitics are not included. |

The fab banner on the Reports tab is computed from placeholders and emitter defects only. It can say "no blockers" on a board whose analog side nobody has simulated.

### The review panel

If several endpoints are routed to `review_panel`, each reviews the same evidence pack and the findings are merged with attribution. Agreement ranks a finding; it never suppresses one. A finding raised by only one reviewer is kept and labelled single-source, and it is often the one the others missed. Two reviewers that describe one problem are counted as agreeing on it even when they rate it differently; the finding is then listed at the worse rating.

The line under the reviewers says when the panel is short: a reviewer that did not answer, with its reason, and a reviewer some of whose findings could not be read and were left out. It also says when the evidence was cut to fit the reviewer with the smallest context window, with which artifact was cut and by how much; every reviewer is shown the same cut evidence. And it says when similar findings could not all be compared with each other, in which case two findings listed separately may be the same one and the corroborated count is the least it could be. A reviewer listed with no findings and no such note read the board and found nothing.

A panel run also asks each reviewer the 27 design rules and writes their answers, rule by rule, to `.pipeline/rules_panel.json`. For that question the reviewers are shown the rules, the design documents (the project's `docs/` folder included, where a decision record usually lives) and the reports that bear on the rules, whole; a reviewer whose context window does not hold all of it is not asked the rules and still reviews. Where reviewers give a rule different statuses, the rule is headed by the least settled answer and marked as differing. The hand-written design rules review (`design-notes/rules-review.json`) is a separate record that a panel run neither reads nor changes. See [workbench.md](workbench.md#the-design-rules-put-to-the-panel).

### Which run each part of Reports is from

The Reports tab is put together from files written at different times: two by the pipeline, two by the panel, one by a reviewer. Each part names the run it is from by the time that run started, written the way the run list writes it (`2026-12-25_051312Z`), so the run can be found there.

| Line | What it names |
|---|---|
| **Board built by the run of ...** | The newest run that generated or routed the board. Everything below should be about that board. |
| **Checks (Stage 7)**, **Review (Stage 8)** | The run that left each report as it is now. |
| **Panel** | The panel's own run (a panel run is in the run list like any other), and the run whose reports it read. |
| **Design rules**, answered by the review panel | The panel run that asked the reviewers the rules, and the run whose reports the rules were answered from. |
| **Design rules**, the written review | When the review was written, and the run whose board it says it read. |

A part the board has moved on from is marked, with the run that rebuilt the board and what to run again. For the checks, the review and the rules review, only a run that wrote the board does that; checking or reviewing the same board again does not. The panel is also behind once a later run writes any of the files a panel is handed, one that did not exist when it sat included: a panel run before Stage 7 judged without the checks, and says so once they exist. The panel's answers to the design rules are behind the same way, by a later run that rebuilt the board or wrote one of the reports the rules are answered from (the bill of materials, the nets, library gaps, the checks, the review).

The design rules are shown answered two ways, under one heading. First, by the review panel: each rule is headed by the least settled answer any reviewer gave it and marked where the reviewers differ, and opening a rule shows every reviewer's own answer, with what it read and what to change. A blocking rule is listed as open when any reviewer left it open. The reviewers are listed with how many rules each answered; one that was not asked says why when hovered, usually that its context window does not hold the rules and the design documents whole. These answers are written by a panel run, so running the panel again answers the rules again. **What the reviewers were shown** lists the documents and reports they answered from and anything left out.

Second, the written review. It is written by a reviewer (a person, or an agent following the `rules-review` skill), never by a run. No run refreshes it: after a rebuild it describes the earlier board until someone redoes it, and the tab says so. A review that records a date and no time, on the day the board was last built, cannot be placed before or after that build, and is marked the same way.

A report no recorded run wrote (one from before runs were recorded, or one written by hand) is shown with the file's own time.

The tab reloads when any run of the project ends, whoever started it: the stage runner, run history, the Release tab, another browser tab or a teammate.

---

## From a reviewed board to a fab order

### Release package

The Release tab (or `python -m blpl.core.release`) builds one zip per board with gerbers for every copper layer, drill files, placement, a BOM grouped by part, the native KiCad project, `fab/impedance.md` when nets are controlled, `board-specs.md`, and a checksum for every file.

`board-specs.md` sits at the root of the package and lists, in one table, what a quote form asks for and none of the quoting sites read from KiCad files: copper layers, board size, finished thickness, laminate and Tg, inner and outer copper weight, surface finish, mask and silkscreen colour, gold fingers and bevel, via protection, castellated edges, whether impedance is controlled, and the board's minimum trace, spacing and drill. The minimum trace and drill are measured on the routed board (vias, plated and unplated holes, the short side of a slot); on a board with no tracks yet they come from the net classes, and the table says so. Spacing is the smallest net-class clearance. Everything `project.yaml` leaves unset is listed again under **Not specified**, so you can see which boxes on the form are the fab's choice rather than yours. Set them in `fabrication:` or on the Board tab.

Tick **Include ODB++ package as a .zip file** (or pass `--odb`) and the package also holds `odb/<project>-odb.zip`: the whole board as one ODB++ job (layer matrix, stackup, copper, drill, components and nets), which many fabs' CAM reads in place of gerbers, drill and placement. It is exported by `kicad-cli` (KiCad 9 or later) at six decimal places of a millimetre, and the release opens it to check it holds a layer matrix and a step with layers in it before calling the step done.

Tick **3D board files (STEP)** (or pass `--step`) and the package also holds `3d/<project>.step`: the assembled board as one STEP file, for the enclosure's CAD. Parts not fitted are left out. A part whose 3D model is not in the libraries is missing from the file; the step's line in the Release tab lists those parts, and `models:` in `project.yaml` is where a part is given a model. Beside it is `3d/<project>-detailed.step`: the same assembly with the copper (tracks, vias, pads and zones on every layer), the silkscreen and the solder mask drawn in, for looking at the board in a CAD tool without importing the KiCad project there. It is several times the size and takes longer to export; the inner layers are inside the board's body, so hide the body or make it transparent to see them.

Tick **Export CircuitHub design package** (or pass `--circuithub`) and the package also holds `circuithub/<project>-circuithub.zip`, ready to upload for a CircuitHub quote. CircuitHub imports a KiCad project natively and does not accept gerbers, so the zip is the project Stage 6 published (`.kicad_pro`, `.kicad_pcb`, `.kicad_sch`) and a BOM CSV in columns its import recognises: Reference Designators, Manufacturer Part Number, Manufacturer, Description, Value and DNP. Parts the assembler does not fit (`assembly.dnp`, `footprint_only`, `hand_fit`) are marked DNP. CircuitHub also reads each part's `MPN` field from the schematic.

The download is named `release_<date-time>.zip`, using the time the package was built (UTC, `YYYY-MM-DD_HHMMSSZ`), and the line under it says whether LCSC numbers were looked up and whether an ODB++ job is inside. Each build is also kept on the server under that time.

The **fab release gate** runs first. A gate that could not run is reported as unknown, never as a pass. A board the gate refuses still gets a package, with `READ-ME-FIRST.txt` inside the zip, because the zip is what gets emailed and the refusal has to travel with it.

### Assembly uploads

The package also contains `assembly/jlcpcb/` and `assembly/pcbway/`, each with a BOM and placement file in that house's own columns:

- **JLCPCB** orders by LCSC part number. Tick the LCSC option in the Release tab (or run `blpl bom-assembly --lcsc`) to resolve each MPN through LCSC, with stock. The MPN is also written into the Comment column.
- **PCBWay** sources by MPN; its SMD/THT column is read from the footprint library and left blank when unknown.
- Placement files are filtered against their BOM, because a house rejects a CPL naming parts the BOM does not.
- `assembly.hand_fit` parts stay in the release BOM and purchase export and are left out of both houses' files.
- Anything that will cost a round-trip with the fab (no LCSC number, zero stock, no MPN, a placed part with no BOM line) is listed on the release step.

### Sourcing and purchasing

- `blpl bom-check` (and the BOM tab) asks which parts in the **emitted** schematic still have no MPN or distributor number. A board can pass every electrical check and still be unorderable.
- The BOM tab exports CSV: every part, or only what is bought. The purchase export is `MPN, MFG, QTY`, sized for a build quantity with per-part attrition (`assembly.attrition`).

---

## Working with the design chat

The chat panel can read the project's documents and pipeline artifacts, search for parts, fetch and extract datasheets, draft tables, run Preflight on a draft, simulate subcircuits, and (when a KiCad assistant server is configured) route and place on a real board.

How it behaves, and how to get the best from it:

- **Edits are proposals.** Each is a diff recorded under `.blpl/proposals/` against the file version it was based on. Accept or reject it. If the file changed since, accepting is refused rather than merged, so the chat cannot overwrite an edit you were in the middle of.
- **Approvals per tool.** Each tool has its own rule, and most run without asking: reads, part searches, datasheet fetches, and datasheet extraction (which spends money on a vision model). Some ask once and are then allowed for the rest of the conversation, such as writing assembly files, running simulations, and routing or moving footprints on a board. A few ask every time, such as extracting a module, bulk autorouting, changing the board outline or adding a zone. Paths are checked against the project's sandbox before you are asked.
- **Start with a diagram.** Describe the product; ask the chat to draw the block diagram and correct it before any table is written. It is faster to fix a diagram than a BOM.
- **Let it cite datasheets.** Ask it to look the part up in the component library first (`library_lookup`), then fetch and extract the datasheet, then render the pinout with `pinout_section`. A pinout typed from memory is an approximation.
- **Ask it to run doctor on its own draft.** The skill requires every Preflight error to be fixed and every warning explained before a document is proposed as finished.
- **Connections from reference circuits.** Ask it to draft the Connections table from the datasheets' application circuits and the BOM's Role and Notes columns, then check each row.
- **Undoing board edits.** With the KiCad bridge, the working tree is committed to a ref before the first edit, so "undo that routing attempt" is one call (`revert_kicad_edits`).

Downloaded datasheets are scanned and treated as data. A datasheet cannot instruct the chat to do anything.

---

## Multi-board projects

A product with more than one PCB gets a `project.md` at the project root and one folder per board:

```
example-handheld/
    project.md        # boards, cables, mates, configurations, rules
    core/             # core.md, project.yaml
    sb-lora/
    .pipeline/        # one build directory; artifacts are qualified by board
```

```markdown
## Boards
- core: the carrier, always present
- sb-lora (optional): the LoRa radio

## Cables
- usb-c: A2<->B11, A3<->B10, B2<->A11, B3<->A10

## Mates
- core.J_MGMT_LORA <-> sb-lora.J_MGMT (via usb-c)

## Configurations
- minimal: core
- full: core, sb-lora

## Rules
- rf across boards: warn
```

- Each board reads only its own folder's markdown and its own `project.yaml`. Refdes and nets are namespaced per board; nothing joins across boards by name. A cross-board connection exists because a Mate says two connectors meet.
- Run every board with `--board all` (or the board selector in the app). The cross-board check (`blpl crossboard`) then lines up every mate pin by pin through its cable, in every configuration. `signal_mismatch` is the one that puts smoke in the room.
- Converting a single-board project: write `project.md` first, then each board's `<board>/<board>.md` and `project.yaml`, and only then remove the moved tables from the root. Board folders that `project.md` does not list are invisible (`DOC-016`).

---

## Modules, the component library and references

### Modules: start from a board that already works

A module is a proven block lifted off a finished board: its manifest, its libraries and its BOM, in `modules/<name>/` (per project) or a shared modules folder. Extraction cuts the netlist at the selection's edge; those cuts become the module's **ports**. Plan the extraction first and look at the ports before extracting.

Use one by naming it in the design markdown:

```markdown
## Modules
- ltc4015-charger: the charger from dev.03, unchanged
```

Its parts arrive prefixed (`ltc4015-charger.U1`), its internal nets are prefixed so two modules never merge, and a carrier net with the same name as a port connects to it. A module carries the circuit, not its layout; copy RF and switching-supply layout by hand for now.

### The component library

Datasheets and their extractions are kept once per part (per user), each part in its own git repository, mounted into projects at `datasheets/<MPN>/`. A project's `.gitmodules` becomes a bill of documents pinned to the exact datasheet revision the board was designed against. Ask the chat to `library_lookup` before fetching anything: an exact hit is the same orderable part; a near hit (different suffix) is a different part until someone checks the datasheet.

### References

A project can point at external folders (a vendor reference design, a prior iteration, a third-party symbol library) with explicit access, in `.blpl/references.json`: access `read` or `read-write`, scope `session`, `project` or `global`, and an informational role. Anything outside the project and its references is refused. See [references.md](references.md).

---

## Security and sharing, from the user's side

What you need to know as a user; the full model is in [security.md](security.md).

- **Sign-in** is through Clerk. There is no other way in.
- **Your passphrase (or passkey) unlocks your own master key.** That key seals your provider API keys, your git credentials and the private key that opens your projects. It is never stored and cannot be reset. Forget the passphrase with no passkey enrolled and all of those are lost together: only work pushed to a git remote, or a project another member can still open, survives. Adding a passkey gives a second door to the same key and re-encrypts nothing, which makes it the only practical safeguard.
- **Provider keys are per user.** There is no shared server key. Add yours under Settings, or route tasks to a keyless local model.
- **Projects are sealed when nobody has them open**: on lock, after 30 minutes idle, never during a run. Opening a project unseals it without a separate step.
- **Sharing** wraps the project key to each member. Removing a member stops future access but cannot unread what they already saw. An invitation link for someone without an account is valid for 24 hours.
- **What none of this protects against:** the operator of a running server can read a project that is open. Use full-disk encryption on any machine that holds projects.

---

## The command line

Install (Python 3.13+):

```bash
uv venv --python 3.13 .venv
uv pip install -e "./core[dev,all-llm]"
git submodule update --init --depth 1 core/kicad-symbols core/kicad-footprints core/kicad-library-utils core/kicad-happy
blpl --help
```

The everyday commands, all taking `--project-dir <proj>` (and `--board <b>` on multi-board projects):

| Command | Does |
|---|---|
| `blpl doctor` | Preflight. Run first. `--json` for machine output. |
| `blpl init` | Write `project.yaml` from your markdown. `--force` to overwrite. |
| `blpl run` | Stages 0 to 8. `--from`, `--to`, `--board all`, `--continue-on-error`, `--no-autoroute`, `--stage0 det|llm|both`. |
| `blpl stage0-det` ... `blpl stage8` | One stage at a time. |
| `blpl resolve-pin-map` | Give a specific IC its pin map (`--lib-symbol` or `--csv`). |
| `blpl autoroute` | Route the latest board (Stage 6a). |
| `blpl crossboard` | Check every declared mate pin by pin. |
| `blpl spice` | Re-run simulation; `--types`, `--monte-carlo N`. |
| `blpl bom-check` | Which emitted parts cannot be ordered yet. |
| `blpl bom-assembly` | Rebuild JLCPCB and PCBWay files from the latest release; `--lcsc`. |
| `blpl skills install` | Install the Claude Code skills into a project. |
| `blpl serve` | Run the web app locally on `127.0.0.1:7878`. |

Exit codes: `0` success; `1` a functional stop that is often expected during iteration (Stage 2 misses, Stage 3 waiting on you); `2` an input error; `3+` from KiCad tools. Full flags: [cli.md](cli.md). A worked example: [tutorial.md](tutorial.md).

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A connector or IC has no pins on the board. | Its pinout heading has no `U`/`J` refdes (`DOC-002`, `STAGE0-001`), or pins were written as a range (`DOC-003`). | Put the refdes in the heading; one row per pin. |
| Many unrelated pins joined in one net. | A repeated `Reserved` or a generic name like `RESET` on several chips (`DOC-004`, `DOC-008`). | Qualify the names; use `NC` forms for open pins. |
| A whole table seems ignored. | Its columns match no known table shape (`DOC-001`). | Rename the columns to the contract above. A net-class table is meant to be ignored; use `project.yaml`. |
| Stage 3 exits 1 and names a part. | A specific IC has no pin map. | Add a pinout table, or `resolve-pin-map`. |
| Stage 4 exits 1 with `STAGE4-007`. | Passives with no Connections rows. | Add the Connections table. |
| Stage 5 halts asking for `project.yaml`. | It does not exist, or does not validate. | Board tab, or `blpl init`; read the validation message. |
| Board is the wrong size. | `dimensions` disagrees with the outline. | Make them agree; the outline's bounding box must equal `dimensions`. |
| Parts named as unplaced. | They do not fit within outline, margins and keepouts. | Larger board, placement hints, or fewer keepouts. |
| A part looks right but Stage 8 says placeholder. | Footprint or symbol could not be resolved (`TBD`, abbreviated or ambiguous package). | Give the full `Library:Footprint`, or draw it in `libraries/`. |
| Every net is unrouted. | No router ran. Check `autoroute_report.json` for the reason. | Expected without a router; the hosted app ships one. |
| "Nothing verified" on simulation. | No simulator, or nothing simulatable. | Install ngspice, or check that filters and crystals are fully drawn. |
| JLCPCB BOM has an empty LCSC column. | LCSC lookup not requested or no network. | Tick LCSC on the Release tab, or `blpl bom-assembly --lcsc`. |
| Sign-in works but every page errors with 401. | The deployment's Clerk issuer and publishable key are from different instances. | Operator fix; the app says so on screen. |
| Chat says a file changed and refuses a proposal. | You or someone else edited it after the proposal was drafted. | Ask the chat to redo the proposal against the current file. |
| KiCad edits disappeared after a run. | Edits were made to the copy in `.pipeline/` or `kicad/`, which every Stage 6 overwrites. | Make the change in markdown or `project.yaml`, or stop regenerating that board. |

---

## Message and code reference

### Preflight (`DOC-*`)

| Code | Severity | What it catches |
|---|---|---|
| `DOC-000` | error | No markdown at the project root. |
| `DOC-001` | warning | A table that matches neither a BOM nor a pinout; it will be discarded. |
| `DOC-002` | error | A pinout table with no refdes in its heading. |
| `DOC-003` | error | A grouped pin range (`1-5`). |
| `DOC-004` | warning or error | A placeholder name (`Reserved`) shorting every pin that carries it. |
| `DOC-005` | warning | A BOM row with no MPN. |
| `DOC-006` | warning | A pinout table with no BOM row. |
| `DOC-007` | warning | No `project.yaml`; Stage 5 will halt. |
| `DOC-008` | warning | One signal name on several components: a shared bus or a silent short. |
| `DOC-009` | warning | A GPIO map whose heading names no host. |
| `DOC-010` | error | A library-form footprint that does not exist. |
| `DOC-011` | warning | An IC with no pinout table; Stage 3 will ask for its pin map. |
| `DOC-012` | error | A package value with no library prefix that matches no footprint. |
| `DOC-013` | error | A package value that names more than one land pattern. |
| `DOC-014` | error | A package value naming one footprint without its library prefix. |
| `DOC-015` | error | A symbol that does not exist in the library. |
| `DOC-016` | usually error | Design tables that no board owns, in a multi-board project. |
| `DOC-017` | warning | A Markdown file beside the design that deterministic Stage 0 takes nothing from. A decision log or notes goes in `docs/`; design prose for `--stage0 llm` stays. |

The tool prints the authoritative severity for each finding; only errors make `doctor` exit non-zero.

### Stage 0 (`STAGE0-*`)

| Code | Meaning |
|---|---|
| `STAGE0-001` | Pinout table has no refdes heading; pins kept under `UNKNOWN_n`. |
| `STAGE0-002` | Rows skipped for a missing pin number or signal. |
| `STAGE0-003` | A pinout-shaped table produced no usable pins. |
| `STAGE0-004` | A table matched no shape; nothing reads it. |
| `STAGE0-005` | A GPIO map whose heading names no host refdes; its rows were not used. |
| `STAGE0-006` | A module named in the design was not found. |
| `STAGE0-007` | A Connections row and a pinout table disagree about a pin (error). |
| `STAGE0-008` | Several parts in one Connections row (refused). |
| `STAGE0-009` | A module extracted before pins were recorded; its parts arrive unconnected. |

### Stage 4

| Code | Meaning |
|---|---|
| `STAGE4-007` | A placed part that no net reaches (error). Add Connections rows. |

### Stage 8 rules you will meet often

| Rule | Meaning |
|---|---|
| `RT-001` | Unrouted net. `expected` if no router ran; a design finding if one did. |
| `LC-007` | Lifecycle audit not run (no distributor credentials). |
| `TE-001` | Test-point coverage; see `test_points.policy`. |
| `RS-001` | Undriven rail. An emitter defect on a net with a power input pin. On a net that only has a rail's name (a divider tap called `VBAT_SENSE`) it is a design finding: accept it with that reason, or rename the net. |
| `PS-002` | Plane split. `expected` on a net with no copper zone, which has no plane to split; a design finding on a net that is poured. |
| `ZC-001` to `ZC-011` | Controlled-impedance setup problems; all but `ZC-004` are errors and block release. |

---

## Where to go next

- [tutorial.md](tutorial.md): a small USB-C power board from markdown to fab files, on the command line.
- [pipeline-stages.md](pipeline-stages.md): every stage's inputs, outputs and rules in depth.
- [cli.md](cli.md): every command and flag.
- [workbench.md](workbench.md): chat, endpoints, modules, review panel and release, in depth.
- [install.md](install.md) and [../app/README.md](../app/README.md): running BLPL yourself.
- [security.md](security.md): the full security model and its honest limits.
- [user-tooltips.md](user-tooltips.md): the tooltip copy deck for the web app (for contributors).
