# MCP File Server & Notes Agent

A sandboxed MCP (Model Context Protocol) file server built with the official MCP Python SDK (`MCPServer`), plus a hardened terminal chat client that connects an LLM to it. The default model is `openai/gpt-oss-120b` on Groq, called through the OpenAI SDK.

It uses all three MCP primitives over stdio:

- **Tools** (the model decides when to call them): `list_files`, `read_file`, `write_file`, `edit_file`, `search_files`
- **Resources** (the client decides to load them): `notes://overview` and the template `notes://file/{+filename}`
- **Prompts** (the user picks them): `summarize_note`

## Project structure

```text
mcp-file-server/
├── notes/                  # Sandboxed workspace folder (created automatically, gitignored)
├── server.py               # MCP server: tools, resources, prompt, path/size safety
├── client.py               # Chat client with tool loop, @mentions, /summarize, and [y/N] confirmation
├── test_mcp_server.py      # Isolated pytest suite using tmp_path
├── eval_agent.py           # 6-task golden evaluation harness (pass rate, latency, tokens)
├── pyproject.toml          # Dependencies and pytest config (managed with uv)
├── .env.example            # Template for environment variables
└── .env                    # Local secrets (gitignored)
```

## Setup

You need Python (see `requires-python` in `pyproject.toml`), [uv](https://docs.astral.sh/uv/), and a Groq API key from [console.groq.com](https://console.groq.com).

```bash
uv sync
```

Copy `.env.example` to `.env` and add your key:

```env
GROQ_API_KEY=your_groq_api_key_here
```

### Optional environment variables

- `NOTES_DIR`: override the default `./notes` workspace folder
- `MODEL`: override the default model (`openai/gpt-oss-120b`)
- `OPENAI_BASE_URL`: override the OpenAI-compatible API endpoint
- `MAX_TOOL_STEPS`: max tool-calling iterations per turn (default `12`)
- `CONFIRM_WRITES`: set to `0` to skip `[y/N]` confirmation on `write_file` / `edit_file` (default `1`)
- `LOG_LEVEL`: client log level to `stderr` (default `INFO`)

## Run

You don't start `server.py` yourself. `client.py` launches it as a subprocess over stdio:

```bash
uv run client.py
```

Or from the parent directory:

```bash
uv --project mcp-file-server run mcp-file-server/client.py
```

### Ways to talk to it

| Input | What happens | MCP feature used |
|---|---|---|
| Plain text, e.g. `what files do I have?` | The model decides which tools to call | Tools |
| `@<file>` anywhere in a message, e.g. `compare @notes.txt and @projects/mcp.md` | The client fetches each unique file and appends its content to your message | Resource template |
| `/summarize <file>` at the start of a message | The client fetches the `summarize_note` prompt and sends it as your message | Prompt |
| `exit` or `quit` | Ends the session | |

At startup the client reads `notes://overview` into the system message and refreshes it automatically after any `write_file` or `edit_file` call. Each turn logs latency, tool-call count, and token usage to `stderr`.

## Server capabilities

### Tools

| Tool | What it does |
|---|---|
| `list_files(subfolder="")` | Lists files and folders in the notes folder or a subfolder. Folders end with `/` |
| `read_file(filename)` | Reads a UTF-8 text file up to 500 KB |
| `write_file(filename, content)` | Atomically creates or overwrites a text file, creating parent folders if needed |
| `edit_file(filename, old_text, new_text)` | Atomically replaces one exact snippet. Rejects empty `old_text` or ambiguous/missing matches |
| `search_files(query, subfolder="")` | Case-insensitive streaming search, returns `file:line: text` hits, stops at 50 matches |

### Resources and prompt

- `notes://overview`: file count, total size, and relative paths
- `notes://file/{+filename}`: read any UTF-8 note by URI (enforces the same 500 KB limit as `read_file`)
- `summarize_note(filename, style)`: prompt asking the model to read a file and summarize it

## Safety & reliability

- **Path sandboxing:** every path is resolved via `Path.resolve()` and checked against `BASE_DIR` by path components (`BASE_DIR in target.parents`). Escapes like `../server.py` or absolute paths outside `NOTES_DIR` return `Access denied`.
- **Size & encoding limits:** tools and `notes://file/...` enforce a 500 KB cap and valid UTF-8 before loading files.
- **Atomic writes:** `write_file` and `edit_file` write to a sibling temp file and swap via `os.replace`.
- **Human-in-the-loop writes:** `client.py` prompts `[y/N]` before executing `write_file` or `edit_file` (when `CONFIRM_WRITES=1`).
- **Loop & error guards:** tool loops are capped by `MAX_TOOL_STEPS`, malformed tool JSON is fed back to the model to recover, and failed API turns are rolled back cleanly.

## Tests & evaluation

Run the isolated `pytest` suite (uses `tmp_path` so `notes/` is never touched):

```bash
uv run pytest -v
```

Run the 6-task golden evaluation harness (measures task pass rate, latency, tool trajectory, and token usage against isolated temp directories):

```bash
uv run eval_agent.py
```

To inspect the server visually in MCP Inspector:

```bash
uv run mcp dev server.py
```