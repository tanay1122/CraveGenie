"""Request-scoped MCP context. The user id comes only from the validated bearer token."""
from __future__ import annotations

from contextvars import ContextVar

# Set by the bearer-auth ASGI wrapper for the duration of one /mcp HTTP request.
current_user_id: ContextVar[str | None] = ContextVar("cravegenie_mcp_user_id", default=None)
