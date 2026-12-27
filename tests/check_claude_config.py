"""Used by the Windows workflow: launch the server from the config the installer wrote."""

import asyncio
import json
import os

from mcp import Client, StdioServerParameters, stdio_client

from music_curator.claude_config import SERVER_NAME, config_locations


async def main() -> None:
    entry = json.loads(config_locations()[-1].read_text(encoding="utf-8"))["mcpServers"][SERVER_NAME]
    async with Client(stdio_client(StdioServerParameters(**entry, env=dict(os.environ)))) as client:
        tools = (await client.list_tools()).tools
        status = (await client.call_tool("get_status", {})).structured_content
    assert len(tools) >= 22 and status["problem"]["code"] == "not_signed_in", status
    print(f"Server started from {entry['command']} with {len(tools)} tools")


asyncio.run(main())
