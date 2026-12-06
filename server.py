import os
from pathlib import Path

from mcp.server import MCPServer

BASE_DIR = Path(os.environ.get("NOTES_DIR", Path(__file__).parent / "notes")).resolve()
BASE_DIR.mkdir(parents=True, exist_ok=True)
MAX_SIZE = 500 * 1024   # 500 KB

mcp = MCPServer("file-server")


# ===================================================
# Helper functions
# ===================================================


def _safe_path(name: str) -> Path:
    """Resolve name under BASE_DIR. Raise ValueError if it escapes."""

    target = (BASE_DIR / name).resolve()
    if target != BASE_DIR and BASE_DIR not in target.parents:
        raise ValueError(f"Access denied: '{name}' is outside the allowed folder.")
    return target

# ===================================================
# Tools
# ===================================================


@mcp.tool()
def list_files(subfolder: str = "") -> str:
    """List files and folders in the notes folder or one of its subfolders.
    Folders end with '/'."""

    try:
        target = _safe_path(subfolder)
    except ValueError as e:
        return str(e)

    if not target.exists():
        return f"Folder not found: '{subfolder}'"
    if not target.is_dir():
        return f"'{subfolder}' is a file, not a folder. Use read_file instead."

    entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    lines = [p.name + "/" if p.is_dir() else p.name for p in entries]
    return "\n".join(lines) if lines else "(empty folder)"


@mcp.tool()
def read_file(filename: str) -> str:
    """Read a text file from the notes folder. Max size 500 KB."""
    try:
        target = _safe_path(filename)
    except ValueError as e:
        return str(e)

    if not target.exists():
        return f"File not found: '{filename}'. Try list_files to see what exists."
    if target.is_dir():
        return f"'{filename}' is a folder. Use list_files to see its contents."

    size = target.stat().st_size  # checked before reading
    if size > MAX_SIZE:
        return f"File too large: {size // 1024} KB (limit is {MAX_SIZE // 1024} KB)."

    try:
        return target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "File not supported: not a text file. Try .txt, .md or similar."


@mcp.tool()
def write_file(filename: str, content: str) -> str:
    """Create a new text file or overwrite an existing one in the notes folder."""

    try:
        target = _safe_path(filename)
    except ValueError as e:
        return str(e)

    if target.exists() and target.is_dir():
        return f"'{filename}' is a folder, not a file."

    size = len(content.encode("utf-8"))
    if size > MAX_SIZE:
        return f"Content too large: {size // 1024} KB (limit is {MAX_SIZE // 1024} KB)."

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Saved '{filename}' ({size} bytes)."


@mcp.tool()
def edit_file(filename: str, old_text: str, new_text: str) -> str:
    """Replace an exact snippet of text inside an existing file.
    old_text must match uniquely so unintended edits are prevented."""

    try:
        target = _safe_path(filename)
    except ValueError as e:
        return str(e)

    if not target.exists():
        return f"File not found: '{filename}'. Try list_files to see what exists."
    if target.is_dir():
        return f"'{filename}' is a folder, not a file."

    try:
        text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return "File not supported: not a text file."

    matches = text.count(old_text)
    if matches == 0:
        return f"Text not found in '{filename}'. Use read_file to check exact wording."
    if matches > 1:
        return f"Found {matches} matches in '{filename}'. Provide more surrounding context in old_text so it matches once."

    updated = text.replace(old_text, new_text, 1)
    if len(updated.encode("utf-8")) > MAX_SIZE:
        return f"Edit rejected: resulting file exceeds {MAX_SIZE // 1024} KB limit."

    target.write_text(updated, encoding="utf-8")
    return f"Updated '{filename}'."


@mcp.tool()
def search_files(query: str, subfolder: str = "") -> str:
    """Search for a case-insensitive keyword or phrase across all text files."""

    if not query.strip():
        return "Query cannot be empty."

    try:
        root = _safe_path(subfolder)
    except ValueError as e:
        return str(e)

    if not root.exists() or not root.is_dir():
        return f"Folder not found: '{subfolder}'"

    needle = query.lower()
    hits = []

    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.stat().st_size > MAX_SIZE:
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue

        rel_path = path.relative_to(BASE_DIR).as_posix()
        for line_no, line in enumerate(lines, start=1):
            if needle in line.lower():
                hits.append(f"{rel_path}:{line_no}: {line.strip()}")
                if len(hits) >= 50:
                    return "\n".join(hits) + "\n... (truncated at 50 matches)"

    return "\n".join(hits) if hits else f"No matches found for '{query}'."


@mcp.resource("notes://overview")
def notes_overview() -> str:
    """Live overview of all files and total size in the notes workspace."""
    files = sorted(p for p in BASE_DIR.rglob("*") if p.is_file())
    if not files:
        return "Workspace is empty (0 files)."

    total_bytes = sum(p.stat().st_size for p in files)
    rel_paths = [f"- {p.relative_to(BASE_DIR).as_posix()}" for p in files]
    return (
        f"Total files: {len(files)} ({total_bytes} bytes)\n"
        + "\n".join(rel_paths)
    )


@mcp.resource("notes://file/{+filename}")
def note_resource(filename: str) -> str:
    """Dynamic resource template to read any note directly by URI."""
    target = _safe_path(filename)
    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"Note not found: '{filename}'")
    return target.read_text(encoding="utf-8")


# ===================================================
# Prompts
# ===================================================


@mcp.prompt()
def summarize_note(filename: str, style: str = "bullet points") -> str:
    """Generate a structured prompt instructing the AI to read and summarize a note."""
    return (
        f"Read the file '{filename}' using read_file, then summarize its key points "
        f"and any pending tasks in {style}."
    )



if __name__ == "__main__":
    mcp.run()  # stdio transport
