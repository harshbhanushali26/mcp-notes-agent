# import asyncio
# import json
# import os
# from openai import AsyncOpenAI
# from mcp import ClientSession, StdioServerParameters
# from mcp.client.stdio import stdio_client
# from dotenv import load_dotenv

# load_dotenv()

# MODEL = "openai/gpt-oss-120b"


# async def run_agent(user_prompt: str):

#     llm = AsyncOpenAI(
#         api_key=os.environ.get("GROQ_API_KEY"),
#         base_url="https://api.groq.com/openai/v1"
#     )

#     server_params = StdioServerParameters(
#         command="uv",
#         args=["run", "server.py"]
#     )

#     async with stdio_client (server_params) as (read, write):
#         async with ClientSession(read, write) as session:
#             await session.initialize()

#             # 1. Convert MCP tools into OpenAI function-calling schema
#             mcp_tools = await session.list_tools()
#             openai_tools = [
#                 {
#                     "type": "function",
#                     "function": {
#                         "name": tool.name,
#                         "description": tool.description or "",
#                         "parameters": tool.input_schema,
#                     },
#                 }
#                 for tool in mcp_tools.tools
#             ]

#             messages = [{"role": "user", "content": user_prompt}]

#             # 2. Agent loop
#             while True:
#                 response = await llm.chat.completions.create(
#                     model=MODEL,
#                     messages=messages,
#                     tools=openai_tools,
#                     tool_choice="auto",
#                 )

#                 msg = response.choices[0].message

#                 assistant_msg = {"role": "assistant", "content": msg.content}
#                 if msg.tool_calls:
#                     assistant_msg["tool_calls"] = [
#                         {
#                             "id": tc.id,
#                             "type": "function",
#                             "function": {
#                                 "name": tc.function.name,
#                                 "arguments": tc.function.arguments,
#                             },
#                         }
#                         for tc in msg.tool_calls
#                     ]
#                 messages.append(assistant_msg)


#                 # If no tool call then final answer and exit the loop
#                 if not msg.tool_calls:
#                     print("\nAgent:", msg.content)
#                     break

#                 # 3. Execute requested MCP tools
#                 for tool_call in msg.tool_calls:
#                     name = tool_call.function.name
#                     args = json.loads(tool_call.function.arguments or "{}")
#                     print(f"[Calling MCP Tool] {name}({args})")

#                     result = await session.call_tool(name, arguments=args)
#                     tool_output = result.content[0].text if result.content else ""

#                     messages.append({
#                         "role": "tool",
#                         "tool_call_id": tool_call.id,
#                         "content": tool_output,
#                     })


# if __name__ == "__main__":
#     prompt = "Search my notes for 'MCP', read that file, and mark 'Test tools' as done."
#     asyncio.run(run_agent(prompt))




import asyncio
import json
import os
import re
from dotenv import load_dotenv
from openai import AsyncOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

MODEL = "openai/gpt-oss-120b"


async def inject_at_mentions(session: ClientSession, user_text: str) -> str:
    """Replace @path/file.md mentions with content fetched via MCP Resource template."""
    mentions = re.findall(r"@([\w./-]+)", user_text)
    if not mentions:
        return user_text

    attached_blocks = []
    for filename in mentions:
        try:
            res = await session.read_resource(f"notes://file/{filename}")
            content = res.contents[0].text
            attached_blocks.append(f"\n--- Attached Resource: {filename} ---\n{content}\n--- End ---")
        except Exception as e:
            attached_blocks.append(f"\n[Could not attach @{filename}: {e}]")

    return user_text + "\n" + "\n".join(attached_blocks)


async def chat_loop():
    llm = AsyncOpenAI(
        api_key=os.environ.get("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
    )
    server_params = StdioServerParameters(command="uv", args=["run", "server.py"])

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 1. RESOURCE: Load workspace overview into system context at startup
            overview_res = await session.read_resource("notes://overview")
            workspace_overview = overview_res.contents[0].text

            # 2. TOOLS: Discover tools for the LLM
            mcp_tools = await session.list_tools()
            openai_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": tool.input_schema,
                    },
                }
                for tool in mcp_tools.tools
            ]

            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are a helpful notes assistant with access to a sandboxed notes folder.\n"
                        f"Current workspace overview:\n{workspace_overview}"
                    ),
                }
            ]

            print("=== MCP Notes Agent Ready ===")
            print("Commands: /summarize <file> | @<file> to attach | 'exit' to quit\n")

            while True:
                user_input = input("You: ").strip()
                if not user_input:
                    continue
                if user_input.lower() in {"exit", "quit"}:
                    break

                # 3. PROMPT: Trigger server-side prompt template with /summarize <filename>
                if user_input.startswith("/summarize "):
                    filename = user_input.removeprefix("/summarize ").strip()
                    prompt_res = await session.get_prompt(
                        "summarize_note",
                        arguments={"filename": filename, "style": "3 concise bullets"},
                    )
                    final_prompt = prompt_res.messages[0].content.text
                    print(f"[Loaded MCP Prompt] -> {final_prompt}")
                else:
                    # Also resolve any @filename resource mentions
                    final_prompt = await inject_at_mentions(session, user_input)
                    print(f"[Final message to model] -> {final_prompt}")

                messages.append({"role": "user", "content": final_prompt})

                # Agent tool-calling loop
                while True:
                    response = await llm.chat.completions.create(
                        model=MODEL,
                        messages=messages,
                        tools=openai_tools,
                        tool_choice="auto",
                    )
                    msg = response.choices[0].message

                    assistant_msg = {"role": "assistant", "content": msg.content}
                    if msg.tool_calls:
                        assistant_msg["tool_calls"] = [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": tc.function.arguments,
                                },
                            }
                            for tc in msg.tool_calls
                        ]
                    messages.append(assistant_msg)

                    if not msg.tool_calls:
                        print(f"\nAgent: {msg.content}\n")
                        break

                    for tool_call in msg.tool_calls:
                        name = tool_call.function.name
                        args = json.loads(tool_call.function.arguments or "{}")
                        print(f"[Calling MCP Tool] {name}({args})")

                        result = await session.call_tool(name, arguments=args)
                        tool_output = result.content[0].text if result.content else ""

                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": tool_output,
                        })


if __name__ == "__main__":
    asyncio.run(chat_loop())
