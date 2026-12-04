"""Large files in an S3-compatible bucket, addressed by what they contain.

Datasheets, STEP models and vendor archives are large, binary, and do not
diff. In git they make every clone carry every version of every one, and a
shared library of them is worse. So the bytes go to a bucket and git keeps a
line per file: its path, its SHA-256 and its size. The hash is the object's
name in the bucket, which gives three things for nothing: the same file
uploaded twice is stored once, a file can never be changed under a reference
to it, and what comes back can be checked against what was asked for.

The client is the standard library and nothing else. The API is four requests
(PUT, GET, HEAD, DELETE) and one signature scheme; an SDK for that would be
the largest dependency the pipeline has, in every image that runs it.

Works with any S3-compatible store that takes path-style requests: Cloudflare
R2, Backblaze B2, MinIO, AWS itself. The bucket is private. Nothing here makes
an object public; a browser download goes through a URL signed for a few
minutes (``presign_get``).
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, urlparse

_CHUNK = 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}")
_EMPTY = hashlib.sha256(b"").hexdigest()


class BlobError(RuntimeError):
    """The store refused, or returned something other than what was asked for."""


class NotConfigured(BlobError):
    """No bucket is configured: the settings to add are named in the message."""


@dataclass(frozen=True)
class Config:
    endpoint: str          # https://<account>.r2.cloudflarestorage.com
    bucket: str
    access_key_id: str
    secret_key: str
    region: str = "auto"   # R2's; AWS and B2 want the bucket's real region

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        """BLPL_BLOB_* settings, or the R2_* names a Cloudflare bucket is
        usually given. Refuses with the names that are missing: a store that
        quietly is not there is files quietly going back into git."""
        e = os.environ if env is None else env

        def pick(*names: str) -> str:
            return next((e[n].strip() for n in names if e.get(n, "").strip()), "")

        got = {
            "endpoint": pick("BLPL_BLOB_ENDPOINT", "R2_ENDPOINT"),
            "bucket": pick("BLPL_BLOB_BUCKET", "R2_BUCKET_NAME"),
            "access_key_id": pick("BLPL_BLOB_ACCESS_KEY_ID", "R2_ACCESS_KEY_ID"),
            "secret_key": pick("BLPL_BLOB_SECRET_KEY", "R2_SECRET_KEY"),
        }
        missing = [k for k, v in got.items() if not v]
        if missing:
            raise NotConfigured(
                "blob storage is not configured: set " + ", ".join(
                    f"BLPL_BLOB_{k.upper()}" for k in missing)
                + " (or the R2_ENDPOINT, R2_BUCKET_NAME, R2_ACCESS_KEY_ID, R2_SECRET_KEY names)")
        if urlparse(got["endpoint"]).scheme != "https":
            # The signature covers the request, not the wire. Over plain http
            # the file and the fact of it are readable in transit.
            raise NotConfigured("the blob storage endpoint must be an https:// address")
        return cls(region=pick("BLPL_BLOB_REGION", "R2_REGION") or "auto", **got)


def configured(env: dict[str, str] | None = None) -> bool:
    try:
        Config.from_env(env)
    except NotConfigured:
        return False
    return True


def sha256_file(path: Path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def key_for(sha256: str) -> str:
    """Where a file with this hash lives in the bucket. Two levels of folder,
    so no listing ever has to page through every object at once."""
    if not _SHA.fullmatch(sha256):
        raise BlobError(f"not a SHA-256: {sha256!r}")
    return f"sha256/{sha256[:2]}/{sha256}"


# --- signing (AWS Signature Version 4) ----------------------------------------


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def _signing_key(cfg: Config, day: str) -> bytes:
    k = _hmac(("AWS4" + cfg.secret_key).encode(), day)
    for part in (cfg.region, "s3", "aws4_request"):
        k = _hmac(k, part)
    return k


def _path(cfg: Config, key: str) -> str:
    base = urlparse(cfg.endpoint).path.rstrip("/")
    return f"{base}/{quote(cfg.bucket, safe='')}/{quote(key, safe='/-_.~')}"


def _sign_headers(cfg: Config, method: str, key: str, payload_hash: str,
                  now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = urlparse(cfg.endpoint).netloc
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp}
    signed = ";".join(sorted(headers))
    canonical = "\n".join([
        method, _path(cfg, key), "",
        "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
    scope = f"{day}/{cfg.region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    sig = hmac.new(_signing_key(cfg, day), to_sign.encode(), hashlib.sha256).hexdigest()
    return {
        "Host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp,
        "Authorization": (f"AWS4-HMAC-SHA256 Credential={cfg.access_key_id}/{scope}, "
                          f"SignedHeaders={signed}, Signature={sig}"),
    }


def presign_get(cfg: Config, sha256: str, *, expires: int = 300, filename: str | None = None,
                now: datetime | None = None) -> str:
    """A URL that downloads one object for ``expires`` seconds, for a browser.

    The bucket stays private: this is the only way a file leaves it to
    someone who does not hold the key, and it stops working by itself.
    """
    key = key_for(sha256)
    now = now or datetime.now(timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    host = urlparse(cfg.endpoint).netloc
    scope = f"{day}/{cfg.region}/s3/aws4_request"
    params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{cfg.access_key_id}/{scope}",
        "X-Amz-Date": stamp,
        "X-Amz-Expires": str(max(1, min(int(expires), 7 * 24 * 3600))),
        "X-Amz-SignedHeaders": "host",
    }
    if filename:
        safe = re.sub(r'[^A-Za-z0-9._+ -]+', "_", filename)[:120] or "download"
        params["response-content-disposition"] = f'attachment; filename="{safe}"'
    query = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(params.items()))
    canonical = "\n".join(["GET", _path(cfg, key), query, f"host:{host}\n", "host",
                           "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    sig = hmac.new(_signing_key(cfg, day), to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{_path(cfg, key)}?{query}&X-Amz-Signature={sig}"


# --- the four requests ---------------------------------------------------------


def _request(cfg: Config, method: str, key: str, *, payload_hash: str = _EMPTY,
             body: BinaryIO | bytes | None = None, length: int = 0,
             timeout: float = 120.0) -> http.client.HTTPResponse:
    u = urlparse(cfg.endpoint)
    conn = http.client.HTTPSConnection(u.netloc, timeout=timeout)
    headers = _sign_headers(cfg, method, key, payload_hash)
    if method == "PUT":
        headers["Content-Length"] = str(length)
    try:
        conn.request(method, _path(cfg, key), body=body, headers=headers)
        return conn.getresponse()
    except OSError as exc:
        conn.close()
        raise BlobError(f"could not reach blob storage at {u.netloc}: {exc}") from exc


def _fail(resp: http.client.HTTPResponse, what: str) -> BlobError:
    detail = resp.read(600).decode("utf-8", "replace")
    code = re.search(r"<Code>([^<]+)</Code>", detail)
    return BlobError(f"{what}: blob storage answered {resp.status}"
                     + (f" ({code.group(1)})" if code else ""))


def exists(cfg: Config, sha256: str) -> bool:
    resp = _request(cfg, "HEAD", key_for(sha256))
    resp.read()
    if resp.status == 200:
        return True
    if resp.status == 404:
        return False
    raise _fail(resp, f"checking for {sha256[:12]}")


def put_file(cfg: Config, path: Path) -> dict:
    """Store one file. Returns ``{"sha256", "size", "uploaded"}``.

    ``uploaded`` is False when the bucket already held those bytes: a second
    contributor of the same datasheet sends nothing.
    """
    path = Path(path)
    digest, size = sha256_file(path)
    if exists(cfg, digest):
        return {"sha256": digest, "size": size, "uploaded": False}
    with open(path, "rb") as f:
        resp = _request(cfg, "PUT", key_for(digest), payload_hash=digest, body=f, length=size,
                        timeout=600.0)
        resp.read()
    if resp.status not in (200, 201):
        raise _fail(resp, f"storing {path.name}")
    return {"sha256": digest, "size": size, "uploaded": True}


def fetch(cfg: Config, sha256: str, dest: Path) -> Path:
    """Download one object to ``dest``, and refuse it unless its hash matches.

    Written beside ``dest`` and moved into place only once verified, so an
    interrupted or wrong download is never mistaken for the file.
    """
    dest = Path(dest)
    resp = _request(cfg, "GET", key_for(sha256))
    if resp.status == 404:
        resp.read()
        raise BlobError(f"{sha256[:12]} is not in blob storage")
    if resp.status != 200:
        raise _fail(resp, f"fetching {sha256[:12]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            while chunk := resp.read(_CHUNK):
                h.update(chunk)
                out.write(chunk)
        if h.hexdigest() != sha256:
            raise BlobError(
                f"blob storage returned different bytes for {sha256[:12]} "
                f"(got {h.hexdigest()[:12]}); nothing was written")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return dest


def delete(cfg: Config, sha256: str) -> None:
    resp = _request(cfg, "DELETE", key_for(sha256))
    resp.read()
    if resp.status not in (200, 204, 404):
        raise _fail(resp, f"deleting {sha256[:12]}")


# --- a local cache --------------------------------------------------------------


def cached(cfg: Config, sha256: str, cache_dir: Path) -> Path:
    """The file with this hash, from the cache or fetched into it.

    The cache is laid out like the bucket and holds only verified files, so a
    hit needs no request and no re-hash: its name is its proof.
    """
    path = Path(cache_dir) / key_for(sha256)
    if not path.is_file():
        fetch(cfg, sha256, path)
    return path


def materialise(cfg: Config, sha256: str, dest: Path, cache_dir: Path) -> Path:
    """Put the file at ``dest`` (a copy from the cache), for a tool that needs
    it at a path: KiCad reads a STEP model from disk, not from a bucket."""
    src = cached(cfg, sha256, cache_dir)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not (dest.is_file() and dest.stat().st_size == src.stat().st_size
            and sha256_file(dest)[0] == sha256):
        # Beside dest and moved into place whole, as fetch does: a copy cut
        # short would leave a partial file that reads as someone's change,
        # and pull would then refuse to put the real one back.
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".part")
        os.close(fd)
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return dest
