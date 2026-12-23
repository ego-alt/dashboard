"""Tools that belong to no one app: the time."""

from __future__ import annotations

from datetime import datetime

from mcp.server.mcpserver import MCPServer

from ..common import READ, Deps


def register(server: MCPServer, deps: Deps) -> None:
    @server.tool(
        name="current_time",
        annotations=READ,
        description="The current local date, time, weekday and time zone at home.",
    )
    async def current_time() -> str:
        return f"{datetime.now(deps.home_zone):%A %Y-%m-%d %H:%M} ({deps.config.timezone})"
