"""Single-worker entry point for a persistent, managed PostgreSQL deployment."""
import hashlib
import io
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

import httpx
import uvicorn
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url

from scripts.seed_v1 import load
from twiggy.catalog import dishes, restaurants, schema

DIGESTS = {
    "restaurants.json": "4b5456c2fc5d90e8f641a93bf0ed376503597e3eab25f3b7b5b1142235eaed08",
    "dishes.json": "c83e1dea36bc499cc46e5b01205694a7c3315d16720ab6caea08b3ed15b15c23",
    "intents.json": "9135aee90a94cc974c912253203610d96d07e3c94f9afa4b1b42bd012df0a2bc",
}


def postgres_url(raw):
    url = make_url(raw)
    if url.drivername not in ("postgres", "postgresql", "postgresql+psycopg") or not url.host:
        raise ValueError("A direct PostgreSQL connection is required")
    if "-pooler." in url.host:
        raise ValueError("Use a direct endpoint for session settings and server cursors")
    return url.set(drivername="postgresql+psycopg").update_query_dict({
        "sslmode": "verify-full", "sslrootcert": "/etc/ssl/certs/ca-certificates.crt",
        "channel_binding": "require",
    })


def verified_catalogue(content):
    with ZipFile(io.BytesIO(content)) as archive, tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        for name, expected in DIGESTS.items():
            entry, = [i for i in archive.infolist() if Path(i.filename).name == name]
            if entry.file_size > 2_000_000:
                raise ValueError("Oversized catalogue entry")
            payload = archive.read(entry)
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError("Unexpected catalogue contents")
            (folder / name).write_bytes(payload)
        return load(folder)


def download():
    url = os.environ["TWIGGY_V1_URL"]
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "d2ufls9ug2ki79.cloudfront.net":
        raise ValueError("Use the supplied HTTPS assessment archive")
    content = bytearray()
    with httpx.stream("GET", url, timeout=20, trust_env=False, follow_redirects=False) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes(65536):
            if len(content) + len(chunk) > 5_000_000:
                raise ValueError("Oversized archive")
            content.extend(chunk)
    return verified_catalogue(content)


def initialize(engine):
    with engine.begin() as db:
        # Serialize overlapping deployments. A failed seed rolls back completely.
        db.exec_driver_sql("SET LOCAL lock_timeout = '45s'")
        db.exec_driver_sql("SELECT pg_advisory_xact_lock(87946003)")
        schema.create_all(db, tables=[restaurants, dishes])
        shops = set(db.scalars(select(restaurants.c.id)))
        menu = set(db.scalars(select(dishes.c.id)))
        if not shops and not menu:
            download().insert_into(db)
        elif (shops != {f"R{i:03}" for i in range(1, 121)}
              or menu != {f"D{i:04}" for i in range(1, 3001)}):
            raise RuntimeError("Incomplete catalogue. Restore a verified backup before startup.")


def main():
    try:
        url = postgres_url(os.environ["DATABASE_URL"])
        port = int(os.environ.get("PORT", "10000"))
        engine = create_engine(url, hide_parameters=True, connect_args={
            "connect_timeout": 10, "options": "-c statement_timeout=60000"})
        try:
            initialize(engine)
        finally:
            engine.dispose()
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    except Exception as exc:
        # Exception details can contain the archive URL or database credentials.
        raise SystemExit(f"Startup failed ({type(exc).__name__}). Check direct database access, "
                         "catalogue integrity and first-run archive configuration.") from None
    uvicorn.run("twiggy.identity:create_app", factory=True, host="0.0.0.0", port=port,
                workers=1, access_log=False, timeout_graceful_shutdown=30,
                proxy_headers=True, forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1"))


if __name__ == "__main__":
    main()
