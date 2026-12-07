"""MCP client. Starts the hostel MCP server over stdio and calls its tools."""
import json
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent


class McpToolServer:
    def __init__(self):
        self.tools: dict = {}
        self.session: ClientSession | None = None
        self._stack: AsyncExitStack | None = None

    async def __aenter__(self):
        self._stack = AsyncExitStack()
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "hostel.mcp_server"],
            env=dict(os.environ),  # pass HOSTEL_NOW and friends to the server
            cwd=str(ROOT),
        )
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        listed = await self.session.list_tools()
        self.tools = {t.name: t for t in listed.tools}
        return self

    async def __aexit__(self, *exc):
        await self._stack.aclose()

    async def call(self, name: str, args: dict) -> dict:
        result = await self.session.call_tool(name, args)
        text = "".join(getattr(c, "text", "") for c in result.content)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return {"status": "error", "message": text}
        return data if isinstance(data, dict) else {"status": "ok", "result": data}
