import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def run_tests():
    server_params = StdioServerParameters(command="uv", args=["run", "server.py"])

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            async def call(tool: str, args: dict) -> str:
                res = await session.call_tool(tool, arguments=args)
                return res.content[0].text

            print("--- 1. Write & Nested Subfolder ---")
            print(await call("write_file", {
                "filename": "projects/mcp.md",
                "content": "# MCP Plan\n- [ ] Build server\n- [ ] Test tools\n"
            }))
            print("Root list:\n" + await call("list_files", {}))
            print("Subfolder list:\n" + await call("list_files", {"subfolder": "projects"}))

            print("\n--- 2. Edit File (Success & Ambiguity Guard) ---")
            print(await call("edit_file", {
                "filename": "projects/mcp.md",
                "old_text": "- [ ] Build server",
                "new_text": "- [x] Build server"
            }))
            # Should fail safely because '- [ ]' or 'server' or newline could match multiple times if vague
            print(await call("edit_file", {
                "filename": "projects/mcp.md",
                "old_text": "- [",
                "new_text": "* ["
            }))

            print("\n--- 3. Search Across Files ---")
            print(await call("search_files", {"query": "build server"}))
            print(await call("search_files", {"query": "nonexistent_word"}))

            print("\n--- 4. Security & Edge Cases ---")
            print("Path traversal:", await call("read_file", {"filename": "../server.py"}))
            print("Write escape:", await call("write_file", {"filename": "../hack.txt", "content": "bad"}))
            print("Missing file:", await call("read_file", {"filename": "missing.txt"}))
            print("Read folder as file:", await call("read_file", {"filename": "projects"}))

asyncio.run(run_tests())
