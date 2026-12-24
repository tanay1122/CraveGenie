"""Official MCP Streamable HTTP client helpers for the evaluation harness."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from common import bearer


@asynccontextmanager
async def mcp_session(base_url: str, token: str) -> AsyncIterator[ClientSession]:
    """Open an authenticated MCP session at `<base_url>/mcp` (bearer only)."""
    async with httpx.AsyncClient(headers=bearer(token), timeout=30.0) as http:
        async with streamable_http_client(f"{base_url.rstrip('/')}/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


def parse_envelope(result: Any) -> dict:
    """Read the structured JSON envelope from an MCP CallToolResult."""
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    content = getattr(result, "content", None) or []
    if content:
        text = getattr(content[0], "text", "")
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except (TypeError, ValueError):
            pass
    return {"ok": False, "error": {"code": "INVALID_TOOL_RESULT", "message": "Unparseable tool result"}}


async def call(session: ClientSession, name: str, arguments: dict | None = None) -> tuple[bool, dict]:
    """Call a tool; return (is_error, envelope)."""
    result = await session.call_tool(name, arguments or {})
    envelope = parse_envelope(result)
    return bool(result.isError), envelope


async def call_ok(session: ClientSession, name: str, arguments: dict | None = None) -> dict:
    is_error, envelope = await call(session, name, arguments)
    if is_error or envelope.get("ok") is not True:
        raise AssertionError(f"MCP {name} expected ok envelope, got {envelope.get('error')}")
    data = envelope.get("data")
    if not isinstance(data, dict):
        raise AssertionError(f"MCP {name} data was not an object")
    return data


async def call_error(session: ClientSession, name: str, arguments: dict | None = None) -> dict:
    is_error, envelope = await call(session, name, arguments)
    if not is_error or envelope.get("ok") is not False:
        raise AssertionError(f"MCP {name} expected error envelope, ok={envelope.get('ok')}")
    err = envelope.get("error")
    if not isinstance(err, dict) or "code" not in err or "message" not in err:
        raise AssertionError("MCP error envelope missing code/message")
    return err
