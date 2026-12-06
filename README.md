# MCP File Server & Notes Agent

A sandboxed MCP (Model Context Protocol) file server built with the official MCP Python SDK (`MCPServer`), plus a terminal chat client that connects an LLM to it. The model is `openai/gpt-oss-120b` on Groq, called through the OpenAI SDK with Groq's base URL.

I built it to learn MCP end to end. It uses all three MCP primitives over stdio:

- **Tools** (the model decides when to call them): `list_files`, `read_file`, `write_file`, `edit_file`, `search_files`
- **Resources** (the app decides to load them): `notes://overview` and the template `notes://file/{+filename}`
- **Prompts** (the user picks them): `summarize_note`

## Project structure

```text
mcp-file-server/
├── notes/                        # Sandboxed workspace folder (created automatically)
├── server.py                     # MCP server: tools, resources, prompt
├── client.py                     # Chat client that launches the server and talks to Groq
├── test_server.py                # Exercises the file tools and path security
├── test_resources_prompts.py     # Exercises the resources and the prompt
├── pyproject.toml                # Dependencies (managed with uv)
└── .env                          # GROQ_API_KEY
```

## Setup

You need Python (see `requires-python` in `pyproject.toml`), [uv](https://docs.astral.sh/uv/), and a Groq API key from [console.groq.com](https://console.groq.com).

```bash
uv sync
# or, from scratch:
uv add "mcp[cli]" openai python-dotenv
```

Create a `.env` file in the project root:

```env
GROQ_API_KEY=your_key_here
```

By default the server uses the `notes/` folder next to `server.py`. To use another folder, set the `NOTES_DIR` environment variable before running.

## Run

You don't start `server.py` yourself. `client.py` launches it as a subprocess over stdio.

```bash
uv run client.py
```

### Ways to talk to it

| Input | What happens | MCP feature used |
|---|---|---|
| Plain text, e.g. `what files do I have?` | The model decides which tools to call | Tools |
| `@<file>` anywhere in a message, e.g. `compare @notes.txt and @projects/mcp.md` | The client fetches each file and appends its content to your message before the model sees it | Resource template |
| `/summarize <file>` at the start of a message | The client asks the server for the `summarize_note` prompt and sends that text as your message | Prompt |
| `exit` or `quit` | Ends the session | |

`@` and `/` are a convention of this client, not part of MCP. MCP only says a server can offer resources and prompts. How a user triggers them is up to the client. The model never sees the symbols, only the final message.

At startup the client also reads `notes://overview` and puts it in the system message, so the model begins with a list of the files.

## How the client works

1. Starts `server.py` and opens a session.
2. Reads `notes://overview` into the system message.
3. Calls `tools/list` and converts each tool into the function-calling format Groq expects (`name`, `description`, and `inputSchema` as `parameters`).
4. For each user message, builds the final text (plain, `@` attachments, or the `/summarize` prompt).
5. Runs the tool-calling loop. The model asks for a tool, the client calls it on the server, and the result goes back as a `tool` message with the matching `tool_call_id`. This repeats until the model replies in plain text.

## Server capabilities

### Tools

| Tool | What it does |
|---|---|
| `list_files(subfolder="")` | Lists files and folders in the notes folder or a subfolder. Folders end with `/` |
| `read_file(filename)` | Reads a UTF-8 text file up to 500 KB |
| `write_file(filename, content)` | Creates or overwrites a text file, creating parent folders if needed |
| `edit_file(filename, old_text, new_text)` | Replaces one exact snippet. Refuses if the snippet matches zero or several times |
| `search_files(query, subfolder="")` | Case-insensitive search, returns `file:line: text` hits, stops at 50 matches |

### Resources and prompt

- `notes://overview`: file count, total size, and relative paths
- `notes://file/{+filename}`: read any note by URI, including nested paths
- `summarize_note(filename, style)`: a prompt asking the model to read a file and summarize it

## Safety

- **Path sandboxing:** every path from the model is resolved to an absolute path and checked against the notes folder by path components, not by string prefix. Anything outside, such as `../server.py`, returns "Access denied". This applies to reads and writes.
- **Size limits:** the tools check a file's size before reading it and cap written content at 500 KB.
- **Binary files:** `read_file`, `edit_file` and `search_files` reject or skip files that are not valid UTF-8.

## Tests

```bash
uv run test_server.py
uv run test_resources_prompts.py
```

Both scripts call the server directly and print the results, so no Groq calls are made. `test_server.py` writes `projects/mcp.md` into the notes folder, so run it against a test folder if you care about the contents of `notes/`.

To inspect the server visually, run it in MCP Inspector:

```bash
uv run mcp dev server.py
```

## Known limitations

- The overview is read once at startup. It can go out of date after the model writes or edits files.
- `write_file` and `edit_file` change files without asking for confirmation.
- The tool-calling loop has no maximum number of steps.
- The `notes://file/...` resource has no size limit and no binary-file check, unlike `read_file`.
- The `@` pattern matches anywhere in the text, so something like an email address is treated as a file mention. File names with spaces are not supported.
- The model sometimes calls `read_file` on a file that was already attached.
- The model may rewrite a whole file with `write_file` instead of using `edit_file`.