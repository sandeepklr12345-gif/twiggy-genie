"""Identity API. Run with uvicorn twiggy.identity:create_app --factory."""
import os
import secrets
import time
from hashlib import sha256
from threading import Lock
from typing import Literal

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import (JSON, Column, ForeignKey, Integer, MetaData, String,
                        Table, create_engine, delete, insert, select)
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

metadata = MetaData()
users = Table("users", metadata,
              Column("id", String, primary_key=True),
              Column("email", String, unique=True),
              Column("password_hash", String),
              Column("role", String, nullable=False),
              Column("profile", JSON, nullable=False))
sessions = Table("sessions", metadata,
                 Column("digest", String, primary_key=True),
                 Column("owner", ForeignKey("users.id"), nullable=False),
                 Column("expires", Integer, nullable=False))
COOKIE = "__Host-twiggy"
TTL = 3600
hasher = PasswordHasher(type=Type.ID, memory_cost=65536, time_cost=3, parallelism=1)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str] = Field(max_length=50)
    city: str = Field(min_length=1, max_length=100)
    budget: int = Field(gt=0, le=1000000, strict=True)
    address: str = Field(default="", max_length=500)

    @field_validator("allergens")
    @classmethod
    def clean_labels(cls, values):
        labels = []
        for value in values:
            label = " ".join(value.split())
            if not label or len(label) > 64 or any(c in label for c in ",;|"):
                raise ValueError("Use one allergen per array entry")
            labels.append(label)
        return labels


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: SecretStr = Field(min_length=15, max_length=256)


class Registration(Credentials):
    profile: Profile


def digest(value):
    return sha256(value.encode()).hexdigest()


def issue(db, owner):
    token = secrets.token_urlsafe(32)
    db.execute(insert(sessions).values(digest=digest(token), owner=owner,
                                       expires=int(time.time()) + TTL))
    return token


def minute_now():
    return int(time.monotonic() // 60)


def create_app():
    url = os.environ["DATABASE_URL"]
    options = {}
    if url.startswith("postgresql"):
        options = dict(pool_pre_ping=True, pool_timeout=5, connect_args={
            "connect_timeout": 5, "options": "-c statement_timeout=10000 -c lock_timeout=3000"})
    engine = create_engine(url, hide_parameters=True, **options)
    metadata.create_all(engine)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_engine = engine
    dummy = hasher.hash(secrets.token_urlsafe())
    buckets = {}
    lock = Lock()
    public = {("POST", "/api/" + name) for name in ("signup", "login", "eval/token")}
    permissions = {
        ("GET", "/api/me"): {"customer", "evaluator"},
        ("POST", "/api/logout"): {"customer", "evaluator"},
        ("POST", "/api/token"): {"customer"},
    }

    def permitted(ip, path, owner=None, internal=False):
        minute = minute_now()
        with lock:
            if buckets.get("minute") != minute:
                buckets.clear()
                buckets["minute"] = minute
            keys = [(("owner", owner), 90)] if owner else [(("peer", ip), 120)]
            if internal:
                keys = [(("genie_owner", owner), 300)] if owner else [(("genie_peer", ip), 600)]
            if not owner and path in ("/api/signup", "/api/login"):
                keys.append(((ip, "auth"), 10))
            for key, limit in keys:
                if buckets.get(key, 0) >= limit:
                    return False
                buckets[key] = buckets.get(key, 0) + 1
        return True

    def lookup(key):
        with engine.connect() as db:
            return db.execute(select(users.c.id, users.c.role, users.c.profile)
                              .join(sessions).where(sessions.c.digest == key,
                                                    sessions.c.expires > int(time.time()))).first()

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid request"}, 422)

    @app.middleware("http")
    async def guard(request, call_next):
        path = request.scope["path"]
        route = (request.method, path)
        internal = path == "/mcp" and request.scope.get("twiggy.internal_mcp") is True
        if not permitted(request.client.host if request.client else "unknown", path, internal=internal):
            return JSONResponse({"detail": "Rate limit"}, 429, headers={"Retry-After": "60"})
        if request.method == "POST":
            site = request.headers.get("sec-fetch-site")
            origin = request.headers.get("origin")
            # Browser form submissions, including same-site sibling domains,
            # must not be able to spend an ambient login cookie.
            cookie_write = COOKIE in request.cookies and "authorization" not in request.headers
            if site == "cross-site" or (cookie_write and (
                    site == "same-site" or (origin and origin != str(request.base_url).rstrip("/")))):
                return JSONResponse({"detail": "Cross-site request"}, 403)
            if route in public and request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "Expected JSON"}, 415)
        if route == ("GET", "/metrics"):
            return await call_next(request)  # Dedicated scrape token checked by the handler.
        if route not in public:
            if route not in permissions:
                return JSONResponse({"detail": "Unknown route"}, 404)
            auth = request.headers.get("authorization")
            if len(request.headers.getlist("authorization")) > 1:
                return JSONResponse({"detail": "Ambiguous credentials"}, 401)
            if path in {"/mcp", "/api/genie", "/api/genie/status"}:
                origin = request.headers.get("origin")
                if origin and path == "/mcp" and origin != os.getenv("MCP_ALLOWED_ORIGIN"):
                    return JSONResponse({"detail": "Origin denied"}, 403)
                if not auth:
                    return JSONResponse({"detail": "Bearer required"}, 401,
                                        headers={"WWW-Authenticate": "Bearer"})
            raw = request.cookies.get(COOKIE, "") if auth is None else (
                auth[7:] if auth[:7].lower() == "bearer " else "")
            request.state.key = digest(raw)
            user = await run_in_threadpool(lookup, request.state.key) if raw else None
            if not user:
                return JSONResponse({"detail": "Unauthorized"}, 401,
                                    headers={"WWW-Authenticate": "Bearer"})
            if user.role not in permissions[route] or (path == "/api/token" and auth is not None):
                return JSONResponse({"detail": "Forbidden"}, 403)
            if path != "/api/logout" and not permitted(None, path, owner=user.id, internal=internal):
                return JSONResponse({"detail": "Account rate limit"}, 429,
                                    headers={"Retry-After": "60"})
            request.state.user = user
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/api/eval/token")
    def evaluate(profile: Profile):
        owner = secrets.token_hex(16)
        with engine.begin() as db:
            db.execute(insert(users).values(id=owner, role="evaluator", profile=profile.model_dump()))
            return {"token": issue(db, owner)}

    @app.post("/api/signup", status_code=201)
    def signup(data: Registration):
        if not data.profile.address:
            raise HTTPException(422, "Address required")
        hashed = hasher.hash(data.password.get_secret_value())
        try:
            with engine.begin() as db:
                db.execute(insert(users).values(id=secrets.token_hex(16), role="customer",
                           email=data.email.casefold(), password_hash=hashed,
                           profile=data.profile.model_dump()))
        except IntegrityError:
            raise HTTPException(409, "Registration unavailable") from None
        return {"registered": True}

    @app.post("/api/login")
    def login(data: Credentials, response: Response):
        with engine.connect() as db:
            user = db.execute(select(users).where(users.c.email == data.email.casefold())).first()
        try:
            hasher.verify(user.password_hash if user else dummy, data.password.get_secret_value())
        except VerifyMismatchError:
            raise HTTPException(401, "Invalid credentials") from None
        if not user:
            raise HTTPException(401, "Invalid credentials")
        with engine.begin() as db:
            token = issue(db, user.id)
        response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite="strict", max_age=TTL)
        return {"authenticated": True}

    @app.get("/api/me")
    def me(request: Request):
        return dict(request.state.user._mapping)

    @app.post("/api/token")
    def token(request: Request):
        with engine.begin() as db:
            return {"token": issue(db, request.state.user.id)}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        with engine.begin() as db:
            db.execute(delete(sessions).where(sessions.c.digest == request.state.key))
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
        return {"revoked": True}

    from twiggy.commerce import install
    from twiggy.mcp_tools import attach
    attach(app, install(app, engine, users, permissions), permissions)
    from twiggy.agent.genie import attach_chat
    attach_chat(app, permissions, public)
    from twiggy.observability import install as instrument
    instrument(app, public, engine)
    from twiggy.browser import SecurityHeaders
    app.add_middleware(SecurityHeaders)
    return app
