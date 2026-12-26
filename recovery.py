"""Encrypted, single-database backup. Restore only into a separate empty target."""
import argparse
import os
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url


def pg(url, command, payload=None):
    cfg = make_url(url)
    env = {**os.environ, "PGCONNECT_TIMEOUT": "8", "PGDATABASE": cfg.database}
    for k, value in {"PGHOST": cfg.host, "PGPORT": cfg.port, "PGUSER": cfg.username,
                     "PGPASSWORD": cfg.password, "PGSSLMODE": cfg.query.get("sslmode"),
                     "PGSSLROOTCERT": cfg.query.get("sslrootcert")}.items():
        if value is not None:
            env[k] = str(value)
    return subprocess.run(command, env=env, input=payload, capture_output=True,
                          check=True, timeout=300).stdout


def sqlite_bytes(url):
    path = Path(make_url(url).database).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(":memory:")) as copy:
            source.backup(copy)
            return copy.serialize()


def backup(url, folder, key):
    cipher = Fernet(key)
    kind = make_url(url).get_backend_name()
    if kind == "sqlite":
        content = sqlite_bytes(url)
    elif kind == "postgresql":
        content = pg(url, ["pg_dump", "-w", "-Fc", "--no-owner", "--no-acl"])
    else:
        raise ValueError("Unsupported database")
    if not content:
        raise ValueError("Empty snapshot")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = folder / f"twiggy-{stamp}-{uuid.uuid4().hex}.enc"
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".partial", delete=False) as out:
        out.write(cipher.encrypt(kind.encode() + b"\n" + content))
        out.flush()
        os.fsync(out.fileno())
    Path(out.name).replace(target)
    return target


def restore(path, url, key):
    kind, content = Fernet(key).decrypt(path.read_bytes()).split(b"\n", 1)
    dst = make_url(url)
    if kind.decode() != dst.get_backend_name():
        raise ValueError("Wrong database type")
    if kind == b"sqlite":
        with closing(sqlite3.connect(":memory:")) as check:
            check.deserialize(content)
            if check.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Integrity check failed")
        with Path(dst.database).open("xb") as out:
            out.write(content)
    elif kind == b"postgresql":
        engine = create_engine(url, connect_args={"connect_timeout": 8})
        try:
            if inspect(engine).get_table_names(schema="public"):
                raise ValueError("Target must be empty")
        finally:
            engine.dispose()
        pg(url, ["pg_restore", "-w", "--no-owner", "--no-acl", "--single-transaction",
                 "--exit-on-error", "--dbname", dst.database], content)
    else:
        raise ValueError("Unsupported database")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restore", type=Path)
    args = parser.parse_args()
    secret = os.environ["BACKUP_KEY"]
    if args.restore:
        restore(args.restore, os.environ["RESTORE_DATABASE_URL"], secret)
        print("Restored to separate target")
    else:
        print(backup(os.environ["DATABASE_URL"], Path(os.environ["BACKUP_DIR"]), secret).name)
