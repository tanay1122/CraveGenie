"""Remote MCP server (official SDK, Streamable HTTP at exactly /mcp)."""
from .server import McpEndpoint, McpRuntime, build_mcp

__all__ = ["McpEndpoint", "McpRuntime", "build_mcp"]
