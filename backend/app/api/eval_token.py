"""Evaluation token endpoint (exact challenge contract)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import EvalTokenRequest, EvalTokenResponse
from ..services import auth as auth_service
from .deps import enforce_rate_limit, get_runtime, get_session, get_settings

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token", response_model=EvalTokenResponse)
async def create_eval_token(
    data: EvalTokenRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> EvalTokenResponse:
    settings = get_settings(request)
    enforce_rate_limit(request, "eval_token", settings.eval_token_rate_limit_per_min)
    rt = get_runtime(request)
    raw_token = await auth_service.create_eval_user(session, settings, data, rt.now())
    # Exact response contract: {"token": "..."} only; no cookie, no extra fields.
    return EvalTokenResponse(token=raw_token)
