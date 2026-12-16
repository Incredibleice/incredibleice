"""Tools: functions the model may ask the harness to run.

How tool calling works (the heart of any agent):

  1. We send the model a list of tool definitions (name, description, JSON
     schema of the arguments) next to the messages.
  2. Instead of answering, the model may reply with tool_calls:
     "call read_file with {"path": "notes.md"}".
  3. The harness runs the function and appends a {"role": "tool"} message
     with the result.
  4. We call the model again; it now sees the result. Repeat until it
     answers in plain text (engine.py caps the number of rounds).

These two tools are read-only and confined to one folder (LAB_WORKSPACE),
which makes them safe to leave reachable from your phone. Writing files and
running commands are the next step; see ARCHITECTURE.md before adding them.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

MAX_READ_CHARS = 20_000      # a big file would eat the context window (and money)


class Toolbox:
    def __init__(self, workspace: Path):
        self.root = Path(workspace).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._funcs: dict[str, Callable[..., str]] = {
            "list_files": self.list_files,
            "read_file": self.read_file,
        }

    # ---- what the model is told ------------------------------------------------
    def definitions(self) -> list[dict[str, Any]]:
        return [
            {"type": "function", "function": {
                "name": "list_files",
                "description": "List files and folders in the lab workspace, relative to its root.",
                "parameters": {"type": "object", "properties": {
                    "path": {"type": "string", "description": "Folder inside the workspace; '.' for the root."}},
                    "required": []}}},
            {"type": "function", "function": {
                "name": "read_file",
                "description": f"Read a text file from the lab workspace (first {MAX_READ_CHARS} characters).",
                "parameters": {"type": "object", "properties": {
                    "path": {"type": "string", "description": "File path inside the workspace."}},
                    "required": ["path"]}}},
        ]

    # ---- running a call ----------------------------------------------------------
    def run(self, name: str, arguments: str) -> str:
        """Never raises: errors go back to the model as text so it can recover."""
        func = self._funcs.get(name)
        if not func:
            return f"Error: there is no tool named {name!r}."
        try:
            args = json.loads(arguments or "{}")
            return func(**args)
        except Exception as e:
            return f"Error: {type(e).__name__}: {e}"

    def _inside(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise PermissionError("path is outside the workspace")
        return p

    def list_files(self, path: str = ".") -> str:
        folder = self._inside(path)
        rows = [f"{c.relative_to(self.root).as_posix()}{'/' if c.is_dir() else ''}"
                for c in sorted(folder.iterdir())][:200]
        return "\n".join(rows) or "(empty folder)"

    def read_file(self, path: str) -> str:
        text = self._inside(path).read_text(encoding="utf-8", errors="replace")
        if len(text) > MAX_READ_CHARS:
            return text[:MAX_READ_CHARS] + f"\n[... cut: file has {len(text)} characters]"
        return text
