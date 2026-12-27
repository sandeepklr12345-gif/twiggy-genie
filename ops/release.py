"""Optional single-host deployment adapter. The controller lives outside releases."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request

ROOT = Path("/srv/twiggy")


def directory(root, label):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", label):
        raise ValueError("Invalid release name")
    parent = (root / "releases").resolve()
    path = (parent / label).resolve(strict=True)
    if path.parent != parent or not any((path / name).is_file() for name in ("twiggy/identity.py", "identity.py")):
        raise ValueError("Missing or invalid application release")
    return path


def restart():
    subprocess.run(["systemctl", "restart", "twiggy.service"], check=True, timeout=60)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(15):
        try:
            with opener.open("http://127.0.0.1:8000/readyz", timeout=2) as result:
                if result.status == 200:
                    return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError("Readiness probe failed")


def activate(root, label, check=restart):
    current = root / "active"
    previous = current.read_text().strip()
    directory(root, previous)
    directory(root, label)
    if previous == label:
        raise ValueError("Already active")

    def switch(name):
        pending = root / "active.next"
        pending.write_text(name)
        pending.replace(current)

    switch(label)
    try:
        check()
    except Exception as failure:
        switch(previous)
        try:
            check()
        except Exception as recovery:
            raise RuntimeError("Rollback failed. Check service immediately") from recovery
        raise RuntimeError("Deployment failed. Previous release restored") from failure


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["run", "backup", "deploy"])
    parser.add_argument("label", nargs="?")
    args = parser.parse_args()
    if args.action == "deploy":
        import fcntl
        with (ROOT / "deployment.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            activate(ROOT, args.label or "")
    else:
        os.chdir(directory(ROOT, (ROOT / "active").read_text().strip()))
        python = str(Path.cwd() / ".venv/bin/python")
        packaged = Path("twiggy/identity.py").is_file()
        backup = ["-m", "scripts.recovery"] if packaged else ["recovery.py"]
        command = backup if args.action == "backup" else [
            "-m", "uvicorn", "twiggy.identity:create_app" if packaged else "identity:create_app", "--factory", "--no-access-log",
            "--forwarded-allow-ips", "127.0.0.1", "--timeout-keep-alive", "5"]
        os.execv(python, [python, *command])
