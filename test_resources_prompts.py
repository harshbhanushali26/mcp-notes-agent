import asyncio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    server_params = StdioServerParameters(command="uv", args=["run", "server.py"])

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 1. List & read static resource
            resources = await session.list_resources()
            print("Resources:", [str(r.uri) for r in resources.resources])

            overview = await session.read_resource("notes://overview")
            print("\n--- notes://overview ---")
            print(overview.contents[0].text)

            # 2. List resource templates & read dynamic resource
            templates = await session.list_resource_templates()
            print("\nResource Templates:", [t.uri_template for t in templates.resource_templates])

            file_res = await session.read_resource("notes://file/projects/mcp.md")
            print("\n--- notes://file/projects/mcp.md ---")
            print(file_res.contents[0].text)

            # 3. List & fetch a prompt template
            prompts = await session.list_prompts()
            print("\nPrompts:", [p.name for p in prompts.prompts])

            prompt = await session.get_prompt(
                "summarize_note",
                arguments={"filename": "projects/mcp.md", "style": "3 short bullets"},
            )
            print("\n--- Generated Prompt ---")
            print(prompt.messages[0].content.text)

asyncio.run(main())
