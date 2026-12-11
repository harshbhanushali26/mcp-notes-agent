import os
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PROJECT_DIR = Path(__file__).parent
MAX_SIZE = 500 * 1024


@asynccontextmanager
async def open_session(notes_dir: Path):
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "server.py"],
        cwd=PROJECT_DIR,
        env={**os.environ, "NOTES_DIR": str(notes_dir)},
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


async def call_tool(session: ClientSession, name: str, args: dict) -> str:
    res = await session.call_tool(name, arguments=args)
    return res.content[0].text


@pytest.mark.asyncio
async def test_tools_crud_and_search(tmp_path: Path):
    async with open_session(tmp_path) as session:
        msg = await call_tool(
            session,
            "write_file",
            {
                "filename": "projects/mcp.md",
                "content": "# MCP Plan\n- [ ] Build server\n- [ ] Test tools\n",
            },
        )
        assert "Saved 'projects/mcp.md'" in msg
        assert await call_tool(session, "list_files", {}) == "projects/"
        assert await call_tool(session, "list_files", {"subfolder": "projects"}) == "mcp.md"

        content = await call_tool(session, "read_file", {"filename": "projects/mcp.md"})
        assert "- [ ] Build server" in content

        # Edit: success, ambiguity, missing match, empty old_text
        edit_ok = await call_tool(
            session,
            "edit_file",
            {
                "filename": "projects/mcp.md",
                "old_text": "- [ ] Build server",
                "new_text": "- [x] Build server",
            },
        )
        assert edit_ok == "Updated 'projects/mcp.md'."

        edit_ambiguous = await call_tool(
            session,
            "edit_file",
            {"filename": "projects/mcp.md", "old_text": "- [", "new_text": "* ["},
        )
        assert "Found 2 matches" in edit_ambiguous

        edit_missing = await call_tool(
            session,
            "edit_file",
            {"filename": "projects/mcp.md", "old_text": "does not exist", "new_text": "x"},
        )
        assert "Text not found" in edit_missing

        edit_empty = await call_tool(
            session,
            "edit_file",
            {"filename": "projects/mcp.md", "old_text": "", "new_text": "x"},
        )
        assert edit_empty == "old_text cannot be empty."

        # Search: hit, miss, empty query
        hit = await call_tool(session, "search_files", {"query": "build server"})
        assert "projects/mcp.md:2: - [x] Build server" in hit

        miss = await call_tool(session, "search_files", {"query": "nonexistent_word"})
        assert "No matches found" in miss

        empty_q = await call_tool(session, "search_files", {"query": "   "})
        assert empty_q == "Query cannot be empty."


@pytest.mark.asyncio
async def test_security_limits_and_binary_files(tmp_path: Path):
    (tmp_path / "big.txt").write_bytes(b"a" * (MAX_SIZE + 1))
    (tmp_path / "image.bin").write_bytes(b"\xff\xfe\x00\x80")
    (tmp_path / "ok.txt").write_text("searchable hello", encoding="utf-8")

    async with open_session(tmp_path) as session:
        # Path traversal (relative and absolute)
        for bad_path in ["../server.py", str(PROJECT_DIR / "server.py")]:
            res = await call_tool(session, "read_file", {"filename": bad_path})
            assert "Access denied" in res

        write_escape = await call_tool(
            session, "write_file", {"filename": "../hack.txt", "content": "bad"}
        )
        assert "Access denied" in write_escape

        # Size limits on read, write, edit, and resource
        big_read = await call_tool(session, "read_file", {"filename": "big.txt"})
        assert "File too large" in big_read

        big_edit = await call_tool(
            session, "edit_file", {"filename": "big.txt", "old_text": "a", "new_text": "b"}
        )
        assert "File too large" in big_edit

        big_write = await call_tool(
            session,
            "write_file",
            {"filename": "too_big.txt", "content": "x" * (MAX_SIZE + 1)},
        )
        assert "Content too large" in big_write

        with pytest.raises(Exception):
            await session.read_resource("notes://file/big.txt")

        # Binary file handling
        bin_read = await call_tool(session, "read_file", {"filename": "image.bin"})
        assert "not a text file" in bin_read

        with pytest.raises(Exception):
            await session.read_resource("notes://file/image.bin")

        # Search skips binary/oversized files without crashing
        search_ok = await call_tool(session, "search_files", {"query": "hello"})
        assert "ok.txt:1: searchable hello" in search_ok


@pytest.mark.asyncio
async def test_resources_and_prompts(tmp_path: Path):
    (tmp_path / "notes.txt").write_text("hello world", encoding="utf-8")
    (tmp_path / "projects").mkdir()
    (tmp_path / "projects" / "mcp.md").write_text("# MCP Plan\n", encoding="utf-8")

    async with open_session(tmp_path) as session:
        resources = await session.list_resources()
        assert [str(r.uri) for r in resources.resources] == ["notes://overview"]

        overview = await session.read_resource("notes://overview")
        overview_text = overview.contents[0].text
        assert "Total files: 2" in overview_text
        assert "- notes.txt" in overview_text
        assert "- projects/mcp.md" in overview_text

        templates = await session.list_resource_templates()
        assert [t.uri_template for t in templates.resource_templates] == [
            "notes://file/{+filename}"
        ]

        file_res = await session.read_resource("notes://file/projects/mcp.md")
        assert file_res.contents[0].text == "# MCP Plan\n"

        prompts = await session.list_prompts()
        assert [p.name for p in prompts.prompts] == ["summarize_note"]

        prompt = await session.get_prompt(
            "summarize_note",
            arguments={"filename": "projects/mcp.md", "style": "3 short bullets"},
        )
        prompt_text = prompt.messages[0].content.text
        assert "projects/mcp.md" in prompt_text
        assert "3 short bullets" in prompt_text