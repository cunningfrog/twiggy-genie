"""Genie's MCP client: the same remote tools any MCP-capable assistant uses, over Streamable HTTP,
with the signed-in user's own bearer token."""
from __future__ import annotations

import json
import os
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ..config import settings


def default_mcp_url() -> str:
    if settings.genie_mcp_url:
        return settings.genie_mcp_url
    return f"http://127.0.0.1:{os.getenv('PORT', '8000')}/mcp"


@dataclass
class ToolOutcome:
    name: str
    args: dict
    ok: bool
    data: dict | None
    error: dict | None
    ms: int

    def summary(self) -> str:
        if not self.ok:
            e = self.error or {}
            return f"{e.get('error_code', 'ERROR')}: {e.get('message', '')}"[:200]
        d = self.data or {}
        if self.name == "search_restaurants":
            return f"{d.get('count', 0)} restaurants match"
        if self.name == "get_menu":
            return f"{len(d.get('dishes', []))} dishes, {d.get('safe_dish_count', 0)} safe for you"
        if self.name in {"add_to_cart"}:
            c = d.get("cart", {})
            return f"{d.get('action')} {d.get('dish_id')}; cart total ₹{c.get('total', 0)}"
        if self.name == "view_cart":
            return f"{d.get('item_count', 0)} items, ₹{d.get('total', 0)}"
        if self.name == "preview_order":
            return f"preview ₹{d.get('total')} (confirmation expires in {d.get('expires_in_seconds')}s)"
        if self.name == "place_order":
            return d.get("message", d.get("status", ""))[:200]
        if self.name in {"track_order", "cancel_order"}:
            return f"{d.get('order_id')}: {d.get('status')}"
        return "ok"


@dataclass
class TwiggyMCP:
    token: str
    url: str = field(default_factory=default_mcp_url)
    calls: list[ToolOutcome] = field(default_factory=list)
    _stack: AsyncExitStack | None = None
    _client: Client | None = None
    _tools: list[Any] | None = None

    async def __aenter__(self) -> "TwiggyMCP":
        self._stack = AsyncExitStack()
        http = await self._stack.enter_async_context(
            httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"},
                               timeout=httpx2.Timeout(30.0, read=60.0))
        )
        transport = streamable_http_client(self.url, http_client=http)
        self._client = await self._stack.enter_async_context(Client(transport, mode="legacy"))
        return self

    async def __aexit__(self, *exc) -> None:
        if self._stack:
            await self._stack.aclose()

    async def list_tools(self) -> list[Any]:
        if self._tools is None:
            res = await self._client.list_tools()
            self._tools = list(res.tools)
        return self._tools

    async def call(self, name: str, args: dict | None = None) -> ToolOutcome:
        args = {k: v for k, v in (args or {}).items() if v is not None}
        t0 = time.perf_counter()
        res = await self._client.call_tool(name, args)
        ms = int((time.perf_counter() - t0) * 1000)
        text = "".join(getattr(c, "text", "") for c in res.content)
        if res.is_error:
            err: dict
            try:
                # "Error executing tool x: {json}"
                err = json.loads(text[text.index("{"):]) if "{" in text else {"message": text}
            except Exception:
                err = {"message": text}
            out = ToolOutcome(name, args, False, None, err, ms)
        else:
            data = res.structured_content
            if isinstance(data, dict) and set(data) == {"result"}:
                data = data["result"]
            if data is None:
                try:
                    data = json.loads(text)
                except Exception:
                    data = {"text": text}
            out = ToolOutcome(name, args, True, data, None, ms)
        self.calls.append(out)
        return out
