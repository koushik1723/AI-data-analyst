"""End-to-end check: start server.py over stdio as an MCP client would, list its tools,
and call them. Needs the API running and ANALYST_USERNAME / ANALYST_PASSWORD set.

Run from mcp_server/:  .venv\\Scripts\\python.exe check_client.py "your question"
"""
import asyncio
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent


async def main(question: str) -> None:
    params = StdioServerParameters(command=sys.executable, args=[str(HERE / "server.py")],
                                   env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            for tool in tools.tools:
                print(f"tool: {tool.name} (read-only: {tool.annotations.read_only_hint})")

            first = await session.call_tool("ask_data_analyst", {"question": question})
            text = first.content[0].text
            print("\n--- ask_data_analyst ---\n" + text)

            thread_id = text.rsplit("thread_id: ", 1)[1].split()[0]
            follow = await session.call_tool("ask_data_analyst",
                                             {"question": "And the month before?", "thread_id": thread_id})
            print("\n--- follow-up ---\n" + follow.content[0].text.split("\n")[0])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "Which region's sales dropped last month?"))
