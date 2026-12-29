"""Внешние инструменты по протоколу MCP: свой небольшой клиент, только `tools/list` и `tools/call`."""

from analyst.mcp.client import McpClient, McpError, Tool

__all__ = ["McpClient", "McpError", "Tool"]
