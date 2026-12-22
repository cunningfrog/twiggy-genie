"""ASGI entrypoint: Twiggy Commerce API + Genie web app + Twiggy MCP server (/mcp) in one service.

Run: uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import simulator
from .api import router as api_router
from .chat import router as chat_router
from .config import ROOT, settings
from .mcp_server import BearerAuthMiddleware, build_mcp_app, mcp
from .seed import seed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("twiggy")

mcp_asgi = BearerAuthMiddleware(build_mcp_app())


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    info = await asyncio.to_thread(seed)
    log.info("database ready: %s", info)
    simulator.bind_loop(asyncio.get_running_loop())
    ticker = asyncio.create_task(simulator.run_ticker())
    async with mcp.session_manager.run():
        try:
            yield
        finally:
            ticker.cancel()


api = FastAPI(title="Twiggy Commerce API + Genie", version="1.0.0", lifespan=lifespan)
api.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["Mcp-Session-Id"])
api.include_router(api_router)
api.include_router(chat_router)

WEB = ROOT / "web"
api.mount("/static", StaticFiles(directory=WEB), name="static")


@api.get("/", include_in_schema=False)
def index():
    return FileResponse(WEB / "index.html")


@api.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


@api.get("/api/info")
def info():
    from .agent.runner import agent_mode_label

    return {
        "name": "Twiggy Genie",
        "mcp_endpoint": "/mcp",
        "agent": agent_mode_label(),
        "high_value_threshold": settings.high_value_threshold,
        "confirmation_ttl_seconds": settings.confirmation_ttl_seconds,
        "enforce_open_hours": settings.enforce_open_hours,
    }


class App:
    """Route /mcp to the MCP transport (behind bearer auth); everything else to FastAPI."""

    def __init__(self, fastapi_app, mcp_app):
        self.fastapi_app = fastapi_app
        self.mcp_app = mcp_app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            if scope["method"] == "OPTIONS":  # CORS preflight for browser-based MCP clients
                await self.fastapi_app(scope, receive, send)
                return
            scope = dict(scope, path="/mcp", raw_path=b"/mcp")
            await _cors_wrap(self.mcp_app)(scope, receive, send)
            return
        await self.fastapi_app(scope, receive, send)


def _cors_wrap(app):
    async def wrapped(scope, receive, send):
        async def send_with_cors(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"access-control-allow-origin", b"*"))
                headers.append((b"access-control-expose-headers", b"Mcp-Session-Id, WWW-Authenticate"))
                message = dict(message, headers=headers)
            await send(message)

        await app(scope, receive, send_with_cors)

    return wrapped


@api.options("/mcp", include_in_schema=False)
def mcp_preflight():
    return JSONResponse({}, headers={
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "*",
    })


app = App(api, mcp_asgi)
