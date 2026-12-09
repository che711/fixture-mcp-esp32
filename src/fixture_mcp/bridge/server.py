"""MCP server: exposes the contract tools to any MCP client (LLM agent or test runner)."""

from __future__ import annotations

import json
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from fixture_mcp import __version__
from fixture_mcp.bridge.dispatcher import Dispatcher
from fixture_mcp.errors import FixtureError

INSTRUCTIONS = """\
This server drives an ESP32-S3 test fixture wired to a device under test.
Call fixture_info first: it lists the pins, relays, UART ports, ADC channels and I2C buses you may use,
with names that say what each one is connected to. The board refuses anything outside that list.
A failed call returns an error object with `code`, `message` and `details`; read `details` before retrying.
The run has a time limit; when it ends, the board switches everything back to the initial state.
"""


def _text(payload: dict[str, Any]) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]


def build_server(dispatcher: Dispatcher) -> Server[Any]:
    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=spec.input_schema(),
                    output_schema=spec.output_schema(),
                )
                for spec in dispatcher.tools()
            ]
        )

    async def call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            result = await dispatcher.call(params.name, params.arguments or {}, source="mcp")
        except FixtureError as exc:
            return types.CallToolResult(content=_text({"error": exc.to_dict()}), is_error=True)
        return types.CallToolResult(content=_text(result), structured_content=result)

    return Server(
        "fixture",
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )


async def serve_stdio(dispatcher: Dispatcher) -> None:
    """One MCP connection = one run: the board session opens before serving and closes after."""
    server = build_server(dispatcher)
    async with dispatcher:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
