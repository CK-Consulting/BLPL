# Large files in a bucket

Datasheets, STEP models and vendor archives are large and binary. In git,
every clone carries every version of every one. BLPL can keep their bytes in
an S3-compatible bucket instead (Cloudflare R2, Backblaze B2, MinIO, AWS) and
keep one line per file in git.

## How it is laid out

A folder that holds large files has a `blobs.json` at its top:

```json
{
  "schema_version": 1,
  "files": {
    "3dmodels/Fanstel.3dshapes/BM20BC.step": {
      "sha256": "9f2c…",
      "size": 1843211,
      "origin": "vendor download"
    }
  }
}
```

`blobs.json` is committed. The files it names are not: a managed block in the
folder's `.gitignore` keeps them out. In the bucket a file is stored under its
SHA-256 (`sha256/9f/9f2c…`), so the same file added twice is stored once, an
object can never change under a reference to it, and every download is
checked against the hash that asked for it.

## Pointers: naming a file without its hash

On a BLPL server an entry names its file by a **pointer** instead:

```json
"3dmodels/Fanstel.3dshapes/BM20BC.step": {"pointer": "bp_k3J9…", "size": 1843211}
```

A hash is a name anyone can use: a member who learned another project's hash
could write it into their own `blobs.json` and be handed the file. A pointer is
issued by the server for one project (or for the shared library), and only the
server can turn it back into the hash, from a table in its database that also
records who registered the file and when. A pointer copied into another
project resolves to nothing.

- A pointer is permanent. It always stands for the same bytes and is never
  re-pointed, so an old commit's `blobs.json` still means the file it meant.
  A changed file gets a new pointer.
- The server takes only pointers: a run there refuses an entry that names a
  file by hash, and says so in the run log. An administrator registers a
  project's existing hash entries once (they become pointers in `blobs.json`).
- Outside a server (the `blpl blobs` commands with your own bucket) entries
  are hashes, as above. `status` lists a pointer entry as `pointer` and `pull`
  does not fetch it: there is no hash here to fetch by or compare with.
- A project cloned from a server carries pointers that only that server can
  resolve. The files themselves come with the server, not with the clone.

## Uploading into the bucket from the app

Where the server has a bucket, the upload dialog shows a **Blob storage**
column. Tick it for a datasheet, a reference document or a 3D model and the
file is sent to the bucket once quarantine has released it; a held file never
is. The project is issued a pointer for it, the `blobs.json` of the folder it
landed in (`libraries/`, `datasheets/`, `references/`) names it, and the file
itself stays in the uploader's checkout and out of git. Symbols, footprints
and vendor bundles are always kept in git.

If the bucket does not take the file, it is kept in git as any other upload
and the result says so. Asking for the bucket on a server without one fails
the upload before anything is written.

## Settings

| Setting | Also read as | |
|---|---|---|
| `BLPL_BLOB_ENDPOINT` | `R2_ENDPOINT` | `https://<account>.r2.cloudflarestorage.com`; must be https |
| `BLPL_BLOB_BUCKET` | `R2_BUCKET_NAME` | |
| `BLPL_BLOB_ACCESS_KEY_ID` | `R2_ACCESS_KEY_ID` | |
| `BLPL_BLOB_SECRET_KEY` | `R2_SECRET_KEY` | |
| `BLPL_BLOB_REGION` | `R2_REGION` | default `auto` (R2); AWS and B2 need the bucket's region |
| `BLPL_BLOB_CACHE` | | where fetched files are kept; default `~/.cache/blpl/blobs` |

The bucket stays private. Nothing BLPL does makes an object public; a
download in a browser goes through a link signed for a few minutes.

## Commands

```bash
blpl blobs add    --dir libraries 3dmodels/Fanstel.3dshapes/BM20BC.step --origin "vendor download"
blpl blobs status --dir libraries      # present / missing / changed, per file
blpl blobs pull   --dir libraries      # fetch what is missing
```

`status` and `pull` exit 1 when a file on disk differs from its entry. Such a
file is never overwritten and never uploaded over the entry by itself: which
of the two is right is yours to decide (`add` it again to record the new
bytes, or delete it and `pull`).

Removing an entry does not delete the object: another folder, or an older
commit of this one, may name the same bytes.

## Before a run

Every `blpl` command that works on a project fetches what is listed and
absent before its first stage: in the project (a `blobs.json` at the top or up
to three folders down) and in the shared library. `blobs`, `init`, `doctor`,
`skills` and `serve` do not. It fetches only missing files and never replaces
or hashes one that is there. A file it cannot get is named in the run log and
left absent; the run goes on, and Stage 8 says which parts have no body
because of it. See [pipeline-stages.md](pipeline-stages.md).

A caller that has already fetched (the app's worker, which keeps the bucket's
credentials out of the sandboxed run) hands the command its report in
`BLPL_BLOB_FETCH_REPORT`. A command that finds that variable takes the fetch
as done and does not look for a store. Because such a caller runs outside the
sandbox on a tree the project's members arrange, the fetch opens every folder
without following links.

## In the app

`app/docker-compose.yml` passes the settings above from the host's environment
to the backend and the worker, and to nothing else. Set them in `app/.env`
(either spelling) and recreate those two containers.

The bucket's key can read, overwrite and delete every project's files and the
shared library's, and a pipeline run executes on content a project's members
wrote. So a run is never given the key. The worker fetches what the invoker's
checkout and the shared library list and lack, before it starts the run's
container, writes what it did to the run's log (`blobs: fetched …`), and
hands the run the report. A member's run fetches into that member's worktree
only. A fetch that fails is said in the log and the run starts anyway.

The fetch cache is `~/.cache/blpl/blobs` inside the worker's container unless
`BLPL_BLOB_CACHE` says otherwise, so by default it is emptied when the
container is recreated and files are fetched again on the next run that
needs them.

### Opening a file that is only in the bucket

A file an upload sent to the bucket is in the uploader's checkout. Every
other member's checkout has the `blobs.json` that names it and not the file,
until a run of theirs fetches it. The file tree lists it all the same, marked
**in blob storage**, with the size the manifest records. Opening or
downloading it reads it from the bucket: the backend fetches it into its own
cache and serves it from there, under the same rules as any project file (a
PDF opens in the viewer only on a clean verdict for those bytes). Nothing is
written into the checkout, so the file cannot be renamed, moved or deleted
from a checkout that lacks it.

Only a pointer issued to the project is followed, as on the worker. An entry
that names a hash, or a pointer issued to another project, is answered with
the reason and no request to the bucket. The assistant's file tools read the
checkout and do not see a file that is only in the bucket.

`GET /api/blob-store` tells a signed-in member whether a store is configured,
and tells an administrator its host, or which settings are missing. It never
returns a key, a key id or the bucket's name.

## What is not here yet

Files are stored as they are: a project's own files are not encrypted before
upload. The app has no screen for the pointer list or for registering
existing hashes (both are API routes), and the assistant cannot read a file
that is in the bucket and not in the checkout.
