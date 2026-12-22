"""Genie chat endpoints: a streaming (Server-Sent Events) chat on top of the Twiggy MCP tools."""
from __future__ import annotations

import json

import anyio
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .agent import runner
from .api import AuthedUser, require_user

router = APIRouter(prefix="/api/chat")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    mode: str | None = Field(default=None, description="Optional override: 'rules' or 'llm'")


@router.post("")
async def chat(body: ChatIn, user: AuthedUser = Depends(require_user)):
    async def stream():
        async for ev in runner.run_turn(user.id, user.token, body.message.strip(), body.session_id, mode=body.mode):
            yield f"event: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/new")
async def new_chat(user: AuthedUser = Depends(require_user)):
    return {"session_id": await anyio.to_thread.run_sync(runner.new_session, user.id)}


@router.get("/history")
async def history(session_id: str | None = None, user: AuthedUser = Depends(require_user)):
    return await anyio.to_thread.run_sync(runner.get_history, user.id, session_id)
