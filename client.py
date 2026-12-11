import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from dotenv import load_dotenv
from openai import AsyncOpenAI
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

MODEL = os.environ.get("MODEL", "openai/gpt-oss-120b")
BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.groq.com/openai/v1")
MAX_TOOL_STEPS = int(os.environ.get("MAX_TOOL_STEPS", "12"))
CONFIRM_WRITES = os.environ.get("CONFIRM_WRITES", "1") != "0"
BASE_DIR = Path(__file__).parent
MUTATING_TOOLS = {"write_file", "edit_file"}

logging.basicConfig(
    stream=sys.stderr,
    level=logging.WARNING,
    format="%(asctime)s [client] %(levelname)s %(message)s",
)
logger = logging.getLogger("mcp-notes-client")
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())


def build_system_message(workspace_overview: str) -> dict:
    return {
        "role": "system",
        "content": (
            "You are a helpful notes assistant with access to a sandboxed notes folder.\n"
            "If a file's contents are already included under '--- Attached Resource: ... ---', "
            "do not call read_file on it again unless it was modified afterward.\n"
            f"Current workspace overview:\n{workspace_overview}"
        ),
    }


async def inject_at_mentions(session: ClientSession, user_text: str) -> str:
    """Replace @path/file.md mentions with content fetched via MCP Resource template."""
    raw_mentions = re.findall(r"(?<!\S)@([\w./-]+)", user_text)
    mentions = list(dict.fromkeys(raw_mentions))  # deduplicate while preserving order
    if not mentions:
        return user_text

    attached_blocks = []
    attached_names = []
    for filename in mentions:
        try:
            res = await session.read_resource(f"notes://file/{filename}")
            content = res.contents[0].text
            attached_blocks.append(f"\n--- Attached Resource: {filename} ---\n{content}\n--- End ---")
            attached_names.append(filename)
        except Exception as e:
            attached_blocks.append(f"\n[Could not attach @{filename}: {e}]")

    if attached_names:
        print(f"[Attached resources: {', '.join(attached_names)}]")

    return user_text + "\n" + "\n".join(attached_blocks)


def extract_tool_output(result) -> str:
    if not getattr(result, "content", None):
        return ""
    parts = [block.text for block in result.content if hasattr(block, "text")]
    text = "\n".join(parts)
    if getattr(result, "isError", False):
        return f"Tool error: {text}"
    return text


async def confirm_mutation(name: str, args: dict) -> bool:
    """Ask the user before executing write_file or edit_file."""
    if not CONFIRM_WRITES:
        return True

    filename = args.get("filename", "<unknown>")
    if name == "write_file":
        content = args.get("content", "")
        print(f"\n[Confirm] write_file -> '{filename}' ({len(content)} chars)")
    elif name == "edit_file":
        old_preview = repr(args.get("old_text", ""))[:80]
        new_preview = repr(args.get("new_text", ""))[:80]
        print(f"\n[Confirm] edit_file -> '{filename}': {old_preview} -> {new_preview}")

    try:
        answer = (await asyncio.to_thread(input, "Allow this change? [y/N]: ")).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes"}


async def chat_loop():
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise SystemExit("Error: GROQ_API_KEY is not set. Copy .env.example to .env and add your key.")

    llm = AsyncOpenAI(api_key=api_key, base_url=BASE_URL)
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "server.py"],
        cwd=BASE_DIR,
    )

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

            messages = [build_system_message(workspace_overview)]

            print("=== MCP Notes Agent Ready ===")
            print("Commands: /summarize <file> | @<file> to attach | 'exit' to quit\n")

            while True:
                try:
                    user_input = (await asyncio.to_thread(input, "You: ")).strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break

                if not user_input:
                    continue
                if user_input.lower() in {"exit", "quit"}:
                    break

                # 3. PROMPT: Trigger server-side prompt template with /summarize <filename>
                if user_input.startswith("/summarize"):
                    filename = user_input.removeprefix("/summarize").strip()
                    if not filename:
                        print("Usage: /summarize <filename>")
                        continue
                    try:
                        prompt_res = await session.get_prompt(
                            "summarize_note",
                            arguments={"filename": filename, "style": "3 concise bullets"},
                        )
                        final_prompt = prompt_res.messages[0].content.text
                        print(f"[Loaded MCP Prompt] -> {final_prompt}")
                    except Exception as e:
                        print(f"[Prompt Error] {e}")
                        continue
                else:
                    final_prompt = await inject_at_mentions(session, user_input)

                turn_start_idx = len(messages)
                messages.append({"role": "user", "content": final_prompt})

                # Agent tool-calling loop
                workspace_mutated = False
                cancelled_by_user = False
                turn_start = time.perf_counter()
                prompt_tokens = 0
                completion_tokens = 0
                tool_calls_count = 0

                for step in range(MAX_TOOL_STEPS):
                    try:
                        response = await llm.chat.completions.create(
                            model=MODEL,
                            messages=messages,
                            tools=openai_tools,
                            tool_choice="auto",
                        )
                    except Exception as e:
                        logger.error("LLM request failed: %s", e)
                        print(f"\n[LLM Error] {e}\n")
                        del messages[turn_start_idx:]
                        break

                    if getattr(response, "usage", None):
                        prompt_tokens += response.usage.prompt_tokens or 0
                        completion_tokens += response.usage.completion_tokens or 0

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
                        tool_calls_count += 1
                        try:
                            args = json.loads(tool_call.function.arguments or "{}")
                        except json.JSONDecodeError as e:
                            tool_output = f"Error: invalid JSON arguments ({e}). Please fix and retry."
                        else:
                            if name in MUTATING_TOOLS and not await confirm_mutation(name, args):
                                tool_output = "Action cancelled by user."
                                cancelled_by_user = True
                            else:
                                print(f"[Calling MCP Tool] {name}({args})")
                                try:
                                    result = await session.call_tool(name, arguments=args)
                                    tool_output = extract_tool_output(result)
                                    if name in MUTATING_TOOLS and not getattr(result, "isError", False):
                                        workspace_mutated = True
                                except Exception as e:
                                    tool_output = f"Tool execution error: {e}"

                        messages.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "content": tool_output,
                        })

                    if cancelled_by_user:
                        print("\nAgent: Cancelled — no files were changed.\n")
                        break
                else:
                    print(f"\n[Stopped] Reached max tool steps ({MAX_TOOL_STEPS}).\n")

                elapsed = time.perf_counter() - turn_start
                logger.info(
                    "Turn stats: %.2fs | %d tool call(s) | tokens: %d in / %d out",
                    elapsed,
                    tool_calls_count,
                    prompt_tokens,
                    completion_tokens,
                )

                # Refresh system overview if files were written or edited
                if workspace_mutated:
                    try:
                        overview_res = await session.read_resource("notes://overview")
                        messages[0] = build_system_message(overview_res.contents[0].text)
                    except Exception as e:
                        logger.warning("Could not refresh workspace overview: %s", e)


if __name__ == "__main__":
    asyncio.run(chat_loop())