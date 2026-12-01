#!/usr/bin/env python3
"""FastAPI wrapper around the checker logic from main.py.

Endpoints:
    GET  /            -> service info
    GET  /health      -> health check
    GET  /check/{username}
    GET  /check?username=foo[&username=bar]
    POST /check       {"usernames": ["foo", "bar"]}
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import os
import re
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import main as checker

MAX_BATCH = 50
MAX_WORKERS = 10
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")

_meta_lock = threading.Lock()
_api_url: str = ""
_api_version: str = ""
_thread_local = threading.local()
_executor: ThreadPoolExecutor | None = None


def _update_meta(version: str, api_url: str) -> None:
    global _api_version, _api_url
    with _meta_lock:
        _api_version = version
        _api_url = api_url


def _get_thread_session(force_refresh: bool = False):
    if (
        force_refresh
        or getattr(_thread_local, "session", None) is None
        or not getattr(_thread_local, "api_url", "")
    ):
        session, version, api_url = checker.init_session()
        _thread_local.session = session
        _thread_local.version = version
        _thread_local.api_url = api_url
        _update_meta(version, api_url)
    return _thread_local.session, _thread_local.version, _thread_local.api_url


def _warmup() -> None:
    session, version, api_url = checker.init_session()
    _update_meta(version, api_url)
    session.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _executor
    _executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(_executor, _warmup)
    except Exception:
        pass
    try:
        yield
    finally:
        if _executor is not None:
            _executor.shutdown(wait=False)
            _executor = None


app = FastAPI(
    title="Telegram Username Checker API",
    description=(
        "Checks Telegram username availability via fragment.com. No rate limits.\n\n"
        "Base URL: `https://tgusernamecheckerapi.xie.su`\n\n"
        "### Quick start\n"
        "```\n"
        "curl https://tgusernamecheckerapi.xie.su/check/durov\n"
        "curl https://tgusernamecheckerapi.xie.su/check?username=telegram\n"
        "curl -X POST https://tgusernamecheckerapi.xie.su/check \\\n"
        "  -H 'Content-Type: application/json' \\\n"
        '  -d \'{"usernames":["durov","some_free_name"]}\'\n'
        "```"
    ),
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class BatchRequest(BaseModel):
    usernames: list[str]


class CheckResult(BaseModel):
    username: str = Field(description="Checked username (without @)")
    status: str = Field(
        description="`taken` if username is registered, `available` if it's free"
    )
    exists: bool = Field(description="Whether the username is registered")
    name: str = Field(description="Account display name (or `-`)")
    dc: str = Field(description="Telegram datacenter id (or `?`)")
    avatar: bool = Field(description="Whether the account has a real avatar photo")
    is_channel: bool = Field(description="Whether the account is a broadcast channel")
    is_group: bool = Field(description="Whether the account is a group/supergroup")
    is_bot: bool = Field(description="Whether the account is a bot")
    premium: bool = Field(description="Whether the account has Telegram Premium")
    stars_ok: bool = Field(
        description="`True` if gifting Stars is allowed, `False` if blocked for taken"
    )
    premium_ok: bool = Field(
        description="`True` if gifting Premium is allowed, `False` if blocked for taken"
    )
    nft_ok: bool = Field(
        description="`True` if transferring NFT gifts is allowed, `False` if blocked for taken"
    )
    market: str = Field(description="Market status from fragment.com page (or `-`)")
    market_price: str = Field(description="Market price info (or empty)")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "username": "durov",
                    "status": "taken",
                    "exists": True,
                    "name": "Pavel Durov",
                    "dc": "4",
                    "avatar": True,
                    "is_channel": True,
                    "is_group": False,
                    "is_bot": False,
                    "premium": False,
                    "stars_ok": False,
                    "premium_ok": False,
                    "nft_ok": True,
                    "market": "-",
                    "market_price": "",
                },
                {
                    "username": "some_free_name",
                    "status": "available",
                    "exists": False,
                    "name": "-",
                    "dc": "?",
                    "avatar": False,
                    "is_channel": False,
                    "is_group": False,
                    "is_bot": False,
                    "premium": False,
                    "stars_ok": False,
                    "premium_ok": False,
                    "nft_ok": False,
                    "market": "Unavailable",
                    "market_price": "",
                },
            ]
        }
    }


class BatchResponse(BaseModel):
    results: list[CheckResult]

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "results": [
                        {
                            "username": "durov",
                            "status": "taken",
                            "exists": True,
                            "name": "Pavel Durov",
                            "dc": "4",
                            "avatar": True,
                            "is_channel": True,
                            "is_group": False,
                            "is_bot": False,
                            "premium": False,
                            "stars_ok": False,
                            "premium_ok": False,
                            "nft_ok": True,
                            "market": "-",
                            "market_price": "",
                        },
                        {
                            "username": "some_free_name",
                            "status": "available",
                            "exists": False,
                            "name": "-",
                            "dc": "?",
                            "avatar": False,
                            "is_channel": False,
                            "is_group": False,
                            "is_bot": False,
                            "premium": False,
                            "stars_ok": False,
                            "premium_ok": False,
                            "nft_ok": False,
                            "market": "Unavailable",
                            "market_price": "",
                        },
                    ]
                }
            ]
        }
    }


class ErrorResponse(BaseModel):
    detail: str

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "detail": "Invalid username: 'bad!!name'. Only 1-32 chars of a-z, 0-9 and _"
                }
            ]
        }
    }


def _check_one(username: str) -> dict:
    """Blocking check of a single username (runs in thread pool with thread-local session)."""
    session, _, api_url = _get_thread_session()
    results = checker.check_username(session, api_url, username)

    if checker.needs_session_refresh(results):
        # Session cookie or Fragment API hash expired / connection dropped -> re-init once
        session, _, api_url = _get_thread_session(force_refresh=True)
        results = checker.check_username(session, api_url, username)

    if checker.needs_session_refresh(results):
        raise RuntimeError(f"Fragment API returned no valid responses for @{username}")

    info = checker.analyze(results)
    info.pop("_valid_responses", None)
    info["market"], info["market_price"] = checker.check_fragment_page(
        session, username
    )
    return {
        "username": username,
        "status": "taken" if info["exists"] else "available",
        **info,
    }


async def run_checks(usernames: list[str]) -> list[dict]:
    loop = asyncio.get_running_loop()
    tasks = [loop.run_in_executor(_executor, _check_one, u) for u in usernames]
    try:
        return await asyncio.gather(*tasks)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Upstream check failed: {e}")


def validate(usernames: list[str]) -> list[str]:
    cleaned = []
    for u in usernames:
        u = u.strip().lstrip("@")
        if not u:
            continue
        if not USERNAME_RE.match(u):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid username: {u!r}. Only 1-32 chars of a-z, 0-9 and _",
            )
        cleaned.append(u.lower())
    if not cleaned:
        raise HTTPException(status_code=400, detail="No usernames provided")
    if len(cleaned) > MAX_BATCH:
        raise HTTPException(
            status_code=400, detail=f"Too many usernames (max {MAX_BATCH} per request)"
        )
    return cleaned


@app.get("/", response_model=dict, summary="Service info")
def root():
    return {
        "service": "Telegram Username Checker API",
        "base_url": "https://tgusernamecheckerapi.xie.su",
        "docs": "/docs",
        "endpoints": {
            "check_single": "GET /check/{username}",
            "check_query": "GET /check?username=foo&username=bar",
            "check_batch": 'POST /check  {"usernames": ["foo", "bar"]}',
            "health": "GET /health",
        },
        "example": "curl https://tgusernamecheckerapi.xie.su/check/durov",
    }


@app.get("/health", response_model=dict, summary="Health check")
def health():
    with _meta_lock:
        api_url = _api_url
        version = _api_version
    return {"ok": bool(api_url), "api_url": api_url, "version": version}


@app.get(
    "/check/{username}",
    response_model=CheckResult,
    summary="Check a single username",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid username"},
        502: {"model": ErrorResponse, "description": "Upstream Fragment API error"},
    },
)
async def check_path(username: str):
    usernames = validate([username])
    results = await run_checks(usernames)
    return results[0]


@app.get(
    "/check",
    response_model=CheckResult | BatchResponse,
    summary="Check one or more usernames via query params",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid username"},
        502: {"model": ErrorResponse, "description": "Upstream Fragment API error"},
    },
)
async def check_query(username: list[str] = Query(default=[])):
    usernames = validate(username)
    results = await run_checks(usernames)
    return results[0] if len(results) == 1 else BatchResponse(results=results)


@app.post(
    "/check",
    response_model=CheckResult | BatchResponse,
    summary="Check one or more usernames via JSON body",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid username"},
        502: {"model": ErrorResponse, "description": "Upstream Fragment API error"},
    },
)
async def check_batch(body: BatchRequest):
    usernames = validate(body.usernames)
    results = await run_checks(usernames)
    return results[0] if len(results) == 1 else BatchResponse(results=results)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=6712)
