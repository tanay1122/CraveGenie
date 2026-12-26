"""Chat endpoints backed by the shared Genie LangGraph agent.

- `POST /api/chat` keeps the exact `{reply, session_id, events}` contract.
- `POST /api/chat/stream` streams the same turn over Server-Sent Events with a
  readable tool-call trace, UI events, reply deltas and a done marker.
"""
from __future__ import annotations

import asyncio
import json
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..schemas import ChatEvent, ChatRequest, ChatResponse
from ..services import agent as agent_service
from .deps import AuthContext, get_auth_context, get_runtime

router = APIRouter(prefix="/api", tags=["chat"])


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


def _reply_chunks(reply: str, words_per_chunk: int = 3) -> list[str]:
    """Split a reply into small word groups so the UI can render it progressively."""
    tokens = re.findall(r"\S+\s*", reply)
    if not tokens:
        return [reply] if reply else []
    return ["".join(tokens[i : i + words_per_chunk]) for i in range(0, len(tokens), words_per_chunk)]


@router.post("/chat", response_model=ChatResponse)
async def chat(
    data: ChatRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> ChatResponse:
    rt = get_runtime(request)
    reply, session_id, events = await agent_service.run_agent(
        ctx.user.id, data.session_id, data.message, rt.now()
    )
    return ChatResponse(
        reply=reply,
        session_id=session_id,
        events=[ChatEvent(type=e["type"], data=e.get("data") or {}) for e in events],
    )


@router.post("/chat/stream")
async def chat_stream(
    data: ChatRequest,
    request: Request,
    ctx: AuthContext = Depends(get_auth_context),
) -> StreamingResponse:
    """Run one turn and stream SSE frames: session, tool*, ui_event*, delta*, done.

    Auth/validation errors happen before the response starts and keep the normal
    JSON error contract. Raw confirmation tokens never appear in any frame.
    """
    rt = get_runtime(request)
    result = await agent_service.run_agent_detailed(
        ctx.user.id, data.session_id, data.message, rt.now()
    )

    async def event_generator():
        yield _sse("session", {"session_id": result.session_id})
        for tool_call in result.tool_calls:
            yield _sse("tool", tool_call)
        for event in result.events:
            yield _sse("ui_event", {"type": event["type"], "data": event.get("data") or {}})
        delay = max(0, int(rt.settings.chat_stream_chunk_delay_ms)) / 1000.0
        for chunk in _reply_chunks(result.reply):
            yield _sse("delta", {"text": chunk})
            if delay > 0:
                await asyncio.sleep(delay)
        yield _sse("done", {"session_id": result.session_id})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
