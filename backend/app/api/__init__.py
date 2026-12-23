"""REST API adapters (thin wrappers over the shared service layer)."""
from __future__ import annotations

from fastapi import APIRouter

from .auth import router as auth_router
from .cart import router as cart_router
from .chat import router as chat_router
from .eval_token import router as eval_token_router
from .health import router as health_router
from .me import router as me_router
from .orders import router as orders_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(me_router)
api_router.include_router(eval_token_router)
api_router.include_router(chat_router)
api_router.include_router(cart_router)
api_router.include_router(orders_router)

__all__ = ["api_router", "health_router"]
