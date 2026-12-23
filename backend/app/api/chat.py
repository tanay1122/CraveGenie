"""Chat endpoint backed by the shared Genie LangGraph agent."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..schemas import ChatEvent, ChatRequest, ChatResponse
from ..services import agent as agent_service
from .deps import AuthContext, get_auth_context, get_runtime

router = APIRouter(prefix="/api", tags=["chat"])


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
