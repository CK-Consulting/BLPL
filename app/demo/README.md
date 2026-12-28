# The public demo

What runs at demo.blpl.app: the real app with a demo project in it, no sign-up, and nothing a stranger could do damage with. Each visitor gets a private copy of the project, which is deleted after two hours. [docs/demo-site.md](../../docs/demo-site.md) says how it works and why each thing is the way it is; this page is how to run it.

## On your own machine

Needs Docker 28 or newer, about 10 GB of disk, and an amd64 machine (KiCad's image and the router are amd64 only).

```sh
git submodule update --init --depth 1 core/kicad-symbols core/kicad-footprints core/kicad-library-utils core/kicad-happy
cd app/demo
cp .env.example .env      # fill in the first two values; no tunnel token needed here
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
```

Then open <http://localhost:1880>. The first build takes several minutes: it runs the demo project through the whole pipeline, so that a visitor opens on a finished board, and it fails if the pipeline does.

## On a VPS, at demo.blpl.app

A server with Docker 28 or newer, 4 cores, 8 GB of memory and 40 GB of disk is a reasonable start: each pipeline run uses up to 2 cores and 3 GB, and two can go at once. It needs no open ports, so its firewall can refuse everything incoming but SSH.

1. In the Cloudflare dashboard, under Zero Trust, Networks, Tunnels, create a tunnel. Copy its token.
2. On the tunnel's Public Hostname tab, add `demo.blpl.app` with the service `http://web:8080`. This also creates the DNS record.
3. On the server:

   ```sh
   git clone https://git.c-k.io/shaun-adm/BLPL-demo && cd BLPL-demo
   git submodule update --init --depth 1 core/kicad-symbols core/kicad-footprints core/kicad-library-utils core/kicad-happy
   cd app/demo
   cp .env.example .env && chmod 600 .env    # fill in all three values
   docker compose up -d --build
   ```

4. Check it: `docker compose ps` shows `backend`, `db` and `web` healthy, and the site opens.

To update: `git pull --recurse-submodules`, then `docker compose up -d --build`. Visits in progress survive it, with a pause of some seconds.

### Bringing in changes from BLPL

This repository is [BLPL](https://github.com/CK-Consulting/BLPL) plus the demo. BLPL itself has no demo code, so its changes are merged in from time to time:

```sh
git remote add blpl https://github.com/CK-Consulting/BLPL    # once
git fetch blpl main && git merge blpl/main
git submodule update --init --depth 1 core/kicad-symbols core/kicad-footprints core/kicad-library-utils core/kicad-happy
```

Conflicts, if any, are in the few app files that ask whether this is the demo: search for `isDemo` in `app/frontend/src` and `_demo` in `app/backend/app`. Then run the backend and frontend tests (`AGENTS.md`), and look at any new route: it is refused in the demo until it is added to the list in `app/backend/app/demo.py`. Fixes to BLPL itself belong in BLPL, and come here with the next merge.

To take it down: `docker compose stop`. Everything in the volumes is visitors' copies and is safe to lose.

### Without Cloudflare

The tunnel is relied on for one thing besides reaching the server: `CF-Connecting-IP`, which the limits per address count by. Anything else in front has to set that header to the visitor's address itself and overwrite whatever the visitor sent, and has to add TLS, because the session cookie is only sent over https. Do not publish the `web` port directly.

### Why not serverless

A visit is a git checkout on disk plus runs of KiCad that take tens of seconds and gigabytes of memory, shared between a web process and a worker. A function platform has none of that, and splitting it up would make it a different app. If the demo outgrows one server, one small VM or container group per region, each with this file, is the step after it.

## Settings

All in `.env`, all optional.

| Variable | Default | What it does |
|---|---|---|
| `BLPL_DEMO_MINUTES` | 120 | How long a copy lasts. |
| `BLPL_DEMO_MAX_VISITORS` | 40 | Copies at once. The next visitor is told to come back. |
| `BLPL_DEMO_MAX_MB` | 200 | The size a copy can grow to. Times twice the number above is the most disk it can take: copies given up by a reset wait up to a minute or so to be deleted. |
| `BLPL_DEMO_STARTS_PER_HOUR` | 12 | Fresh copies per address, resets included. |
| `BLPL_DEMO_WORKERS` | 2 | Pipeline runs at once. Allow 2 cores and 3 GB for each. |
| `BLPL_DEMO_MAX_QUEUE` | 12 | Runs waiting before new ones are refused. |
| `BLPL_DEMO_RUN_SECONDS` | 300 | A run is stopped after this. |

## A different demo project

The project is one folder. Point these at another one and rebuild:

| Variable | Default | What it is |
|---|---|---|
| `BLPL_DEMO_PROJECT` | `app/demo/project` | The folder, from the repository's root: Markdown, `project.yaml`, `libraries/`. |
| `BLPL_DEMO_NAME` | `room-sensor` | What copies are called. |
| `BLPL_DEMO_DOCUMENT` | `room-sensor.md` | The design document the assistant's scripts read and edit. |
| `BLPL_DEMO_RAIL` | `+3V3` | The supply net its power LED goes on. |

The scripts look for a table under a heading called *Verified parts*, one under *Connections*, and a pinout heading for a `U` or a `J`. A project without them still works; the scripts say what they could not find. `app/backend/tests/test_demo_llm.py` runs them against the project here.

The project must be one we may publish: a board of our own, or one whose license allows it, with the license in the folder.
