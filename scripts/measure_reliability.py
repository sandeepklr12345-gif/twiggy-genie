"""Reproducible Phase 15 reliability, failure, and recovery benchmark on a disposable SQLite DB."""
import argparse
import asyncio
import json
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, func, select

from scripts.recovery import backup, restore
from scripts.seed_v1 import load
from tests.fixtures import point, sample
from twiggy.catalog import dishes, restaurants, schema
from twiggy.identity import create_app


def percentile(values, pct):
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 2)


def measure(data_dir=None, iterations=20):
    prev_db = os.environ.get("DATABASE_URL")
    prev_timeout = os.environ.get("GENIE_LLM_TIMEOUT")
    prev_llm = os.environ.pop("GENIE_LLM_URL", None)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "source.db"
            url = f"sqlite:///{db_path}"
            os.environ["DATABASE_URL"] = url
            engine = create_engine(url)
            catalog = load(Path(data_dir)) if data_dir else sample
            catalog.seed(engine)
            engine.dispose()

            latencies = []
            errors = 0
            app = create_app()
            with TestClient(app) as client:
                ready = client.get("/readyz").json()
                token = client.post("/api/eval/token", json={
                    "city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500
                }).json()["token"]
                headers = {"Authorization": "Bearer " + token}

                for _ in range(iterations):
                    t0 = time.perf_counter()
                    r_ready = client.get("/readyz")
                    r_cart = client.post("/api/view_cart", headers=headers)
                    latencies.append((time.perf_counter() - t0) * 1000)
                    if r_ready.status_code != 200 or r_cart.status_code != 200:
                        errors += 1

                # Seed a persisted cart + committed order before backup/restore drill
                dish_id = "D0001" if data_dir else "d"
                client.post("/api/add_to_cart", headers=headers, json={"dish": dish_id, "quantity": 1})
                prev = client.post("/api/preview_order", headers=headers, json=point).json()
                order = client.post("/api/place_order", headers=headers,
                                    json={"confirmation_id": prev["confirmation_id"]}).json()
                # Also create an unsubmitted cart before snapshot
                client.post("/api/add_to_cart", headers=headers,
                            json={"dish": dish_id, "quantity": 1}).raise_for_status()

                # Measure LLM timeout resilience
                os.environ["GENIE_LLM_URL"] = "https://provider.invalid/chat/completions"
                os.environ["GENIE_LLM_TIMEOUT"] = "0.05"
                orig_post = httpx.AsyncClient.post

                async def slow_post(*args, **kwargs):
                    await asyncio.sleep(2)
                    raise AssertionError("timeout missed")

                httpx.AsyncClient.post = slow_post
                try:
                    t_llm = time.perf_counter()
                    fallback_resp = client.post("/api/genie", headers=headers,
                                                json={"message": "craving rice under 500", "destination": point})
                    llm_fallback_ms = round((time.perf_counter() - t_llm) * 1000, 2)
                    assert fallback_resp.status_code == 200
                    assert '"event": "parser", "data": "fallback"' in fallback_resp.text
                finally:
                    httpx.AsyncClient.post = orig_post
                    os.environ.pop("GENIE_LLM_URL", None)
                    os.environ.pop("GENIE_LLM_TIMEOUT", None)
            app.state.db_engine.dispose()

            # Measure encrypted backup + restore recovery time
            key = Fernet.generate_key()
            t_rec = time.perf_counter()
            archive = backup(url, tmp_path / "backups", key)
            restored_url = f"sqlite:///{tmp_path / 'restored.db'}"
            restore(archive, restored_url, key)
            recovery_ms = round((time.perf_counter() - t_rec) * 1000, 2)

            restored_engine = create_engine(restored_url)
            try:
                with restored_engine.connect() as db:
                    r_count = db.scalar(select(func.count()).select_from(restaurants))
                    d_count = db.scalar(select(func.count()).select_from(dishes))
                    orders = schema.tables["orders"]
                    restored_order = db.scalar(select(orders.c.data).where(orders.c.id == order["order_id"]))
                    assert restored_order is not None and restored_order["total"] == order["total"]
                    carts = schema.tables["carts"]
                    assert db.scalar(select(carts.c["items"])) == {dish_id: 1}
            finally:
                restored_engine.dispose()

            return {
                "catalogue": "v1" if data_dir else "synthetic",
                "iterations": iterations,
                "mean_ms": round(statistics.mean(latencies), 2),
                "p95_ms": percentile(latencies, 0.95),
                "error_rate": round(errors / iterations, 4),
                "llm_timeout_fallback_ms": llm_fallback_ms,
                "recovery_ms": recovery_ms,
                "backup_bytes": archive.stat().st_size,
                "restored_counts": {"restaurants": r_count, "dishes": d_count},
                "readiness": ready,
            }
    finally:
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
        if prev_llm is not None:
            os.environ["GENIE_LLM_URL"] = prev_llm
        if prev_timeout is not None:
            os.environ["GENIE_LLM_TIMEOUT"] = prev_timeout


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=os.getenv("TWIGGY_DATA"))
    parser.add_argument("--iterations", type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(measure(args.data, args.iterations), indent=2))
