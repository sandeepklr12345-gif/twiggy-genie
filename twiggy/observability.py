"""Bounded labels and allowlisted request logs. No headers, bodies, URLs or exception text."""
import asyncio
import json
import logging
import os
import secrets
import time
from contextvars import ContextVar
from functools import lru_cache

from fastapi import Request, Response
from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from starlette.responses import JSONResponse
from twiggy.agent.provider import timeout_seconds

logger = logging.getLogger("twiggy.requests")
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.setLevel(logging.INFO)
request_id = ContextVar("request_id", default=None)
registry = CollectorRegistry()
requests = Counter("twiggy_requests", "HTTP outcomes", ["route", "status"], registry=registry)
latency = Histogram("twiggy_duration_seconds", "Time including streaming", ["route"],
                    buckets=(.01, .025, .05, .1, .25, .5, 1, 2, 4, 8, 15, 30, 60, 120, 240),
                    registry=registry)
failures = Counter("twiggy_failures", "Handled upstream failures", ["component"], registry=registry)


@lru_cache(maxsize=1)
def provider():
    result = TracerProvider(resource=Resource.create({"service.name": "twiggy"}))
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        result.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(timeout=5)))
    return result


def span(name, kind=trace.SpanKind.INTERNAL, parent=None):
    return provider().get_tracer("twiggy").start_as_current_span(
        name, kind=kind, context=parent, record_exception=False, set_status_on_exception=False)


class Observe:
    def __init__(self, app, paths):
        self.app, self.paths = app, paths

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        path = scope["path"] if scope["path"] in self.paths else "unknown"
        rid = request_id.get() or secrets.token_hex(16)
        token = request_id.set(rid)
        status = 500
        sent = False

        async def forward(message):
            nonlocal status, sent
            if message["type"] == "http.response.start":
                status, sent = message["status"], True
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        parent = None
        if not trace.get_current_span().get_span_context().is_valid:
            headers = dict(scope["headers"])
            parent = propagate.extract({"traceparent": headers.get(b"traceparent", b"").decode("ascii", "ignore")})
        with span(path, trace.SpanKind.SERVER, parent) as current:
            current.set_attribute("request.id", rid)
            try:
                limit = 20
                if path == "/api/genie":
                    limit = timeout_seconds() + 35
                elif path == "/api/genie/status":
                    limit = 65  # Twelve snapshots at five-second intervals plus transport time.
                async with asyncio.timeout(limit):
                    await self.app(scope, receive, forward)
            except Exception as exc:
                code = 504 if isinstance(exc, TimeoutError) else 500
                if not sent:
                    await JSONResponse({"detail": "Request failed", "request_id": rid},
                                       code)(scope, receive, forward)
                else:
                    status = code
                    raise
            finally:
                seconds = time.perf_counter() - started
                current.set_attribute("http.response.status_code", status)
                if status >= 500:
                    current.set_status(trace.StatusCode.ERROR)
                latency.labels(path).observe(seconds)
                requests.labels(path, str(status)).inc()
                logger.info(json.dumps(dict(timestamp=time.time(), request_id=rid, route=path,
                            trace_id=f"{current.get_span_context().trace_id:032x}",
                            status=status, duration_ms=round(seconds * 1000, 2))))
                request_id.reset(token)


def readiness_report(engine, app, strict_v1=False):
    """Inspect database health, catalogue counts, release commit, and MCP mount status."""
    from sqlalchemy import func, select
    from twiggy.mcp_tools import TOOLS
    from twiggy.catalog import dishes, restaurants

    started = time.perf_counter()
    db_status = "ok"
    shop_count = 0
    dish_count = 0
    try:
        with engine.connect() as db:
            shop_count = int(db.scalar(select(func.count()).select_from(restaurants)) or 0)
            dish_count = int(db.scalar(select(func.count()).select_from(dishes)) or 0)
    except Exception:
        db_status = "unavailable"
    db_ms = round((time.perf_counter() - started) * 1000, 2)

    mcp_mounted = any(getattr(route, "path", None) == "/mcp" for route in getattr(app, "routes", ()))
    v1_complete = shop_count == 120 and dish_count == 3000
    has_rows = shop_count > 0 and dish_count > 0
    catalogue_ok = v1_complete if strict_v1 else has_rows
    ready = db_status == "ok" and catalogue_ok and mcp_mounted
    release = (os.getenv("RELEASE_COMMIT") or os.getenv("RENDER_GIT_COMMIT") or "").strip()[:12] or "unknown"
    if not all(c in "0123456789abcdef" for c in release):
        release = "unknown"
    return {
        "ready": ready,
        "database": {"status": db_status, "latency_ms": db_ms},
        "catalogue": {"restaurants": shop_count, "dishes": dish_count, "v1_complete": v1_complete},
        "mcp": {"mounted": mcp_mounted, "tools": len(TOOLS) if mcp_mounted else 0},
        "release": release,
    }


def install(app, public, engine):

    public.update({("GET", "/healthz"), ("GET", "/readyz")})

    @app.get("/healthz")
    def health():
        revision = os.getenv("RENDER_GIT_COMMIT", "")
        if len(revision) == 40 and all(c in "0123456789abcdef" for c in revision):
            return {"alive": True, "revision": revision[:12]}
        return {"alive": True}

    @app.get("/readyz")
    def ready(request: Request):
        strict = request.query_params.get("strict") == "1" or os.getenv("STRICT_V1_READINESS") == "1"
        report = readiness_report(engine, app, strict_v1=strict)
        return JSONResponse(report, 200 if report["ready"] else 503)

    @app.get("/metrics")
    def metrics(request: Request):
        secret = os.getenv("METRICS_TOKEN", "")
        supplied = request.headers.get("authorization", "").encode()
        if not secret or not secrets.compare_digest(supplied, ("Bearer " + secret).encode()):
            return Response(status_code=403)
        return Response(generate_latest(registry), media_type="text/plain; version=0.0.4",
                        headers={"Cache-Control": "no-store"})

    app.add_middleware(Observe, paths={r.path for r in app.routes})
